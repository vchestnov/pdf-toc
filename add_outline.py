#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import pikepdf


DEFAULT_PDF = "/home/seva/docs/lit/math/ag/cox/cox-little-oshea-using-algebraic-geometry.pdf"
NUM_PREFIX_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\b")
# LINE_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<page>\d{1,4})[ \t]+(?P<title>.*\S)\s*$")
LINE_RE = re.compile(
    # r"^(?P<indent>[ \t]*)(?P<page>\d{1,4})"
    r"^(?P<indent>[ \t]*)(?P<anchor>\^)?(?P<page>\d{1,4})"
    r"(?:[ \t]+(?P<offset>[+-]\d+))?"
    r"[ \t]+(?P<title>.*\S)\s*$"
)
PART_RE = re.compile(r"^(?P<roman>[IVXLCDM]+)\b(?!\.)\s+.+")  # I Basic Constructions
CHAPTER_RE = re.compile(r"^(?P<n>\d+)\s+\S")                  # 7 Completions ...
SUBSEC_RE = re.compile(r"^\d+\.\d+\b")  # 15.1, 2.3, 1.11, ...
NUMSEC_RE = re.compile(r"^(?P<num>\d+(?:\.\d+)*)\b")          # 8.2.1 ...
APPENDIX_HDR_RE = re.compile(r"^Appendix\b", re.IGNORECASE)   # Appendix 1 ...
APPENDIX_SEC_RE = re.compile(r"^A\d+(?:\.\d+)*\b", re.IGNORECASE)  # A3.12.1 ...
JUNK_RE = re.compile(r"\bContents\b", re.IGNORECASE)


@dataclass
class TocItem:
    level: int          # 0 = top-level
    printed_page: int   # from toc.txt
    title: str
    offset_override: Optional[int] = None


def indent_to_level(indent: str, spaces_per_level: int = 4) -> int:
    """
    Convert leading whitespace into a nesting level.
    - Each tab counts as 1 level
    - Every `spaces_per_level` spaces counts as 1 level
    Mixed indentation is handled additively.
    """
    tabs = indent.count("\t")
    spaces = indent.count(" ")
    return tabs + (spaces // spaces_per_level)


def structural_base(title: str) -> Optional[int]:
    t = title.strip()

    if JUNK_RE.search(t):
        return None 

    if PART_RE.match(t) or APPENDIX_HDR_RE.match(t):
        return 0

    if CHAPTER_RE.match(t):
        return 1

    m = NUMSEC_RE.match(t)
    if m:
        # Chapter X is handled above; here X.Y, X.Y.Z, ...
        dots = m.group("num").count(".")
        return 1 + dots  # 1.1 => 2, 1.4.1 => 3, ...

    if APPENDIX_SEC_RE.match(t):
        dots = t.split()[0].count(".")  
        return 1 + dots

    return None


def parse_toc(path: Path, default_offset: int, spaces_per_level: int = 4) -> List[TocItem]:
    items: List[TocItem] = []
    current_offset = default_offset

    context_base = 0

    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.rstrip("\n")
        if not s.strip():
            continue
        if s.lstrip().startswith("#"):
            continue

        m = LINE_RE.match(s)
        if not m:
            continue

        indent = m.group("indent")
        page = int(m.group("page"))
        offs = m.group("offset")
        title = m.group("title").strip()
        anchor = m.group("anchor") is not None

        if not title:
            continue
        if JUNK_RE.search(title):
            continue

        offset_override = None
        if offs is not None:
            current_offset = int(offs)
            offset_override = current_offset

        indent_lvl = indent_to_level(indent, spaces_per_level=spaces_per_level)

        base = structural_base(title)

        if anchor:
            level = 0 + indent_lvl
            context_base = 0
        elif base is not None:
            # Structured lines: own base + indentation
            level = base + indent_lvl
            # Update context
            context_base = base
        else:
            # Unnumbered: attach as child of current context
            level = (context_base + 1) + indent_lvl

        # Merge obvious wrapped fragments: if page number jumps backwards a
        # lot, it's probably a wrapped fragment. Attach it to previous title
        # instead of making a bogus bookmark.
        if items and page < items[-1].printed_page - 3:
            items[-1].title = (items[-1].title + " " + title).strip()
            continue

        items.append(TocItem(
            level=level,
            printed_page=page,
            # title=title + " === " + str(level) + ":" + str(indent_lvl),
            title=title,
            offset_override=offset_override
        ))

    return items


def clamp_page_index(idx: int, n_pages: int) -> int:
    if idx < 0:
        return 0
    if idx >= n_pages:
        return n_pages - 1
    return idx


def add_outline(
    in_pdf: Path,
    out_pdf: Path,
    toc_items: List[TocItem],
    default_offset: int,
) -> None:
    """
    offset maps printed page number -> PDF page index (0-based):
      pdf_index = (printed_page - 1) + offset
    Example: if printed page 1 corresponds to PDF page index 15, offset = 15.
    """
    pdf = pikepdf.open(in_pdf)
    n_pages = len(pdf.pages)

    current_offset = default_offset

    with pdf.open_outline() as outline:
        root = outline.root
        stack: List[Tuple[int, pikepdf.OutlineItem]] = []

        for item in toc_items:
            if item.offset_override is not None:
                current_offset = item.offset_override

            pdf_index = (item.printed_page - 1) + current_offset
            pdf_index = clamp_page_index(pdf_index, n_pages)

            # oi = pikepdf.OutlineItem(item.title, pdf.pages[pdf_index].obj)
            oi = pikepdf.OutlineItem(item.title, pdf_index, "Fit")

            # Maintain a stack of (level, OutlineItem) for nesting
            while stack and stack[-1][0] >= item.level:
                stack.pop()

            if not stack:
                root.append(oi)
            else:
                stack[-1][1].children.append(oi)

            stack.append((item.level, oi))

    pdf.save(out_pdf)


def main() -> int:
    ap = argparse.ArgumentParser(description="Inject a TOC outline into a PDF from a toc.txt file.")
    ap.add_argument("--pdf", default=DEFAULT_PDF, help="Input PDF path")
    ap.add_argument("--toc", default="toc.txt", help="toc.txt path")
    ap.add_argument("--out", default="output_with_toc.pdf", help="Output PDF path")
    ap.add_argument(
        "--offset",
        type=int,
        required=True,
        help="Offset such that pdf_index = (printed_page - 1) + offset",
    )
    args = ap.parse_args()

    in_pdf = Path(args.pdf).expanduser()
    toc_path = Path(args.toc).expanduser()
    out_pdf = Path(args.out).expanduser()

    items = parse_toc(toc_path, default_offset=args.offset, spaces_per_level=4)
    if not items:
        raise SystemExit("No TOC items parsed from toc.txt (check formatting).")

    add_outline(in_pdf, out_pdf, items, default_offset=args.offset)
    print(f"Wrote: {out_pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
