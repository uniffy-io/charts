"""Runs the rendered Valkey pod in Docker and checks what each user may do."""

import unittest
from concurrent.futures import ThreadPoolExecutor

from chart import docker, pods, render
from pod import Pod

DEFINITION = render("full")


KEYS = [e["valueFrom"]["secretKeyRef"]["key"] for e in pods(DEFINITION)["valkey"]["initContainers"][0]["env"]]


class Server(Pod):
    def __init__(self) -> None:
        self.passwords = {key: f"pw {i} $'\"" for i, key in enumerate(KEYS)}
        super().__init__(DEFINITION, "valkey", self.passwords)

    def ask(self, user: str, password: str, *command: str, database: int = 0) -> str:
        # An accepted subscription would wait for messages forever.
        result = self.run("timeout", "2", "valkey-cli", "--no-auth-warning", "-n", str(database), "--user", user, "--pass", password, *command)
        return (result.stdout + result.stderr).strip()


class ValkeyUsers(unittest.TestCase):
    server: Server

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = Server()
        # Also after a failed start, so that no container stays behind.
        cls.addClassCleanup(cls.server.remove)
        cls.server.start()

    def check(self, user: str, key: str, allowed: list[str], refused: list[str], database: int = 0) -> None:
        def run(command: str) -> str:
            return self.server.ask(user, self.server.passwords[key], *command.split(), database=database)

        with ThreadPoolExecutor(8) as pool:
            answers = dict(zip(allowed + refused, pool.map(run, allowed + refused), strict=True))
        for command in allowed:
            with self.subTest(user=user, allowed=command):
                # INFO counts refusals by name, so only the first line tells.
                self.assertNotRegex(answers[command].partition("\n")[0], "NOPERM|ACL failure|WRONGPASS|NOAUTH")
        for command in refused:
            with self.subTest(user=user, refused=command):
                self.assertRegex(answers[command], "NOPERM|ACL failure")

    def test_nobody_enters_without_a_login(self) -> None:
        self.assertIn("NOAUTH", docker("exec", self.server.name, "valkey-cli", "ping"))
        self.assertIn("WRONGPASS", self.server.ask("default", "", "ping"))
        self.assertIn("NOPERM", self.server.ask("probe", "probe", "get", "a"))

    def test_app_users(self) -> None:
        for process in ("api", "core", "egress"):
            self.check(
                f"uniffy-{process}",
                f"UNIFFY_VALKEY_PASSWORD_{process.upper()}",
                ["set a 1", "info server", "config get maxmemory-policy", "publish realtime:doc:x 1", "xadd s * a 1", "dbsize"],
                ["keys *", "flushall", "config set maxmemory 1", "acl list", "shutdown"],
            )
            self.assertIn("NOPERM", self.server.ask(f"uniffy-{process}", self.server.passwords[f"UNIFFY_VALKEY_PASSWORD_{process.upper()}"], "get", "a", database=1))

    def test_media_reaches_only_its_queue(self) -> None:
        self.check(
            "uniffy-media",
            "UNIFFY_VALKEY_PASSWORD_MEDIA",
            [
                "zadd uniffy:queue:media 1 media:1",
                "zrangebyscore uniffy:queue:media -inf +inf",
                "incrby arq:retry:media:1 1",
                "psetex arq:in-progress:media:1 1000 1",
                "get arq:job:media:1",
                "zrange arq:abort 0 -1",
                "psetex uniffy:queue:media:health-check 1000 ok",
                "xadd uniffy:media:results * job 1",
            ],
            [
                "zadd uniffy:queue:core 1 x",
                "get arq:job:egress:1",
                "get auth:session",
                "xrange uniffy:media:results - +",
                "publish notifications:x 1",
                "subscribe realtime:doc:x",
                "eval return(1) 0",
                "scan 0",
                "info",
                "keys *",
            ],
        )

    def test_livekit_and_the_app_do_not_meet(self) -> None:
        self.server.ask("uniffy-api", self.server.passwords["UNIFFY_VALKEY_PASSWORD_API"], "set", "secret", "1")
        self.check(
            "livekit",
            "UNIFFY_LIVEKIT_VALKEY_PASSWORD",
            [
                "hset rooms a 1",
                "set room_lock:a 1 nx",
                "publish Room|DeleteRoom|a|REQ 1",
                "eval return(server.call('dbsize')) 0",
                "client setinfo lib-name x",
            ],
            [
                "select 0",
                "eval return(server.call('select',0)) 0",
                "move rooms 0",
                "copy rooms rooms db 0",
                "swapdb 0 1",
                "publish notifications:x 1",
                "subscribe notifications:x",
                "psubscribe *",
                "pubsub channels",
                "script flush",
                "function flush",
                "flushall",
                "keys *",
                "info",
                "acl list",
            ],
            database=1,
        )
        for process in ("api", "core", "egress"):
            self.check(
                f"uniffy-{process}",
                f"UNIFFY_VALKEY_PASSWORD_{process.upper()}",
                ["publish notifications:x 1", "psubscribe org_deks:invalidate:*"],
                ["publish Room|DeleteRoom|a|REQ 1", "subscribe Room|DeleteRoom|a|REQ", "psubscribe *", "psubscribe *|*", "select 1"],
            )

    def test_extra_user(self) -> None:
        self.check("exporter", "UNIFFY_VALKEY_PASSWORD_EXPORTER", ["info", "acl log"], ["get a", "acl list"])


if __name__ == "__main__":
    unittest.main()
