#!/usr/bin/env python3
# =============================================================================
#
#   APA v7 PDF Renamer
#   ==================
#
#   WHAT THIS SCRIPT DOES:
#       Scans a folder of PDF files and renames any file that does NOT already
#       follow the APA v7 naming convention. It automatically extracts the
#       title, authors, and year from each PDF's embedded metadata and
#       first-page text, then proposes a new filename like:
#
#           {Authors} - ({Year}) - {Title}.pdf
#
#       Example:
#           BEFORE:  2305.08291v1.pdf
#           AFTER:   Long, J. - (2023) - Large language model guided tree-of-thought.pdf
#
#   HOW IT DETECTS "ALREADY RENAMED" FILES:
#       Any filename matching the pattern  Something - (YYYY) - Something.pdf
#       is considered already APA-named and will be skipped automatically.
#
# -----------------------------------------------------------------------------
#
#   HOW TO RUN:
#
#       1. Preview what would be renamed (no changes made):
#              python3 apa_rename.py --dry-run
#
#       2. Interactive mode (review each file one by one):
#              python3 apa_rename.py
#
#       3. Auto-rename high-confidence files (no prompts):
#              python3 apa_rename.py --auto
#
#       4. Scan a different folder:
#              python3 apa_rename.py /path/to/your/pdfs
#
#       5. Skip files where the title can't be extracted:
#              python3 apa_rename.py --skip-unknown
#
#       6. Combine flags:
#              python3 apa_rename.py --auto --skip-unknown
#
# -----------------------------------------------------------------------------
#
#   INTERACTIVE MODE OPTIONS (when not using --auto or --dry-run):
#
#       Y  = Yes, rename this file with the proposed name
#       N  = No, skip this file
#       E  = Edit the title manually (type a corrected title)
#       A  = Edit the authors manually (type authors separated by semicolons)
#            Example:  Smith, J.; Doe, A.; Lee, K.
#       S  = Skip all remaining files and stop
#
# -----------------------------------------------------------------------------
#
#   HOW IT EXTRACTS INFORMATION:
#
#       1. PDF Metadata  — Most publisher PDFs embed title & author in metadata.
#          The script reads these fields first (most reliable source).
#
#       2. First-Page Text — If metadata is missing, the script reads the first
#          page text and uses heuristics:
#          - Title:   Identified by largest font size or first substantial line
#          - Authors: Lines following the title that contain name-like patterns
#          - Year:    From metadata date, DOI, or text patterns like "(2024)"
#
#       3. Confidence: The script scores each extraction (title + authors + year).
#          In --auto mode, only files with 2+ out of 3 fields are auto-renamed.
#
# -----------------------------------------------------------------------------
#
#   REQUIREMENTS:
#       pip install PyMuPDF
#
#   NOTE:
#       - The default scan directory is set below (DEFAULT_DIR variable).
#         Change it if your reference folder moves.
#       - Filenames are capped at 250 bytes to respect macOS limits.
#       - Diacritics in author names are stripped (e.g. é → e, ü → u) for
#         cleaner filenames.
#       - The script itself (apa_rename.py) is ignored during scanning.
#
#   CREATED: September 2026 — for Nabil's DBA dissertation references.
#
# =============================================================================

import fitz  # PyMuPDF
import os
import re
import sys
import unicodedata
import argparse


# ──────────────────────────────────────────────────────────────────────────────
# Default directory — update this to your reference folder path
# ──────────────────────────────────────────────────────────────────────────────
DEFAULT_DIR = "/Users/nabil/Documents/DBA_Folder/dba/_dissertation/reference"

# Maximum filename length in bytes (macOS HFS+/APFS = 255)
MAX_FILENAME_BYTES = 250


# ──────────────────────────────────────────────────────────────────────────────
# APA v7 Convention Detection
# ──────────────────────────────────────────────────────────────────────────────
APA_PATTERN = re.compile(
    r'^.+\s*-\s*\(\d{4}\)\s*-\s*.+\.pdf$',
    re.IGNORECASE
)


def is_apa_named(filename: str) -> bool:
    """Check if a filename already follows the APA v7 naming convention."""
    return bool(APA_PATTERN.match(filename))


# ──────────────────────────────────────────────────────────────────────────────
# PDF Metadata & Text Extraction
# ──────────────────────────────────────────────────────────────────────────────
def extract_pdf_info(filepath: str) -> dict:
    """Extract metadata, first-page text, and font info from a PDF."""
    info = {
        "meta_title": "",
        "meta_author": "",
        "meta_date": "",
        "meta_subject": "",
        "first_page_text": "",
        "first_page_lines": [],
        "font_sizes": [],  # (text, font_size) pairs from first page
    }

    try:
        doc = fitz.open(filepath)
    except Exception:
        return info

    # Extract metadata
    meta = doc.metadata or {}
    info["meta_title"] = (meta.get("title") or "").strip()
    info["meta_author"] = (meta.get("author") or "").strip()
    info["meta_date"] = (meta.get("creationDate") or "").strip()
    info["meta_subject"] = (meta.get("subject") or "").strip()

    # Extract first page text
    if len(doc) > 0:
        page = doc[0]
        info["first_page_text"] = page.get_text() or ""
        info["first_page_lines"] = [
            line.strip() for line in info["first_page_text"].split("\n")
            if line.strip()
        ]

        # Extract text with font sizes for title detection
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE).get("blocks", [])
        for block in blocks:
            if "lines" not in block:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    text = span["text"].strip()
                    if text:
                        info["font_sizes"].append((text, span["size"]))

    doc.close()
    return info


# ──────────────────────────────────────────────────────────────────────────────
# Year Extraction
# ──────────────────────────────────────────────────────────────────────────────
def extract_year(info: dict) -> str:
    """Extract publication year from PDF metadata or text."""
    # 1. From metadata creation date (format: D:20210514172326Z or similar)
    date_str = info["meta_date"]
    m = re.search(r'D:(\d{4})', date_str)
    if m:
        year = m.group(1)
        if 1950 <= int(year) <= 2030:
            return year

    # 2. From subject line (often contains year in journal citations)
    subject = info["meta_subject"]
    m = re.search(r'\b((?:19|20)\d{2})\b', subject)
    if m:
        return m.group(1)

    # 3. From first page text — look for year patterns
    text = info["first_page_text"][:2000]

    # Look for patterns like "Published: 2024", "2024", "(2024)" etc.
    # Prefer years that appear near publication indicators
    pub_patterns = [
        r'(?:Published|Received|Accepted|Available online|Publication date)[:\s]*.*?((?:19|20)\d{2})',
        r'(?:©|Copyright)\s*(?:19|20)(\d{2})',
        r'\b((?:19|20)\d{2})\b',
    ]
    for pattern in pub_patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            year = m.group(1)
            if len(year) == 2:
                year = "20" + year
            if 1950 <= int(year) <= 2030:
                return year

    return ""


# ──────────────────────────────────────────────────────────────────────────────
# Title Extraction
# ──────────────────────────────────────────────────────────────────────────────
# Lines to skip at the top of the first page (headers, journal info, etc.)
SKIP_PATTERNS = [
    r'^(see discussions|all content following|the user has requested)',
    r'^(arXiv:|preprint|citation[s]?:|read[s]?:)',
    r'^(doi:|https?://|www\.)',
    r'^(article|research\s+(article|paper)|review|survey|chapter)',
    r'^\d+$',  # just a number
    r'^(volume|vol\.?|issue|pp\.?|page)',
    r'^(received|accepted|published|available online)',
    r'^(ISSN|ISBN|©|copyright)',
    r'^(university of|downloaded from)',
    r'^(contents lists available|journal homepage)',
    r'^(academic editor|licensee)',
    r'^\s*$',
    r'^(abstract|keywords|introduction)$',
    r'^(open access|creative commons)',
    r'^\d{4}-\d{1,2}-\d{1,2}$',  # date like 2024-01-15
    r'^(EBSCO Export|LongDbName|ShortDbName|RecordType)',
    r'^(Citation for published version)',
    r'^(Document Version|Publication date|Handle)',
]
SKIP_RE = [re.compile(p, re.IGNORECASE) for p in SKIP_PATTERNS]


def should_skip_line(line: str) -> bool:
    """Check if a line is a header/noise that should be skipped."""
    for pattern in SKIP_RE:
        if pattern.search(line):
            return True
    # Skip very short lines (likely headers or page numbers)
    if len(line) < 5:
        return True
    return False


def extract_title(info: dict) -> str:
    """Extract the paper title from metadata or first-page text."""
    # 1. Prefer metadata title if it looks like a real title
    meta_title = info["meta_title"]
    if meta_title and len(meta_title) > 10 and not meta_title.endswith((".dvi", ".tex", ".indd")):
        # Clean up the metadata title
        title = meta_title.strip()
        # Remove trailing periods
        title = title.rstrip(".")
        return title

    # 2. Use font size analysis — title is usually the largest text
    if info["font_sizes"]:
        max_size = max(size for _, size in info["font_sizes"])
        # Collect spans with the largest font size
        title_parts = []
        for text, size in info["font_sizes"]:
            if size >= max_size * 0.9 and len(text) > 3:
                title_parts.append(text)
            elif title_parts:
                break  # Stop after we leave the title area

        if title_parts:
            title = " ".join(title_parts).strip()
            # Clean up
            title = re.sub(r'\s+', ' ', title)
            title = title.rstrip(".")
            if len(title) > 15:
                return title

    # 3. Fall back to heuristic: first substantial non-skippable line
    for line in info["first_page_lines"]:
        if should_skip_line(line):
            continue
        # Title candidates are usually longer and capitalized
        if len(line) > 15:
            return line.rstrip(".")

    return ""


# ──────────────────────────────────────────────────────────────────────────────
# Author Extraction
# ──────────────────────────────────────────────────────────────────────────────
def looks_like_author_line(line: str) -> bool:
    """Check if a line looks like it contains author names."""
    if len(line) < 3 or len(line) > 500:
        return False

    # Skip obvious non-author lines
    non_author = [
        r'^(abstract|keywords|introduction|background|department|school|university)',
        r'^(received|accepted|published|doi|https?://)',
        r'^(article|research|review|this paper|we |in this|the )',
        r'^\d',
        r'^(a |an |the )',
    ]
    for p in non_author:
        if re.match(p, line, re.IGNORECASE):
            return False

    # Check for name-like patterns (e.g., "John Smith", "J. Smith", "Smith, J.")
    name_pattern = r'[A-Z][a-zà-ÿ]+(?:\s+[A-Z]\.?)+'
    name_count = len(re.findall(name_pattern, line))

    # Also check for "Last, First" pattern
    last_first = r'[A-Z][a-zà-ÿ]+,\s*[A-Z]'
    lf_count = len(re.findall(last_first, line))

    return (name_count >= 1 or lf_count >= 1)


def parse_author_name(name: str) -> str:
    """
    Convert a name to APA v7 format: Last, F. M.
    Handles various input formats:
      - "John Smith" → "Smith, J."
      - "J. Smith" → "Smith, J."
      - "Smith, John" → "Smith, J."
      - "Smith, J." → "Smith, J."
    """
    name = name.strip().strip(",").strip()
    if not name:
        return ""

    # Remove superscript markers (1, 2, *, †, ‡, etc.)
    name = re.sub(r'[0-9*†‡§¶∗⋆♣♢]+$', '', name).strip()
    name = re.sub(r'^[0-9*†‡§¶∗⋆♣♢]+', '', name).strip()
    name = re.sub(r'[,\s]+[0-9*†‡§¶∗⋆♣♢,\s]+$', '', name).strip()

    if not name or len(name) < 2:
        return ""

    # Already in "Last, F." or "Last, First" format
    if "," in name:
        parts = name.split(",", 1)
        last = parts[0].strip()
        firsts = parts[1].strip()
        if not firsts:
            return last
        # Convert first names to initials
        initials = []
        for part in firsts.split():
            part = part.strip(".")
            if part:
                initials.append(part[0].upper() + ".")
        return f"{last}, {' '.join(initials)}"

    # "First [Middle] Last" format
    parts = name.split()
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        first, last = parts
        return f"{last}, {first[0].upper()}."
    # 3+ parts: assume last word is surname
    last = parts[-1]
    initials = [p[0].upper() + "." for p in parts[:-1] if p]
    return f"{last}, {' '.join(initials)}"


def extract_authors(info: dict) -> list:
    """Extract and format author names from metadata or first-page text."""
    authors = []

    # 1. Try metadata author field
    meta_author = info["meta_author"]
    if meta_author and len(meta_author) > 2:
        # Clean up common issues
        meta_author = meta_author.strip().rstrip(";").strip()
        # Metadata authors may be separated by , or ; or "and"
        if ";" in meta_author:
            raw_names = [n.strip() for n in meta_author.split(";") if n.strip()]
        elif " and " in meta_author.lower():
            meta_author = re.sub(r'\s+and\s+', ', ', meta_author, flags=re.IGNORECASE)
            raw_names = [n.strip() for n in meta_author.split(",") if n.strip()]
        else:
            parts = [p.strip() for p in meta_author.split(",") if p.strip()]
            if len(parts) == 2 and not any(c.isupper() for c in parts[1][1:3] if c.isalpha()):
                raw_names = [meta_author]
            else:
                raw_names = parts

        for name in raw_names:
            formatted = parse_author_name(name)
            if formatted and len(formatted) > 2:
                authors.append(formatted)

    if authors:
        return authors

    # 2. Fall back to first-page text parsing
    lines = info["first_page_lines"]
    title = extract_title(info)

    found_title = False
    author_lines_text = []

    for i, line in enumerate(lines):
        if not found_title:
            if title and (line.strip().startswith(title[:30]) or
                          title[:30].lower() in line.lower()):
                found_title = True
            continue

        if found_title:
            if looks_like_author_line(line):
                author_lines_text.append(line)
            elif author_lines_text:
                break
            if i > 20:
                break

    if author_lines_text:
        author_text = " ".join(author_lines_text)
        author_text = re.sub(r'\band\b', ',', author_text, flags=re.IGNORECASE)
        author_text = re.sub(r'&', ',', author_text)
        raw_names = [n.strip() for n in author_text.split(",") if n.strip()]

        for name in raw_names:
            if any(kw in name.lower() for kw in [
                'university', 'department', 'institute', 'school',
                'lab', 'inc', 'ltd', 'corp', 'email', '@', 'research'
            ]):
                continue
            formatted = parse_author_name(name)
            if formatted and len(formatted) > 2:
                authors.append(formatted)

    return authors


# ──────────────────────────────────────────────────────────────────────────────
# APA v7 Filename Construction
# ──────────────────────────────────────────────────────────────────────────────
def format_apa_filename(authors: list, year: str, title: str) -> str:
    """Build an APA v7 formatted filename."""
    if not authors:
        author_str = "Unknown"
    elif len(authors) == 1:
        author_str = authors[0]
    elif len(authors) == 2:
        author_str = f"{authors[0]}, & {authors[1]}"
    elif len(authors) <= 7:
        author_str = ", ".join(authors[:-1]) + ", & " + authors[-1]
    else:
        author_str = ", ".join(authors[:6]) + ", et al."

    year_str = year if year else "n.d."

    title_clean = title.strip()
    title_clean = title_clean.replace(":", " -")
    for char in ['/', '\\', '?', '*', '"', '<', '>', '|']:
        title_clean = title_clean.replace(char, "")
    title_clean = re.sub(r'\s+', ' ', title_clean).strip()

    filename = f"{author_str} - ({year_str}) - {title_clean}.pdf"
    filename = truncate_filename(filename)
    return filename


def truncate_filename(filename: str) -> str:
    """Truncate filename to fit within macOS byte limits."""
    if len(filename.encode('utf-8')) <= MAX_FILENAME_BYTES:
        return filename

    base, ext = os.path.splitext(filename)
    while len((base + ext).encode('utf-8')) > MAX_FILENAME_BYTES:
        base = base[:-1]
    return base.rstrip() + ext


def strip_diacritics(text: str) -> str:
    """Remove diacritical marks from characters (e→e, u→u, etc.)."""
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


# ──────────────────────────────────────────────────────────────────────────────
# Main Logic
# ──────────────────────────────────────────────────────────────────────────────
def scan_and_rename(directory: str, auto: bool = False, dry_run: bool = False,
                    skip_unknown: bool = False):
    """Scan directory for non-APA PDFs and rename them."""
    if not os.path.isdir(directory):
        print(f"❌ Directory not found: {directory}")
        sys.exit(1)

    pdf_files = sorted([
        f for f in os.listdir(directory)
        if f.lower().endswith('.pdf') and f != 'apa_rename.py'
    ])

    non_apa = [f for f in pdf_files if not is_apa_named(f)]

    print("=" * 80)
    print("  APA v7 PDF Renamer")
    print("=" * 80)
    print(f"  Directory:    {directory}")
    print(f"  Total PDFs:   {len(pdf_files)}")
    print(f"  Already APA:  {len(pdf_files) - len(non_apa)}")
    print(f"  To process:   {len(non_apa)}")
    print(f"  Mode:         {'DRY RUN' if dry_run else 'AUTO' if auto else 'INTERACTIVE'}")
    print("=" * 80)
    print()

    if not non_apa:
        print("✅ All PDFs already follow APA v7 naming convention!")
        return

    renamed_count = 0
    skipped_count = 0
    failed_count = 0

    for i, filename in enumerate(non_apa, 1):
        filepath = os.path.join(directory, filename)
        print(f"─── [{i}/{len(non_apa)}] ───────────────────────────────────────────")
        print(f"📄 Current:  {filename}")

        info = extract_pdf_info(filepath)
        title = extract_title(info)
        authors = extract_authors(info)
        year = extract_year(info)

        has_title = bool(title and len(title) > 10)
        has_authors = bool(authors)
        has_year = bool(year)
        confidence = sum([has_title, has_authors, has_year])

        if not has_title:
            print(f"   ⚠️  Could not extract title")
            if skip_unknown:
                print(f"   ⏭️  Skipping (--skip-unknown)")
                skipped_count += 1
                print()
                continue

        print(f"   Title:    {title or '???'}")
        print(f"   Authors:  {', '.join(authors) if authors else '???'}")
        print(f"   Year:     {year or '???'}")

        proposed = format_apa_filename(authors, year, title if title else filename.replace('.pdf', ''))
        proposed = strip_diacritics(proposed)
        print(f"   ✨ Proposed: {proposed}")

        proposed_path = os.path.join(directory, proposed)
        if os.path.exists(proposed_path):
            print(f"   ⚠️  Target file already exists! Skipping.")
            skipped_count += 1
            print()
            continue

        if dry_run:
            renamed_count += 1
            print()
            continue

        if auto and confidence >= 2:
            try:
                os.rename(filepath, proposed_path)
                print(f"   ✅ Renamed!")
                renamed_count += 1
            except Exception as e:
                print(f"   ❌ Error: {e}")
                failed_count += 1
        else:
            print()
            skip_rest = False
            while True:
                response = input("   [Y]es / [N]o / [E]dit title / [A]uthors edit / [S]kip all? > ").strip().lower()

                if response in ('y', 'yes', ''):
                    try:
                        os.rename(filepath, proposed_path)
                        print(f"   ✅ Renamed!")
                        renamed_count += 1
                    except Exception as e:
                        print(f"   ❌ Error: {e}")
                        failed_count += 1
                    break

                elif response in ('n', 'no'):
                    print(f"   ⏭️  Skipped.")
                    skipped_count += 1
                    break

                elif response in ('e', 'edit'):
                    new_title = input("   Enter corrected title: ").strip()
                    if new_title:
                        title = new_title
                        proposed = format_apa_filename(authors, year, title)
                        proposed = strip_diacritics(proposed)
                        proposed_path = os.path.join(directory, proposed)
                        print(f"   ✨ Updated: {proposed}")
                    continue

                elif response in ('a', 'authors'):
                    new_authors = input("   Enter authors (comma-separated, Last, F. format): ").strip()
                    if new_authors:
                        authors = [a.strip() for a in new_authors.split(";") if a.strip()]
                        proposed = format_apa_filename(authors, year, title)
                        proposed = strip_diacritics(proposed)
                        proposed_path = os.path.join(directory, proposed)
                        print(f"   ✨ Updated: {proposed}")
                    continue

                elif response in ('s', 'skip'):
                    print(f"   ⏭️  Skipping remaining files.")
                    skipped_count += len(non_apa) - i
                    skip_rest = True
                    break

                else:
                    print("   Please enter Y, N, E, A, or S.")

            if skip_rest:
                break

        print()

    print()
    print("=" * 80)
    print(f"  Summary")
    print(f"  {'Would rename' if dry_run else 'Renamed'}:  {renamed_count}")
    print(f"  Skipped:   {skipped_count}")
    print(f"  Failed:    {failed_count}")
    print("=" * 80)


# ──────────────────────────────────────────────────────────────────────────────
# CLI Entry Point
# ──────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Rename PDFs to APA v7 reference style: Authors - (Year) - Title.pdf"
    )
    parser.add_argument(
        "directory", nargs="?", default=DEFAULT_DIR,
        help=f"Directory containing PDFs (default: {DEFAULT_DIR})"
    )
    parser.add_argument(
        "--auto", action="store_true",
        help="Auto-rename files with high-confidence extraction (no prompts)"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Preview proposed renames without making changes"
    )
    parser.add_argument(
        "--skip-unknown", action="store_true",
        help="Skip files where title extraction fails"
    )

    args = parser.parse_args()

    scan_and_rename(
        directory=args.directory,
        auto=args.auto,
        dry_run=args.dry_run,
        skip_unknown=args.skip_unknown,
    )


if __name__ == "__main__":
    main()
