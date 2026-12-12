# Changelog

All notable changes to comorbidicare are listed here, newest first.
Versions follow [semantic versioning](https://semver.org/).

## 0.2.1 (2026-12-12)

### Added

- Warning when SNOMED CT codes in diagnoses, problems or `map_codes_to_comorbidities`
  input are stored as floats too long to be exact (over 2**53). This can
  happen with iCARE data model v2.0, which keeps real column types. The
  warning shows the SQL cast to text that fixes it.

### Docs

- Explain the iCARE v2.0 changes (true NULLs, typed columns) in
  "Prepare iCARE tables".

## 0.2.0 (2026-12-02)

Changes raised in feedback on the 2 December 2026 presentation.

**Results can change:** undated diagnoses are now dated with their spell's
discharge date by default, not its admission date. Pass
`date_fallback="admission"` to get the 0.1.0 behaviour.

### Added

- `spells_df` argument to `build_comorbidity_table`: dates of all of the
  patients' spells, used to date undated diagnoses from admissions outside
  the cohort (#6). Without it, those diagnoses are dropped and comorbidities
  are underestimated.
- The pipeline logs a warning with the number of diagnosis rows that have no
  usable date.
- `cutoff="admission_24h"`: count evidence dated before admission + 24 hours
  (#7).
- `date_fallback` argument (in the pipeline and `clean_diagnoses`): which
  spell date fills a missing diagnosis date (#8). With `cutoff="discharge"`,
  undated codes from the cohort spell itself are still counted.
- `build_comorbidity_features(include_same_spell=...)` and a `spell_identifier`
  column in mapped diagnoses evidence, to support the above.

### Changed

- Missing diagnosis dates are filled with the spell's **discharge** date by
  default (was admission), since ICD-10 codes are usually assigned at the end
  of the stay (#8). `spells_df` then needs `discharge_date`.
- `clean_diagnoses(spell_admission_dates_df=...)` is renamed to
  `spell_dates_df`, since it can now hold discharge dates.

## 0.1.0 (2026-11-06)

First release.

- Derive the 17 Charlson comorbidities for each admission from iCARE
  diagnoses (ICD-10, SNOMED CT), problems (SNOMED CT) and prescribing tables.
- Optional weighted CCI score (no age adjustment).
- Evidence cutoff before discharge (default) or before admission.
- `column_map` for input tables with non-standard column names.
