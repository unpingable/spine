# SPDX-License-Identifier: Apache-2.0
"""The stupid CLI. Verbs: declare, check, build, render, edition. No daemon, no database,
no plugins.

    spine build specimens/predicate_witness_manifest.yaml --out output/index.json
    spine render output/index.json --out output/index.md
    spine edition create specimens/predicate_witness_manifest.yaml \\
        --created-at 2026-06-25T00:00:00Z --out editions
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from .check import CONFIRMED, SourceTree, SourceTreeError, check_manifest, declare, render_check
from .edition import write_edition
from .edition_diff import diff_editions, load_edition, render_edition_diff
from .index import SpineIndex, build_index
from .manifest import load_manifest
from .refusal import SpineRefusal
from .render import render_markdown


def _cmd_build(args: argparse.Namespace) -> int:
    manifest = load_manifest(args.manifest)
    index = build_index(manifest, observed_at=args.observed_at)
    out = index.model_dump_json(indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out + "\n")
        print(f"built {len(index.entries)} entries -> {args.out} ({index.index_digest})")
    else:
        print(out)
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    index = SpineIndex.model_validate_json(Path(args.index).read_text())
    md = render_markdown(index)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md)
        print(f"rendered {len(index.entries)} entries -> {args.out}")
    else:
        sys.stdout.write(md)
    return 0


def _cmd_edition_create(args: argparse.Namespace) -> int:
    edition, edition_dir = write_edition(
        args.manifest, created_at=args.created_at, out_root=args.out
    )
    print(f"froze edition {edition.edition_id} -> {edition_dir}")
    print("  (An Edition freezes what Spine located; it does not ratify it.)")
    return 0


def _cmd_edition_compare(args: argparse.Namespace) -> int:
    base = load_edition(args.base)
    target = load_edition(args.target)
    diff = diff_editions(base, target)
    md = render_edition_diff(diff)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md)
        print(
            f"compared {base[0].edition_id} -> {target[0].edition_id}: "
            f"+{len(diff.added)} -{len(diff.removed)} ~{len(diff.changed)} "
            f"={len(diff.unchanged)} -> {args.out}"
        )
        print("  (A diff describes package drift; it does not say which Edition is current.)")
    else:
        sys.stdout.write(md)
    return 0


def _named(pairs: list[str], option: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not (name and sep and value):
            raise SourceTreeError(f"{option} takes NAME=VALUE, got {pair!r}")
        if name in out:
            raise SourceTreeError(f"{option} given twice for {name!r}")
        out[name] = value
    return out


def _source_trees(args: argparse.Namespace) -> dict[str, SourceTree]:
    roots = _named(args.repo, "--repo")
    revs = _named(args.rev, "--rev")
    if unknown := sorted(set(revs) - set(roots)):
        raise SourceTreeError(f"--rev names {unknown} but no --repo does")
    return {name: SourceTree(Path(root), revs.get(name)) for name, root in roots.items()}


def _cmd_declare(args: argparse.Namespace) -> int:
    trees = _source_trees(args)
    if len(trees) != 1:
        raise SourceTreeError("declare takes exactly one --repo")
    [(name, tree)] = trees.items()
    text = yaml.safe_dump(declare(name, tree, args.files), sort_keys=False, allow_unicode=True)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "x", encoding="utf-8") as fh:
            fh.write(text)
        print(f"declared {len(args.files)} files -> {args.out}")
    else:
        sys.stdout.write(text)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    results = check_manifest(load_manifest(args.manifest), _source_trees(args))
    sys.stdout.write(render_check(results))
    return 0 if all(r.outcome in CONFIRMED for r in results) else 1


def _add_source_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repo", action="append", default=[], metavar="NAME=PATH", help="source tree to read"
    )
    parser.add_argument(
        "--rev", action="append", default=[], metavar="NAME=REV",
        help="read this git revision instead of the working tree",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spine", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("declare", help="draft a manifest from files you name")
    d.add_argument("files", nargs="+", help="paths relative to the source tree")
    d.add_argument("--out", help="write a new manifest here (default: stdout)")
    _add_source_options(d)
    d.set_defaults(func=_cmd_declare)

    c = sub.add_parser("check", help="compare a manifest with the documents it names")
    c.add_argument("manifest")
    _add_source_options(c)
    c.set_defaults(func=_cmd_check)

    b = sub.add_parser("build", help="build a deterministic index from a manifest")
    b.add_argument("manifest")
    b.add_argument("--out", help="write index JSON here (default: stdout)")
    b.add_argument(
        "--observed-at",
        required=True,
        help="ISO 8601 observation time (explicit, for determinism)",
    )
    b.set_defaults(func=_cmd_build)

    r = sub.add_parser("render", help="render an index as the sign-says markdown view")
    r.add_argument("index")
    r.add_argument("--out", help="write markdown here (default: stdout)")
    r.set_defaults(func=_cmd_render)

    e = sub.add_parser(
        "edition", help="package an immutable, citable edition of a render"
    )
    esub = e.add_subparsers(dest="edition_cmd", required=True)
    ec = esub.add_parser(
        "create",
        help="freeze a manifest+index+render into an immutable edition directory",
    )
    ec.add_argument("manifest")
    ec.add_argument(
        "--created-at",
        required=True,
        help="ISO 8601 packaging time (explicit, for determinism)",
    )
    ec.add_argument(
        "--out",
        required=True,
        help="editions root; the edition is written to <out>/<edition_id>",
    )
    ec.set_defaults(func=_cmd_edition_create)

    ecmp = esub.add_parser(
        "compare",
        help="describe package drift between two frozen editions (never succession)",
    )
    ecmp.add_argument("base", help="base edition directory (<editions>/<edition_id>)")
    ecmp.add_argument("target", help="target edition directory (<editions>/<edition_id>)")
    ecmp.add_argument("--out", help="write the diff markdown here (default: stdout)")
    ecmp.set_defaults(func=_cmd_edition_compare)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SpineRefusal as exc:
        # Fail closed and loud: a refusal is the point, not an error to swallow.
        print(f"spine refused: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        print(f"spine: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
