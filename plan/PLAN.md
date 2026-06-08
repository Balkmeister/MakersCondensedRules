# Makerspace Rulebook Generator — Overall Plan

## Purpose

We have years of board meeting minutes spread across many PDF and DOCX files. Decisions have been
revisited and revised over time. We need a single, up-to-date rulebook that reflects **only the
currently valid decisions**, with a traceable reference back to the exact meeting and agenda point
where each rule was last decided.

The rulebook should be bilingual (Swedish and English) since not all members speak Swedish.

---

## Pipeline Overview

```
Styrelsemöten/          (source: PDFs and DOCX files)
      │
      ▼  Step 1
01_extracted/           (plain text of each meeting, as Markdown, deduplicated by date)
      │
      ▼  Step 2
02_decisions/           (structured list of rule-decisions taken in each meeting)
      │
      ▼  Step 3
03_ruleset/             (consolidated, deduplicated, current-only ruleset as Markdown)
      │
      ▼  Step 4
04_output/              (final bilingual rulebook — Markdown + printable PDF)
```

Each step is a separate script so it can be re-run independently. If new meeting minutes are added,
you can re-run from Step 1 onwards to update the rulebook.

---

## Key Design Decisions

| Decision | Rationale |
|---|---|
| Four discrete steps | Each step can be inspected and corrected before proceeding. No black-box single run. |
| Deduplicate by date (Step 1) | Some meetings have duplicate files (e.g., different naming conventions, a Rev1 and a final). Same date = same content; keep one. |
| LLM for Steps 2 & 3 | Extracting semantic decisions from natural-language minutes requires understanding context. We use Anthropic Claude for this. |
| Latest-decision wins (Step 3) | When the same topic appears in multiple meetings, only the most recent decision is kept in the final ruleset. Superseded decisions are archived with a note. |
| Bilingual output (Step 4) | The rulebook is rendered in both Swedish and English. The Swedish version is authoritative; the English is a translation. |
| Markdown as primary format | Markdown is human-readable, version-controllable, and can be converted to PDF via tools like `pandoc`. |

---

## Steps at a Glance

| Step | Script | Input | Output |
|---|---|---|---|
| 1 | `step1_extract.py` | `Styrelsemöten/` | `01_extracted/YYYY-MM-DD.md` |
| 2 | `step2_decisions.py` | `01_extracted/` | `02_decisions/YYYY-MM-DD.md` |
| 3 | `step3_consolidate.py` | `02_decisions/` | `03_ruleset/ruleset.md` |
| 4 | `step4_render.py` | `03_ruleset/` | `04_output/rulebook_sv.md`, `rulebook_en.md`, `rulebook.pdf` |

See the individual step plan files for details:
- [Step 1 — Extract Text](step1_extract_text.md)
- [Step 2 — Extract Decisions](step2_extract_decisions.md)
- [Step 3 — Consolidate Rules](step3_consolidate_rules.md)
- [Step 4 — Render Document](step4_render_document.md)

---

## Dependencies

- Python 3.10+
- `pdfminer.six` — PDF text extraction
- `python-docx` — DOCX text extraction
- `anthropic` — Claude API client
- `pandoc` (system tool) — Markdown to PDF rendering

All Python dependencies are listed in `requirements.txt`.

---

## Running the Full Pipeline

```bash
python step1_extract.py
python step2_decisions.py
python step3_consolidate.py
python step4_render.py
```

Each script is safe to re-run. Existing output files are skipped unless `--force` is passed.
