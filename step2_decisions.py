"""
Step 2 — Extract rule decisions from each meeting's extracted text.

Reads every file in 01_extracted/, sends the content to Claude, and asks it to
identify all binding rule decisions. Writes one structured Markdown file per
meeting to 02_decisions/.

Usage:
    python step2_decisions.py [--force] [--verbose] [--date YYYY-MM-DD]

Environment variable required:
    ANTHROPIC_API_KEY
"""

from __future__ import annotations

import argparse
import os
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
INPUT_DIR = ROOT / "01_extracted"
OUTPUT_DIR = ROOT / "02_decisions"
ERROR_LOG = OUTPUT_DIR / "_errors.md"

# ── Claude settings ───────────────────────────────────────────────────────────
MODEL = "claude-opus-4-5"
MAX_TOKENS = 4096
# Characters per chunk — Claude handles ~180k tokens but we keep chunks manageable
CHUNK_SIZE = 80_000

# ── prompt ────────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """\
Du är en assistent som hjälper till att dokumentera beslut från styrelseprotokoll \
för en ideell förening (ett makerspace).

Din uppgift är att läsa ett styrelseprotokoll och identifiera alla BINDANDE BESLUT \
som fattas. Ett bindande beslut är en regel, policy, avgift, riktlinje eller \
stadgeändring som styrelsen röstat för eller enats om och som gäller framöver.

Inkludera INTE:
- Åtgärdspunkter tilldelade till en specifik person (att-göra-uppgifter)
- Rapporter utan bindande resolution
- Diskussioner som inte leder till ett formellt beslut
- Administrativa godkännanden (justering av protokoll, firmatecknarlistor etc.)
- Val av mötesordförande/sekreterare/justerare för det enskilda mötet

Om du är osäker på om något är ett bindande beslut — inkludera det. Senare steg \
filtrerar vidare.

För varje beslut, skriv ett block med exakt följande format (håll dig till svenska):

## §<punkt> <rubrik>
**Kategori:** <en av: Avgifter | Medlemskap | Tillgång & Nycklar | Utrustning | Säkerhet | Lokalen | Styrning | Övrigt>
**Beslut:** <ett kort, fristående påstående om vad som beslutades>
**Ersätter:** <beskriv vilket tidigare beslut detta ersätter, eller skriv – om det är nytt>

Använd den faktiska §-numreringen från protokollet om den finns. Om protokollet \
saknar numrering, använd beskrivande rubriker (t.ex. §Avgifter).

Om mötet inte innehöll några bindande beslut alls, skriv exakt:
INGA BESLUT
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


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE) -> list[str]:
    """Split text into chunks at paragraph boundaries."""
    if len(text) <= chunk_size:
        return [text]
    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        if len(current) + len(paragraph) + 2 > chunk_size and current:
            chunks.append(current.strip())
            current = paragraph
        else:
            current += "\n\n" + paragraph
    if current.strip():
        chunks.append(current.strip())
    return chunks


def call_claude(client: anthropic.Anthropic, meeting_date: str, text: str, verbose: bool) -> str:
    """Send meeting text to Claude and return the decisions markdown."""
    chunks = chunk_text(text)
    results: list[str] = []

    for i, chunk in enumerate(chunks):
        if verbose and len(chunks) > 1:
            print(f"    Chunk {i+1}/{len(chunks)} ({len(chunk)} chars)...")

        user_message = (
            f"Här följer protokollet från styrelsemötet {meeting_date}:\n\n"
            f"---\n\n{chunk}\n\n---\n\n"
            f"Identifiera alla bindande beslut enligt instruktionerna."
        )
        if len(chunks) > 1 and i < len(chunks) - 1:
            user_message += (
                "\n\nOBS: Detta är del {i+1} av {len(chunks)} av protokollet. "
                "Lista besluten du hittar i denna del."
            )

        # Retry with exponential backoff on rate limit errors
        for attempt in range(4):
            try:
                response = client.messages.create(
                    model=MODEL,
                    max_tokens=MAX_TOKENS,
                    system=SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": user_message}],
                )
                results.append(response.content[0].text.strip())
                break
            except anthropic.RateLimitError:
                wait = 2 ** attempt * 5
                if verbose:
                    print(f"    Rate limited, waiting {wait}s...")
                time.sleep(wait)
            except anthropic.APIError as e:
                raise RuntimeError(f"Claude API error: {e}") from e

    return "\n\n".join(results)


def write_decisions(
    meeting_date: str,
    raw_response: str,
    source_file: Path,
    original_file: str,
    output_dir: Path,
    verbose: bool,
) -> None:
    out_path = output_dir / f"{meeting_date}.md"
    generated = datetime.now().date().isoformat()

    if raw_response.strip() == "INGA BESLUT":
        body = "_Inga bindande beslut identifierades i detta protokoll._"
    else:
        body = raw_response

    content = (
        f"# Beslut — Styrelsemöte {meeting_date}\n\n"
        f"**Källfil:** `{original_file}`  \n"
        f"**Extraherad från:** `{source_file.name}`  \n"
        f"**Genererad:** {generated} (Step 2)\n\n"
        f"---\n\n"
        f"{body}\n"
    )
    out_path.write_text(content, encoding="utf-8")
    if verbose:
        decisions = raw_response.count("\n## §")
        print(f"  [WRITE] {out_path.name} ({decisions} beslut)")


def append_error(log_path: Path, meeting_date: str, error: str) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    entry = f"- **{meeting_date}** ({timestamp}): {error}\n"
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)


def get_source_files(input_dir: Path) -> list[Path]:
    return sorted(
        p for p in input_dir.glob("*.md")
        if not p.name.startswith("_")
    )


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Step 2: extract rule decisions via Claude.")
    parser.add_argument("--force", action="store_true", help="Re-process even if output exists.")
    parser.add_argument("--verbose", action="store_true", help="Print progress details.")
    parser.add_argument("--date", metavar="YYYY-MM-DD", help="Process only this single meeting.")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(exist_ok=True)

    # Initialise error log
    if not ERROR_LOG.exists():
        ERROR_LOG.write_text(
            "# Step 2 — Error Log\n\n_Files that failed Claude processing._\n\n",
            encoding="utf-8",
        )

    client = get_client()

    source_files = get_source_files(INPUT_DIR)
    if args.date:
        source_files = [f for f in source_files if f.stem == args.date]
        if not source_files:
            sys.exit(f"No extracted file found for date: {args.date}")

    print(f"Processing {len(source_files)} meeting files...")

    processed = skipped = errors = 0
    for source_path in source_files:
        meeting_date = source_path.stem
        out_path = OUTPUT_DIR / f"{meeting_date}.md"

        if out_path.exists() and not args.force:
            if args.verbose:
                print(f"  [SKIP] {meeting_date} already processed")
            skipped += 1
            continue

        if args.verbose:
            print(f"  Processing {meeting_date}...")

        text = source_path.read_text(encoding="utf-8")

        # Extract original source filename from Step 1 header before stripping it
        original_file = meeting_date  # fallback
        for line in text.splitlines()[:6]:
            if line.startswith("**Källfil:**"):
                original_file = line.replace("**Källfil:**", "").strip().strip("`")
                break

        # Strip the Step 1 header so Claude only sees the raw meeting text
        if "---" in text:
            text = text.split("---", 1)[1].strip()

        if len(text) < 50:
            if args.verbose:
                print(f"  [SKIP] {meeting_date} — content too short (empty OCR?)")
            write_decisions(meeting_date, "INGA BESLUT", source_path, original_file, OUTPUT_DIR, args.verbose)
            skipped += 1
            continue

        try:
            raw = call_claude(client, meeting_date, text, args.verbose)
            write_decisions(meeting_date, raw, source_path, original_file, OUTPUT_DIR, args.verbose)
            processed += 1
        except Exception as exc:
            print(f"  [ERROR] {meeting_date}: {exc}")
            append_error(ERROR_LOG, meeting_date, str(exc))
            errors += 1

    print(f"\nDone. Processed: {processed}, Skipped: {skipped}, Errors: {errors}")
    if errors:
        print(f"Error details: {ERROR_LOG}")


if __name__ == "__main__":
    main()
