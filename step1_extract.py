"""
Step 1 — Extract text from source meeting minutes files.

Reads every PDF/DOCX in Styrelsemöten/, determines the meeting date (first from
document content, then from filename as fallback), deduplicates files that share
a date, and writes one clean Markdown file per unique meeting to 01_extracted/.

Usage:
    python step1_extract.py [--force] [--verbose]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

# ── optional heavy imports ────────────────────────────────────────────────────
try:
    from pdfminer.high_level import extract_text as pdf_extract_text
except ImportError:
    pdf_extract_text = None  # type: ignore

try:
    import fitz as pymupdf  # PyMuPDF
except ImportError:
    pymupdf = None  # type: ignore

try:
    from docx import Document as DocxDocument
except ImportError:
    DocxDocument = None  # type: ignore

# Minimum characters extracted before we consider a page "has text"
_OCR_FALLBACK_THRESHOLD = 50


# ── paths ─────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent
SOURCE_DIR = ROOT / "Styrelsemöten"
OUTPUT_DIR = ROOT / "01_extracted"
DEDUP_LOG = OUTPUT_DIR / "_dedup_log.md"

# ── Explicit date overrides for files whose date cannot be auto-detected ────────
# Key: exact filename (stem only, no extension)
# Value: ISO date string
FILENAME_DATE_OVERRIDES: dict[str, str] = {
    "Makers_-_Mote_23e_februari":  "2023-02-23",
    "Makers_-_Mote_23e_februari (1)": "2023-02-23",
    "Mote_25e_mars":               "2022-03-25",
    "Styrelsemote_1_juni":         "2022-06-01",
    "Styrelsemöte 02-03-25":       "2025-03-02",
}

# ── Swedish month name mapping ────────────────────────────────────────────────
SV_MONTHS = {
    "januari": 1, "februari": 2, "mars": 3, "april": 4,
    "maj": 5, "juni": 6, "juli": 7, "augusti": 8,
    "september": 9, "oktober": 10, "november": 11, "december": 12,
}

# ── date patterns searched inside document text ───────────────────────────────
# Each pattern must yield named groups: year, month, day  (month may be a name)
_CONTENT_DATE_PATTERNS: list[re.Pattern[str]] = [
    # ISO: 2024-12-17
    re.compile(r"\b(?P<year>20\d{2})[.\-/](?P<month>\d{1,2})[.\-/](?P<day>\d{1,2})\b"),
    # Swedish numeric: 17/12/2024 or 17-12-2024
    re.compile(r"\b(?P<day>\d{1,2})[.\-/](?P<month>\d{1,2})[.\-/](?P<year>20\d{2})\b"),
    # Swedish prose: "17 december 2024" or "17e december 2024"
    re.compile(
        r"\b(?P<day>\d{1,2})(?:e|:e)?\s+(?P<month>"
        + "|".join(SV_MONTHS.keys())
        + r")\s+(?P<year>20\d{2})\b",
        re.IGNORECASE,
    ),
    # Swedish prose without year but with year later on same line — skip (too ambiguous)
]

# ── date patterns for filenames ───────────────────────────────────────────────
_FILENAME_DATE_PATTERNS: list[re.Pattern[str]] = [
    # YYYY-MM-DD or YYYY_MM_DD
    re.compile(r"(?P<year>20\d{2})[-_](?P<month>\d{2})[-_](?P<day>\d{2})"),
    # YYYYMMDD (8 digits)
    re.compile(r"(?P<year>20\d{2})(?P<month>\d{2})(?P<day>\d{2})"),
    # YYMMDD (6 digits like 241217)
    re.compile(r"(?P<year2>\d{2})(?P<month>\d{2})(?P<day>\d{2})"),
    # D_M_YY or DD_MM_YY (e.g., MoV_Styrelsemote_2_11_22)
    re.compile(r"_(?P<day>\d{1,2})_(?P<month>\d{1,2})_(?P<year2>\d{2})\b"),
    # Swedish month name in filename: 19_januari_2023
    re.compile(
        r"(?P<day>\d{1,2})(?:e|_e)?[_\s](?P<month>"
        + "|".join(SV_MONTHS.keys())
        + r")[_\s](?P<year>20\d{2})",
        re.IGNORECASE,
    ),
]


def _resolve_month(raw: str) -> int | None:
    """Return integer month from a numeric string or Swedish month name."""
    if raw.isdigit():
        m = int(raw)
        return m if 1 <= m <= 12 else None
    return SV_MONTHS.get(raw.lower())


def _to_date(m: re.Match[str]) -> date | None:
    """Convert a regex match (with named groups) to a date object or None."""
    gd = m.groupdict()
    try:
        year_str = gd.get("year") or ("20" + gd["year2"])
        year = int(year_str)
        month = _resolve_month(gd["month"])
        day = int(gd["day"])
        if month is None:
            return None
        return date(year, month, day)
    except (KeyError, ValueError):
        return None


def _date_from_content(text: str) -> date | None:
    """
    Search only the first 8 lines of extracted text for a meeting date.
    The meeting date is always in the title/heading at the very top.
    Searching deeper risks picking up dates *referenced* in the body
    (e.g. "beslutet från 2025-04-09") which are not the meeting date.
    """
    head = "\n".join(text.splitlines()[:8])
    for pattern in _CONTENT_DATE_PATTERNS:
        for m in pattern.finditer(head):
            d = _to_date(m)
            if d and 2015 <= d.year <= 2035:
                return d
    return None


def _date_from_filename(name: str) -> date | None:
    """Parse a date from a filename string."""
    for pattern in _FILENAME_DATE_PATTERNS:
        m = pattern.search(name)
        if m:
            d = _to_date(m)
            if d and 2015 <= d.year <= 2035:
                return d
    return None


# ── text extraction ───────────────────────────────────────────────────────────

def _clean_text(text: str) -> str:
    """Collapse excessive blank lines and strip leading/trailing whitespace."""
    lines = text.splitlines()
    cleaned: list[str] = []
    blank_count = 0
    for line in lines:
        stripped = line.rstrip()
        if stripped == "":
            blank_count += 1
            if blank_count <= 1:
                cleaned.append("")
        else:
            blank_count = 0
            cleaned.append(stripped)
    return "\n".join(cleaned).strip()


def _ocr_pdf_with_pymupdf(path: Path) -> str:
    """
    OCR a PDF using PyMuPDF's built-in Tesseract integration.
    Requires Tesseract + Swedish language data installed on the system.
    Falls back to English if Swedish data is not available.
    """
    if pymupdf is None:
        return ""
    doc = pymupdf.open(str(path))
    parts: list[str] = []
    for page in doc:
        # Try Swedish first, fall back to English
        for lang in ("swe+eng", "eng"):
            try:
                tp = page.get_textpage_ocr(language=lang, dpi=300, full=True)
                text = page.get_text(textpage=tp)
                if text.strip():
                    parts.append(text)
                    break
            except Exception:
                continue
    doc.close()
    return _clean_text("\n".join(parts))


def extract_text_from_pdf(path: Path) -> str:
    """
    Extract text from a PDF.
    Strategy:
      1. Try PyMuPDF native text layer (fast, no OCR needed)
      2. If result is too short (scanned image PDF), fall back to OCR via Tesseract
      3. If Tesseract is not available, return empty string and log a warning
    """
    if pymupdf is None and pdf_extract_text is None:
        sys.exit("Neither pymupdf nor pdfminer.six is installed.")

    # Step 1: native text layer via PyMuPDF
    native_text = ""
    if pymupdf is not None:
        doc = pymupdf.open(str(path))
        parts = [page.get_text() for page in doc]
        doc.close()
        native_text = _clean_text("\n".join(parts))

    # Fallback to pdfminer if PyMuPDF gave nothing
    if not native_text and pdf_extract_text is not None:
        native_text = _clean_text(pdf_extract_text(str(path)) or "")

    if len(native_text) >= _OCR_FALLBACK_THRESHOLD:
        return native_text

    # Step 2: OCR fallback for scanned image PDFs
    # Check whether Tesseract is available before attempting
    import shutil
    if shutil.which("tesseract") is None:
        print(
            f"  [WARN] '{path.name}' appears to be a scanned PDF but Tesseract is not installed.\n"
            "         Install Tesseract with Swedish language data and re-run to extract text.\n"
            "         See: https://github.com/UB-Mannheim/tesseract/wiki"
        )
        return native_text  # return whatever little was extracted

    print(f"  [OCR] '{path.name}' — no text layer found, running OCR (this may take a moment)...")
    return _ocr_pdf_with_pymupdf(path)


def extract_text_from_docx(path: Path) -> str:
    if DocxDocument is None:
        sys.exit("python-docx is not installed. Run: pip install python-docx")
    doc = DocxDocument(str(path))
    parts: list[str] = []
    for para in doc.paragraphs:
        parts.append(para.text)
    for table in doc.tables:
        for row in table.rows:
            row_text = "\t".join(cell.text for cell in row.cells)
            parts.append(row_text)
    return _clean_text("\n".join(parts))


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return extract_text_from_pdf(path)
    if suffix in (".docx", ".doc"):
        return extract_text_from_docx(path)
    raise ValueError(f"Unsupported file type: {suffix}")


# ── file priority for deduplication ──────────────────────────────────────────

def _file_priority(path: Path) -> int:
    """Lower number = higher priority (preferred when deduplicating)."""
    name = path.name
    # Appendices and standalone-decision docs are never the canonical minutes
    if re.search(r"[Bb]ilaga|Nej_till", name):
        return 20
    if path.suffix.lower() == ".pdf":
        # Penalise revision / duplicate markers
        if re.search(r"[Rr]ev\d|[Rr]ev_|\(1\)", name):
            return 2
        return 1
    if path.suffix.lower() in (".docx", ".doc"):
        return 3
    return 10


# ── main ──────────────────────────────────────────────────────────────────────

def collect_files(source_dir: Path) -> list[Path]:
    exts = {".pdf", ".docx", ".doc"}
    files = [p for p in source_dir.iterdir() if p.suffix.lower() in exts and not p.name.startswith("~")]
    return sorted(files)


def build_date_map(
    files: list[Path], verbose: bool
) -> tuple[dict[date, Path], list[str]]:
    """
    Returns:
        date_map  — {meeting_date: best_file}
        log_lines — lines for the dedup log
    """
    # First pass: resolve date for every file
    resolved: list[tuple[Path, date, str]] = []  # (path, date, source)
    log_lines: list[str] = []

    for path in files:
        text = ""
        try:
            text = extract_text(path)
        except Exception as exc:
            log_lines.append(f"- **SKIP** `{path.name}` — extraction failed: {exc}")
            if verbose:
                print(f"  [SKIP] {path.name}: {exc}")
            continue

        # Check explicit override first
        override_str = FILENAME_DATE_OVERRIDES.get(path.stem)
        override_date = date.fromisoformat(override_str) if override_str else None

        content_date = _date_from_content(text)
        filename_date = _date_from_filename(path.stem)

        if override_date:
            chosen_date = override_date
            source = "override"
            log_lines.append(f"- **OVERRIDE** `{path.name}` → {chosen_date} (manually specified)")
        else:
            if content_date and filename_date and content_date != filename_date:
                log_lines.append(
                    f"- **DATE MISMATCH** `{path.name}` — "
                    f"content says {content_date}, filename says {filename_date}. "
                    f"Using content date."
                )
                if verbose:
                    print(f"  [MISMATCH] {path.name}: content={content_date} filename={filename_date}")
            chosen_date = content_date or filename_date
            source = "content" if content_date else "filename"

        if chosen_date is None:
            log_lines.append(f"- **NO DATE** `{path.name}` — could not determine date. Skipped.")
            if verbose:
                print(f"  [NO DATE] {path.name}")
            continue

        resolved.append((path, chosen_date, source))
        if verbose:
            print(f"  {path.name} → {chosen_date} (via {source})")

    # Second pass: deduplicate — keep highest-priority file per date
    date_map: dict[date, Path] = {}
    for path, d, src in resolved:
        if d not in date_map:
            date_map[d] = path
        else:
            existing = date_map[d]
            if _file_priority(path) < _file_priority(existing):
                log_lines.append(
                    f"- **DEDUP** `{path.name}` preferred over `{existing.name}` for {d}"
                )
                date_map[d] = path
            else:
                log_lines.append(
                    f"- **DEDUP** `{path.name}` skipped in favour of `{existing.name}` for {d}"
                )
            if verbose:
                print(f"  [DEDUP] {d}: keeping {date_map[d].name}")

    return date_map, log_lines


def write_extracted(
    meeting_date: date,
    source_path: Path,
    text: str,
    output_dir: Path,
    force: bool,
    verbose: bool,
) -> bool:
    """Write extracted text to output_dir/YYYY-MM-DD.md. Returns True if written."""
    out_path = output_dir / f"{meeting_date.isoformat()}.md"
    if out_path.exists() and not force:
        if verbose:
            print(f"  [SKIP] {out_path.name} already exists (use --force to overwrite)")
        return False

    header = (
        f"# Styrelsemöte {meeting_date.isoformat()}\n\n"
        f"**Källfil:** `{source_path.name}`  \n"
        f"**Extraherad:** {datetime.now().date().isoformat()} (Step 1)\n\n"
        f"---\n\n"
    )
    out_path.write_text(header + text, encoding="utf-8")
    if verbose:
        print(f"  [WRITE] {out_path.name}")
    return True


def write_dedup_log(log_lines: list[str], log_path: Path) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    content = f"# Step 1 — Deduplication & Date Log\n\n_Generated: {now}_\n\n"
    if log_lines:
        content += "\n".join(log_lines) + "\n"
    else:
        content += "_No issues detected._\n"
    log_path.write_text(content, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 1: extract meeting minutes to Markdown.")
    parser.add_argument("--force", action="store_true", help="Re-extract even if output exists.")
    parser.add_argument("--verbose", action="store_true", help="Print progress details.")
    args = parser.parse_args()

    if not SOURCE_DIR.exists():
        sys.exit(f"Source directory not found: {SOURCE_DIR}")

    OUTPUT_DIR.mkdir(exist_ok=True)

    print(f"Scanning {SOURCE_DIR} ...")
    files = collect_files(SOURCE_DIR)
    print(f"Found {len(files)} source files.")

    print("Resolving dates and deduplicating ...")
    date_map, log_lines = build_date_map(files, verbose=args.verbose)
    print(f"{len(date_map)} unique meeting dates found.")

    written = 0
    skipped = 0
    for meeting_date in sorted(date_map):
        source_path = date_map[meeting_date]
        if args.verbose:
            print(f"Processing {meeting_date} from {source_path.name} ...")
        try:
            text = extract_text(source_path)
        except Exception as exc:
            print(f"  [ERROR] {source_path.name}: {exc}")
            log_lines.append(f"- **ERROR** `{source_path.name}` during final extraction: {exc}")
            continue

        ok = write_extracted(meeting_date, source_path, text, OUTPUT_DIR, args.force, args.verbose)
        if ok:
            written += 1
        else:
            skipped += 1

    # Remove output files that no longer correspond to any source date
    # (e.g. a previously misfiled file that has since been correctly dated)
    if args.force:
        expected = {f"{d.isoformat()}.md" for d in date_map} | {"_dedup_log.md"}
        for orphan in OUTPUT_DIR.glob("*.md"):
            if orphan.name not in expected:
                orphan.unlink()
                print(f"  [REMOVE] {orphan.name} (no longer in date map)")
                log_lines.append(f"- **REMOVED** `{orphan.name}` — orphaned output file")

    write_dedup_log(log_lines, DEDUP_LOG)
    print(f"\nDone. Written: {written}, Skipped (already exist): {skipped}")
    print(f"Dedup/date log: {DEDUP_LOG}")


if __name__ == "__main__":
    main()
