#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml==6.0.3"]
# ///
"""Checks, describes, packages and pushes a release of one chart. CONTRIBUTING.md has the steps."""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPOSITORY = "https://github.com/uniffy-io/charts"
REGISTRY = "ghcr.io/uniffy-io/charts"
APP_REPOSITORY = "https://github.com/uniffy-io/uniffy"
ISSUER = "https://token.actions.githubusercontent.com"
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?")
SECTIONS = ("Breaking changes", "Enhancements", "Bug fixes", "Performance", "Documentation")
OTHER = "Other changes"
APP_IMAGES = {"backend": "uniffy", "media": "uniffy-media-worker", "frontend": "uniffy-frontend"}


class ReleaseError(Exception):
    pass


def run(*command: str, cwd: pathlib.Path | None = None) -> str:
    result = subprocess.run(command, cwd=cwd or ROOT, capture_output=True, text=True, check=False)
    if result.returncode:
        raise ReleaseError(f"{' '.join(command[:3])}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def order(version: str) -> tuple[int, ...]:
    """Sort key. A release candidate comes before its release."""
    # Without quotes, YAML reads 0.1 as a number.
    match = VERSION.fullmatch(str(version))
    if not match:
        raise ReleaseError(f"{version} is not a version like 1.2.3 or 1.2.3-rc.1")
    major, minor, patch, candidate = match.groups()
    return int(major), int(minor), int(patch), int(candidate) if candidate else sys.maxsize


def chart_file(chart: str, name: str, ref: str | None = None) -> dict:
    path = f"charts/{chart}/{name}"
    return yaml.safe_load(run("git", "show", f"{ref}:{path}") if ref else (ROOT / path).read_text())


def released(chart: str) -> list[str]:
    """Versions with a tag in the history of this commit, oldest first."""
    tags = run("git", "tag", "--list", f"{chart}-*", "--merged", "HEAD").split()
    versions = [tag.removeprefix(f"{chart}-") for tag in tags]
    return sorted((v for v in versions if VERSION.fullmatch(v)), key=order)


def base_version(chart: str) -> str | None:
    """The last stable version before this one. Notes of a candidate and of its release cover the same changes."""
    current = order(chart_file(chart, "Chart.yaml")["version"])
    return next((v for v in reversed(released(chart)) if order(v) < current and "-rc." not in v), None)


def parse_notes(body: str) -> dict[str, list[str]] | None:
    """Entries by section from the "Release notes" part of a pull request. None if it has no such part."""
    body = re.sub(r"<!--.*?-->", "", body.replace("\r\n", "\n"), flags=re.S)
    part = re.search(r"^## Release notes[ \t]*\n(.*?)(?=^## |\Z)", body, flags=re.S | re.M)
    if not part:
        return None
    notes: dict[str, list[str]] = {}
    section = None
    for line in part[1].splitlines():
        if line.startswith("### "):
            section = line.removeprefix("### ").strip()
            if section not in SECTIONS:
                raise ReleaseError(f'Release notes: "{section}" is no section. Use {", ".join(SECTIONS)}.')
        elif line.startswith("- "):
            if not section:
                raise ReleaseError("Release notes: put every entry below a section.")
            notes.setdefault(section, []).append(line.removeprefix("- ").strip())
        elif line.strip() and section and notes.get(section):
            # Code blocks and paragraphs stay with their entry.
            notes[section][-1] += "\n" + (line if line.startswith("  ") else f"  {line}")
        elif line.strip() and line.strip().rstrip(".").lower() != "none":
            raise ReleaseError(f'Release notes: "{line.strip()}" is no entry. Start entries with "- ", or write None.')
    return notes


def description(number: str) -> str:
    """Of a merged pull request, for a commit whose message was changed during the merge."""
    request = urllib.request.Request(f"https://api.github.com/repos/{REPOSITORY.removeprefix('https://github.com/')}/pulls/{number}")
    if token := os.environ.get("GH_TOKEN"):
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["body"] or ""
    except OSError as error:
        raise ReleaseError(f"Cannot read the description of pull request {number}: {error}") from error


def pull_request() -> tuple[str, str, str] | None:
    """Title, body and number of the pull request that runs this, from the workflow."""
    if number := os.environ.get("PR_NUMBER"):
        return os.environ["PR_TITLE"], os.environ.get("PR_BODY", ""), number
    return None


def changes(chart: str) -> dict[str, list[str]]:
    """Entries of every change to the chart since the last stable version, with links."""
    base, pr = base_version(chart), pull_request()
    # A pull request is tested as a merge commit, which is not one of the changes.
    head = "HEAD^1" if pr else "HEAD"
    span = f"{chart}-{base}..{head}" if base else head
    log = run("git", "log", "--reverse", "--first-parent", "--format=%H%x00%s%x00%b%x01", span, "--", f"charts/{chart}")
    found = [entry.strip("\n").split("\0") for entry in log.split("\1") if entry.strip()]
    if pr and run("git", "diff", "--name-only", "HEAD^1", "HEAD", "--", f"charts/{chart}"):
        found.append(["", f"{pr[0]} (#{pr[2]})", pr[1]])
    notes: dict[str, list[str]] = {}
    for commit, subject, body in found:
        number = re.search(r" \(#(\d+)\)$", subject)
        link = f"[#{number[1]}]({REPOSITORY}/pull/{number[1]})" if number else f"[{commit[:7]}]({REPOSITORY}/commit/{commit})"
        entries = parse_notes(body)
        if entries is None and number and commit:
            entries = parse_notes(description(number[1]))
        if entries is None:
            entries = {OTHER: [subject.removesuffix(number[0]) if number else subject]}
        for section, lines in entries.items():
            for line in lines:
                first, *rest = line.split("\n")
                notes.setdefault(section, []).append("\n".join([f"{first} ({link})", *rest]))
    return notes


def check(chart: str, tag: str | None = None) -> None:
    version = chart_file(chart, "Chart.yaml")["version"]
    major, minor, patch, _ = order(version)
    versions = released(chart)
    if tag:
        if tag != f"{chart}-{version}":
            raise ReleaseError(f"The tag is {tag}, but Chart.yaml says {version}.")
        versions = [v for v in versions if v != version]
    elif version in versions:
        if run("git", "diff", "--name-only", f"{chart}-{version}", "HEAD", "--", f"charts/{chart}"):
            raise ReleaseError(f"{chart} {version} is published and never changes. Raise the version in charts/{chart}/Chart.yaml.")
        return
    if versions and order(versions[-1]) > order(version):
        raise ReleaseError(f"{version} is older than the published {versions[-1]}.")
    if (pr := pull_request()) and run("git", "diff", "--name-only", "HEAD^1", "HEAD", "--", f"charts/{chart}") and parse_notes(pr[1]) is None:
        raise ReleaseError('This pull request changes the chart. Add a "## Release notes" part to its description, or write None there.')
    base = base_version(chart)
    if base and "Breaking changes" in changes(chart):
        before = order(base)
        if (major, minor) == before[:2] or (before[0] > 0 and major == before[0]):
            raise ReleaseError(f"Breaking changes since {base} need a new {'major' if before[0] else 'minor'} version, not {version}.")


def flatten(values: dict, prefix: str = "") -> dict[str, object]:
    found = {}
    for key, value in values.items():
        if isinstance(value, dict) and value:
            found |= flatten(value, f"{prefix}{key}.")
        else:
            found[f"{prefix}{key}"] = value
    return found


def blocks(names: set[str], others: set[str]) -> list[str]:
    """Names that only one side has. A block that is missing as a whole counts once."""
    parents = {name[:i] for name in others for i in range(len(name)) if name[i] == "."} | others
    found = set()
    for name in names - others:
        parts = name.split(".")
        found.add(next(p for i in range(1, len(parts) + 1) if (p := ".".join(parts[:i])) not in parents))
    return sorted(found)


def value_changes(chart: str, base: str) -> list[str]:
    before, now = ({k: v for k, v in flatten(chart_file(chart, "values.yaml", ref)).items() if not re.search(r"(^|\.)image\.", k)} for ref in (f"{chart}-{base}", None))
    lines = [f"- Removed: `{name}`" for name in blocks(set(before), set(now))]
    lines += [f"- New: `{name}`" for name in blocks(set(now), set(before))]
    show = lambda value: yaml.safe_dump(value, default_flow_style=True, width=1000).removesuffix("\n...\n").strip()  # noqa: E731
    lines += [f"- New default: `{name}` is `{show(now[name])}`, was `{show(before[name])}`" for name in sorted(before.keys() & now.keys()) if before[name] != now[name]]
    return lines


def components(chart: str, ref: str | None = None) -> dict[str, dict]:
    """Image blocks of the servers that the chart brings along."""
    return {b["image"]["name"]: b["image"] for b in chart_file(chart, "values.yaml", ref).values() if isinstance(b, dict) and "name" in (b.get("image") or {})}


def images(chart: str) -> list[str]:
    app = chart_file(chart, "values.yaml")["image"]
    found = [(f"{app['registry']}/{name}", app["digests"][key]) for key, name in APP_IMAGES.items()]
    found += [(f"{image['registry']}/{image['name']}", image["digest"]) for image in components(chart).values()]
    for name, digest in found:
        if not digest:
            raise ReleaseError(f"{name} has no digest in values.yaml. Run: scripts/release.py app {chart} {chart_file(chart, 'Chart.yaml')['appVersion']}")
    return [f"{name}@{digest}" for name, digest in found]


def notes(chart: str, digest: str | None, date: str | None) -> str:
    meta = chart_file(chart, "Chart.yaml")
    version, base = meta["version"], base_version(chart)
    tag = f"{chart}-{version}"
    found = changes(chart)
    out = [
        f"### {chart.capitalize()} Helm Chart {version}",
        f"Installs Uniffy {meta['appVersion']} on Kubernetes {meta['kubeVersion'].removeprefix('>=').removesuffix('-0')} or later.",
        f"Released on {date}." if date else "Unreleased.",
    ]
    for section in (*SECTIONS, OTHER):
        if section in found:
            out += [f"### {section}", "\n".join(f"- {line}" for line in found[section])]
    if base and (lines := value_changes(chart, base)):
        out += ["### Values", "\n".join(lines)]
    before = {name: image["tag"] for name, image in components(chart, f"{chart}-{base}").items()} if base else {}
    rows = [("uniffy", meta["appVersion"], chart_file(chart, "Chart.yaml", f"{chart}-{base}")["appVersion"] if base else None)]
    rows += [(name, image["tag"], before.get(name)) for name, image in components(chart).items()]
    out += ["### Components", "\n".join(["| Image | Version | Before |", "|---|---|---|", *(f"| {n} | {v} | {'unchanged' if b == v else b or 'new'} |" for n, v, b in rows)])]
    out += ["### Install", f"```bash\nhelm upgrade --install {chart} oci://{REGISTRY}/{chart} \\\n  --version {version} -n {chart} -f values.yaml\n```"]
    if digest:
        identity = f"{REPOSITORY}/.github/workflows/release.yml@refs/tags/{tag}"
        out += [
            "### Verify",
            f"The chart is signed. Its digest is `{digest}`. Check it with Cosign 3 or newer:",
            f"```bash\ncosign verify {REGISTRY}/{chart}@{digest} \\\n  --certificate-oidc-issuer {ISSUER} \\\n  --certificate-identity {identity}\n```",
            "`images.txt` lists every image of this chart with its digest, for private registries. It is signed in the same way, see `images.txt.sigstore.json`.",
        ]
    if base:
        out.append(f"**Full Changelog**: [{chart}-{base}...{tag}]({REPOSITORY}/compare/{chart}-{base}...{tag})")
    return "\n\n".join(out) + "\n"


def app_digests(version: str) -> dict[str, str]:
    """Image digests of a Uniffy release, from its signed list."""
    with tempfile.TemporaryDirectory() as directory:
        for name in ("images.txt", "images.txt.sigstore.json"):
            with urllib.request.urlopen(f"{APP_REPOSITORY}/releases/download/v{version}/{name}", timeout=30) as response:
                pathlib.Path(directory, name).write_bytes(response.read())
        run(
            "cosign", "verify-blob", f"{directory}/images.txt", "--bundle", f"{directory}/images.txt.sigstore.json", "--certificate-oidc-issuer", ISSUER,
            "--certificate-identity", f"{APP_REPOSITORY}/.github/workflows/release.yml@refs/tags/v{version}",
        )
        listed = dict(re.findall(r"^\S+/([\w-]+)@(sha256:[0-9a-f]{64})$", pathlib.Path(directory, "images.txt").read_text(), flags=re.M))
    return {key: listed[name] for key, name in APP_IMAGES.items()}


def app(chart: str, version: str | None) -> None:
    """Moves the chart to a Uniffy release. Without a version, checks that it already names the right digests."""
    folder = ROOT / "charts" / chart
    digests = app_digests(version or chart_file(chart, "Chart.yaml")["appVersion"])
    if not version:
        if chart_file(chart, "values.yaml")["image"]["digests"] != digests:
            raise ReleaseError("image.digests in values.yaml are not those of the signed Uniffy release in appVersion.")
        return
    meta, values = (folder / "Chart.yaml").read_text(), (folder / "values.yaml").read_text()
    meta = re.sub(r'^appVersion: .*$', f'appVersion: "{version}"', meta, flags=re.M)
    for key, digest in digests.items():
        values, count = re.subn(rf'^    {key}: ".*"$', f'    {key}: "{digest}"', values, flags=re.M)
        if count != 1:
            raise ReleaseError(f"values.yaml has {count} lines for the digest of {key}, not one.")
    (folder / "Chart.yaml").write_text(meta)
    (folder / "values.yaml").write_text(values)


def package(chart: str, out: pathlib.Path) -> pathlib.Path:
    """The same commit always gives the same file, so a repeated release changes nothing."""
    time = int(run("git", "log", "-1", "--format=%ct"))
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        staged = pathlib.Path(directory, chart)
        # Only what is committed, and never a file that lies around.
        for name in run("git", "ls-files", "--", f"charts/{chart}").split("\n"):
            if name:
                target = staged / pathlib.Path(name).relative_to(f"charts/{chart}")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
        shutil.copyfile(ROOT / "LICENSE", staged / "LICENSE")
        for path in (staged, *staged.rglob("*")):
            path.chmod(0o755 if path.is_dir() else 0o644)
            os.utime(path, (time, time))
        run("helm", "package", str(staged), "--destination", str(out.resolve()))
    file = out / f"{chart}-{chart_file(chart, 'Chart.yaml')['version']}.tgz"
    os.utime(file, (time, time))
    return file


def push(chart: str, file: pathlib.Path, registry: str, *options: str) -> str:
    """Returns the digest in the registry. A published version is never replaced."""
    version = chart_file(chart, "Chart.yaml")["version"]
    with tempfile.TemporaryDirectory() as directory:
        pull = subprocess.run(["helm", "pull", f"oci://{registry}/{chart}", "--version", version, "--destination", directory, *options], capture_output=True, text=True, check=False)
        answer = pull.stdout + pull.stderr
        if pull.returncode == 0:
            if pathlib.Path(directory, file.name).read_bytes() != file.read_bytes():
                raise ReleaseError(f"{chart} {version} is already published with other content.")
        elif "not found" in answer:
            result = subprocess.run(["helm", "push", str(file), f"oci://{registry}", *options], capture_output=True, text=True, check=False)
            answer = result.stdout + result.stderr
            if result.returncode:
                raise ReleaseError(answer.strip())
        else:
            raise ReleaseError(f"Cannot tell whether {chart} {version} is published: {answer.strip()}")
    return re.search(r"^Digest: (sha256:[0-9a-f]{64})$", answer, flags=re.M)[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in {
        "check": "version, tag and release notes fit together",
        "notes": "print the release notes",
        "images": "print every image with its digest",
        "app": "move the chart to a Uniffy release",
        "package": "build the chart archive",
        "push": "publish the chart archive",
    }.items():
        commands.add_parser(name, help=text).add_argument("chart")
    commands.choices["check"].add_argument("--tag")
    commands.choices["notes"].add_argument("--digest")
    commands.choices["notes"].add_argument("--date")
    commands.choices["app"].add_argument("version", nargs="?", help="without it, only check the current digests")
    commands.choices["package"].add_argument("out", type=pathlib.Path)
    commands.choices["push"].add_argument("file", type=pathlib.Path)
    commands.choices["push"].add_argument("--registry", default=REGISTRY)
    args = parser.parse_args()
    try:
        match args.command:
            case "check":
                check(args.chart, args.tag)
            case "notes":
                print(notes(args.chart, args.digest, args.date), end="")
            case "images":
                print("\n".join(images(args.chart)))
            case "app":
                app(args.chart, args.version)
            case "package":
                print(package(args.chart, args.out))
            case "push":
                print(push(args.chart, args.file, args.registry))
    except ReleaseError as error:
        # The prefix makes GitHub show the message at the top of the run.
        sys.exit(f"{'::error::' if os.environ.get('GITHUB_ACTIONS') else 'Error: '}{error}")


if __name__ == "__main__":
    main()
