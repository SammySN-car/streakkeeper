"""Tests for the deterministic scan."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from streakkeeper.scan import find_candidates, heading_level, snippet  # noqa: E402


INTRO = "# Demo\n\nA demo project for tests, long enough to count.\n\n"


def write(root: pathlib.Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class ScanTest(unittest.TestCase):
    def test_fully_documented_file_yields_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "good.py",
                '"""This module demonstrates a fully documented function."""\n'
                "\n"
                "\n"
                "def documented(x):\n"
                '    """Return x plus one, with enough words to be useful."""\n'
                "    return x + 1\n",
            )
            self.assertEqual(find_candidates(root), [])

    def test_missing_and_thin_docs_are_found_private_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "bad.py",
                '"""This module has one undocumented function and one thin one."""\n'
                "\n"
                "\n"
                "def missing(x):\n"
                "    return x\n"
                "\n"
                "\n"
                "def thin(x):\n"
                '    """Adds."""\n'
                "    return x + 1\n"
                "\n"
                "\n"
                "def _private(x):\n"
                "    return x\n",
            )
            found = find_candidates(root)
            names = {c.name: c.reason for c in found if c.kind == "function"}
            self.assertEqual(names, {"missing": "missing", "thin": "thin"})

    def test_method_without_docstring_is_a_method_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "thing.py",
                '"""This module holds a documented class with one method."""\n'
                "\n"
                "\n"
                "class Thing:\n"
                '    """A class with enough explanation to count as useful."""\n'
                "\n"
                "    def method(self):\n"
                "        return 1\n",
            )
            found = find_candidates(root)
            self.assertEqual([(c.kind, c.name) for c in found], [("method", "method")])

    def test_nested_function_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "nested.py",
                '"""This module holds an outer function with an inner one."""\n'
                "\n"
                "\n"
                "def outer():\n"
                '    """Outer function with a clear explanation of its job."""\n'
                "\n"
                "    def inner():\n"
                "        return 1\n"
                "\n"
                "    return inner\n",
            )
            self.assertEqual(find_candidates(root), [])

    def test_readme_section_that_says_nothing_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "README.md",
                "# Demo\n"
                "\n"
                "This project does something useful for somebody, described here.\n"
                "\n"
                "## Install\n"
                "\n"
                "Run it.\n"
                "\n"
                "## Usage\n"
                "\n"
                "This section explains usage in enough detail to be useful.\n",
            )
            found = find_candidates(root)
            self.assertEqual([(c.kind, c.name) for c in found], [("readme-section", "Install")])

    def test_generated_folders_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, ".venv/bad.py", "def missing(x):\n    return x\n")
            write(root, "node_modules/bad.py", "def missing(x):\n    return x\n")
            self.assertEqual(find_candidates(root), [])


class ReadmeFenceTest(unittest.TestCase):
    def test_a_comment_inside_a_code_block_is_not_a_heading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "README.md",
                "# Demo\n"
                "\n"
                "A project that does something useful, described in a full sentence.\n"
                "\n"
                "### Ollama\n"
                "\n"
                "```bash\n"
                "ollama pull llama3.2\n"
                "# Runs on localhost:11434 by default\n"
                "```\n",
            )
            found = [c for c in find_candidates(root) if c.kind == "readme-section"]
            self.assertEqual(found, [])

    def test_a_section_that_is_only_a_command_is_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "README.md",
                "# Demo\n"
                "\n"
                "```bash\n"
                "make test\n"
                "```\n"
                "\n"
                "## Usage\n"
                "\n"
                "Enough detail about usage to be considered useful here.\n",
            )
            found = [c for c in find_candidates(root) if c.kind == "readme-section"]
            self.assertEqual(found, [])

    def test_a_heading_with_nothing_under_it_is_still_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(
                root,
                "README.md",
                "# Demo\n"
                "\n"
                "A project that does something useful, described in a full sentence.\n"
                "\n"
                "## Empty\n",
            )
            found = [c for c in find_candidates(root) if c.kind == "readme-section"]
            self.assertEqual([c.name for c in found], ["Empty"])


class EmptyModuleTest(unittest.TestCase):
    """A file with no statements has nothing to document."""

    def test_an_empty_file_yields_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "pkg/__init__.py", "")
            self.assertEqual(find_candidates(root), [])

    def test_a_comment_only_file_yields_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "pkg/__init__.py", "# package marker\n\n# and nothing else\n")
            self.assertEqual(find_candidates(root), [])

    def test_a_module_with_code_is_still_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "thing.py", "VALUE = 1\n")
            found = [c for c in find_candidates(root) if c.kind == "module"]
            self.assertEqual([c.path for c in found], ["thing.py"])

    def test_a_module_candidate_shows_the_models_more_than_line_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "pkg/__init__.py", "from .a import run\n\n__all__ = ['run']\n")
            module = next(c for c in find_candidates(root) if c.kind == "module")
            self.assertEqual(module.end_lineno, 3)
            self.assertIn("__all__", snippet(root, module, 30))


    def test_members_of_a_private_class_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "m.py", '"""A module docstring that is long enough to count."""\n'
                  "class _Hidden:\n    def run(self):\n        return 1\n")
            self.assertEqual(find_candidates(root), [])

    def test_a_one_line_definition_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "m.py", '"""A module docstring that is long enough to count."""\n'
                  "def one(): return 1\n")
            self.assertEqual(find_candidates(root), [])

    def test_project_code_comes_before_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "tests/test_a.py", "def test_a():\n    return 1\n")
            write(root, "z.py", "def z():\n    return 1\n")
            paths = [c.path for c in find_candidates(root)]
            self.assertEqual(paths[0], "z.py")
            self.assertTrue(paths[-1].startswith("tests/"))

    def test_a_parent_section_is_judged_on_its_own_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "README.md", "# Demo\n\n## Usage\n\n### Run\n\n"
                  "Start it with the run command and wait for the ready line.\n")
            names = [c.name for c in find_candidates(root)]
            self.assertIn("Usage", names)
            self.assertNotIn("Run", names)


    def test_a_short_licence_line_is_never_rewritten(self) -> None:
        # The nightly run once replaced "MIT. See [LICENSE](LICENSE)." with filler.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "README.md", "# Demo\n\n## License\n\nMIT. See [LICENSE](LICENSE).\n")
            self.assertNotIn("License", [c.name for c in find_candidates(root)])

    def test_project_fact_headings_are_skipped_even_when_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "README.md", "# Demo\n\n## Licence\n\n## Contributing\n\n## Contact\n\n## Usage\n")
            names = [c.name for c in find_candidates(root)]
            self.assertEqual([n for n in names if n != "Demo"], ["Usage"])

    def test_a_short_section_with_a_link_image_or_table_is_kept(self) -> None:
        bodies = ["See [the docs](docs/).", "![demo](demo.gif)", "| a | b |", "<img src=x>", "https://x.io"]
        for body in bodies:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                write(root, "README.md", f"{INTRO}## Usage\n\n{body}\n")
                self.assertEqual(find_candidates(root), [])

    def test_a_short_plain_section_is_still_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            write(root, "README.md", INTRO + "## Usage\n\nRun it.\n")
            self.assertEqual([c.name for c in find_candidates(root)], ["Usage"])

class HeadingTest(unittest.TestCase):
    def test_hashes_need_a_space_to_make_a_heading(self) -> None:
        self.assertEqual(heading_level("## Install"), 2)
        self.assertEqual(heading_level("#"), 1)
        self.assertEqual(heading_level("#hashtag"), 0)
        self.assertEqual(heading_level("#!/bin/sh"), 0)
        self.assertEqual(heading_level("####### seven"), 0)


if __name__ == "__main__":
    unittest.main()
