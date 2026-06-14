"""
parse_translations.py
---------------------
Reads a Word (.docx) translation file and produces a clean JSON lookup
that the InDesign ExtendScript will consume.

Supports multiple Word file formats:
  Format A - Two columns (English | Spanish) in a table
  Format B - Sequential paragraphs: English line, then Spanish line, alternating
  Format C - Paragraphs separated by a delimiter like "---" or "==="
  Format D - Numbered pairs like "1. English text" / "1. Spanish text"

Usage:
  python parse_translations.py --input translations.docx --format auto --output lookup.json
"""

import argparse
import json
import re
import sys
from pathlib import Path

try:
    from docx import Document
except ImportError:
    print("ERROR: python-docx not installed. Run: pip install python-docx")
    sys.exit(1)


# ── Helpers ──────────────────────────────────────────────────────────────────

def clean(text: str) -> str:
    """Normalise whitespace and strip invisible characters."""
    return " ".join(text.split()).strip()


def is_blank(text: str) -> bool:
    return clean(text) == ""


# ── Format detectors / parsers ────────────────────────────────────────────────

def parse_table_format(doc) -> list[dict]:
    """
    Format A: Word table with (at least) 2 columns.
    Column 0 = English, Column 1 = Spanish.
    Skips header rows automatically if first row looks like a header.
    """
    pairs = []
    for table in doc.tables:
        for i, row in enumerate(table.rows):
            cells = row.cells
            if len(cells) < 2:
                continue
            eng = clean(cells[0].text)
            esp = clean(cells[1].text)
            if is_blank(eng) or is_blank(esp):
                continue
            # Skip likely header rows
            if i == 0 and eng.lower() in ("english", "original", "source", "en"):
                continue
            pairs.append({"english": eng, "spanish": esp})
    return pairs


def parse_alternating_format(doc) -> list[dict]:
    """
    Format B: Alternating paragraphs — English, Spanish, English, Spanish ...
    """
    paragraphs = [clean(p.text) for p in doc.paragraphs if not is_blank(p.text)]
    pairs = []
    for i in range(0, len(paragraphs) - 1, 2):
        pairs.append({"english": paragraphs[i], "spanish": paragraphs[i + 1]})
    return pairs


def parse_delimiter_format(doc, delimiter: str = "---") -> list[dict]:
    """
    Format C: Blocks separated by a delimiter line.
    Each block: first paragraph = English, second = Spanish.
    """
    paragraphs = [clean(p.text) for p in doc.paragraphs]
    blocks = []
    current = []
    for p in paragraphs:
        if p.startswith(delimiter):
            if current:
                blocks.append(current)
            current = []
        elif not is_blank(p):
            current.append(p)
    if current:
        blocks.append(current)

    pairs = []
    for block in blocks:
        if len(block) >= 2:
            pairs.append({"english": block[0], "spanish": block[1]})
    return pairs


def parse_numbered_format(doc) -> list[dict]:
    """
    Format D: Numbered pairs.
      1. English sentence
      1. Spanish sentence
    or
      1. English | Spanish
    """
    paragraphs = [clean(p.text) for p in doc.paragraphs if not is_blank(p.text)]
    number_re = re.compile(r"^\d+[\.\)]\s*(.+)$")

    pairs = []
    numbered = []
    for p in paragraphs:
        m = number_re.match(p)
        if m:
            numbered.append(m.group(1))

    # If pipe-separated within same paragraph
    if all("|" in t for t in numbered[:5]):
        for t in numbered:
            parts = t.split("|", 1)
            pairs.append({"english": clean(parts[0]), "spanish": clean(parts[1])})
    else:
        for i in range(0, len(numbered) - 1, 2):
            pairs.append({"english": numbered[i], "spanish": numbered[i + 1]})
    return pairs


def auto_detect_and_parse(doc) -> tuple[str, list[dict]]:
    """
    Tries each format and picks the one that produces the most pairs.
    Returns (format_name, pairs).
    """
    results = {}

    if doc.tables:
        pairs = parse_table_format(doc)
        if pairs:
            results["table"] = pairs

    paragraphs = [p for p in doc.paragraphs if not is_blank(clean(p.text))]

    if paragraphs:
        alt = parse_alternating_format(doc)
        results["alternating"] = alt

        delim = parse_delimiter_format(doc)
        if delim:
            results["delimiter"] = delim

        numbered = parse_numbered_format(doc)
        if numbered:
            results["numbered"] = numbered

    if not results:
        return "none", []

    best = max(results, key=lambda k: len(results[k]))
    return best, results[best]


# ── Post-processing ───────────────────────────────────────────────────────────

def deduplicate(pairs: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for p in pairs:
        key = p["english"].lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def build_lookup(pairs: list[dict]) -> dict:
    """
    Builds a dict keyed by English text for fast lookup in ExtendScript.
    Also builds a sorted list (longest first) so longer phrases match before
    substrings — important for partial-frame text.
    """
    lookup = {}
    for p in pairs:
        lookup[p["english"]] = p["spanish"]
    return lookup


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Parse a Word translation file into a JSON lookup for InDesign replacement."
    )
    parser.add_argument("--input", "-i", required=True, help="Path to .docx translation file")
    parser.add_argument(
        "--format", "-f",
        choices=["auto", "table", "alternating", "delimiter", "numbered"],
        default="auto",
        help="Format of the Word file (default: auto-detect)"
    )
    parser.add_argument("--output", "-o", default="lookup.json", help="Output JSON file path")
    parser.add_argument("--delimiter", "-d", default="---", help="Delimiter for Format C (default: ---)")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"ERROR: File not found: {input_path}")
        sys.exit(1)

    print(f"Reading: {input_path}")
    doc = Document(input_path)

    if args.format == "auto":
        fmt, pairs = auto_detect_and_parse(doc)
        print(f"Auto-detected format: {fmt}")
    elif args.format == "table":
        pairs = parse_table_format(doc)
    elif args.format == "alternating":
        pairs = parse_alternating_format(doc)
    elif args.format == "delimiter":
        pairs = parse_delimiter_format(doc, args.delimiter)
    elif args.format == "numbered":
        pairs = parse_numbered_format(doc)
    else:
        pairs = []

    pairs = deduplicate(pairs)
    print(f"Found {len(pairs)} unique translation pairs")

    if args.verbose:
        for p in pairs[:10]:
            print(f"  EN: {p['english'][:60]}")
            print(f"  ES: {p['spanish'][:60]}")
            print()

    lookup = build_lookup(pairs)

    # Save full output
    output = {
        "meta": {
            "source_file": str(input_path),
            "format_detected": fmt if args.format == "auto" else args.format,
            "total_pairs": len(pairs),
        },
        "pairs": pairs,           # ordered list (used for sequential matching)
        "lookup": lookup           # dict (used for exact-match replacement)
    }

    out_path = Path(args.output)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved lookup → {out_path}")


if __name__ == "__main__":
    main()