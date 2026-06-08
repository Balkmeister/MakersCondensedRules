"""
Step 3 — Consolidate all per-meeting decisions into a single current ruleset.

Reads all files from 02_decisions/, feeds them chronologically to Claude, and
produces a deduplicated, latest-wins ruleset grouped by category.

Outputs:
  03_ruleset/ruleset.md        — current rules, all categories
  03_ruleset/_needs_review.md  — conflicts that need human judgment

Usage:
    python step3_consolidate.py [--force] [--verbose]

Environment variable required:
    ANTHROPIC_API_KEY
"""

from __future__ import annotations

import argparse
import os
import re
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
INPUT_DIR = ROOT / "02_decisions"
OUTPUT_DIR = ROOT / "03_ruleset"
RULESET_FILE = OUTPUT_DIR / "ruleset.md"
HISTORY_FILE = OUTPUT_DIR / "_history.md"
REVIEW_FILE = OUTPUT_DIR / "_needs_review.md"

# ── Claude settings ───────────────────────────────────────────────────────────
MODEL = "claude-opus-4-5"
MAX_TOKENS = 8192

# ── prompt ────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """\
Du är en assistent som sammanställer ett regelregister för ett makerspace (ideell förening).

Du får en samling beslutsfiler från styrelsemöten, sorterade från äldst till nyast.
Varje fil innehåller de bindande beslut som fattades vid ett specifikt möte.

Din uppgift är att:
1. Identifiera alla unika regelbeslut tvärs över alla möten
2. Filtrera bort beslut som INTE direkt påverkar hur föreningens vanliga medlemmar beter sig, vad \
de får/inte får göra, eller vad det kostar dem. Följande typer ska ALLTID utelämnas, oavsett kategori:
   - Intern styrelseadministration: val av firmatecknare, bankkonton, fullmakter, officiell \
     föreningsadress, revisorer, styrelsens interna arbetsordning
   - Styrelsens interna befogenheter: inköpsgränser för ordförande/kassör, utslagsröster
   - Föreningens visuella identitet: logotyp, typsnitt, grafisk profil (om det inte rör \
     säkerhetsskyltar som påverkar hur utrustning används)
   - Kommunikationsplattformar: inställningar i Discord, hemsidestruktur
   - Unika engångshändelser eller arrangemang utan policykaraktär (t.ex. specifika utflykter, \
     samåkning, enstaka materialupplag för namngiven person)
   Om ett beslut inte har någon praktisk konsekvens för vad en vanlig medlem får, ska eller inte \
   ska göra i lokalen eller i föreningen, utelämna det helt.
3. Gruppera kvarvarande beslut som handlar om samma ämne
4. För varje ämnesgrupp: behåll ENDAST det senaste beslutet som det gällande regelverket
5. Notera om ett beslut explicit ersätter ett tidigare (t.ex. "Ersätter: beslut från 2023-01-19")
6. Flagga eventuella motstridiga beslut där det är oklart vilket som gäller

Skriv ut resultatet i exakt följande format. Kategorier (i ordning):
- Avgifter
- Medlemskap
- Tillgång & Nycklar
- Utrustning
- Säkerhet
- Lokalen
- Styrning
- Övrigt

För varje gällande regel, använd detta block:

### Regel: <kort beskrivande titel>
**Beslut:** <det gällande beslutet, formulerat som en fristående regel>
**Källa:** Styrelsemöte <YYYY-MM-DD>, <§-punkt>
**Källfil:** `FYLLS_I_AUTOMATISKT`
**Historik:**
- <YYYY-MM-DD>, <§-punkt>: <tidigare version av regeln> *(ersatt <YYYY-MM-DD>)*

Om det inte finns historik, skriv: **Historik:** *(inga tidigare versioner)*

Om en kategori inte har några regler alls, utelämna den helt.

Avsluta med ett separat avsnitt för konflikter:

## ⚠️ Behöver manuell granskning

För varje konflikt:
### Konflikt: <ämne>
<förklara konflikten och lista de motstridiga besluten med datum och §-punkt>

Om det inte finns några konflikter, skriv: *Inga konflikter identifierades.*

Källmaterialet kan ibland vara bristfälligt skrivet. När du formulerar **Beslut:**-fältet för varje \
regel, skriv om texten så att den är korrekt på svenska — rätta stavfel, grammatikfel och otydliga \
meningar. Behåll den faktiska innebörden exakt, men se till att formuleringen är tydlig, fullständig \
och korrekt.

Skriv ALLTID på svenska. Var noggrann — detta är det officiella regelregistret för föreningen.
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


def get_decision_files(input_dir: Path) -> list[Path]:
    """Return all decision files sorted chronologically (oldest first)."""
    return sorted(
        p for p in input_dir.glob("*.md")
        if not p.name.startswith("_")
    )


def _parse_header_field(text: str, field: str) -> str:
    """Extract a value from a Step 2 header line like **Källfil:** `value`."""
    for line in text.splitlines()[:8]:
        if line.startswith(f"**{field}:**"):
            return line.replace(f"**{field}:**", "").strip().strip("`")
    return ""


def build_date_to_source_map(decision_files: list[Path]) -> dict[str, str]:
    """Build a mapping of meeting date -> original source filename."""
    mapping: dict[str, str] = {}
    for path in decision_files:
        text = path.read_text(encoding="utf-8")
        original = _parse_header_field(text, "Källfil")
        mapping[path.stem] = original or path.stem
    return mapping


def build_combined_input(decision_files: list[Path]) -> str:
    """Concatenate all decision files into one input string for Claude.
    Section headers include the meeting date only. Source filenames are
    injected into the output post-hoc from the date→filename map.
    """
    parts: list[str] = []
    for path in decision_files:
        text = path.read_text(encoding="utf-8")
        # Strip header block, keep decisions body
        if "---" in text:
            body = text.split("---", 1)[1].strip()
        else:
            body = text.strip()
        if body and not body.startswith("_Inga bindande"):
            parts.append(f"=== Möte: {path.stem} ===\n\n{body}")
    return "\n\n".join(parts)


def inject_source_filenames(text: str, date_to_source: dict[str, str]) -> str:
    """
    After Claude writes each rule block it includes:
        **Källa:** Styrelsemöte YYYY-MM-DD, ...
        **Källfil:** `<placeholder or missing>`

    This function replaces whatever Claude wrote for **Källfil:** with the
    correct original filename looked up from date_to_source, based on the
    date in the preceding **Källa:** line.

    It also patches history lines: lines starting with '- YYYY-MM-DD' that
    contain a `(...)` source reference.
    """
    lines = text.splitlines()
    result: list[str] = []
    current_date: str | None = None

    date_pat = re.compile(r"Styrelsemöte (\d{4}-\d{2}-\d{2})")
    hist_pat = re.compile(r"^(- (\d{4}-\d{2}-\d{2}),.*?)( \(`[^`]*`\))?(:.*)$")

    i = 0
    while i < len(lines):
        line = lines[i]

        # Track the date from **Källa:** lines
        m = date_pat.search(line)
        if m and line.strip().startswith("**Källa:"):
            current_date = m.group(1)
            result.append(line)
            i += 1
            continue

        # Replace **Källfil:** line
        if line.strip().startswith("**Källfil:") and current_date:
            filename = date_to_source.get(current_date, current_date)
            result.append(f"**Källfil:** `{filename}`")
            i += 1
            continue

        # Inject filename into history lines: - YYYY-MM-DD, §x: text
        hm = hist_pat.match(line)
        if hm:
            hist_date = hm.group(2)
            hist_filename = date_to_source.get(hist_date, hist_date)
            prefix = hm.group(1)   # '- YYYY-MM-DD, §x'
            suffix = hm.group(4)   # ': text *(ersatt ...)*'
            result.append(f"{prefix} (`{hist_filename}`){suffix}")
            i += 1
            continue

        result.append(line)
        i += 1

    return "\n".join(result)


def split_history(ruleset_body: str) -> tuple[str, str]:
    """
    Split each rule block into a clean version (no Historik) for ruleset.md
    and collect all Historik sections into a separate history string.

    Returns (clean_ruleset_body, history_body).
    """
    rule_blocks = re.split(r'(?=^### Regel:)', ruleset_body, flags=re.MULTILINE)
    clean_parts: list[str] = []
    history_parts: list[str] = []

    for block in rule_blocks:
        if not block.strip():
            continue
        # Extract Historik section from this block
        hist_match = re.search(r'(\*\*Historik:\*\*.*?)(?=\n---\n|\n### |\Z)', block, re.DOTALL)
        if hist_match:
            hist_text = hist_match.group(1).strip()
            # Only keep non-trivial history
            if "inga tidigare versioner" not in hist_text:
                # Find the rule title for the history header
                title_match = re.search(r'^### Regel: (.+)$', block, re.MULTILINE)
                title = title_match.group(1) if title_match else "Okänd regel"
                history_parts.append(f"### {title}\n{hist_text}")
            # Remove Historik block from the rule
            clean_block = block[:hist_match.start()].rstrip()
            clean_parts.append(clean_block)
        else:
            clean_parts.append(block.rstrip())

    clean_body = "\n\n---\n\n".join(clean_parts)
    history_body = "\n\n---\n\n".join(history_parts)
    return clean_body, history_body


def call_claude(client: anthropic.Anthropic, combined: str, verbose: bool) -> str:
    """Send all decisions to Claude for consolidation."""
    user_message = (
        "Här följer alla beslutsfiler från styrelsemöten, sorterade från äldst till nyast.\n\n"
        "---\n\n"
        f"{combined}\n\n"
        "---\n\n"
        "Sammanställ nu det gällande regelregistret enligt instruktionerna."
    )

    if verbose:
        print(f"  Sending {len(combined):,} chars to Claude...")

    for attempt in range(4):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_message}],
            )
            return response.content[0].text.strip()
        except anthropic.RateLimitError:
            wait = 2 ** attempt * 5
            if verbose:
                print(f"  Rate limited, waiting {wait}s...")
            time.sleep(wait)
        except anthropic.APIError as e:
            raise RuntimeError(f"Claude API error: {e}") from e

    raise RuntimeError("Claude API failed after 4 attempts")


def split_review_section(raw: str) -> tuple[str, str]:
    """
    Split Claude's response into (main_ruleset, needs_review).
    The review section starts at '## ⚠️ Behöver manuell granskning'.
    """
    marker = "## ⚠️ Behöver manuell granskning"
    if marker in raw:
        idx = raw.index(marker)
        return raw[:idx].strip(), raw[idx:].strip()
    return raw.strip(), ""


def write_ruleset(ruleset_body: str, output_path: Path) -> None:
    generated = datetime.now().isoformat(timespec="seconds")
    content = (
        f"# Makerspace — Aktuellt Regelsamling\n\n"
        f"**Senast uppdaterad:** {generated} (Step 3)\n\n"
        f"---\n\n"
        f"{ruleset_body}\n"
    )
    output_path.write_text(content, encoding="utf-8")


def write_review(review_body: str, output_path: Path) -> None:
    generated = datetime.now().isoformat(timespec="seconds")
    if review_body:
        content = f"{review_body}\n\n_Genererad: {generated}_\n"
    else:
        content = (
            f"# ⚠️ Behöver manuell granskning\n\n"
            f"_Inga konflikter identifierades._\n\n"
            f"_Genererad: {generated}_\n"
        )
    output_path.write_text(content, encoding="utf-8")


def write_history(history_body: str, output_path: Path) -> None:
    generated = datetime.now().isoformat(timespec="seconds")
    if history_body:
        content = (
            f"# Historik — Ersatta beslut\n\n"
            f"_Regler som har ersatts av senare beslut. Genererad: {generated}_\n\n"
            f"---\n\n"
            f"{history_body}\n"
        )
    else:
        content = (
            f"# Historik — Ersatta beslut\n\n"
            f"_Inga ersatta beslut hittades._\n\n"
            f"_Genererad: {generated}_\n"
        )
    output_path.write_text(content, encoding="utf-8")




def main() -> None:
    parser = argparse.ArgumentParser(description="Step 3: consolidate decisions into ruleset.")
    parser.add_argument("--force", action="store_true", help="Regenerate even if output exists.")
    parser.add_argument("--verbose", action="store_true", help="Print progress details.")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(exist_ok=True)

    if RULESET_FILE.exists() and not args.force:
        print(f"Ruleset already exists: {RULESET_FILE}")
        print("Use --force to regenerate.")
        return

    decision_files = get_decision_files(INPUT_DIR)
    if not decision_files:
        sys.exit(f"No decision files found in {INPUT_DIR}. Run step2_decisions.py first.")

    # Filter out files with no decisions
    non_empty = []
    skipped_empty = 0
    for f in decision_files:
        body = f.read_text(encoding="utf-8")
        if "---" in body:
            body = body.split("---", 1)[1].strip()
        if body and not body.startswith("_Inga bindande"):
            non_empty.append(f)
        else:
            skipped_empty += 1

    print(f"Found {len(decision_files)} decision files ({skipped_empty} empty, {len(non_empty)} with decisions).")

    # Build date→source map from ALL decision files (including empty ones)
    date_to_source = build_date_to_source_map(decision_files)

    combined = build_combined_input(non_empty)
    if args.verbose:
        print(f"Combined input: {len(combined):,} chars across {len(non_empty)} meetings.")

    client = get_client()

    print("Sending to Claude for consolidation...")
    raw = call_claude(client, combined, args.verbose)

    # Inject correct source filenames post-hoc (reliable; don't trust Claude to copy strings)
    raw = inject_source_filenames(raw, date_to_source)

    ruleset_body, review_body = split_review_section(raw)
    clean_ruleset, history_body = split_history(ruleset_body)

    write_ruleset(clean_ruleset, RULESET_FILE)
    write_history(history_body, HISTORY_FILE)
    write_review(review_body, REVIEW_FILE)

    rule_count = clean_ruleset.count("\n### Regel:")
    history_count = history_body.count("\n### ")
    conflict_count = review_body.count("\n### Konflikt:")
    print(f"\nDone.")
    print(f"  Regler:     {rule_count}  -> {RULESET_FILE}")
    print(f"  Historik:   {history_count}  -> {HISTORY_FILE}")
    print(f"  Konflikter: {conflict_count}  -> {REVIEW_FILE}")


if __name__ == "__main__":
    main()
