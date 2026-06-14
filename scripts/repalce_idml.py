"""
replace_idml.py
---------------
Replaces English text with Spanish translations in an IDML file.
Reads the lookup.json produced by parse_translations.py and applies
replacements to every Story XML file inside the IDML.

Strategies supported:
  --mode exact       : Replace only when the full paragraph text matches exactly
  --mode contains    : Replace when English string is found anywhere in paragraph
  --mode sequential  : Match by position/order (when translation file is same order as doc)

Produces:
  document_ES.idml   — translated IDML ready to open in InDesign
  replacement_log.json — full log of every replacement made (and what was skipped)

Usage:
  python replace_idml.py --input document.idml --lookup lookup.json --output document_ES.idml
"""

import argparse
import json
import re
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


# ── XML helpers ───────────────────────────────────────────────────────────────

def strip_ns(tag: str) -> str:
    return re.sub(r"\{[^}]+\}", "", tag)


def get_namespace(tag: str) -> str:
    m = re.match(r"\{([^}]+)\}", tag)
    return m.group(1) if m else ""


# ── Core replacement logic ────────────────────────────────────────────────────

def replace_in_content_nodes(root: ET.Element, lookup: dict, pairs: list, mode: str, pair_index: list) -> list:
    """
    Walk all Content nodes in a Story element and replace text.
    Returns a list of replacement log entries.
    """
    log = []

    for elem in root.iter():
        if strip_ns(elem.tag) != "Content":
            continue
        if not elem.text:
            continue

        original = elem.text.strip()
        if not original:
            continue

        replaced = False

        if mode in ("exact", "contains"):
            # Try exact match first
            if original in lookup:
                spanish = lookup[original]
                log.append({
                    "mode": "exact",
                    "original": original,
                    "replacement": spanish,
                })
                elem.text = elem.text.replace(original, spanish)
                replaced = True

            # Try case-insensitive match
            if not replaced:
                original_lower = original.lower()
                for eng, esp in lookup.items():
                    if eng.lower() == original_lower:
                        log.append({
                            "mode": "exact_ci",
                            "original": original,
                            "replacement": esp,
                        })
                        elem.text = elem.text.replace(original, esp)
                        replaced = True
                        break

            # Contains mode: replace substrings
            if not replaced and mode == "contains":
                # Sort by length descending so longer phrases match first
                sorted_pairs = sorted(lookup.items(), key=lambda x: len(x[0]), reverse=True)
                for eng, esp in sorted_pairs:
                    if eng in elem.text:
                        log.append({
                            "mode": "contains",
                            "original": eng,
                            "replacement": esp,
                            "context": original[:80],
                        })
                        elem.text = elem.text.replace(eng, esp)
                        replaced = True

        elif mode == "sequential":
            # Use positional matching — pairs list is in document order
            idx = pair_index[0]
            if idx < len(pairs):
                pair = pairs[idx]
                # Loose match: normalize whitespace before comparing
                if " ".join(original.split()) == " ".join(pair["english"].split()):
                    log.append({
                        "mode": "sequential",
                        "index": idx,
                        "original": original,
                        "replacement": pair["spanish"],
                    })
                    elem.text = pair["spanish"]
                    pair_index[0] += 1
                    replaced = True
                elif original.lower() in pair["english"].lower() or pair["english"].lower() in original.lower():
                    # Fuzzy sequential match
                    log.append({
                        "mode": "sequential_fuzzy",
                        "index": idx,
                        "original": original,
                        "replacement": pair["spanish"],
                    })
                    elem.text = pair["spanish"]
                    pair_index[0] += 1
                    replaced = True

        if not replaced and len(original) > 2:
            log.append({
                "mode": "skipped",
                "original": original,
                "reason": "no matching translation found",
            })

    return log


def process_story_file(xml_bytes: bytes, lookup: dict, pairs: list, mode: str, pair_index: list) -> tuple[bytes, list]:
    """Process a single Story XML file. Returns modified XML bytes + log."""
    # Register all namespaces to preserve them
    namespaces = {}
    for event, elem in ET.iterparse(xml_bytes if isinstance(xml_bytes, str) else __import__('io').BytesIO(xml_bytes)):
        for prefix, uri in elem.items():
            pass

    # Parse
    try:
        xml_str = xml_bytes.decode("utf-8")
    except UnicodeDecodeError:
        xml_str = xml_bytes.decode("utf-8", errors="replace")

    # Preserve namespace declarations
    ns_matches = re.findall(r'xmlns(?::([^=]+))?="([^"]+)"', xml_str)
    for prefix, uri in ns_matches:
        if prefix:
            ET.register_namespace(prefix, uri)
        else:
            ET.register_namespace("", uri)

    root = ET.fromstring(xml_str)
    log = replace_in_content_nodes(root, lookup, pairs, mode, pair_index)

    # Serialize back to XML
    out_xml = ET.tostring(root, encoding="unicode", xml_declaration=False)

    # Re-add XML declaration
    out_bytes = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + out_xml).encode("utf-8")
    return out_bytes, log


# ── IDML processing ───────────────────────────────────────────────────────────

def replace_idml(idml_path: Path, lookup: dict, pairs: list, output_path: Path, mode: str) -> dict:
    """
    Read the IDML, replace text in all Story files, write a new IDML.
    Returns the full replacement log.
    """
    full_log = {
        "input": str(idml_path),
        "output": str(output_path),
        "mode": mode,
        "total_replacements": 0,
        "total_skipped": 0,
        "stories": [],
    }

    pair_index = [0]  # mutable index for sequential mode

    with zipfile.ZipFile(idml_path, "r") as zf_in:
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf_out:
            for item in zf_in.namelist():
                data = zf_in.read(item)

                if item.startswith("Stories/") and item.endswith(".xml"):
                    modified_data, story_log = process_story_file(data, lookup, pairs, mode, pair_index)

                    replacements = [e for e in story_log if e["mode"] != "skipped"]
                    skipped = [e for e in story_log if e["mode"] == "skipped"]

                    full_log["total_replacements"] += len(replacements)
                    full_log["total_skipped"] += len(skipped)

                    if story_log:
                        full_log["stories"].append({
                            "file": item,
                            "replacements": len(replacements),
                            "skipped": len(skipped),
                            "log": story_log,
                        })

                    zf_out.writestr(item, modified_data)
                else:
                    # Copy everything else unchanged (images, styles, spreads, etc.)
                    zf_out.writestr(item, data)

    return full_log


# ── Coverage checker ──────────────────────────────────────────────────────────

def check_coverage(log: dict, lookup: dict) -> dict:
    """Analyse how well the translation file covered the document."""
    all_originals = set()
    for story in log["stories"]:
        for entry in story["log"]:
            if entry["mode"] != "skipped":
                all_originals.add(entry.get("original", ""))

    covered = len(all_originals)
    total_translations = len(lookup)
    skipped_total = log["total_skipped"]

    return {
        "translations_used": covered,
        "translations_available": total_translations,
        "strings_not_translated": skipped_total,
        "coverage_pct": round(covered / max(total_translations, 1) * 100, 1),
    }


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Replace English text with Spanish in an IDML file.")
    parser.add_argument("--input", "-i", required=True, help="Input .idml file")
    parser.add_argument("--lookup", "-l", required=True, help="lookup.json from parse_translations.py")
    parser.add_argument("--output", "-o", default=None, help="Output .idml file (default: input_ES.idml)")
    parser.add_argument(
        "--mode", "-m",
        choices=["exact", "contains", "sequential"],
        default="exact",
        help="Matching strategy (default: exact)"
    )
    parser.add_argument("--log", default="replacement_log.json", help="Output log file")
    args = parser.parse_args()

    idml_path = Path(args.input)
    lookup_path = Path(args.lookup)

    if not idml_path.exists():
        print(f"ERROR: IDML not found: {idml_path}")
        return
    if not lookup_path.exists():
        print(f"ERROR: Lookup not found: {lookup_path}")
        return

    output_path = Path(args.output) if args.output else idml_path.with_stem(idml_path.stem + "_ES")

    print(f"Loading lookup: {lookup_path}")
    with open(lookup_path, encoding="utf-8") as f:
        lookup_data = json.load(f)

    lookup = lookup_data.get("lookup", {})
    pairs = lookup_data.get("pairs", [])
    print(f"  {len(lookup):,} translation pairs loaded")
    print(f"  Mode: {args.mode}")
    print(f"\nProcessing: {idml_path}")

    log = replace_idml(idml_path, lookup, pairs, output_path, args.mode)
    coverage = check_coverage(log, lookup)

    print(f"\n── Results ──────────────────────────────────")
    print(f"  Replacements made : {log['total_replacements']:,}")
    print(f"  Strings skipped   : {log['total_skipped']:,}")
    print(f"  Stories processed : {len(log['stories'])}")
    print(f"  Coverage          : {coverage['coverage_pct']}%")
    print(f"\nOutput: {output_path}")

    log["coverage"] = coverage
    log_path = Path(args.log)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Log   : {log_path}")

    if log["total_skipped"] > log["total_replacements"]:
        print(f"\n⚠  More strings skipped than replaced.")
        print("   Consider running audit_idml.py first to inspect unmatched strings,")
        print("   or switch to --mode contains for looser matching.")


if __name__ == "__main__":
    main()