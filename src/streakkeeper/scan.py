"""Find places where the documentation could be better.

Deterministic, no model involved. For Python files, walk the syntax tree and
report:

- modules, classes, functions and methods with no docstring
- ones whose docstring is too short to explain anything
- README sections that are a heading followed by almost nothing

Private names, nested functions and generated folders are ignored. Each result
is a Candidate: a file and a location inside it, which is all the local model
needs to go and read that part of the code.
"""

from __future__ import annotations

import ast
import os
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "site-packages",
    ".idea",
    ".vscode",
    "migrations",
}

# A docstring shorter than this explains too little to be useful.
THIN_DOC_CHARS = 40
# A README section shorter than this is a heading with no substance.
THIN_SECTION_CHARS = 40

_FENCES = ("```", "~~~")

# Sections whose content is a fact about the project (its licence, its people,
# how to reach them) rather than an explanation. A model can only invent these,
# so they are never proposed, however short they are.
_PROTECTED_HEADINGS = (
    "licen",
    "copyright",
    "contribut",
    "code of conduct",
    "security",
    "acknowledg",
    "credit",
    "author",
    "maintainer",
    "citation",
    "cite",
    "changelog",
    "release",
    "support",
    "contact",
    "sponsor",
    "funding",
)
# A short body that links, embeds an image or holds a table is already doing
# its job: "MIT. See [LICENSE](LICENSE)." is short, not thin.
_CONTENT_MARKERS = ("](", "<", "http://", "https://", "|")


@dataclass(frozen=True)
class Candidate:
    """One place that could be documented better."""

    path: str
    lineno: int
    end_lineno: int
    kind: str
    name: str
    reason: str
    current_doc: str | None


def snippet(workdir: Path, candidate: Candidate, max_lines: int) -> str:
    """The first `max_lines` lines of the candidate's code, for a model to read."""
    try:
        lines = (workdir / candidate.path).read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, OSError):
        return "(unreadable)"
    start = max(candidate.lineno - 1, 0)
    end = min(candidate.end_lineno, start + max_lines)
    return "\n".join(lines[start:end])


def find_candidates(workdir: Path) -> list[Candidate]:
    """Walk one repository and return every documentation gap it can prove.

    Results come best first by a fixed rule (see priority), so the order is
    stable from night to night and still sensible when no model is reachable.
    """
    found: list[Candidate] = []
    for path in sorted(_walk(workdir)):
        if path.suffix == ".py":
            found.extend(_python_candidates(workdir, path))
        elif path.name.lower().startswith("readme") and path.suffix.lower() in {".md", ".markdown"}:
            found.extend(_readme_candidates(workdir, path))
    return sorted(found, key=priority)


_KIND_RANK = {"readme-section": 0, "module": 1, "class": 2, "function": 3, "method": 4}


def _is_test_path(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    return (
        any(part in {"test", "tests", "testing"} for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def priority(candidate: Candidate) -> tuple:
    """Sort key: project code before tests, missing before thin, outer before inner.

    Readers gain the most from a README section or a public module-level
    definition; a test helper or a method deep in a class matters least.
    """
    return (
        _is_test_path(candidate.path),
        candidate.reason != "missing",
        _KIND_RANK.get(candidate.kind, len(_KIND_RANK)),
        candidate.path,
        candidate.lineno,
    )


def _walk(workdir: Path):
    for dirpath, dirnames, filenames in os.walk(workdir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _reason(doc: str | None) -> str:
    return "missing" if doc is None else "thin"


def _needs_work(doc: str | None) -> bool:
    return doc is None or len(doc.strip()) < THIN_DOC_CHARS


def _python_candidates(workdir: Path, path: Path) -> list[Candidate]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (UnicodeDecodeError, SyntaxError, OSError):
        return []

    rel = path.relative_to(workdir).as_posix()
    out: list[Candidate] = []

    module_doc = ast.get_docstring(tree)
    # A file with no statements has nothing to describe. Proposing it invites a
    # docstring invented from the filename, and leaves verify with an empty body.
    if tree.body and _needs_work(module_doc):
        # The span covers the whole file, so the models read the start of the
        # module instead of only its first line.
        end = max(len(source.splitlines()), 1)
        out.append(Candidate(rel, 1, end, "module", path.stem, _reason(module_doc), module_doc))

    for kind, node in _definitions(tree, "module"):
        if node.name.startswith("_") or _inline_body(node):
            continue
        doc = ast.get_docstring(node)
        if _needs_work(doc):
            out.append(
                Candidate(
                    rel,
                    node.lineno,
                    node.end_lineno or node.lineno,
                    kind,
                    node.name,
                    _reason(doc),
                    doc,
                )
            )
    return out


def _inline_body(node: ast.AST) -> bool:
    """True for a one-line definition such as `def f(): return 1`.

    There is no line to put a docstring on without rewriting the def line
    itself, which the code-unchanged check would rightly refuse.
    """
    return bool(node.body) and node.body[0].lineno == node.lineno


def _definitions(node: ast.AST, parent: str):
    """Yield (kind, node) for definitions that are worth documenting."""
    for child in ast.iter_child_nodes(node):
        if parent in {"function", "method"} and isinstance(
            child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            continue
        if isinstance(child, ast.ClassDef):
            yield "class", child
            # The members of a private class are private too.
            if not child.name.startswith("_"):
                yield from _definitions(child, "class")
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield ("method" if parent == "class" else "function"), child
            yield from _definitions(child, "function")
        else:
            yield from _definitions(child, parent)


def heading_level(line: str) -> int:
    """The Markdown heading level of a line, or 0 when it is not a heading.

    A heading is one to six hashes followed by a space or the end of the line,
    so "#hashtag" and "#!/bin/sh" are text, not headings.
    """
    stripped = line.strip()
    level = len(stripped) - len(stripped.lstrip("#"))
    if not 1 <= level <= 6:
        return 0
    if len(stripped) > level and stripped[level] not in " \t":
        return 0
    return level


def is_fence(line: str) -> bool:
    return line.strip().startswith(_FENCES)


def headings(lines: list[str]) -> list[tuple[int, int]]:
    """(index, level) of every heading, ignoring anything inside a code fence.

    A shell comment such as "# Runs on localhost" is not a heading. Treating
    it as one cuts a section in the wrong place, which makes the section look
    thin and invites a rewrite that would delete the code block.
    """
    found: list[tuple[int, int]] = []
    in_fence = False
    for index, line in enumerate(lines):
        if is_fence(line):
            in_fence = not in_fence
            continue
        if not in_fence and (level := heading_level(line)):
            found.append((index, level))
    return found


def section_body_end(lines: list[str], start: int) -> int:
    """Index where the text directly under the heading at `start` stops.

    That is the next heading of any level. A parent section's subsections are
    not its body: counting them would let a rewrite of the parent delete them.
    """
    for index, _ in headings(lines):
        if index > start:
            return index
    return len(lines)


def _protected(heading: str, section: list[str]) -> bool:
    """True for a README section a rewrite must never touch.

    Either the heading names a project fact (licence, contributors, contact),
    or the short body already carries a link, an image, HTML or a table.
    """
    title = heading.strip().lstrip("#").strip().lower()
    if any(word in title for word in _PROTECTED_HEADINGS):
        return True
    body = " ".join(line.strip() for line in section)
    return any(marker in body for marker in _CONTENT_MARKERS)


def _readme_candidates(workdir: Path, path: Path) -> list[Candidate]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, OSError):
        return []

    rel = path.relative_to(workdir).as_posix()
    found = headings(lines)
    out: list[Candidate] = []

    for index, (line_no, _level) in enumerate(found):
        end = found[index + 1][0] if index + 1 < len(found) else len(lines)
        section = lines[line_no + 1 : end]
        if _protected(lines[line_no], section):
            continue
        if any(is_fence(line) for line in section):
            # A section that carries a command or an example is left alone:
            # rewriting it would delete the code block.
            continue

        body = [line.strip() for line in section if line.strip()]
        text = " ".join(body)
        if len(text) < THIN_SECTION_CHARS:
            name = lines[line_no].strip().lstrip("#").strip()
            out.append(
                Candidate(
                    rel,
                    line_no + 1,
                    max(line_no + 1, end),
                    "readme-section",
                    name,
                    _reason(text or None),
                    text or None,
                )
            )
    return out
