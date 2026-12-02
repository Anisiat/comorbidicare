---
hide:
  - toc
---

# Pipeline and cutoff

This page explains what happens inside `build_comorbidity_table()`, how missing
data is handled, and how to choose between an admission and a discharge cutoff.

## The four steps

```mermaid
%%{init: {"flowchart": {"rankSpacing": 25, "nodeSpacing": 15, "padding": 6}}}%%
flowchart LR
    subgraph ALL["<b>build_comorbidity_table()</b> runs all four steps"]
    direction LR
    subgraph S1["<b>Step 1</b> · standardise_columns"]
        c1["Cohort<br><small>admission +<br>discharge dates</small>"]
        d1["Diagnoses"]
        p1["Problems"]
        r1["Prescribing"]
    end

    subgraph S2["<b>Step 2</b> · clean_*"]
        d2["Diagnoses"]
        p2["Problems"]
        r2["Prescribing"]
    end

    subgraph S3["<b>Step 3</b> · map_codes_to_comorbidities"]
        e1["ICD-10"]
        e2["SNOMED CT"]
        e3["Problems"]
        e4["Prescribing"]
    end

    subgraph S4["<b>Step 4</b> · build_comorbidity_features"]
        long["Combined<br>evidence"]
        out["<b>Feature<br>table</b>"]
    end
    end

    d1 --> d2
    p1 --> p2
    r1 --> r2
    c1 -. "admission date" .-> d2
    d2 --> e1 & e2
    p2 --> e3
    r2 --> e4
    e1 & e2 & e3 & e4 --> long
    long --> out
    c1 -. "cutoff date" .-> out

    classDef standardise fill:#e0e7ff,stroke:#4338ca,color:#111827
    classDef clean fill:#dcfce7,stroke:#15803d,color:#111827
    classDef map fill:#fef3c7,stroke:#b45309,color:#111827
    classDef build fill:#fce7f3,stroke:#be185d,color:#111827

    class c1,d1,p1,r1 standardise
    class d2,p2,r2 clean
    class e1,e2,e3,e4 map
    class long,out build

    style ALL fill:transparent,stroke:#6b7280,stroke-width:2px,stroke-dasharray:6 4
    style S1 fill:#eef2ff,stroke:#4338ca,color:#111827
    style S2 fill:#f0fdf4,stroke:#15803d,color:#111827
    style S3 fill:#fffbeb,stroke:#b45309,color:#111827
    style S4 fill:#fdf2f8,stroke:#be185d,color:#111827
```

Every mapped evidence table has **the same five columns** (output of map_codes_to_comorbidities), whatever table it
came from:

| Column | Contains |
|---|---|
| `subject` | The patient |
| `comorbidity_code_value` | The code or medicine name that was looked up |
| `comorbidity_code_source` | Which table it came from, e.g. `diagnoses` |
| `comorbidity` | The Charlson condition, or empty if the code isn't on the list |
| `comorbidity_date` | The date of the evidence |

!!! tip "Stack all evidence tables"
      Because the column names  match, the tables can simply be stacked into one long
      table. Feature building does this for you: you pass the evidence tables as a
      list. The combined table is used internally and is not returned.

In steps:

1. **Standardise columns.** Each input table's columns are renamed to the
   package's canonical names, using `column_map` if you gave one. From here
   on, every step uses the same names, whatever your data called them.
2. **Clean.** Each table is cleaned on its own: codes are tidied, identifiers
   turned into text and dates parsed. Diagnoses with no date get a fallback
   date (see [Missing diagnosis dates](#missing-diagnosis-dates)).
3. **Map.** Each code column is mapped to Charlson conditions, giving one
   **evidence table** per source. Every evidence table has the same columns,
   so they can be combined: patient, condition, code, source and date.
4. **Build features.** Evidence from all sources is combined. For each spell
   in the cohort, a condition is flagged `1` if any evidence for that patient
   is dated before the spell's cutoff. Spells with no evidence get all `0`s.
   The score is calculated last.

Your input tables are never changed; each step works on a copy.

## Missing data

iCARE extracts are often incomplete. Diagnosis dates and SNOMED CT diagnosis
codes are often missing, while ICD-10 codes, problem-list dates and
prescribing dates are usually present. The package is designed to use what is
there:

- Any one evidence table is enough to run.
- Diagnoses need ICD-10 **or** SNOMED CT codes, not both.
- Evidence from each source is kept separately until the last step, so a gap
  in one table doesn't affect the others.

### Missing diagnosis dates

A diagnosis with no date can't be compared to a cutoff. When the diagnoses
table includes `spell_identifier`, a missing date is replaced with a date of
**that diagnosis's spell**: by default its discharge date, or its admission
date with `date_fallback="admission"`. The spell dates come from `spells_df`
if you pass it, otherwise from the cohort.

Which date to use:

- `"discharge"` (default): ICD-10 codes are usually assigned by clinical
  coders at the end of the stay, so this is closer to when the code was
  recorded. It is the more cautious choice for earlier spells: a code only
  counts once the spell it was recorded in has ended.
- `"admission"`: the earliest the condition could have been known in that
  stay. This was the behaviour before version 0.2.0.

Without `spell_identifier`, or if the spell isn't in `spells_df` (or the
cohort), diagnoses without a date are left out. The pipeline logs a warning
with the number of diagnosis rows that had no usable date.

!!! warning "Pass dates for all of your patients' spells"
    If your cohort holds only some of each patient's spells and you don't
    pass `spells_df`, undated diagnoses from their other admissions are
    dropped, and comorbidities are underestimated. Pull spell IDs, admission
    and discharge dates for **all** of your patients' spells and pass them as
    `spells_df`; see [Prepare iCARE tables](../how-to/prepare-icare-tables.md).

## Choosing a cutoff

Evidence only counts if it is dated **strictly before** the cutoff. Evidence
on the cutoff date itself is excluded.

| `cutoff` | Evidence counted | Gains | Loses |
|---|---|---|---|
| `"discharge"` (default) | Before discharge, including during the stay | Long-standing conditions first coded during this admission | May include conditions that started during the stay |
| `"admission_24h"` | Before admission + 24 hours | Conditions recorded early in the stay, most likely pre-existing | Long-standing conditions first coded later in the stay; may include a little of what started in the first day |
| `"admission"` | Before admission only | Only what was known when the patient arrived | Long-standing conditions first coded during this admission |

`"admission_24h"` is a middle ground. It mostly matters for timed evidence
(prescriptions, problems, dated diagnoses): medicines charted on the first
day, for example, usually reflect conditions the patient arrived with. If the
admission date has no time, admission + 24 hours means "on or before the
admission day".

!!! warning "Use an admission cutoff for prediction models"
    If the comorbidities are features in a model that predicts an outcome of
    the admission, codes recorded during the stay can carry information about
    that outcome. This is called **leakage**, and it makes a model look better
    than it will be in practice. An admission cutoff avoids it.

Use the default discharge cutoff when you want the fullest description of a
patient's comorbidities, for example to describe a cohort or adjust for
comorbidity burden.

Whichever you choose, report it in your methods.

### How the cutoff interacts with the date fallback

Undated diagnoses from the **current** spell are given one of its own dates:

| `date_fallback` | `"admission"` cutoff | `"admission_24h"` cutoff | `"discharge"` cutoff |
|---|---|---|---|
| `"discharge"` (default) | Excluded | Excluded, unless the stay is under 24 hours | Counted (see below) |
| `"admission"` | Excluded (dated on the cutoff) | Counted | Counted |

With a discharge fallback and the discharge cutoff, these codes would fall
exactly on the cutoff and be excluded. Because they belong to the spell being
scored, they are counted anyway.

!!! note "Admission fallback with the 24-hour cutoff"
    With `date_fallback="admission"`, every undated code from the current
    spell is dated on the admission day, so `"admission_24h"` counts all of
    them, just like `"discharge"`. Keep the default discharge fallback if you
    want the 24-hour cutoff to leave out diagnoses coded during the stay.

Undated diagnoses from **earlier** spells get that spell's admission or
discharge date, so they count with any cutoff as long as that spell ended (or,
with the admission fallback, began) before the cutoff.

## Dates and identifiers

- **Dates** are read one by one, so mixed formats in the same column work.
  Dates with a timezone are converted to UTC. Dates without one are treated
  as UTC. If your dates are local clock times and the offset matters, add the
  timezone before passing them in.
- **Patient and spell identifiers** are turned into text, so `123` and `"123"`
  are the same patient. Leading zeros in text identifiers are kept.
- **SNOMED CT codes** stored as decimals, such as `95443002.0`, are tidied so
  they still match. Long codes that were stored as numbers may already have
  lost digits, which can't be recovered. Read them as text from the start
  (see [Prepare iCARE tables](../how-to/prepare-icare-tables.md)).
