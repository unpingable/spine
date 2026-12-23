# SPDX-License-Identifier: Apache-2.0
"""Compare a declared manifest with the documents it names.

``build`` and ``edition create`` work from the manifest alone: they never open a
declared document. This module does. For each entry it reads one declared file
and reports whether the file is there and whether the declared ``status_quote``
is still the whole status paragraph in its header. It discovers nothing, corrects nothing, and does not say
what a changed status means.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from .manifest import Manifest, _check_no_crawl
from .refusal import SpineRefusal

QUOTE_FOUND = "quote-found"          # file read; its header status is the declared quote
FILE_FOUND = "file-found"            # file read; the entry declares no quote
QUOTE_NOT_FOUND = "quote-not-found"  # file read; its header status is something else
FILE_MISSING = "file-missing"
NOT_CHECKED = "not-checked"          # no source tree was supplied for this repo

CONFIRMED = frozenset({QUOTE_FOUND, FILE_FOUND})

_STATUS_LINE = re.compile(r"^\s*(?:[-*]\s+)?\**status\**\s*:", re.IGNORECASE)
_SECTION = re.compile(r"^##+\s")


class SourceTreeError(SpineRefusal):
    """A supplied source tree or revision cannot be read."""


@dataclass(frozen=True)
class SourceTree:
    """A checkout, or one revision of it. With ``rev`` the working tree is not read."""

    root: Path
    rev: str | None = None

    def validate(self) -> None:
        if not self.root.is_dir():
            raise SourceTreeError(f"source tree {str(self.root)!r} is not a directory")
        if self.rev is not None:
            found = self._git("rev-parse", "--verify", "--quiet", f"{self.rev}^{{commit}}")
            if self.rev.startswith("-") or found.returncode != 0:
                raise SourceTreeError(f"{str(self.root)!r} has no revision {self.rev!r}")

    def read(self, path: str) -> str | None:
        """Text of one declared file, or None when it is not in this tree."""
        if self.rev is not None:
            # Tree paths start at the top of the repository; root may be below it.
            prefix = _decode(self._git("rev-parse", "--show-prefix").stdout).removesuffix("\n")
            blob = self._git("cat-file", "blob", f"{self.rev}:{prefix}{path}")
            return _decode(blob.stdout) if blob.returncode == 0 else None
        full = (self.root / path).resolve()
        if not full.is_relative_to(self.root.resolve()) or not full.is_file():
            return None
        return _decode(full.read_bytes())

    def _git(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", "-C", str(self.root), *args], capture_output=True, check=False
        )


@dataclass(frozen=True)
class CheckResult:
    canonical_location: str
    outcome: str
    declared_quote: str | None = None
    found_quote: str | None = None


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def header_status(text: str) -> str | None:
    """The first ``Status:`` paragraph above the first ``##`` heading, verbatim."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if _SECTION.match(line):
            return None
        if _STATUS_LINE.match(line):
            end = start
            while end < len(lines) and lines[end].strip():
                end += 1
            return "\n".join(lines[start:end])
    return None


def _lines(paragraph: str) -> list[str]:
    return [line.rstrip() for line in paragraph.strip().splitlines()]


def check_manifest(manifest: Manifest, trees: Mapping[str, SourceTree]) -> list[CheckResult]:
    """Read every declared file for which a source tree was supplied."""
    for tree in trees.values():
        tree.validate()
    results = []
    for art in sorted(manifest.artifacts, key=lambda a: a.canonical_location):
        tree = trees.get(art.repo)
        found = None
        if tree is None:
            outcome = NOT_CHECKED
        elif (text := tree.read(art.path)) is None:
            outcome = FILE_MISSING
        elif art.status_quote is None:
            outcome = FILE_FOUND
        else:
            found = header_status(text)
            same = found is not None and _lines(found) == _lines(art.status_quote)
            outcome = QUOTE_FOUND if same else QUOTE_NOT_FOUND
        results.append(CheckResult(art.canonical_location, outcome, art.status_quote, found))
    return results


def declare(repo: str, tree: SourceTree, paths: list[str]) -> dict:
    """Draft a manifest for explicitly named files, copying each status verbatim.

    ``reported_status`` is always ``unknown``: choosing a normalized status is a
    person's edit. A named file that is not there is a refusal, not a blank entry.
    """
    tree.validate()
    artifacts = []
    for path in paths:
        _check_no_crawl(path)
        text = tree.read(path)
        if text is None:
            raise SourceTreeError(f"{repo}:{path} is not a file in the supplied source tree")
        entry = {"repo": repo, "path": path, "reported_status": "unknown"}
        quote = header_status(text)
        if quote is not None:
            entry["status_source_ref"] = f"{repo}:{path}#status"
            entry["status_quote"] = quote
        artifacts.append(entry)
    return {"adapter": "provisional_git_manifest_v0", "artifacts": artifacts}


def render_check(results: list[CheckResult]) -> str:
    out = []
    for r in results:
        out.append(f"{r.outcome:<16} {r.canonical_location}")
        if r.outcome == QUOTE_NOT_FOUND:
            declared, document = _first_difference(r.declared_quote or "", r.found_quote)
            out.append(f"    declared: {declared}")
            out.append(f"    document: {document}")
    confirmed = sum(r.outcome in CONFIRMED for r in results)
    out.append(f"{confirmed} of {len(results)} entries confirmed against the supplied sources")
    return "\n".join(out) + "\n"


def _first_difference(declared: str, found: str | None) -> tuple[str, str]:
    """The first line on which two status paragraphs differ."""
    if found is None:
        return declared.split("\n", 1)[0], "(no Status line above the first section)"
    for old, new in zip_longest(declared.split("\n"), found.split("\n"), fillvalue="(ends)"):
        if old != new:
            return old, new
    # Same wording, so the document differs from the quote only outside this paragraph.
    return declared.split("\n", 1)[0], found.split("\n", 1)[0]
