# Step 3 — Consolidate into Current Ruleset

## Goal

Read all decision files from `02_decisions/` (sorted chronologically), merge them into a single
ruleset, and resolve conflicts so that **only the most recent decision on each topic is kept** as a
current rule. Write the result to `03_ruleset/ruleset.md`.

---

## Consolidation Logic

The Claude API is used to perform this step because identifying that two decisions concern the
"same topic" requires semantic understanding, not just keyword matching.

The model is given all decision files (sorted oldest-first) and asked to:

1. Group decisions by topic/subject matter across all meetings
2. For each group, identify which decision is the **currently valid** one (latest date wins)
3. Note any decisions that were **explicitly superseded** (e.g., "ändrar beslutet från 2023-01-19")
4. Flag any **contradictions** where the supersession is ambiguous — these are surfaced for human
   review rather than silently resolved

---

## Output Structure

The ruleset is organised into **categories**. Within each category, rules are listed with full
provenance. Superseded rules are listed in a separate "Historik" (History) section for traceability.

```markdown
# Makerspace — Aktuellt Regelsamling

**Senast uppdaterad:** YYYY-MM-DD (Step 3)

---

## Avgifter (Fees)

### Regel: Ordinarie medlemsavgift
**Beslut:** Medlemsavgiften är 500 kr/år.
**Källa:** Styrelsemöte 2024-12-17, §3
**Historik:**
- 2023-01-19, §2: Avgiften var 400 kr/år *(ersatt 2024-12-17)*

---

## Utrustning (Equipment)

### Regel: Laserskärare — uppsikt
**Beslut:** Det är inte tillåtet att lämna pågående jobb utan uppsikt vid laserskäraren.
**Källa:** Styrelsemöte 2023-08-22, §5
**Historik:** *(inga tidigare versioner)*

---

## ⚠️ Behöver manuell granskning

### Konflikt: Nyckelpolicy
Motstridiga beslut hittades — se nedan för detaljer:
- 2022-11-02, §4: ...
- 2024-04-28, §7: ...
```

---

## Categories

The following categories are used (in Swedish, with English translation):

| Swedish | English |
|---|---|
| Avgifter | Fees & Subscriptions |
| Medlemskap | Membership |
| Tillgång & Nycklar | Access & Keys |
| Utrustning | Equipment & Tools |
| Säkerhet | Safety |
| Lokalen | The Space / Premises |
| Styrning | Governance |
| Övrigt | Other |

---

## Human Review

Items flagged as conflicts are written to `03_ruleset/_needs_review.md`. The pipeline does not
block on these — the final ruleset is still generated, with the conflict items included under the
review section. A human must resolve them before the ruleset is considered final.

---

## Script: `step3_consolidate.py`

**Inputs:** `02_decisions/*.md` (all decision files)  
**Outputs:**
- `03_ruleset/ruleset.md` — the current ruleset
- `03_ruleset/_needs_review.md` — items needing human judgment

**Flags:**
- `--force` — regenerate even if output exists

**Environment variable required:** `ANTHROPIC_API_KEY`
