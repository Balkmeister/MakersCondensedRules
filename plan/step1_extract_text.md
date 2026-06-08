# Step 1 — Extract Text from Source Files

## Goal

Read every meeting minutes file from `Styrelsemöten/`, convert its content to clean plain Markdown
text, and write one `.md` file per unique meeting date to `01_extracted/`.

---

## Deduplication Logic

Several meetings have multiple files with the same date (e.g., a `.docx` draft and a final `.pdf`,
or a `_Rev1` and a plain version). The assumption is:

> **Two files with the same date have the same content and can be safely deduplicated.**

Priority order when multiple files share a date (highest = preferred):
1. `.pdf` without "Rev" or "(1)" in the name (assumed final)
2. `.docx`
3. Any remaining file

Only **one** file per date is processed. The others are logged but skipped.

---

## Date Parsing

The date of a meeting is determined using a **two-source strategy**:

### Primary source: document content

The extracted text of each file is searched for a date written inside the document itself
(e.g., "Datum: 2024-12-17", "Möte den 17 december 2024", or a date on the first page/heading).
This is the most reliable source because it is the date the secretary recorded in the minutes.

Patterns searched (Swedish month names are normalised to ISO dates):

| Document text example | Parsed date |
|---|---|
| `Datum: 2024-12-17` | 2024-12-17 |
| `Datum: 17/12/2024` | 2024-12-17 |
| `17 december 2024` | 2024-12-17 |
| `17e december 2024` | 2024-12-17 |
| `2024-12-17` (anywhere near top) | 2024-12-17 |

### Fallback source: filename

If no date can be found in the document text, the filename is parsed using regex patterns:

| Example filename | Parsed date |
|---|---|
| `2023-10-11_Styrelsemöte.pdf` | 2023-10-11 |
| `241217.pdf` | 2024-12-17 |
| `Styrelsemöte 20250512.docx` | 2025-05-12 |
| `Styrelsemote_19_januari_2023.docx` | 2023-01-19 |
| `MoV_Styrelsemote_2_11_22.docx` | 2022-11-02 |
| `Makers_-_Mote_23e_februari.docx` | (month name parsed) |
| `möte_20210304.pdf` | 2021-03-04 |

### Conflict logging

If the date found in the document content differs from the date parsed from the filename, both
dates are logged to `01_extracted/_dedup_log.md` and the **content date is used** (it is
authoritative). This helps catch misfiled documents.

Files where no date can be found from either source are logged as warnings and skipped.

---

## Text Extraction

| Format | Library | Notes |
|---|---|---|
| `.pdf` | `pdfminer.six` | Layout-aware extraction; preserves paragraph flow |
| `.docx` | `python-docx` | Paragraph and table text extracted in reading order |

The extracted text is lightly cleaned:
- Multiple consecutive blank lines collapsed to one
- Page headers/footers (repeated strings like page numbers) stripped if detectable
- Text is **not** modified in any other way — no translation, no summarisation at this step

---

## Output Format

Each output file is named `YYYY-MM-DD.md` and has a short front-matter header:

```markdown
# Styrelsemöte YYYY-MM-DD

**Källfil:** `original_filename.pdf`
**Extraherad:** YYYY-MM-DD (Step 1)

---

<raw extracted text>
```

---

## Script: `step1_extract.py`

**Inputs:** `Styrelsemöten/` directory  
**Outputs:** `01_extracted/YYYY-MM-DD.md` for each unique meeting date  
**Flags:**
- `--force` — re-extract even if the output file already exists
- `--verbose` — print each file being processed

**Side-effects:** Writes a deduplication log to `01_extracted/_dedup_log.md` listing which source
files were skipped and why.
