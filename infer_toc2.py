#!/usr/bin/env python3
import re
import sys
import subprocess
from pathlib import Path
from typing import Optional, List, Tuple

PDF_DEV_DEFAULT = "/home/seva/docs/lit/math/ag/cox/cox-little-oshea-using-algebraic-geometry.pdf"

# --- cleaning / detection regexes (mostly your originals) ---
DOT_LEADER_RE = re.compile(r"(?:\s*\.)*\s*$")
LEADING_ROMAN_CONTENTS_RE = re.compile(r"^\s*[ivxlcdm]+\s+contents\s+", re.IGNORECASE)
ROMAN_RE = re.compile(r"^[ivxlcdm]+$", re.IGNORECASE)

WRAP_OK_RE = re.compile(r".*[A-Za-z0-9)]\s*$")
WRAP_BAD_RE = re.compile(r"^\s*[ivxlcdm]+\s*$", re.IGNORECASE)

PART_TITLE_RE = re.compile(r"^[IVXLCDM]+\b(?!\.)\s+", re.IGNORECASE)
APPENDIX_TITLE_RE = re.compile(r"^Appendix\b", re.IGNORECASE)
CHAPTER_TITLE_RE = re.compile(r"^\d+\s+\S")
SECTION_TITLE_RE = re.compile(r"^\d+\.\d+\b")

EXERCISE_HDR_RE = re.compile(r"\b(exercises|problems|projects)\b", re.IGNORECASE)

STRUCTURED_RE = re.compile(
    r"^(?:"
    r"[IVXLCDM]+\b(?!\.)\s+"
    r"|Appendix\b"
    r"|\d+\s+\S"
    r"|\d+\.\d+\b"
    r"|A\d+(?:\.\d+)*\b"
    r")",
    re.IGNORECASE,
)

NUM_PREFIX_RE = re.compile(r"^\s*(\d+(\.\d+)*)(\s+|\.)(?=\S)")

# Capture leading indentation so we can preserve it in toc.txt
LINE_RE = re.compile(
    r"""
    ^(?P<indent>\s*)
    (?P<title>.*?)
    \s*
    (?:\.{2,}\s*)?                 # optional dot leaders
    (?P<page>(\d{1,4}|[ivxlcdm]{1,12}))
    \s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)

SPACES_PER_LEVEL = 4

def run_pdftotext(pdf: Path, first: int, last: int) -> str:
    cmd = ["pdftotext", "-layout", "-f", str(first), "-l", str(last), str(pdf), "-"]
    out = subprocess.check_output(cmd, stderr=subprocess.STDOUT)
    return out.decode("utf-8", errors="replace")

def clean_title(title: str) -> str:
    t = DOT_LEADER_RE.sub("", title)
    t = LEADING_ROMAN_CONTENTS_RE.sub("", t)
    t = re.sub(r"\bcontents\b", "", t, flags=re.IGNORECASE)
    t = " ".join(t.split())
    return t.strip()

def roman_to_int(s: str) -> Optional[int]:
    s = s.lower().strip()
    if not s or not ROMAN_RE.match(s):
        return None
    vals = {"i":1,"v":5,"x":10,"l":50,"c":100,"d":500,"m":1000}
    total = 0
    prev = 0
    for ch in reversed(s):
        v = vals[ch]
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total

def is_structured_title(title: str) -> bool:
    return STRUCTURED_RE.match(title.strip()) is not None

def looks_like_toc_page(text: str) -> bool:
    lines = [ln.rstrip("\n") for ln in text.splitlines() if ln.strip()]
    if len(lines) < 10:
        return False
    hits = sum(1 for ln in lines if LINE_RE.match(ln.rstrip()))
    return hits >= max(8, int(0.25 * len(lines)))

def extract_toc_block(pdf: Path, scan_pages: int = 60) -> Tuple[int, int, str]:
    contents_start = None
    for p in range(1, scan_pages + 1):
        txt = run_pdftotext(pdf, p, p)
        if re.search(r"\bcontents\b", txt, re.IGNORECASE):
            contents_start = p
            break

    if contents_start is None:
        for p in range(1, scan_pages + 1):
            txt = run_pdftotext(pdf, p, p)
            if looks_like_toc_page(txt):
                contents_start = p
                break

    if contents_start is None:
        raise RuntimeError("Could not find a Contents/TOC page in the first scan range.")

    start = contents_start
    end = start
    gap = 0
    acc: List[str] = []

    for p in range(start, scan_pages + 1):
        txt = run_pdftotext(pdf, p, p)
        if looks_like_toc_page(txt) or re.search(r"\bcontents\b", txt, re.IGNORECASE):
            acc.append(txt)
            end = p
            gap = 0
        else:
            gap += 1
            if gap >= 2:
                break

    return start, end, "\n".join(acc)

def normalize_indent(indent: str, spaces_per_level: int = SPACES_PER_LEVEL) -> str:
    """
    Normalize indentation to tabs-or-4-spaces style.
    - keep tabs as tabs
    - convert groups of spaces to multiples of spaces_per_level
    """
    if not indent:
        return ""
    tabs = indent.count("\t")
    spaces = indent.count(" ")
    levels_from_spaces = spaces // spaces_per_level
    return ("\t" * tabs) + (" " * (spaces_per_level * levels_from_spaces))

def should_mark_offset_break(prev_page: Optional[int], page: int) -> bool:
    """
    Heuristic: mark likely offset breakpoint when printed page restarts / drops a lot.
    You’ll replace '+0' with the correct '+15' etc manually later.
    """
    if prev_page is None:
        return False
    # Big backwards jump (e.g. 200 -> 1) OR restart to small numbers after being larger
    if page <= 5 and prev_page >= 20:
        return True
    if page < prev_page - 10:
        return True
    return False

def parse_toc_lines(raw: str, mark_offsets: bool) -> List[Tuple[str, int, str, Optional[int]]]:
    """
    Returns list of (indent_str, page_number, title, offset_marker)
    where offset_marker is an int like 0 if we want to emit '+0' on that line.
    """
    entries: List[Tuple[str, int, str, Optional[int]]] = []
    pending_frag = ""
    pending_indent = ""

    prev_page: Optional[int] = None

    for ln in raw.splitlines():
        if not ln.strip():
            continue
        s = ln.rstrip()

        m = LINE_RE.match(s)
        if not m:
            frag = s.strip()
            if len(frag) <= 2:
                continue
            if WRAP_BAD_RE.match(frag):
                continue
            if re.search(r"\bcontents\b", frag, re.IGNORECASE):
                continue
            if pending_frag:
                pending_frag = (pending_frag + " " + frag).strip()
            else:
                if WRAP_OK_RE.match(frag) and len(frag) < 100:
                    pending_frag = frag
                    pending_indent = ""  # don’t invent indent for fragments
            continue

        indent_raw = m.group("indent") or ""
        indent = normalize_indent(indent_raw)

        raw_title = m.group("title").strip()
        if pending_frag:
            raw_title = (pending_frag + " " + raw_title).strip()

        title = clean_title(raw_title)
        page_s = m.group("page").strip()
        page = int(page_s) if page_s.isdigit() else roman_to_int(page_s)

        pending_frag = ""
        pending_indent = ""

        if page is None or not title:
            continue
        if re.fullmatch(r"contents", title, flags=re.IGNORECASE):
            continue

        # Optional offset marker
        offset_marker = 0 if (mark_offsets and should_mark_offset_break(prev_page, page)) else None
        prev_page = page

        entries.append((indent, page, title, offset_marker))

    # De-duplicate exact repeats
    dedup: List[Tuple[str, int, str, Optional[int]]] = []
    seen = set()
    for indent, page, title, offm in entries:
        key = (page, title)
        if key in seen:
            continue
        seen.add(key)
        dedup.append((indent, page, title, offm))
    return dedup

def write_toc_txt(entries: List[Tuple[str, int, str, Optional[int]]], out_path: Path) -> None:
    with out_path.open("w", encoding="utf-8") as f:
        f.write("# page  title\n")
        for indent, page, title, offm in entries:
            # Emit in add_outline.py-compatible format:
            # [indent][^]page[ +/-offset] <tab> title
            # We don’t auto-add '^' here (leave manual), but you can easily add heuristics later.
            offs = f" +{offm}" if offm is not None else ""
            f.write(f"{indent}{page}{offs}\t{title}\n")

def main() -> int:
    pdf = Path(sys.argv[1]) if len(sys.argv) >= 2 else Path(PDF_DEV_DEFAULT)
    out = Path(sys.argv[2]) if len(sys.argv) >= 3 else Path("toc.txt")

    # optional flag
    mark_offsets = ("--mark-offsets" in sys.argv[3:])

    if not pdf.exists():
        print(f"Error: PDF not found: {pdf}", file=sys.stderr)
        return 2

    start, end, block = extract_toc_block(pdf, scan_pages=80)
    print(f"Detected TOC pages: {start}..{end}", file=sys.stderr)

    entries = parse_toc_lines(block, mark_offsets=mark_offsets)
    print(f"Parsed {len(entries)} entries.", file=sys.stderr)

    write_toc_txt(entries, out)
    print(f"Wrote: {out}", file=sys.stderr)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

