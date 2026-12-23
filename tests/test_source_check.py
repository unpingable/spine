# SPDX-License-Identifier: Apache-2.0
"""``spine check`` and ``spine declare`` read the declared documents."""

from __future__ import annotations

import subprocess

import pytest

from spine.check import header_status
from spine.cli import main

DOC = "# Note\n\n**Status:** DRAFT (two\nlines)\n\n## Part\n\nStatus: other\n"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "docs-repo"
    root.mkdir()
    (root / "a.md").write_text(DOC)
    (root / "plain.md").write_text("# Plain\n\n## Part\n\nStatus: not a header\n")
    return root


def _declare(repo, tmp_path, *files):
    out = tmp_path / "manifest.yaml"
    assert main(["declare", "--repo", f"r={repo}", "--out", str(out), *files]) == 0
    return out


def test_declared_files_check_clean_and_build(repo, tmp_path, capsys):
    manifest = _declare(repo, tmp_path, "a.md", "plain.md")
    assert main(["check", str(manifest), "--repo", f"r={repo}"]) == 0
    out = capsys.readouterr().out
    assert "quote-found      r:a.md" in out
    assert "file-found       r:plain.md" in out
    assert main(["build", str(manifest), "--observed-at", "2026-12-23T00:00:00Z"]) == 0


def test_build_does_not_notice_what_check_reports(repo, tmp_path, capsys):
    manifest = _declare(repo, tmp_path, "a.md", "plain.md")
    (repo / "a.md").write_text(DOC.replace("DRAFT", "RATIFIED"))
    (repo / "plain.md").unlink()
    assert main(["build", str(manifest), "--observed-at", "2026-12-23T00:00:00Z"]) == 0
    capsys.readouterr()
    assert main(["check", str(manifest), "--repo", f"r={repo}"]) == 1
    out = capsys.readouterr().out
    assert "quote-not-found  r:a.md" in out
    assert "document: **Status:** RATIFIED (two\n" in out
    assert "file-missing     r:plain.md" in out
    assert "0 of 2 entries confirmed" in out


def test_report_shows_the_line_that_changed(repo, tmp_path, capsys):
    manifest = _declare(repo, tmp_path, "a.md")
    (repo / "a.md").write_text(DOC.replace("lines)", "words)"))
    assert main(["check", str(manifest), "--repo", f"r={repo}"]) == 1
    assert "declared: lines)\n    document: words)\n" in capsys.readouterr().out


def test_repo_without_a_source_tree_is_not_a_pass(repo, tmp_path, capsys):
    manifest = _declare(repo, tmp_path, "a.md")
    assert main(["check", str(manifest)]) == 1
    assert "not-checked      r:a.md" in capsys.readouterr().out


def test_revision_is_read_instead_of_the_working_tree(repo, tmp_path, capsys):
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    manifest = _declare(repo, tmp_path, "a.md")
    (repo / "a.md").write_text("# Emptied\n")
    source = ["--repo", f"r={repo}"]
    assert main(["check", str(manifest), *source]) == 1
    assert main(["check", str(manifest), *source, "--rev", "r=HEAD"]) == 0
    assert main(["check", str(manifest), *source, "--rev", "r=absent"]) == 2


def test_file_outside_the_source_tree_is_not_read(repo, tmp_path):
    (tmp_path / "outside.md").write_text(DOC)
    (repo / "link.md").symlink_to(tmp_path / "outside.md")
    for path in ("../outside.md", "link.md"):
        assert main(["declare", "--repo", f"r={repo}", path]) == 2


def test_declare_refuses_globs_and_missing_files_and_keeps_existing_output(repo, tmp_path):
    for path in ("*.md", "sub/", "absent.md"):
        assert main(["declare", "--repo", f"r={repo}", path]) == 2
    out = _declare(repo, tmp_path, "a.md")
    with pytest.raises(FileExistsError):
        main(["declare", "--repo", f"r={repo}", "--out", str(out), "a.md"])


def test_header_status_takes_the_whole_paragraph_above_the_first_section():
    assert header_status(DOC) == "**Status:** DRAFT (two\nlines)"
    assert header_status("# T\n\n## Part\n\nStatus: x\n") is None
