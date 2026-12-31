"""Runs the rendered Meilisearch in Docker with the keys that the chart computed."""

import base64
import json
import time
import unittest

import yaml
from chart import find, helm, render
from pod import Pod

DEFINITION = render("lab")


def keys() -> dict[str, str]:
    """A fresh pair, as each new installation gets it."""
    items = [i for i in yaml.safe_load_all(helm("lab").stdout) if i]
    return {name: base64.b64decode(value).decode() for name, value in find(items, "Secret", "uniffy-search")["data"].items()}


class Server(Pod):
    def __init__(self) -> None:
        super().__init__(DEFINITION, "search", keys())

    def ask(self, key: str, method: str, path: str, data: object = None) -> tuple[int, dict]:
        body = ("--data-binary", json.dumps(data)) if data is not None else ()
        result = self.run("curl", "-s", "-X", method, "-H", f"Authorization: Bearer {key}", "-H", "Content-Type: application/json", *body, "-w", "\n%{http_code}", f"http://127.0.0.1:7700/{path}")
        text, _, status = result.stdout.rpartition("\n")
        return int(status), json.loads(text or "{}")

    def finish(self, answer: tuple[int, dict]) -> None:
        for _ in range(100):
            task = self.ask(self.secrets["UNIFFY_MEILISEARCH_API_KEY"], "GET", f"tasks/{answer[1]['taskUid']}")[1]
            if task["status"] in ("succeeded", "failed"):
                assert task["status"] == "succeeded", task
                return
            time.sleep(0.05)
        raise AssertionError(task)

    def fill(self) -> None:
        self.finish(self.ask(self.secrets["UNIFFY_MEILISEARCH_MASTER_KEY"], "POST", "indexes", {"uid": "uniffy", "primaryKey": "id"}))
        self.finish(self.ask(self.secrets["UNIFFY_MEILISEARCH_API_KEY"], "POST", "indexes/uniffy/documents", [{"id": 1, "title": "Quarterly secret-plan"}]))

    def hits(self) -> int:
        return len(self.ask(self.secrets["UNIFFY_MEILISEARCH_API_KEY"], "POST", "indexes/uniffy/search", {"q": "secret-plan"})[1].get("hits", []))


class Search(unittest.TestCase):
    def setUp(self) -> None:
        self.server = Server()
        self.addCleanup(self.server.remove)
        self.setup_log = self.server.start()
        self.server.fill()

    def test_the_key_of_the_app_is_limited(self) -> None:
        app = self.server.secrets["UNIFFY_MEILISEARCH_API_KEY"]
        self.assertEqual(self.server.hits(), 1)
        self.assertEqual(self.server.ask(app, "GET", "indexes/uniffy/settings")[0], 200)
        self.assertEqual(self.server.ask(app, "POST", "indexes/uniffy/documents/delete-batch", [2])[0], 202)
        for method, path, data in (
            ("PATCH", "indexes/uniffy/settings", {"stopWords": []}),
            ("DELETE", "indexes/uniffy", None),
            ("POST", "indexes", {"uid": "other"}),
            ("POST", "indexes/other/search", {"q": ""}),
            ("GET", "keys", None),
            ("POST", "dumps", None),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.server.ask(app, method, path, data)[0], 403)
        self.assertIn(self.server.ask("", "POST", "indexes/uniffy/search", {"q": ""})[0], (401, 403))
        log = self.setup_log + self.server.log()
        for secret in (*self.server.secrets.values(), "secret-plan"):
            self.assertNotIn(secret, log)

    def test_the_index_outlives_new_keys_and_a_crash(self) -> None:
        old = self.server.secrets
        self.server.stop()
        self.server.secrets = keys()
        self.server.start()
        self.assertEqual(self.server.hits(), 1)
        for key in old.values():
            self.assertEqual(self.server.ask(key, "GET", "indexes/uniffy/settings")[0], 403)
        self.server.kill()
        self.server.start()
        self.assertEqual(self.server.hits(), 1)


if __name__ == "__main__":
    unittest.main()
