"""Rendering helpers shared by the tests."""

import functools
import pathlib
import re
import subprocess

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
CHART = ROOT / "charts" / "uniffy"
VALUES = ROOT / "tests" / "values"
EXPECTED = ROOT / "tests" / "expected"
VALUE_SETS = sorted(path.stem for path in VALUES.glob("*.yaml"))


def helm(value_set: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["helm", "template", "uniffy", str(CHART), "-n", "uniffy", "-f", str(VALUES / f"{value_set}.yaml"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


@functools.cache
def render_text(value_set: str) -> str:
    result = helm(value_set)
    if result.returncode:
        raise AssertionError(result.stderr)
    # Generated passwords differ on every run.
    text = re.sub(r"((?:LIVEKIT|MEILISEARCH|POSTGRES|S3|VALKEY)_[A-Z0-9_]+): [A-Za-z0-9+/=]{64,88}$", r"\1: Z2VuZXJhdGVk", result.stdout, flags=re.MULTILINE)
    return re.sub(r"(checksum/(?:livekit|postgres|search|storage|valkey)-secret): [0-9a-f]{64}$", r"\1: generated", text, flags=re.MULTILINE)


def render(value_set: str) -> list[dict]:
    return [item for item in yaml.safe_load_all(render_text(value_set)) if item]


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result.stdout.strip()


def find(items: list[dict], kind: str, name: str) -> dict:
    return next(i for i in items if i["kind"] == kind and i["metadata"]["name"].startswith(name))


def pods(items: list[dict]) -> dict[str, dict]:
    """Pod specs by component."""
    found = {}
    for item in items:
        spec = item["spec"] if item["kind"] == "Pod" else item.get("spec", {}).get("template", {}).get("spec")
        if spec:
            found[item["metadata"]["labels"]["app.kubernetes.io/component"]] = spec
    return found


def containers(pod: dict) -> list[dict]:
    return pod.get("initContainers", []) + pod["containers"]


def secrets_of(container: dict) -> dict[str, str]:
    """Environment name to Secret key."""
    return {
        env["name"]: env["valueFrom"]["secretKeyRef"]["key"]
        for env in container.get("env", [])
        if "secretKeyRef" in env.get("valueFrom", {})
    }
