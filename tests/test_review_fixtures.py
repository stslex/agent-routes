"""Exercise the review pilot offline, including split tool directories on Nix."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from macOS.scripts import review_fixtures as fixtures


class FixtureTest(unittest.TestCase):
    def test_isolated_changes_and_split_tool_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            paths = []
            for name in ("bash", "tee"):
                directory = root / (name + " tools")
                directory.mkdir()
                (directory / name).symlink_to(fixtures.fixture_tool(name))
                paths.append(str(directory))
            with patch.dict(os.environ, PATH=os.pathsep.join(paths)):
                self.assertTrue(fixtures.verify(fixtures.CASES[0]))
            generated = root / "pilot"
            fixtures.generate(generated)
            self.assertEqual(len(list(generated.iterdir())), 6)
            for name, filename, _, _, _ in fixtures.CASES:
                repo = generated / name
                self.assertEqual(
                    {p.name for p in repo.iterdir()}, {".git", "SPEC.md", filename}
                )
                changes = subprocess.check_output(
                    ["git", "diff", "--name-only", "HEAD"], cwd=repo, text=True
                )
                self.assertEqual(changes.strip(), filename)

    def test_relative_path_entries_cannot_supply_a_fixture_tool(self):
        with (
            patch.dict(os.environ, PATH=".:./bin"),
            self.assertRaisesRegex(ValueError, "require bash"),
        ):
            fixtures.verify(fixtures.CASES[0])

    def test_expanded_corpus_has_two_clean_controls_and_no_answer_key(self):
        controls = [
            case.name
            for case in fixtures.MODULE_CHANGES
            if case.expected == case.observed
        ]
        self.assertEqual(controls, ["inventory", "scheduling"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            first, second = root / "first", root / "second"
            for path in (first, second):
                fixtures.generate(path, extended=True)
                self.assertEqual(len(list(path.iterdir())), 12)
                for case in fixtures.MODULE_CHANGES:
                    repo = path / case.name
                    self.assertEqual(
                        {p.name for p in repo.iterdir()},
                        {".git", "SPEC.md", "main.py", "rules.py"},
                    )
                    for name in ("SPEC.md", "rules.py", "main.py"):
                        self.assertNotIn(case.probe, (repo / name).read_text())
            for repo in first.iterdir():
                for action in (["rev-parse", "HEAD"], ["diff", "HEAD"]):
                    self.assertEqual(
                        subprocess.check_output(["git", *action], cwd=repo),
                        subprocess.check_output(
                            ["git", *action], cwd=second / repo.name
                        ),
                    )
