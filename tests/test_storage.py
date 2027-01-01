"""Runs the rendered object storage in Docker and checks what each login may do."""

import base64
import hashlib
import re
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from chart import render
from pod import Pod

DEFINITION = render("lab")
PROCESSES = ("api", "core", "egress", "media", "migrate")
BULK_DELETE = "<Delete><Object><Key>org/kept</Key></Object></Delete>"
# Request, and the processes that may do it.
RIGHTS = {
    ("PUT", "org/{process}", "x"): {"api", "egress"},
    ("POST", "org/{process}.bin?uploads=", ""): {"api", "egress"},
    ("PUT", "media/{process}", "x"): {"api", "egress", "media"},
    ("PUT", "system/{process}", "x"): {"api", "core", "egress"},
    ("PUT", "media/%2e%2e/org/{process}-outside", "x"): {"api", "egress"},
    ("GET", "org/kept", ""): {"api", "core", "egress", "media"},
    ("DELETE", "org/{process}-gone", ""): {"core"},
    ("POST", "?delete=", BULK_DELETE.replace("kept", "gone")): {"core"},
    ("GET", "?list-type=2", ""): {"core", "migrate"},
    ("GET", "?policy=", ""): set(),
    ("PUT", "?versioning=", "<VersioningConfiguration><Status>Enabled</Status></VersioningConfiguration>"): set(),
}


class Server(Pod):
    def __init__(self) -> None:
        super().__init__(DEFINITION, "storage", {})
        self.new_passwords()

    def new_passwords(self) -> None:
        self.secrets = {f"UNIFFY_S3_SECRET_KEY_{process.upper()}": uuid.uuid4().hex for process in PROCESSES}

    def request(self, process: str, method: str, path: str, data: str = "", *options: str, password: str | None = None) -> tuple[int, str]:
        login = f"uniffy-{process}:{password or self.secrets.get(f'UNIFFY_S3_SECRET_KEY_{process.upper()}')}"
        digest = base64.b64encode(hashlib.md5(data.encode()).digest()).decode()
        result = self.run(
            "curl", "-s", "-m", "10", "-X", method, "--aws-sigv4", "aws:amz:us-east-1:s3", "-u", login, "-H", "x-amz-content-sha256: UNSIGNED-PAYLOAD",
            "-H", f"Content-MD5: {digest}", *options, *(("--data-binary", data) if data else ()), "-w", "\n%{http_code}", f"http://127.0.0.1:9000/{path}",
        )
        body, _, status = result.stdout.rpartition("\n")
        # A bulk delete answers 200 and names what it refused in the body.
        return (403 if "<Code>AccessDenied</Code>" in body else int(status)), body

    def file(self, process: str, method: str, name: str, *args: str, **kwargs: str) -> int:
        return self.request(process, method, f"uniffy-files/{name}", *args, **kwargs)[0]


class StorageRights(unittest.TestCase):
    server: Server
    setup_log: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = Server()
        cls.addClassCleanup(cls.server.remove)
        cls.setup_log = cls.server.start()
        assert cls.server.file("api", "PUT", "org/kept", "content") == 200

    def test_each_process_has_only_its_rights(self) -> None:
        with ThreadPoolExecutor(8) as pool:
            answers = {
                (request, process): pool.submit(self.server.file, process, request[0], request[1].format(process=process), request[2])
                for request in RIGHTS for process in PROCESSES
            }
        for (request, process), answer in answers.items():
            with self.subTest(request[:2], process=process):
                self.assertEqual(answer.result() < 300, process in RIGHTS[request], answer.result())
        self.assertEqual(self.server.request("api", "GET", "uniffy-files/org/kept")[1], "content")

    def test_uploads_in_parts(self) -> None:
        upload = re.search("<UploadId>(.+?)<", self.server.request("api", "POST", "uniffy-files/org/parts.bin?uploads=")[1])[1]
        self.assertEqual(self.server.file("api", "PUT", f"org/parts.bin?partNumber=1&uploadId={upload}", "part"), 200)
        self.assertEqual(self.server.file("api", "GET", f"org/parts.bin?uploadId={upload}"), 200)
        self.assertEqual(self.server.file("media", "DELETE", f"org/parts.bin?uploadId={upload}"), 403)
        self.assertEqual(self.server.file("api", "DELETE", f"org/parts.bin?uploadId={upload}"), 204)

    def test_copies_need_both_rights(self) -> None:
        source = ("", "-H", "x-amz-copy-source: /uniffy-files/org/kept")
        self.assertEqual(self.server.file("api", "PUT", "org/copy", *source), 200)
        self.assertEqual(self.server.file("media", "PUT", "media/copy", *source), 200)
        self.assertEqual(self.server.file("media", "PUT", "org/copy-by-media", *source), 403)

    def test_nobody_manages_the_server(self) -> None:
        for process in PROCESSES:
            with self.subTest(process):
                self.assertEqual(self.server.request(process, "PUT", "other-bucket")[0], 403)
                self.assertEqual(self.server.request(process, "GET", "rustfs/admin/v3/list-users")[0], 403)

    def test_nobody_enters_without_a_login(self) -> None:
        self.assertEqual(self.server.run("curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "http://127.0.0.1:9000/uniffy-files/org/kept").stdout, "403")
        self.assertEqual(self.server.file("api", "GET", "org/kept", password=self.server.secrets["UNIFFY_S3_SECRET_KEY_CORE"]), 403)
        self.assertEqual(self.server.file("root", "GET", "org/kept", password="rustfsadmin"), 403)

    def test_the_log_shows_no_password(self) -> None:
        root = self.server.run("cat", "/run/rustfs/password").stdout.strip()
        self.assertRegex(root, "^[0-9a-f]{64}$")
        for password in (root, *self.server.secrets.values()):
            self.assertNotIn(password, self.setup_log + self.server.log())


class StorageVolume(unittest.TestCase):
    def test_files_outlive_new_passwords_and_a_crash(self) -> None:
        server = Server()
        self.addCleanup(server.remove)
        server.start()
        root = server.run("cat", "/run/rustfs/password").stdout
        self.assertEqual(server.file("api", "PUT", "org/kept", "content"), 200)
        old = dict(server.secrets)
        server.stop()
        server.new_passwords()
        server.start()
        self.assertNotEqual(server.run("cat", "/run/rustfs/password").stdout, root)
        for process in ("api", "core", "egress", "media"):
            self.assertEqual(server.file(process, "GET", "org/kept"), 200)
            self.assertEqual(server.file(process, "GET", "org/kept", password=old[f"UNIFFY_S3_SECRET_KEY_{process.upper()}"]), 403)
        server.kill()
        server.start()
        self.assertEqual(server.request("api", "GET", "uniffy-files/org/kept"), (200, "content"))


if __name__ == "__main__":
    unittest.main()
