"""Runs the rendered PostgreSQL pod in Docker through first start, restart, crash and reinstall."""

import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from chart import docker, render
from pod import Pod

DEFINITION = render("lab")
USERS = {
    "uniffy_owner": "UNIFFY_POSTGRES_MIGRATION_PASSWORD",
    "uniffy_api": "UNIFFY_POSTGRES_PASSWORD_API",
    "uniffy_core": "UNIFFY_POSTGRES_PASSWORD_CORE",
    "uniffy_egress": "UNIFFY_POSTGRES_PASSWORD_EGRESS",
}


class Server(Pod):
    def __init__(self) -> None:
        self.new_passwords()
        # The value set asks for more connections than a small machine can hold.
        super().__init__(DEFINITION, "postgres", self.keys(), replace=("'1000000'", "'123'"))

    def new_passwords(self) -> None:
        self.passwords = {user: f"{uuid.uuid4().hex} $'\"\\" for user in USERS}
        self.secrets = self.keys()

    def keys(self) -> dict[str, str]:
        return {key: self.passwords[user] for user, key in USERS.items()}

    def query(self, user: str, sql: str, password: str | None = None, database: str = "uniffy") -> str:
        env = {"PGPASSWORD": self.passwords.get(user, "") if password is None else password}
        result = self.run("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", user, "-d", database, "-c", sql, env=env)
        return (result.stdout + result.stderr).strip()

    def admin(self, sql: str) -> str:
        return docker("exec", self.name, "psql", "-XAtq", "-U", "postgres", "-d", "uniffy", "-c", sql)


class PostgresUsers(unittest.TestCase):
    server: Server
    setup_log: str

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = Server()
        cls.addClassCleanup(cls.server.remove)
        cls.setup_log = cls.server.start()

    def test_every_user_enters_with_its_own_password_only(self) -> None:
        passwords = self.server.passwords
        with ThreadPoolExecutor(8) as pool:
            answers = {(user, owner): pool.submit(self.server.query, user, "SELECT current_user", passwords[owner]) for user in USERS for owner in USERS}
        for (user, owner), answer in answers.items():
            with self.subTest(user=user, password=owner):
                if user == owner:
                    self.assertEqual(answer.result(), user)
                else:
                    self.assertIn("password authentication failed", answer.result())

    def test_the_superuser_stays_inside_the_pod(self) -> None:
        self.assertEqual(self.server.admin("SELECT current_user"), "postgres")
        self.assertIn("no pg_hba.conf entry", self.server.query("postgres", "SELECT 1", ""))
        self.assertEqual(self.server.admin("SELECT count(*) FROM pg_roles WHERE rolsuper"), "1")
        for user in USERS:
            self.assertIn("no pg_hba.conf entry", self.server.query(user, "SELECT 1", database="postgres"))

    def test_the_owner_can_build_the_schema(self) -> None:
        for extension in ("pg_trgm", "uuid-ossp", "unaccent"):
            self.assertEqual(self.server.query("uniffy_owner", f'CREATE EXTENSION "{extension}"'), "")
        self.assertEqual(self.server.query("uniffy_owner", "CREATE TABLE built (name text)"), "")
        for user in set(USERS) - {"uniffy_owner"}:
            self.assertIn("permission denied for schema public", self.server.query(user, "CREATE TABLE mine (a int)"))
            self.assertIn("permission denied for table built", self.server.query(user, "SELECT * FROM built"))

    def test_settings_arrive(self) -> None:
        for name, value in {"max_connections": "123", "work_mem": "16MB", "autovacuum": "on", "uniffy.note": "it's quoted", "data_checksums": "on", "server_encoding": "UTF8"}.items():
            with self.subTest(name):
                self.assertEqual(self.server.admin(f"SHOW {name}"), value)

    def test_the_log_shows_no_password_and_no_refused_row(self) -> None:
        self.server.query("uniffy_owner", "CREATE TABLE people (mail text UNIQUE)")
        # The statement itself is in the log here, because the value set asks for that.
        insert = "INSERT INTO people SELECT 'typed' || '-by-somebody'"
        self.server.query("uniffy_owner", insert)
        self.assertIn("duplicate key", self.server.query("uniffy_owner", insert))
        log = self.setup_log + self.server.log()
        self.assertIn("INSERT INTO people", log)
        self.assertNotIn("typed-by-somebody", log)
        for password in self.server.passwords.values():
            self.assertNotIn(password.split()[0], log)


class PostgresVolume(unittest.TestCase):
    def setUp(self) -> None:
        self.server = Server()
        self.addCleanup(self.server.remove)

    def test_data_outlives_a_new_installation_with_new_passwords(self) -> None:
        self.server.start()
        self.server.query("uniffy_owner", "CREATE TABLE kept AS SELECT 1 AS a")
        old = dict(self.server.passwords)
        self.server.stop()
        self.server.new_passwords()
        self.server.start()
        self.assertEqual(self.server.query("uniffy_owner", "SELECT a FROM kept"), "1")
        for user in USERS:
            self.assertEqual(self.server.query(user, "SELECT current_user"), user)
            self.assertIn("password authentication failed", self.server.query(user, "SELECT 1", old[user]))

    def test_a_crash_loses_nothing(self) -> None:
        self.server.start()
        self.server.query("uniffy_owner", "CREATE TABLE kept AS SELECT 1 AS a")
        self.server.kill()
        self.assertIn("postmaster.pid", self.server.as_root("ls /volumes/data/18/docker"))
        self.assertIn("database system was not properly shut down", self.server.start())
        self.assertEqual(self.server.query("uniffy_owner", "SELECT a FROM kept"), "1")

    def test_an_interrupted_first_start_is_repeated(self) -> None:
        self.server.as_root(f"mkdir -p /volumes/data/18/docker.new/base; echo 18 > /volumes/data/18/docker.new/PG_VERSION; chown -R {self.server.user} /volumes/data/18")
        self.server.start()
        self.assertEqual(self.server.query("uniffy_api", "SELECT 1"), "1")


if __name__ == "__main__":
    unittest.main()
