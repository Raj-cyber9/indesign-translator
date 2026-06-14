"""
audit_idml.py
-------------
Extracts ALL text from an IDML file and produces:
  1. audit_report.json  — full inventory of every story, frame, and text snippet
  2. audit_report.html  — human-readable visual report
  3. text_extract.txt   — plain list of all unique English strings found

Run this BEFORE the replacement to:
  - See exactly what text exists in the document
  - Identify any text that may not be covered by the translation file
  - Understand the document structure

Usage:
  python audit_idml.py --input document.idml --output ./audit/
"""

import argparse
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET


IDML_NS = {
    "idPkg":  "http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging",
    "":       "http://ns.adobe.com/AdobeInDesign/idml/1.0/",
}

# Strip XML namespace from tag names
def strip_ns(tag: str) -> str:
    return re.sub(r"\{[^}]+\}", "", tag)


def get_text_from_element(elem) -> list[str]:
    """Recursively pull all Content text from an XML element."""
    texts = []
    for child in elem.iter():
        if strip_ns(child.tag) == "Content" and child.text:
            t = child.text.strip()
            if t:
                texts.append(t)
    return texts


def parse_story(story_xml: str) -> dict:
    """Parse a single Story XML file and return structured text data."""
    root = ET.fromstring(story_xml)
    story_id = root.attrib.get("Self", "unknown")

    paragraphs = []
    for para in root.iter():
        if strip_ns(para.tag) == "ParagraphStyleRange":
            style = para.attrib.get("AppliedParagraphStyle", "")
            texts = get_text_from_element(para)
            full_text = " ".join(texts).strip()
            if full_text:
                paragraphs.append({
                    "style": style.split("/")[-1] if "/" in style else style,
                    "text": full_text,
                    "char_count": len(full_text),
                })

    return {
        "story_id": story_id,
        "paragraph_count": len(paragraphs),
        "paragraphs": paragraphs,
        "total_chars": sum(p["char_count"] for p in paragraphs),
    }


def parse_spreads(idml_zip: zipfile.ZipFile) -> dict:
    """Parse spread files to understand page layout and frame positions."""
    spreads_info = {}
    spread_files = [f for f in idml_zip.namelist() if f.startswith("Spreads/")]

    for sf in spread_files:
        xml = idml_zip.read(sf).decode("utf-8")
        root = ET.fromstring(xml)
        page_items = []

        for elem in root.iter():
            tag = strip_ns(elem.tag)
            if tag in ("TextFrame", "Group", "Rectangle", "Polygon", "Oval"):
                item = {
                    "type": tag,
                    "self": elem.attrib.get("Self", ""),
                    "story_ref": elem.attrib.get("ParentStory", ""),
                    "layer": elem.attrib.get("ItemLayer", ""),
                }
                page_items.append(item)

        spreads_info[sf] = page_items

    return spreads_info


def audit_idml(idml_path: Path) -> dict:
    """Full audit of an IDML file."""
    report = {
        "file": str(idml_path),
        "stories": [],
        "summary": {},
        "unique_texts": [],
        "warnings": [],
    }

    with zipfile.ZipFile(idml_path, "r") as zf:
        all_files = zf.namelist()

        # Parse all stories
        story_files = [f for f in all_files if f.startswith("Stories/")]
        print(f"Found {len(story_files)} story files")

        all_texts = []
        for sf in story_files:
            try:
                xml = zf.read(sf).decode("utf-8")
                story_data = parse_story(xml)
                if story_data["paragraph_count"] > 0:
                    report["stories"].append(story_data)
                    for p in story_data["paragraphs"]:
                        all_texts.append(p["text"])
            except Exception as e:
                report["warnings"].append(f"Could not parse {sf}: {e}")

        # Check for master pages
        master_files = [f for f in all_files if "MasterSpreads/" in f]
        if master_files:
            print(f"Found {len(master_files)} master spread files (headers/footers)")
            for mf in master_files:
                try:
                    xml = zf.read(mf).decode("utf-8")
                    root = ET.fromstring(xml)
                    master_texts = get_text_from_element(root)
                    if master_texts:
                        report["warnings"].append(
                            f"Master page {mf} contains text: {master_texts[:3]}..."
                        )
                except Exception as e:
                    report["warnings"].append(f"Could not parse master {mf}: {e}")

        # Deduplicate and sort unique texts
        unique = sorted(set(t for t in all_texts if len(t) > 1), key=lambda x: x.lower())
        report["unique_texts"] = unique

        # Summary stats
        total_paragraphs = sum(s["paragraph_count"] for s in report["stories"])
        total_chars = sum(s["total_chars"] for s in report["stories"])
        report["summary"] = {
            "total_stories": len(report["stories"]),
            "total_paragraphs": total_paragraphs,
            "total_characters": total_chars,
            "unique_text_strings": len(unique),
            "story_files_found": len(story_files),
            "master_pages": len(master_files),
        }

    return report


def save_html_report(report: dict, out_path: Path):
    """Generate a readable HTML audit report."""
    stories_html = ""
    for story in report["stories"][:100]:  # cap at 100 for readability
        paras_html = "".join(
            f'<div class="para"><span class="style">{p["style"]}</span> {p["text"]}</div>'
            for p in story["paragraphs"][:20]
        )
        if len(story["paragraphs"]) > 20:
            paras_html += f'<div class="more">... and {len(story["paragraphs"]) - 20} more paragraphs</div>'

        stories_html += f"""
        <div class="story">
            <div class="story-header">Story: {story["story_id"]} — {story["paragraph_count"]} paragraphs, {story["total_chars"]:,} chars</div>
            {paras_html}
        </div>"""

    warnings_html = "".join(f'<div class="warning">⚠ {w}</div>' for w in report["warnings"])

    s = report["summary"]
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>IDML Audit Report</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 0; background: #f5f5f5; color: #222; }}
  .header {{ background: #1a1a2e; color: white; padding: 24px 32px; }}
  .header h1 {{ margin: 0 0 4px; font-size: 22px; }}
  .header p {{ margin: 0; opacity: 0.7; font-size: 13px; }}
  .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 16px; padding: 24px 32px; background: white; border-bottom: 1px solid #eee; }}
  .stat {{ background: #f8f9ff; border: 1px solid #e0e4ff; border-radius: 8px; padding: 16px; text-align: center; }}
  .stat .num {{ font-size: 28px; font-weight: 700; color: #3a3aff; }}
  .stat .label {{ font-size: 12px; color: #666; margin-top: 4px; }}
  .content {{ padding: 24px 32px; }}
  .story {{ background: white; border: 1px solid #e0e0e0; border-radius: 8px; margin-bottom: 16px; overflow: hidden; }}
  .story-header {{ background: #f0f4ff; padding: 10px 16px; font-size: 13px; font-weight: 600; color: #3344aa; border-bottom: 1px solid #dde; }}
  .para {{ padding: 6px 16px; border-bottom: 1px solid #f5f5f5; font-size: 13px; line-height: 1.5; }}
  .para:last-child {{ border-bottom: none; }}
  .style {{ display: inline-block; background: #e8f0fe; color: #1a56db; font-size: 10px; padding: 1px 6px; border-radius: 10px; margin-right: 8px; font-family: monospace; }}
  .warning {{ background: #fff8e1; border-left: 4px solid #f59e0b; padding: 10px 16px; margin-bottom: 8px; font-size: 13px; border-radius: 0 6px 6px 0; }}
  .more {{ padding: 6px 16px; color: #999; font-size: 12px; font-style: italic; }}
  h2 {{ font-size: 16px; color: #333; margin: 24px 0 12px; }}
  .file {{ font-size: 12px; background: #222; color: #aff; padding: 6px 12px; border-radius: 4px; font-family: monospace; display: inline-block; margin-bottom: 16px; }}
</style>
</head>
<body>
<div class="header">
  <h1>IDML Audit Report</h1>
  <p>{report["file"]}</p>
</div>
<div class="summary">
  <div class="stat"><div class="num">{s["total_stories"]}</div><div class="label">Text Stories</div></div>
  <div class="stat"><div class="num">{s["total_paragraphs"]:,}</div><div class="label">Paragraphs</div></div>
  <div class="stat"><div class="num">{s["unique_text_strings"]:,}</div><div class="label">Unique Strings</div></div>
  <div class="stat"><div class="num">{s["total_characters"]:,}</div><div class="label">Total Characters</div></div>
  <div class="stat"><div class="num">{s["master_pages"]}</div><div class="label">Master Pages</div></div>
</div>
<div class="content">
  {"<h2>⚠ Warnings</h2>" + warnings_html if report["warnings"] else ""}
  <h2>Stories ({len(report["stories"])} with text)</h2>
  {stories_html}
  {"<p><em>Showing first 100 stories only. See audit_report.json for full data.</em></p>" if len(report["stories"]) > 100 else ""}
</div>
</body>
</html>"""

    out_path.write_text(html, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Audit an IDML file and extract all text.")
    parser.add_argument("--input", "-i", required=True, help="Path to .idml file")
    parser.add_argument("--output", "-o", default="./audit", help="Output directory")
    args = parser.parse_args()

    idml_path = Path(args.input)
    if not idml_path.exists():
        print(f"ERROR: File not found: {idml_path}")
        return

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Auditing: {idml_path}")
    report = audit_idml(idml_path)

    s = report["summary"]
    print(f"\n── Summary ──────────────────────────────")
    print(f"  Stories with text : {s['total_stories']}")
    print(f"  Total paragraphs  : {s['total_paragraphs']:,}")
    print(f"  Unique strings    : {s['unique_text_strings']:,}")
    print(f"  Total characters  : {s['total_characters']:,}")
    print(f"  Master pages      : {s['master_pages']}")
    if report["warnings"]:
        print(f"\n  ⚠ {len(report['warnings'])} warnings — check audit_report.html")

    # Save JSON
    json_path = out_dir / "audit_report.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved: {json_path}")

    # Save HTML
    html_path = out_dir / "audit_report.html"
    save_html_report(report, html_path)
    print(f"Saved: {html_path}")

    # Save plain text extract
    txt_path = out_dir / "text_extract.txt"
    txt_path.write_text("\n".join(report["unique_texts"]), encoding="utf-8")
    print(f"Saved: {txt_path}")


if __name__ == "__main__":
    main()