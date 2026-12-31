"""Runs the release script on a small repository with the real chart in it."""

import hashlib
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest
import uuid
from unittest import mock

from chart import CHART, docker
from chart import ROOT as REAL

SPEC = importlib.util.spec_from_file_location("release", REAL / "scripts" / "release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)
NOTES = "Text.\n\n## Release notes\n\n### {section}\n\n- {entry}\n\n## Tests\n\n- Ran them.\n"
# Settings of the developer, such as signing, must not reach the test repository.
GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", **{f"GIT_{who}_{what}": "test@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}


class Repository(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = pathlib.Path(directory.name)
        self.chart = self.root / "charts" / "uniffy"
        shutil.copytree(CHART, self.chart)
        shutil.copy(REAL / "LICENSE", self.root)
        clean = {"PR_NUMBER": "", "GITHUB_ACTIONS": ""}
        # Descriptions on GitHub by number of the pull request.
        self.descriptions: dict[str, str] = {}
        for patch in (mock.patch.object(release, "ROOT", self.root), mock.patch.object(release, "description", lambda number: self.descriptions.get(number, "")), mock.patch.dict(os.environ, GIT | clean)):
            patch.start()
            self.addCleanup(patch.stop)
        self.set_version("0.1.0")
        self.git("init", "-q", "-b", "main")
        self.commit("[FEAT] First chart (#1)", NOTES.format(section="Enhancements", entry="Install Uniffy."))

    def git(self, *args: str) -> str:
        return release.run("git", *args)

    def commit(self, title: str, body: str = "") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", title, "-m", body)

    def edit(self, name: str, old: str, new: str) -> None:
        text = (self.chart / name).read_text()
        self.assertEqual(text.count(old), 1, old)
        (self.chart / name).write_text(text.replace(old, new))

    def set_version(self, version: str) -> None:
        text = (self.chart / "Chart.yaml").read_text()
        (self.chart / "Chart.yaml").write_text(re.sub(r"^version: .*$", f"version: {version}", text, flags=re.M))

    def change(self, version: str, section: str, entry: str, number: int = 2) -> None:
        self.set_version(version)
        self.commit(f"[FEAT] Change (#{number})", NOTES.format(section=section, entry=entry))

    def refused(self, message: str, *args: str) -> None:
        with self.assertRaisesRegex(release.ReleaseError, message):
            release.check("uniffy", *args)


class Check(Repository):
    def test_the_tag_names_the_version(self) -> None:
        release.check("uniffy")
        self.git("tag", "uniffy-0.1.0")
        release.check("uniffy", "uniffy-0.1.0")
        self.refused("Chart.yaml says 0.1.0", "uniffy-0.2.0")

    def test_a_published_version_never_changes(self) -> None:
        self.git("tag", "uniffy-0.1.0")
        release.check("uniffy")
        (self.root / "README.md").write_text("Other files may change.")
        self.commit("[DOCS] Readme (#2)")
        release.check("uniffy")
        self.edit("values.yaml", "waitSeconds: 600", "waitSeconds: 601")
        self.change("0.1.0", "Bug fixes", "Fix.")
        self.refused("0.1.0 is published and never changes")
        self.change("0.1.1", "Bug fixes", "Fix.")
        release.check("uniffy")
        self.change("0.0.9", "Bug fixes", "Fix.")
        self.refused("older than the published 0.1.0")

    def test_breaking_changes_need_a_larger_step(self) -> None:
        for before, small, large, name in (("0.1.0", "0.1.1", "0.2.0", "minor"), ("1.0.0", "1.1.0", "2.0.0", "major")):
            with self.subTest(before):
                self.change(before, "Enhancements", "More.")
                self.git("tag", f"uniffy-{before}")
                self.change(small, "Breaking changes", "Rename it.")
                self.refused(f"need a new {name} version, not {small}")
                self.set_version(large)
                self.commit("[CHORE] Version (#3)", "## Release notes\n\nNone.")
                release.check("uniffy")

    def test_candidates_come_before_the_release(self) -> None:
        self.set_version("0.1.0-rc.1")
        self.commit("[CHORE] Candidate (#2)", "## Release notes\n\nNone")
        self.git("tag", "uniffy-0.1.0-rc.1")
        self.change("0.1.0", "Bug fixes", "Fix the candidate.")
        release.check("uniffy")
        self.assertIsNone(release.base_version("uniffy"))
        self.assertIn("Install Uniffy.", release.notes("uniffy", None, None))
        self.set_version("0.1")
        self.refused("is not a version like")


class PullRequest(Repository):
    def merge(self, body: str, chart: bool = True) -> None:
        """HEAD becomes what GitHub tests: the pull request merged into main."""
        self.git("checkout", "-q", "-b", "work")
        (self.chart / "extra.txt" if chart else self.root / "extra.txt").write_text("x")
        self.commit("wip")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge work into main", "work")
        patch = mock.patch.dict(os.environ, {"PR_NUMBER": "7", "PR_TITLE": "[FIX] Seven", "PR_BODY": body})
        patch.start()
        self.addCleanup(patch.stop)

    def test_its_notes_are_previewed(self) -> None:
        self.merge(NOTES.format(section="Bug fixes", entry="[Search] Stop at once.").replace("\n", "\r\n"))
        release.check("uniffy")
        text = release.notes("uniffy", None, None)
        self.assertIn("### Bug fixes\n\n- [Search] Stop at once. ([#7](https://github.com/uniffy-io/charts/pull/7))", text)
        self.assertNotIn("Merge work", text)
        self.assertNotIn("wip", text)

    def test_it_must_say_something_about_the_chart(self) -> None:
        self.merge("No notes here.")
        self.refused('Add a "## Release notes" part')

    def test_the_unchanged_template_is_no_note(self) -> None:
        template = (REAL / ".github" / "pull_request_template.md").read_text()
        self.assertEqual(release.parse_notes(template), {})

    def test_other_files_need_no_notes(self) -> None:
        self.merge("No notes here.", chart=False)
        release.check("uniffy")

    def test_mistakes_are_named(self) -> None:
        for body, message in (
            ("## Release notes\n\n### Features\n\n- A", '"Features" is no section'),
            ("## Release notes\n\n- A", "below a section"),
            ("## Release notes\n\nJust text", "is no entry"),
        ):
            with self.subTest(message), self.assertRaisesRegex(release.ReleaseError, message):
                release.parse_notes(body)


class Notes(Repository):
    def test_a_release_with_a_past(self) -> None:
        self.git("tag", "uniffy-0.1.0")
        self.edit("values.yaml", "\noperatorApi:\n  allowedCIDRs: []\n", "\noperator:\n  networks: []\n  open: true\n")
        self.edit("values.yaml", "\n  waitSeconds: 600\n", "\n  waitSeconds: 900\n")
        self.edit("values.yaml", "tag: v1.60.2", "tag: v1.61.0")
        self.change("0.2.0", "Breaking changes", "[Routes] Rename `operatorApi`. Move your networks:\n\n  ```yaml\n  operator: { networks: [] }\n  ```")
        (self.chart / "README.md").write_text("x")
        self.commit("[DOCS] Without notes (#3)")
        text = release.notes("uniffy", f"sha256:{'a' * 64}", "2027-01-02")
        for part in (
            "### Uniffy Helm Chart 0.2.0\n",
            "Released on 2027-01-02.",
            "- [Routes] Rename `operatorApi`. Move your networks: ([#2](https://github.com/uniffy-io/charts/pull/2))\n  ```yaml\n  operator: { networks: [] }\n  ```",
            "### Other changes\n\n- [DOCS] Without notes ([#3]",
            "- Removed: `operatorApi`\n- New: `operator`\n- New default: `migrate.waitSeconds` is `900`, was `600`\n",
            "| meilisearch | v1.61.0 | v1.60.2 |",
            "| rustfs | 1.1.0 | unchanged |",
            f"cosign verify ghcr.io/uniffy-io/charts/uniffy@sha256:{'a' * 64}",
            "release.yml@refs/tags/uniffy-0.2.0",
            "compare/uniffy-0.1.0...uniffy-0.2.0",
        ):
            with self.subTest(part):
                self.assertIn(part, text)
        self.assertNotIn("Install Uniffy.", text)

    def test_a_message_that_was_changed_during_the_merge(self) -> None:
        self.git("tag", "uniffy-0.1.0")
        self.edit("values.yaml", "waitSeconds: 600", "waitSeconds: 601")
        self.set_version("0.1.1")
        self.commit("[FIX] Wait longer (#4)", "* Reworded by hand.")
        self.descriptions["4"] = NOTES.format(section="Bug fixes", entry="Wait longer.")
        text = release.notes("uniffy", None, None)
        self.assertIn("### Bug fixes\n\n- Wait longer. ([#4]", text)
        self.assertNotIn("Other changes", text)

    def test_the_first_release(self) -> None:
        text = release.notes("uniffy", None, None)
        self.assertIn("### Enhancements\n\n- Install Uniffy. ([#1]", text)
        self.assertIn("| postgres | 18.7-alpine | new |", text)
        for part in ("### Values", "Full Changelog", "### Verify"):
            self.assertNotIn(part, text)


class AppRelease(Repository):
    DIGESTS = {"backend": f"sha256:{'1' * 64}", "media": f"sha256:{'2' * 64}", "frontend": f"sha256:{'3' * 64}"}

    def test_the_chart_moves_to_its_digests(self) -> None:
        with mock.patch.object(release, "app_digests", return_value=self.DIGESTS):
            self.edit("values.yaml", '    backend: ""', f'    backend: "sha256:{"9" * 64}"') if '    backend: ""' in (self.chart / "values.yaml").read_text() else None
            with self.assertRaisesRegex(release.ReleaseError, "are not those of the signed"):
                release.app("uniffy", None)
            before = (self.chart / "values.yaml").read_text().count("\n")
            release.app("uniffy", "0.1.2")
            release.app("uniffy", None)
        self.assertEqual((self.chart / "values.yaml").read_text().count("\n"), before)
        self.assertEqual(release.chart_file("uniffy", "Chart.yaml")["appVersion"], "0.1.2")
        images = release.images("uniffy")
        self.assertIn(f"ghcr.io/uniffy-io/uniffy-media-worker@{self.DIGESTS['media']}", images)
        self.assertEqual(len(images), 8)
        for image in images:
            self.assertRegex(image, r"^[a-z0-9./-]+@sha256:[0-9a-f]{64}$")

    def test_no_release_without_digests(self) -> None:
        with mock.patch.object(release, "app_digests", return_value=dict.fromkeys(self.DIGESTS, "")):
            release.app("uniffy", "0.1.2")
        with self.assertRaisesRegex(release.ReleaseError, "has no digest"):
            release.images("uniffy")


class Publish(Repository):
    def setUp(self) -> None:
        super().setUp()
        self.name = f"uniffy-chart-test-registry-{uuid.uuid4().hex[:8]}"
        docker("run", "-d", "--name", self.name, "-p", "127.0.0.1::5000", "registry:3")
        self.addCleanup(subprocess.run, ["docker", "rm", "-fv", self.name], capture_output=True, check=False)
        self.registry = docker("port", self.name, "5000").splitlines()[0] + "/charts"

    def push(self, file: pathlib.Path) -> str:
        for _ in range(30):
            try:
                return release.push("uniffy", file, self.registry, "--plain-http")
            except release.ReleaseError as error:
                if "connection re" not in str(error) and "EOF" not in str(error):
                    raise
                time.sleep(0.2)
        raise AssertionError("no registry")

    def test_a_repeated_release_changes_nothing(self) -> None:
        (self.chart / "forgotten.env").write_text("not committed")
        first = release.package("uniffy", self.root / "a")
        time.sleep(1.1)
        second = release.package("uniffy", self.root / "b")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with tarfile.open(first) as archive:
            names = archive.getnames()
        self.assertIn("uniffy/LICENSE", names)
        self.assertNotIn("uniffy/forgotten.env", names)
        digest = self.push(first)
        self.assertRegex(digest, "^sha256:[0-9a-f]{64}$")
        self.assertEqual(self.push(second), digest)

        self.edit("values.yaml", "waitSeconds: 600", "waitSeconds: 601")
        self.commit("[FIX] Same version (#2)")
        with self.assertRaisesRegex(release.ReleaseError, "already published with other content"):
            self.push(release.package("uniffy", self.root / "c"))
        result = subprocess.run(["helm", "pull", f"oci://{self.registry}/uniffy", "--version", "0.1.0", "--plain-http", "-d", str(self.root)], capture_output=True, text=True, check=True)
        self.assertIn(digest, result.stdout + result.stderr)
        self.assertEqual(hashlib.sha256((self.root / "uniffy-0.1.0.tgz").read_bytes()).digest(), hashlib.sha256(first.read_bytes()).digest())

    def test_an_unclear_answer_publishes_nothing(self) -> None:
        file = release.package("uniffy", self.root / "a")
        docker("rm", "-fv", self.name)
        with self.assertRaisesRegex(release.ReleaseError, "Cannot tell whether"):
            release.push("uniffy", file, self.registry, "--plain-http")


if __name__ == "__main__":
    unittest.main()
