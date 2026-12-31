"""Runs a pod of the rendered chart in Docker, as locked down as in a cluster and without a network."""

import pathlib
import subprocess
import tempfile
import time
import uuid

from chart import docker, find, pods


class Pod:
    """The data volume outlives a restart, everything else is new, as in Kubernetes."""

    network = "none"

    def __init__(self, items: list[dict], component: str, secrets: dict[str, str], replace: tuple[str, str] | None = None) -> None:
        self.spec = pods(items)[component]
        self.secrets = secrets
        self.name = f"uniffy-chart-test-{component}-{uuid.uuid4().hex[:8]}"
        self.directory = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.directory.name)
        root.chmod(0o755)
        self.user, self.group = (self.spec["securityContext"][key] for key in ("runAsUser", "runAsGroup"))
        self.sources = {"data": f"{self.name}-data"}
        for volume in self.spec["volumes"]:
            if "configMap" in volume:
                (root / volume["name"]).mkdir()
                for name, content in find(items, "ConfigMap", volume["configMap"]["name"])["data"].items():
                    (root / volume["name"] / name).write_text(content.replace(*replace) if replace else content)
                self.sources[volume["name"]] = str(root / volume["name"])
            else:
                self.sources[volume["name"]] = f"{self.name}-{volume['name']}"
        self.temporary = [self.sources[v["name"]] for v in self.spec["volumes"] if "emptyDir" in v]

    def image(self, container: dict) -> str:
        # A value set may name a private registry.
        return container["image"].replace("registry.example.com/uniffy/valkey", "docker.io/valkey/valkey")

    def as_root(self, script: str) -> str:
        volumes = [arg for name in [self.sources["data"], *self.temporary] for arg in ("-v", f"{name}:/volumes/{name.removeprefix(self.name + '-')}:nocopy")]
        return docker("run", "--rm", "--network=none", "--user=0", *volumes, "--entrypoint=sh", self.image(self.spec["containers"][0]), "-euc", script)

    def options(self, container: dict) -> list[str]:
        env = [f"{e['name']}={e['value'] if 'value' in e else self.secrets[e['valueFrom']['secretKeyRef']['key']]}" for e in container.get("env", [])]
        # Without nocopy, Docker gives an empty volume the owner that the image has there.
        mounts = [
            f"{self.sources[m['name']]}:{m['mountPath']}:{'ro' if m.get('readOnly') else 'rw'}{'' if self.sources[m['name']].startswith('/') else ',nocopy'}"
            for m in container["volumeMounts"]
        ]
        return [
            f"--network={self.network}", f"--user={self.user}:{self.group}", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--memory={container['resources']['limits']['memory'].removesuffix('i')}",
            *(arg for value in env for arg in ("-e", value)),
            *(arg for value in mounts for arg in ("-v", value)),
            "--entrypoint", container["command"][0], self.image(container), *container["command"][1:], *container.get("args", []),
        ]

    def start(self) -> str:
        """Returns the log of the init containers."""
        subprocess.run(["docker", "volume", "rm", "-f", *self.temporary], capture_output=True, check=False)
        # What Kubernetes does with fsGroup.
        self.as_root(f"chgrp -R {self.group} /volumes; chmod -R g+rwX /volumes; find /volumes -type d -exec chmod g+s {{}} +; chmod 777 /volumes/*")
        log = ""
        for container in self.spec["initContainers"]:
            result = subprocess.run(["docker", "run", "--rm", *self.options(container)], capture_output=True, text=True, check=False)
            log += result.stdout + result.stderr
            if result.returncode:
                raise AssertionError(log)
        docker("run", "-d", "--name", self.name, *self.options(self.spec["containers"][0]))
        probe = self.spec["containers"][0]["readinessProbe"]
        port = self.spec["containers"][0]["ports"][0]["containerPort"]
        command = probe["exec"]["command"] if "exec" in probe else ["curl", "-sf", "-o", "/dev/null", f"http://127.0.0.1:{port}{probe['httpGet']['path']}"]
        for _ in range(150):
            if self.run(*command).returncode == 0:
                return log
            if docker("inspect", "-f", "{{.State.Running}}", self.name) == "false":
                break
            time.sleep(0.1)
        raise AssertionError(self.log())

    def run(self, *command: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        options = [arg for name, value in (env or {}).items() for arg in ("-e", f"{name}={value}")]
        return subprocess.run(["docker", "exec", *options, self.name, *command], capture_output=True, text=True, check=False)

    def log(self) -> str:
        result = subprocess.run(["docker", "logs", self.name], capture_output=True, text=True, check=False)
        return result.stdout + result.stderr

    def stop(self) -> None:
        docker("stop", "--time=30", self.name)
        code = docker("inspect", "-f", "{{.State.ExitCode}}", self.name)
        docker("rm", "-f", self.name)
        if code == "137":
            raise AssertionError("did not stop by itself")

    def kill(self) -> None:
        docker("rm", "-f", self.name)

    def remove(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, check=False)
        subprocess.run(["docker", "volume", "rm", "-f", self.sources["data"], *self.temporary], capture_output=True, check=False)
        self.directory.cleanup()
