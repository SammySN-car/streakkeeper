"""The nightly flow.

gate -> rotate -> clone -> scan -> rank -> write -> review -> verify -> commit
"""

from __future__ import annotations

import argparse
import os
import sys

from . import env, github, rank, review, scan, verify, write

MAX_ATTEMPTS = 3
SHORTLIST = 15


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be a whole number, got {raw!r}") from None
    if value < 1:
        raise RuntimeError(f"{name} must be at least 1, got {value}")
    return value


def _ci_output(key: str, value: str) -> None:
    """Hand a value to later workflow steps. Does nothing outside Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{key}={value}\n")


def _ci_summary(text: str) -> None:
    """Add a line to the run's summary page. Does nothing outside Actions."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


def check(force: bool = False) -> int:
    """Only the gate: report whether tonight needs a commit.

    The workflow runs this before installing the local model, so a night that
    already has a contribution finishes in seconds instead of minutes.
    """
    needed = force or github.contributions_today() == 0
    print("A commit is needed tonight." if needed else "Already contributed today; nothing to do.")
    _ci_output("needed", "true" if needed else "false")
    if not needed:
        _ci_summary("Already contributed today; nothing to do.")
    return 0


def run(dry_run: bool = False, force: bool = False) -> int:
    """Run one nightly pass and return a process exit code."""
    if not force and github.contributions_today() > 0:
        print("Already contributed today; nothing to do.")
        _ci_summary("Already contributed today; nothing to do.")
        return 0

    max_repos = _positive_int("MAX_REPOS", 8)
    repos = github.rotated_repos(github.owned_repos(), github.local_now().date())
    if not repos:
        print("No usable repositories found.")
        return 1

    for repo in repos[:max_repos]:
        print(f"Looking at {repo.full_name}")
        try:
            workdir = github.clone(repo)
        except RuntimeError as exc:
            print(f"  skipped: {exc}")
            continue

        try:
            candidates = scan.find_candidates(workdir)
            if not candidates:
                print("  nothing to document")
                continue

            shortlist = rank.top_candidates(candidates, workdir, limit=SHORTLIST)
            if _document(repo, workdir, shortlist, dry_run):
                return 0
        except RuntimeError as exc:
            # A failed push or an unusable repository costs this repository,
            # not the night. A missing reviewer is different: see _document.
            if isinstance(exc, review.ReviewUnavailable):
                raise
            print(f"  skipped: {exc}")
        finally:
            github.discard(workdir)

    print("No documentation written tonight.")
    _ci_summary("No documentation written tonight.")
    return 0


def _read(path) -> tuple[str, str]:
    """The file's text with plain newlines, and the newline it really uses."""
    raw = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def _document(repo, workdir, shortlist, dry_run: bool) -> bool:
    """Try the best few places until one passes every gate. True means done.

    A bad draft, a rejection or an edit that cannot be applied cleanly moves on
    to the next place. Only an unreachable reviewer stops the night, because
    nothing may be committed without a review.
    """
    for candidate in shortlist[:MAX_ATTEMPTS]:
        try:
            text = write.draft(candidate, workdir)
        except RuntimeError as exc:
            print(f"  draft failed for {candidate.name}: {exc}")
            continue

        approved, reason = review.check(candidate, workdir, text)
        if not approved:
            print(f"  review rejected {candidate.name}: {reason}")
            continue

        target = workdir / candidate.path
        try:
            old_source, newline = _read(target)
            new_source = verify.apply(old_source, candidate, text)
        except (OSError, UnicodeDecodeError, ValueError, SyntaxError) as exc:
            print(f"  could not apply {candidate.name}: {exc}")
            continue

        if candidate.kind != "readme-section" and not verify.code_unchanged(
            old_source, new_source
        ):
            print(f"  refused {candidate.name}: the edit would change code in {candidate.path}")
            continue

        location = f"{repo.full_name}/{candidate.path}:{candidate.lineno}"
        if dry_run:
            print(f"Would update {location}")
            print(f"  reviewed: {reason or 'approved'}")
            print("  --- new text ---")
            for line in text.splitlines():
                print(f"  {line}")
            _ci_summary(f"Dry run: would document `{candidate.name}` in {location}")
            return True

        target.write_bytes(new_source.replace("\n", newline).encode("utf-8"))
        github.commit_and_push(workdir, candidate.path, f"docs: document {candidate.name}")
        print(f"Committed {candidate.path} to {repo.full_name}")
        _ci_summary(f"Documented `{candidate.name}` in {location}")
        return True

    return False


def main(argv: list[str] | None = None) -> int:
    """Loads the environment and parses command-line arguments, accepting --dry-run and --force flags. It executes the core logic using these parsed arguments. If the execution raises a RuntimeError, it prints the error message to standard error and returns an exit code of 1."""
    env.load()

    parser = argparse.ArgumentParser(prog="streakkeeper")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would change and change nothing",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="ignore today's contribution count; for testing only",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="only report whether a commit is needed today, then stop",
    )
    args = parser.parse_args(argv)
    try:
        if args.check:
            return check(force=args.force)
        return run(dry_run=args.dry_run, force=args.force)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
