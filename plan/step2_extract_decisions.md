# Step 2 — Extract Decisions from Each Meeting

## Goal

For each extracted meeting file in `01_extracted/`, use the Claude API to identify all **rule
decisions** that were made in that meeting and write them to a structured Markdown file in
`02_decisions/`.

A "rule decision" is any resolution, policy, or standing rule that the board voted on or agreed to
— not administrative items like booking a venue or sending an email.

---

## What Counts as a Rule Decision

The LLM is prompted to identify statements of the form:
- "The board decided that…"
- "It was resolved that…"
- "Policy X shall be…"
- "Members are required to / are allowed to / are not allowed to…"
- "The fee for X is set to…"
- Any change to a previously existing rule

Items that are **not** extracted as rules:
- Action items assigned to a specific person (to-do tasks)
- Reports with no binding resolution
- Discussions without a conclusion
- Administrative approvals (approving minutes, signing authority lists)

---

## LLM Prompt Strategy

Each meeting file is sent to Claude with a system prompt that instructs it to:

1. Read the meeting minutes carefully
2. Identify each rule decision, including the agenda point number/title it appears under
3. Express each decision as a short, standalone rule statement in **Swedish** (the source language)
4. Tag each rule with a **topic category** (e.g., Membership, Fees, Equipment, Safety, Access, Governance)
5. Note whether the decision **explicitly supersedes** a previous rule

The prompt explicitly asks the model to be conservative — when in doubt, include the item and let
Step 3 decide.

---

## Output Format

Each output file is named `YYYY-MM-DD.md` and structured as:

```markdown
# Beslut — Styrelsemöte YYYY-MM-DD

## §3 Medlemsavgifter
**Kategori:** Avgifter
**Beslut:** Medlemsavgiften för 2024 fastställs till 500 kr/år.
**Ersätter:** –

## §5 Verkstadsregler
**Kategori:** Utrustning
**Beslut:** Det är inte tillåtet att lämna pågående jobb utan uppsikt vid laserskäraren.
**Ersätter:** –
```

Each `§` section corresponds to one decision. If multiple decisions came from the same agenda point
they each get their own block but share the same `§` reference.

---

## Error Handling

- If the Claude API call fails, the file is skipped and logged to `02_decisions/_errors.md`
- If the model returns no decisions for a file, an empty decisions file is written with a note
- Token limits: very long meeting files are chunked before sending; results are merged

---

## Script: `step2_decisions.py`

**Inputs:** `01_extracted/YYYY-MM-DD.md`  
**Outputs:** `02_decisions/YYYY-MM-DD.md`  
**Flags:**
- `--force` — re-process even if output already exists
- `--date YYYY-MM-DD` — process only a single meeting (useful for testing)
- `--verbose` — print API responses

**Environment variable required:** `ANTHROPIC_API_KEY`
