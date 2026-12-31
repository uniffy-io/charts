"""Installs the chart with all its servers in a throwaway k3s that runs in Docker."""

import json
import pathlib
import subprocess
import tempfile
import time
import unittest
import uuid

from chart import CHART, docker

IMAGE = "rancher/k3s:v1.37.2-k3s1@sha256:21ea6e0fac4e3930c2ce8aa40ddd41a8b18cb3e9a0222c030dc005e7e88c4332"
STORES = ("postgres", "search", "storage", "valkey")
# The servers of the chart. The processes of the app wait for a database schema and are not started here.
VALUES = """
hostname: uniffy.example.com
gateway: { enabled: false }
postgres: { enabled: true }
storage: { enabled: true }
search: { enabled: true }
calls: { enabled: true }
backend: { replicas: 0 }
workerCore: { replicas: 0 }
workerEgress: { replicas: 0 }
workerMedia: { replicas: 0 }
frontend: { replicas: 0 }
"""


class Cluster(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.config = pathlib.Path(directory.name, "kubeconfig")
        cls.values = pathlib.Path(directory.name, "values.yaml")
        cls.values.write_text(VALUES)
        cls.name = f"uniffy-chart-test-k3s-{uuid.uuid4().hex[:8]}"
        docker(
            "run", "-d", "--name", cls.name, "--privileged", "--tmpfs", "/run", "--tmpfs", "/var/run", "-p", "127.0.0.1::6443", IMAGE,
            "server", "--disable=traefik,metrics-server,servicelb", "--tls-san=127.0.0.1",
        )
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-fv", cls.name], capture_output=True, check=False)
        cls.wait("serviceaccount/default", "storageclass/local-path")
        address = docker("port", cls.name, "6443").splitlines()[0]
        # Always this file, never the configuration of the person who runs the test.
        cls.config.write_text(docker("exec", cls.name, "cat", "/etc/rancher/k3s/k3s.yaml").replace("127.0.0.1:6443", address))
        cls.config.chmod(0o600)
        cls.kubectl("create", "namespace", "uniffy")
        cls.kubectl("label", "namespace", "uniffy", "pod-security.kubernetes.io/enforce=restricted")
        cls.install()

    @classmethod
    def kubectl(cls, *args: str) -> str:
        return docker("exec", cls.name, "kubectl", *args)

    @classmethod
    def wait(cls, *objects: str) -> None:
        for _ in range(120):
            found = [subprocess.run(["docker", "exec", cls.name, "kubectl", "get", name], capture_output=True, check=False).returncode for name in objects]
            if not any(found):
                return
            time.sleep(0.5)
        raise AssertionError(f"no {objects}")

    @classmethod
    def helm(cls, *args: str) -> None:
        result = subprocess.run(["helm", *args, "--kubeconfig", str(cls.config), "-n", "uniffy"], capture_output=True, text=True, check=False)
        if result.returncode:
            raise AssertionError(result.stderr)

    @classmethod
    def install(cls) -> None:
        cls.helm("upgrade", "--install", "uniffy", str(CHART), "-f", str(cls.values))
        try:
            for name in (*(f"statefulset/uniffy-{store}" for store in STORES), "deployment/uniffy-livekit"):
                cls.kubectl("-n", "uniffy", "rollout", "status", name, "--timeout=180s")
        except AssertionError as error:
            raise AssertionError(f"{error}\n{cls.kubectl('-n', 'uniffy', 'get', 'pods,events')}") from None

    def servers(self) -> dict[str, tuple[str, str]]:
        """Id of the pod and digest of the passwords by component."""
        items = json.loads(self.kubectl("-n", "uniffy", "get", "pods", "-o", "json"))["items"]
        found = {i["metadata"]["labels"]["app.kubernetes.io/component"]: i for i in items}
        return {name: (found[name]["metadata"]["uid"], found[name]["metadata"]["annotations"][f"checksum/{name}-secret"]) for name in (*STORES, "livekit")}

    def sql(self, statement: str) -> str:
        return self.kubectl("-n", "uniffy", "exec", "uniffy-postgres-0", "-c", "postgres", "--", "psql", "-XAtq", "uniffy", "-c", statement)

    def test_upgrade_and_reinstall(self) -> None:
        self.sql("CREATE TABLE kept AS SELECT 1 AS a")
        before = self.servers()
        self.install()
        self.assertEqual(self.servers(), before, "an upgrade without a change must restart nothing")
        self.helm("uninstall", "uniffy", "--wait")
        self.install()
        after = self.servers()
        for name, (_, passwords) in before.items():
            self.assertNotEqual(after[name][1], passwords)
        self.assertEqual(self.sql("SELECT a FROM kept"), "1")

    def test_stores_reach_nothing(self) -> None:
        api = self.kubectl("get", "service", "kubernetes", "-o", "jsonpath={.spec.clusterIP}")
        for store in STORES:
            with self.subTest(store):
                answer = self.kubectl("-n", "uniffy", "exec", f"uniffy-{store}-0", "-c", store, "--", "sh", "-c", f"nc -z -w 3 {api} 443 && echo open || echo blocked")
                self.assertEqual(answer.splitlines()[-1], "blocked")


if __name__ == "__main__":
    unittest.main()
