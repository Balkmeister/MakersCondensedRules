"""
Step 4 — Render the final bilingual rulebook.

Reads 03_ruleset/ruleset.md and produces:
  - 04_output/rulebook_sv.md   Swedish version (authoritative)
  - 04_output/rulebook_en.md   English translation
  - 04_output/rulebook_sv.pdf  Swedish PDF (requires pandoc)
  - 04_output/rulebook_en.pdf  English PDF (requires pandoc)

Usage:
    python step4_render.py [--force] [--no-pdf] [--verbose]

Environment variable required:
    ANTHROPIC_API_KEY  (for translation)
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import anthropic
except ImportError:
    sys.exit("anthropic package not installed. Run: pip install anthropic")

# ── paths ─────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parent
RULESET_FILE = ROOT / "03_ruleset" / "ruleset.md"
REVIEW_FILE = ROOT / "03_ruleset" / "_needs_review.md"
OUTPUT_DIR = ROOT / "04_output"
SV_MD = OUTPUT_DIR / "rulebook_sv.md"
EN_MD = OUTPUT_DIR / "rulebook_en.md"
SV_PDF = OUTPUT_DIR / "rulebook_sv.pdf"
EN_PDF = OUTPUT_DIR / "rulebook_en.pdf"

# ── Claude settings ───────────────────────────────────────────────────────────
MODEL = "claude-opus-4-5"
MAX_TOKENS = 16000

# ── prompts ───────────────────────────────────────────────────────────────────
INTRO_SV = """\
Detta dokument är Makerspace Västerås officiella regelsamling, automatiskt sammanställd
från styrelsebeslut fattade mellan 2021 och {year}. Den svenska versionen är auktoritativ.
Varje regel innehåller en källreferens till det styrelsemöte där beslutet fattades,
samt det ursprungliga protokollfilnamnet för enkel verifiering.
"""

INTRO_EN = """\
This document is the official rulebook of Makerspace Västerås, automatically compiled
from board decisions made between 2021 and {year}. The Swedish version is authoritative.
Each rule includes a source reference to the board meeting where the decision was made,
along with the original minutes filename for easy verification.
"""

CONDENSE_SYSTEM = """\
Du omstrukturerar en regelbok för Makerspace Västerås till ett mer lättläst format.

Du får en numrerad lista [1]–[N] med alla regler (rubrik, beslut, källa, källfil).

Din uppgift:
1. Gruppera reglerna i 6–9 logiska kapitel med svenska rubriker som passar innehållet.
   Förslag: Avgifter, Medlemskap, Tillgång & Nycklar, Nyckelvärdar, Utrustning,
   Säkerhet, Lokalen, Verksamhet & Samarbeten, Styrning & Kommunikation.
2. Skriv 3–8 meningar klar, naturlig löpande svenska per kapitel som täcker alla
   regler i det kapitlet. Inga punktlistor — enbart prosa.
3. Infoga notreferensen [N] direkt inline efter varje faktapåstående som stöds av
   en specifik regel. Varje regel MÅSTE refereras minst en gång. Notnumren ska vara
   globalt konsekutiva över alla kapitel, dvs [1], [2], [3]... utan omstart per kapitel.
4. Skriv INTE anteckningar inuti kapitlena. Samla istället ALLA anteckningar
   i ett enda avslutande avsnitt "## Anteckningar" längst ned i dokumentet,
   i nummerordning [1], [2], [3]... med detta format per anteckning:

**[N] Regelrubrik**  
**Beslut:** besluttext  
**Källa:** källreferens  
**Källfil:** `filnamn`

   Separera varje anteckning med en blank rad.

Strukturen ska alltså vara:
  ## Kapitel 1 (prosa med [1][2][3]...)
  ## Kapitel 2 (prosa med [4][5]...)
  ...
  ## Anteckningar
  [1] ...
  [2] ...

Returnera ENBART detta innehåll — inga extra titlar, inledningar eller avslutningstext.
Börja direkt med "## [Kapitelnamn]".
"""

TRANSLATE_SYSTEM = """\
You are translating the official rulebook of a Swedish non-profit makerspace from Swedish to English.

Rules:
- Translate naturally and clearly, as if written natively in English
- Do NOT translate: meeting dates, §-point numbers, original filenames (in backticks)
- Keep all Markdown formatting exactly (##, ###, **, *, ---, etc.)
- Keep Swedish proper nouns that have no English equivalent (e.g. "Makers Västerås")
- The audience is makerspace members — use clear, friendly but formal language
- Do NOT add, remove, or reorder any content
"""


# ── helpers ───────────────────────────────────────────────────────────────────

def get_client() -> anthropic.Anthropic:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit(
            "ANTHROPIC_API_KEY environment variable not set.\n"
            "Set it with: $env:ANTHROPIC_API_KEY = 'your-key-here'"
        )
    return anthropic.Anthropic(api_key=api_key)


def load_ruleset() -> str:
    if not RULESET_FILE.exists():
        sys.exit(f"Ruleset not found: {RULESET_FILE}\nRun step3_consolidate.py first.")
    text = RULESET_FILE.read_text(encoding="utf-8")
    # Strip the Step 3 header, keep body
    if "---" in text:
        text = text.split("---", 1)[1].strip()
    return text


def load_review() -> str:
    if not REVIEW_FILE.exists():
        return ""
    text = REVIEW_FILE.read_text(encoding="utf-8")
    if "_Inga konflikter" in text:
        return ""
    return text.strip()


def parse_rules_numbered(ruleset_body: str) -> str:
    """Parse all ### Regel: blocks and return a numbered list for Claude input."""
    pattern = re.compile(
        r'### Regel: ([^\n]+)\n'
        r'\*\*Beslut:\*\* ([^\n]+)\n'
        r'\*\*Källa:\*\* ([^\n]+)\n'
        r'\*\*Källfil:\*\* ([^\n]+)',
    )
    rules = pattern.findall(ruleset_body)
    lines = []
    for i, (title, beslut, kalla, kallfil) in enumerate(rules, 1):
        lines.append(f"[{i}] {title.strip()}")
        lines.append(f"    Beslut: {beslut.strip()}")
        lines.append(f"    Källa: {kalla.strip()}")
        lines.append(f"    Källfil: {kallfil.strip()}")
        lines.append("")
    return "\n".join(lines)


def condense_ruleset(
    client: anthropic.Anthropic, numbered_rules: str, verbose: bool
) -> str:
    """Ask Claude to restructure numbered rules into condensed chapters with endnotes."""
    if verbose:
        rule_count = numbered_rules.count("\n[")
        print(f"  Condensing {rule_count + 1} rules into chapters...")

    for attempt in range(4):
        try:
            with client.messages.stream(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=CONDENSE_SYSTEM,
                messages=[{
                    "role": "user",
                    "content": (
                        "Här är alla regler numrerade [1]–[N]:\n\n"
                        f"{numbered_rules}\n\n"
                        "Omstrukturera dessa till kapitel med löpande prosa och anteckningar "
                        "som beskrivet i instruktionerna."
                    ),
                }],
            ) as stream:
                return stream.get_final_text().strip()
        except anthropic.RateLimitError:
            wait = 2 ** attempt * 5
            if verbose:
                print(f"  Rate limited, waiting {wait}s...")
            time.sleep(wait)
        except anthropic.APIError as e:
            raise RuntimeError(f"Claude API error: {e}") from e

    raise RuntimeError("Condensing failed after 4 attempts")


def build_swedish_rulebook(condensed_body: str, date_range: str, review_body: str) -> str:
    year = datetime.now().year
    now = datetime.now().strftime("%Y-%m-%d")
    toc_note = "_Innehållsförteckning genereras automatiskt vid PDF-export._"

    intro = INTRO_SV.format(year=year).strip()

    sections = [
        "# Makerspace Västerås — Regelbok",
        "",
        f"**Version:** {now}  ",
        "**Språk:** Svenska (auktoritativ)  ",
        "**Engelsk version:** `rulebook_en.md`",
        "",        "---",
        "",
        "## Inledning",
        "",
        intro,
        "",
        "---",
        "",
        toc_note,
        "",
        "---",
        "",
        "# Regelregister för Makerspace Västerås",
        "",
        f"*{date_range}*",
        "",
        "---",
        "",
        condensed_body,
    ]

    if review_body:
        sections += [
            "",
            "---",
            "",
            "## Bilaga: Behöver manuell granskning",
            "",
            review_body,
        ]

    return "\n".join(sections)


def translate_to_english(
    client: anthropic.Anthropic, swedish_body: str, verbose: bool
) -> str:
    """Translate the ruleset body (not the title page) to English."""
    if verbose:
        print(f"  Translating {len(swedish_body):,} chars to English...")

    for attempt in range(4):
        try:
            with client.messages.stream(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=TRANSLATE_SYSTEM,
                messages=[{
                    "role": "user",
                    "content": (
                        "Translate the following Swedish makerspace rulebook to English.\n\n"
                        "---\n\n"
                        f"{swedish_body}\n\n"
                        "---"
                    ),
                }],
            ) as stream:
                return stream.get_final_text().strip()
        except anthropic.RateLimitError:
            wait = 2 ** attempt * 5
            if verbose:
                print(f"  Rate limited, waiting {wait}s...")
            time.sleep(wait)
        except anthropic.APIError as e:
            raise RuntimeError(f"Claude API error: {e}") from e

    raise RuntimeError("Translation failed after 4 attempts")


def build_english_rulebook(translated_body: str, date_range_en: str, review_body: str) -> str:
    year = datetime.now().year
    now = datetime.now().strftime("%Y-%m-%d")
    toc_note = "_Table of contents is generated automatically on PDF export._"

    intro = INTRO_EN.format(year=year).strip()

    sections = [
        "# Makerspace Västerås — Rulebook",
        "",
        f"**Version:** {now}  ",
        "**Language:** English (translation)  ",
        "**Authoritative version:** `rulebook_sv.md`",
        "",
        "---",
        "",
        "## Introduction",
        "",
        intro,
        "",
        "---",
        "",
        toc_note,
        "",
        "---",
        "",
        "# Rule Registry for Makerspace Västerås",
        "",
        f"*{date_range_en}*",
        "",
        "---",
        "",
        translated_body,
    ]

    if review_body:
        sections += [
            "",
            "---",
            "",
            "## Appendix: Items Requiring Manual Review",
            "",
            "_Note: The following items could not be automatically resolved "
            "and require human judgment. See the Swedish version for details._",
            "",
            review_body,
        ]

    return "\n".join(sections)


CSS_STYLE = """\
body { font-family: Arial, Helvetica, sans-serif; font-size: 11pt;
       margin: 2.5cm; max-width: 100%; color: #111; }
h1 { font-size: 1.6em; border-bottom: 2px solid #333; padding-bottom: 4px; }
h2 { font-size: 1.3em; border-bottom: 1px solid #aaa; padding-bottom: 2px; margin-top: 1.5em; }
h3 { font-size: 1.05em; margin-top: 1em; }
code { background: #f4f4f4; padding: 1px 4px; border-radius: 3px; font-size: 0.9em; }
hr { border: none; border-top: 1px solid #ccc; margin: 1.2em 0; }
strong { font-weight: 600; }
p { line-height: 1.5; }
@page { size: A4; margin: 2.5cm; }
"""


def render_pdf(md_path: Path, pdf_path: Path, verbose: bool) -> bool:
    """Render a Markdown file to PDF via pandoc. Returns True on success."""
    if shutil.which("pandoc") is None:
        print("  [WARN] pandoc not found — skipping PDF generation.")
        print("         Install pandoc from https://pandoc.org/installing.html")
        return False

    # Prefer xelatex; fall back to weasyprint (pip install weasyprint)
    if shutil.which("xelatex"):
        cmd = [
            "pandoc", str(md_path),
            "-o", str(pdf_path),
            "--pdf-engine=xelatex",
            "--toc", "--toc-depth=2",
            "-V", "fontsize=11pt",
            "-V", "geometry=a4paper, margin=2.5cm",
            "-V", "linkcolor=blue",
            "--standalone",
        ]
    else:
        # Write temporary CSS file next to output
        css_path = pdf_path.with_suffix(".css")
        css_path.write_text(CSS_STYLE, encoding="utf-8")
        cmd = [
            "pandoc", str(md_path),
            "-o", str(pdf_path),
            "--pdf-engine=weasyprint",
            "--toc", "--toc-depth=2",
            "--css", str(css_path),
            "--standalone",
        ]

    if verbose:
        engine = "xelatex" if shutil.which("xelatex") else "weasyprint"
        print(f"  Running pandoc ({engine}): {md_path.name} -> {pdf_path.name}")

    result = subprocess.run(cmd, capture_output=True, text=True)

    # Clean up temp CSS if it was created
    css_path_maybe = pdf_path.with_suffix(".css")
    if css_path_maybe.exists() and shutil.which("xelatex") is None:
        css_path_maybe.unlink()

    if result.returncode != 0:
        print(f"  [ERROR] pandoc failed:\n{result.stderr}")
        return False
    return True


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Step 4: render bilingual rulebook.")
    parser.add_argument("--force", action="store_true", help="Regenerate even if outputs exist.")
    parser.add_argument("--no-pdf", action="store_true", help="Skip PDF generation.")
    parser.add_argument("--verbose", action="store_true", help="Print progress details.")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(exist_ok=True)

    if SV_MD.exists() and EN_MD.exists() and not args.force:
        print("Rulebook already exists. Use --force to regenerate.")
        return

    print("Loading ruleset...")
    ruleset_raw = load_ruleset()
    review_body = load_review()

    # Extract date range for title headers
    date_match = re.search(
        r'fr[åa]n (\d{4}-\d{2}-\d{2}) till (\d{4}-\d{2}-\d{2})', ruleset_raw
    )
    if date_match:
        start, end = date_match.group(1), date_match.group(2)
        date_range_sv = f"Sammanställt baserat på styrelsebeslut från {start} till {end}"
        date_range_en = f"Compiled based on board decisions from {start} to {end}"
    else:
        date_range_sv = date_range_en = ""

    # ── Condense ruleset into prose chapters with endnotes ────────────────────
    print("Condensing ruleset with note numbers...")
    client = get_client()
    numbered_rules = parse_rules_numbered(ruleset_raw)
    condensed_sv = condense_ruleset(client, numbered_rules, args.verbose)

    # ── Swedish version ───────────────────────────────────────────────────────
    print("Building Swedish rulebook...")
    sv_content = build_swedish_rulebook(condensed_sv, date_range_sv, review_body)
    SV_MD.write_text(sv_content, encoding="utf-8")
    print(f"  Written: {SV_MD}")

    # ── English translation ───────────────────────────────────────────────────
    print("Translating to English...")
    translated = translate_to_english(client, condensed_sv, args.verbose)
    en_content = build_english_rulebook(translated, date_range_en, review_body)
    EN_MD.write_text(en_content, encoding="utf-8")
    print(f"  Written: {EN_MD}")

    # ── PDF rendering ─────────────────────────────────────────────────────────
    if not args.no_pdf:
        print("Rendering PDFs...")
        sv_ok = render_pdf(SV_MD, SV_PDF, args.verbose)
        en_ok = render_pdf(EN_MD, EN_PDF, args.verbose)
        if sv_ok:
            print(f"  Written: {SV_PDF}")
        if en_ok:
            print(f"  Written: {EN_PDF}")
    else:
        print("Skipping PDF generation (--no-pdf).")

    print("\nDone.")


if __name__ == "__main__":
    main()
