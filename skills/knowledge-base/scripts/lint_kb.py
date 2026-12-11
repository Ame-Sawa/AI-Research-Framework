#!/usr/bin/env python3
"""Deterministic mechanical linter for federated knowledge-base hubs and sub-KBs.

Usage:
    python lint_kb.py [--hub <KB_HUB.md>] <subkb_dir> [<subkb_dir> ...]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

MAX_WIKI_LINES = 300
MAX_WIKI_BYTES = 32 * 1024
# Match both Markdown links [text](target) and images ![alt](target), including <path with spaces>
LINK_RE = re.compile(
    r"!?\[[^\]]*\]\((?:<([^>]+)>|([^)\s]+))(?:\s+\"[^\"]*\")?\)"
)
# Match catalog.md table rows: | `orig_path` | ... | `status` | raw_doc |
TABLE_ROW_RE = re.compile(r"^\|(.+)\|\s*$", re.MULTILINE)
VALID_STATUSES = {"archived", "parsed", "compiled", "no-material"}
ACTIVE_HUB_STATUSES = ("运行中", "Tier 0 就绪", "已启用", "active")


def strip_fenced_code(text: str) -> str:
    return re.sub(r"```[\s\S]*?```", "", text)


def contains_exact_filename(text: str, filename: str) -> bool:
    pattern = re.compile(
        r"(?<![A-Za-z0-9_.-])" + re.escape(filename) + r"(?![A-Za-z0-9_.-])"
    )
    return pattern.search(text) is not None


def check_links(md_file: Path, base_root: Path, errors: list[str]) -> None:
    text = strip_fenced_code(md_file.read_text(encoding="utf-8"))
    for match in LINK_RE.finditer(text):
        raw_target = (match.group(1) or match.group(2) or "").strip()
        if not raw_target or raw_target.startswith(
            ("http://", "https://", "mailto:", "#", "file://")
        ):
            continue
        target_path = unquote(raw_target.split("#", 1)[0])
        if not target_path:
            continue
        resolved = (md_file.parent / target_path).resolve()
        if not resolved.exists():
            try:
                rel = md_file.relative_to(base_root).as_posix()
            except ValueError:
                rel = md_file.as_posix()
            errors.append(f"broken link in {rel}: {raw_target}")


def parse_catalog_rows(catalog_text: str) -> list[tuple[str, str, str]]:
    """Return list of (orig_path, status, raw_doc_cell) from catalog.md tables."""
    rows: list[tuple[str, str, str]] = []
    for match in TABLE_ROW_RE.finditer(catalog_text):
        cells = [c.strip() for c in match.group(1).split("|")]
        if len(cells) < 3:
            continue
        first = cells[0]
        if not (first.startswith("`") and first.endswith("`")):
            continue
        orig_path = first.strip("`").strip()
        if not orig_path or orig_path.startswith(":---"):
            continue
        status = cells[-2].strip("`").strip()
        raw_doc_cell = cells[-1].strip()
        rows.append((orig_path, status, raw_doc_cell))
    return rows


def extract_raw_doc_path(cell: str) -> str | None:
    cleaned = cell.strip()
    if cleaned in ("", "-", "—", "N/A", "none"):
        return None
    m = re.search(r"\[[^\]]+\]\(([^)]+)\)", cleaned)
    if m:
        return unquote(m.group(1).strip())
    return cleaned.strip("`").strip()


def lint_hub(hub_file: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not hub_file.is_file():
        return [f"hub file not found: {hub_file}"], warnings

    repo_root = hub_file.parent.resolve()
    hub_text = hub_file.read_text(encoding="utf-8")
    check_links(hub_file, repo_root, errors)

    for match in TABLE_ROW_RE.finditer(hub_text):
        cells = [c.strip() for c in match.group(1).split("|")]
        if len(cells) < 6:
            continue
        subkb_cell = cells[1].strip("`").strip()
        status_cell = cells[-1]
        if not subkb_cell.endswith("/"):
            continue
        if any(tag in status_cell for tag in ACTIVE_HUB_STATUSES):
            subkb_dir = (repo_root / subkb_cell).resolve()
            if not subkb_dir.is_dir():
                errors.append(
                    f"active sub-KB in {hub_file.name} missing directory: {subkb_cell}"
                )
            elif not (subkb_dir / "index.md").is_file():
                errors.append(
                    f"active sub-KB in {hub_file.name} missing index.md: {subkb_cell}"
                )

    cross_dir = repo_root / "docs" / "cross-domain"
    if cross_dir.is_dir():
        for md in sorted(cross_dir.rglob("*.md")):
            check_links(md, repo_root, errors)

    return errors, warnings


def lint_subkb(kb_root: Path) -> tuple[list[str], list[str], dict[str, int]]:
    errors: list[str] = []
    warnings: list[str] = []
    stats = {"wiki": 0, "raw_docs": 0, "raw_originals": 0, "catalog_entries": 0}

    required_files = ["index.md", "log.md"]
    required_dirs = ["wiki", "raw/docs", "raw/originals"]
    for rel in required_files:
        if not (kb_root / rel).is_file():
            errors.append(f"missing required file: {rel}")
    for rel in required_dirs:
        if not (kb_root / rel).is_dir():
            errors.append(f"missing required directory: {rel}")
    if errors:
        return errors, warnings, stats

    index_file = kb_root / "index.md"
    index_text = index_file.read_text(encoding="utf-8")
    catalog_file = kb_root / "catalog.md"
    catalog_text = (
        catalog_file.read_text(encoding="utf-8") if catalog_file.is_file() else ""
    )
    registry_text = index_text + "\n" + catalog_text

    # 1. Check links in index.md and catalog.md
    check_links(index_file, kb_root, errors)
    if catalog_file.is_file():
        check_links(catalog_file, kb_root, errors)

    # 2. Check wiki/ (strictly flat, links, orphan, bloat)
    wiki_dir = kb_root / "wiki"
    for nested in sorted(p for p in wiki_dir.iterdir() if p.is_dir()):
        errors.append(
            f"nested directory forbidden under wiki/: wiki/{nested.name}/"
        )

    wiki_files = sorted(p for p in wiki_dir.glob("*.md") if p.is_file())
    stats["wiki"] = len(wiki_files)
    all_wiki_text_parts: list[str] = []
    for wf in wiki_files:
        wf_text = wf.read_text(encoding="utf-8")
        all_wiki_text_parts.append(wf_text)
        check_links(wf, kb_root, errors)
        if not contains_exact_filename(index_text, wf.name):
            errors.append(f"orphan wiki page not listed in index.md: wiki/{wf.name}")
        raw_bytes = wf.read_bytes()
        line_count = len(raw_bytes.splitlines())
        if line_count > MAX_WIKI_LINES or len(raw_bytes) > MAX_WIKI_BYTES:
            warnings.append(
                f"bloated wiki page: wiki/{wf.name} "
                f"({line_count} lines, {len(raw_bytes) / 1024:.1f} KB)"
            )
    all_wiki_text = "\n".join(all_wiki_text_parts)

    # 3. Check raw/docs/*.md registration and local MinerU image assets only
    # (External repo snapshots in raw/docs/ are read-only and may contain upstream repo links.)
    raw_docs_dir = kb_root / "raw" / "docs"
    raw_doc_files = sorted(p for p in raw_docs_dir.rglob("*.md") if p.is_file())
    stats["raw_docs"] = len(raw_doc_files)
    local_img_re = re.compile(
        r"!\[[^\]]*\]\((?:<([^>]+)>|([^)\s]+))(?:\s+\"[^\"]*\")?\)"
    )
    for rdf in raw_doc_files:
        if not contains_exact_filename(registry_text, rdf.name):
            rel = rdf.relative_to(raw_docs_dir).as_posix()
            errors.append(f"unindexed raw/docs file: raw/docs/{rel}")
        rdf_text = strip_fenced_code(rdf.read_text(encoding="utf-8"))
        for m in local_img_re.finditer(rdf_text):
            target = unquote((m.group(1) or m.group(2) or "").strip().split("#", 1)[0])
            if target.startswith(("assets/", "./assets/", "images/", "./images/")):
                if not (rdf.parent / target).resolve().exists():
                    rel = rdf.relative_to(kb_root).as_posix()
                    errors.append(f"broken local image asset in {rel}: {target}")

    # 4. Check raw/originals against catalog.md (ignoring placeholder README.md & Syncthing metadata)
    raw_orig_dir = kb_root / "raw" / "originals"
    sync_meta_dirs = {".stfolder", ".stversions"}
    orig_files = sorted(
        p.relative_to(raw_orig_dir).as_posix()
        for p in raw_orig_dir.rglob("*")
        if p.is_file()
        and p.relative_to(raw_orig_dir).as_posix().lower() != "readme.md"
        and not (set(p.relative_to(raw_orig_dir).parts) & sync_meta_dirs)
        and p.name != ".stignore"
        and not p.name.startswith("~syncthing~")
    )
    stats["raw_originals"] = len(orig_files)

    if catalog_file.is_file():
        cat_rows = parse_catalog_rows(catalog_text)
        cat_entries = [r[0] for r in cat_rows]
        stats["catalog_entries"] = len(cat_entries)
        orig_set, cat_set = set(orig_files), set(cat_entries)
        for missing_in_cat in sorted(orig_set - cat_set):
            errors.append(f"uncataloged raw/originals file: {missing_in_cat}")
        for missing_on_disk in sorted(cat_set - orig_set):
            errors.append(f"catalog.md entry missing on disk: {missing_on_disk}")

        # 5. State-machine causal consistency checks
        for orig_path, status, raw_doc_cell in cat_rows:
            if status not in VALID_STATUSES:
                errors.append(
                    f"invalid catalog status '{status}' for {orig_path}"
                )
                continue
            raw_doc_ref = extract_raw_doc_path(raw_doc_cell)
            if status in ("parsed", "compiled"):
                if not raw_doc_ref:
                    errors.append(
                        f"catalog status '{status}' missing raw/docs path: {orig_path}"
                    )
                    continue
                cand1 = (kb_root / raw_doc_ref).resolve()
                cand2 = (raw_docs_dir / raw_doc_ref).resolve()
                resolved_doc = cand1 if cand1.is_file() else (cand2 if cand2.is_file() else None)
                if resolved_doc is None:
                    errors.append(
                        f"catalog '{status}' raw/docs file missing on disk: {raw_doc_ref} (for {orig_path})"
                    )
                elif status == "compiled" and not contains_exact_filename(
                    all_wiki_text, resolved_doc.name
                ):
                    errors.append(
                        f"catalog status is 'compiled' but {resolved_doc.name} is not cited by any wiki/*.md"
                    )
            elif status == "archived" and raw_doc_ref:
                warnings.append(
                    f"catalog status is 'archived' but raw/docs cell is populated ({raw_doc_ref}): {orig_path}"
                )

    return errors, warnings, stats


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic linter for federated KB hub and sub-KBs."
    )
    parser.add_argument(
        "--hub",
        type=Path,
        default=None,
        help="Optional path to root KB_HUB.md to validate active sub-KBs and cross-domain links.",
    )
    parser.add_argument("subkbs", nargs="*", type=Path, help="Sub-KB directories to lint.")
    args = parser.parse_args(argv[1:])

    if args.hub is None and not args.subkbs:
        parser.print_help(sys.stderr)
        return 2

    total_errors = 0

    if args.hub is not None:
        hub_path = args.hub.resolve()
        print(f"=== LINT HUB: {hub_path} ===")
        h_errors, h_warnings = lint_hub(hub_path)
        for w in h_warnings:
            print(f"  [WARN]  {w}")
        for e in h_errors:
            print(f"  [ERROR] {e}")
        if not h_errors and not h_warnings:
            print("  [OK]    0 errors, 0 warnings")
        total_errors += len(h_errors)

    for subkb in args.subkbs:
        kb_root = subkb.resolve()
        print(f"=== LINT SUB-KB: {kb_root} ===")
        if not kb_root.is_dir():
            print(f"  [ERROR] directory not found: {kb_root}")
            total_errors += 1
            continue
        errors, warnings, stats = lint_subkb(kb_root)
        print(
            f"  Stats: wiki={stats['wiki']}, raw/docs={stats['raw_docs']}, "
            f"raw/originals={stats['raw_originals']}, catalog={stats['catalog_entries']}"
        )
        for w in warnings:
            print(f"  [WARN]  {w}")
        for e in errors:
            print(f"  [ERROR] {e}")
        if not errors and not warnings:
            print("  [OK]    0 errors, 0 warnings")
        elif not errors:
            print(f"  [OK]    0 errors, {len(warnings)} warning(s)")
        total_errors += len(errors)

    return 1 if total_errors > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
