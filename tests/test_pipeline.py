from copy import deepcopy
import inspect

import pandas as pd
import pytest

from comorbidicare.pipeline import build_comorbidity_table

def test_requires_at_least_one_evidence_table():
    cohort_df = pd.DataFrame({
        'subject_id': [1, 2],
        'spell_id': [101, 102],
        'cutoff_date': ['2023-01-01', '2023-01-02']
    })

    with pytest.raises(ValueError, match="At least one comorbidity evidence table is required."):
        build_comorbidity_table(
            cohort_df=cohort_df,
            diagnoses_df=None,
            prescriptions_df=None,
            problems_df=None,
        )

@pytest.mark.parametrize(
    "invalid_cohort_df",
    [
        pd.DataFrame(),  # Empty DataFrame
        pd.DataFrame({'subject_id': [1, 2]}),  # Missing required columns
        pd.DataFrame({'spell_id': [101, 102]}),  # Missing required columns
        pd.DataFrame({'cutoff_date': ['2023-01-01', '2023-01-02']}),
        None  # Missing required columns
    ]
)
def test_requires_cohort_and_complete_cols(invalid_cohort_df, raw_problems_df):
    with pytest.raises(ValueError):
        build_comorbidity_table(
            cohort_df=invalid_cohort_df,
            problems_df=raw_problems_df,
        )

def test_returns_one_row_per_subject_and_spell(cohort_df):

    diagnoses_df = pd.DataFrame({
        'subject': [1, 2],
        'spell_identifier': [101, 102],
        'diagnosis_code_icd': ['A', 'B'],
        'diagnosis_date': ['2022-12-31', '2023-01-01']
    })

    result_df = build_comorbidity_table(
        cohort_df=cohort_df,
        diagnoses_df=diagnoses_df,
        prescriptions_df=None,
        problems_df=None,
    )

    assert result_df.shape[0] == cohort_df.shape[0]


def test_default_pipeline_integrates_all_sources(
    cohort_df, raw_diagnoses_df, raw_prescriptions_df, raw_problems_df,
):
    result = build_comorbidity_table(
        cohort_df, raw_diagnoses_df, raw_prescriptions_df, raw_problems_df, cci_score=True,
    ).set_index("subject")
    assert result.loc["s1", "myocardial_infarction"] == 1
    assert result.loc["s1", "peripheral_vascular_disease"] == 1
    assert result.loc["s1", "chronic_pulmonary_disease"] == 1
    assert result.loc["s1", "cci_score"] == 3
    assert result.loc["s2", "cci_score"] == 0


def test_partial_overrides_across_all_tables(
    cohort_df, raw_diagnoses_df, raw_prescriptions_df, raw_problems_df,
):
    tables = {
        "cohort": cohort_df,
        "diagnoses": raw_diagnoses_df,
        "prescriptions": raw_prescriptions_df,
        "problems": raw_problems_df,
    }
    mapping = {
        "cohort": {"subject": "patient", "spell_identifier": "visit"},
        "diagnoses": {"subject": "person", "diagnosis_code_icd": "icd10", "spell_identifier": "encounter"},
        "prescriptions": {"subject": "patient_id", "medication_name_short": "drug"},
        "problems": {"problem_dt_tm": "recorded_at"},
    }
    renamed = {
        name: df.rename(columns={col: mapping[name].get(col.lower(), col) for col in df.columns})
        for name, df in tables.items()
    }
    originals = {name: df.copy(deep=True) for name, df in renamed.items()}
    original_mapping = deepcopy(mapping)
    expected = build_comorbidity_table(*tables.values(), cci_score=True)
    actual = build_comorbidity_table(*renamed.values(), column_map=mapping, cci_score=True)
    pd.testing.assert_frame_equal(actual, expected)
    assert mapping == original_mapping
    for name in renamed:
        pd.testing.assert_frame_equal(renamed[name], originals[name])


@pytest.mark.parametrize("code_col, code, condition", [
    ("diagnosis_code_icd", "I21.0", "myocardial_infarction"),
    ("diagnosis_code_snomed", "95443002", "peripheral_vascular_disease"),
])
def test_single_diagnosis_code_system_and_admission_fallback(cohort_df, code_col, code, condition):
    diagnoses = pd.DataFrame({"subject": ["s1"], "spell_identifier": ["A1"], code_col: [code]})
    result = build_comorbidity_table(cohort_df, diagnoses_df=diagnoses).set_index("subject")
    assert result.loc["s1", condition] == 1


def test_pipeline_has_only_one_column_configuration_api():
    assert list(inspect.signature(build_comorbidity_table).parameters) == [
        "cohort_df", "diagnoses_df", "prescriptions_df", "problems_df",
        "cci_score", "column_map", "cutoff", "spells_df", "date_fallback",
    ]


def test_schema_errors_precede_cleaning(cohort_df, raw_problems_df, monkeypatch):
    def unexpected_cleaning(*args, **kwargs):
        pytest.fail("Cleaning must not start before schema validation finishes")

    monkeypatch.setattr("comorbidicare.pipeline.clean_problems", unexpected_cleaning)
    with pytest.raises(ValueError, match="problems.*problem_code.*column_map"):
        build_comorbidity_table(cohort_df, problems_df=raw_problems_df.drop(columns="PROBLEM_CODE"))


def test_dated_diagnoses_without_spell_column(cohort_df, raw_diagnoses_df):
    result = build_comorbidity_table(
        cohort_df, raw_diagnoses_df.drop(columns="SPELL_IDENTIFIER"),
    ).set_index("subject")
    assert result.loc["s1", "myocardial_infarction"] == 1


def test_missing_cohort_column_is_reported_early(cohort_df, raw_problems_df):
    with pytest.raises(ValueError, match="cohort.*subject.*column_map"):
        build_comorbidity_table(cohort_df.drop(columns="subject"), problems_df=raw_problems_df)


@pytest.mark.parametrize("cutoff, expected", [("admission", 0), ("discharge", 1)])
def test_cutoff_switch_with_renamed_dates(cohort_df, cutoff, expected):
    cohort = cohort_df.rename(columns={"admission_date": "start", "discharge_date": "end"})
    problems = pd.DataFrame({
        "subject": ["s1"], "problem_code": ["95443002"],
        "problem_dt_tm": ["2025-06-02"],
    })
    result = build_comorbidity_table(
        cohort, problems_df=problems, cutoff=cutoff, cci_score=True,
        column_map={"cohort": {"admission_date": "start", "discharge_date": "end"}},
    ).set_index("subject")
    assert result.loc["s1", "peripheral_vascular_disease"] == expected
    assert result.loc["s1", "cci_score"] == expected


def test_invalid_cutoff_rejected(cohort_df, raw_problems_df):
    with pytest.raises(ValueError, match="cutoff must be"):
        build_comorbidity_table(cohort_df, problems_df=raw_problems_df, cutoff="other")


def test_admission_fallback_uses_each_spells_own_admission_date():
    cohort = pd.DataFrame({
        "subject": ["s1", "s1"],
        "spell_identifier": ["A1", "A2"],
        "admission_date": ["2025-01-01", "2025-06-01"],
        "discharge_date": ["2025-01-10", "2025-06-10"],
    })
    diagnoses = pd.DataFrame({
        "subject": ["s1", "s1"],
        "spell_identifier": ["A1", "A2"],
        "diagnosis_code_icd": ["I21", "I21"],
        "diagnosis_date": [None, None],
    })
    result = build_comorbidity_table(cohort, diagnoses_df=diagnoses).set_index("spell_identifier")
    assert result.loc["A1", "myocardial_infarction"] == 1
    assert result.loc["A2", "myocardial_infarction"] == 1


def test_pipeline_admission_fallback_overrides_diagnoses_own_admission_date():
    cohort = pd.DataFrame({
        "subject": ["s1"],
        "spell_identifier": ["A1"],
        "admission_date": ["2025-01-01"],
        "discharge_date": ["2025-01-10"],
    })
    diagnoses = pd.DataFrame({
        "subject": ["s1"],
        "spell_identifier": ["A1"],
        "diagnosis_code_icd": ["I21"],
        "diagnosis_date": [None],
        "admission_date": ["1999-01-01"],  # stale value on the diagnoses table itself
    })
    result = build_comorbidity_table(cohort, diagnoses_df=diagnoses, cutoff="admission")
    # The cohort's admission date (2025-01-01) is used and falls exactly on the
    # cutoff, so it's excluded. If the diagnoses table's own stale 1999 date
    # had been used instead, it would have been well before the cutoff and counted.
    assert result.loc[0, "myocardial_infarction"] == 0


def test_admission_cutoff_excludes_fallback_evidence_on_admission_date():
    cohort = pd.DataFrame({
        "subject": ["s1"],
        "spell_identifier": ["A1"],
        "admission_date": ["2025-01-01"],
        "discharge_date": ["2025-01-10"],
    })
    diagnoses = pd.DataFrame({
        "subject": ["s1"],
        "spell_identifier": ["A1"],
        "diagnosis_code_icd": ["I21"],
        "diagnosis_date": [None],
    })
    admission_result = build_comorbidity_table(cohort, diagnoses_df=diagnoses, cutoff="admission")
    discharge_result = build_comorbidity_table(cohort, diagnoses_df=diagnoses, cutoff="discharge")
    assert admission_result.loc[0, "myocardial_infarction"] == 0
    assert discharge_result.loc[0, "myocardial_infarction"] == 1


def test_missing_spell_identifier_disables_admission_fallback(cohort_df):
    diagnoses = pd.DataFrame({
        "subject": ["s1"],
        "diagnosis_code_icd": ["I21"],
        "diagnosis_date": [None],
    })
    result = build_comorbidity_table(cohort_df, diagnoses_df=diagnoses).set_index("subject")
    assert result.loc["s1", "myocardial_infarction"] == 0


def test_duplicate_diagnoses_of_same_comorbidity_collapse_to_single_flag_per_spell():
    cohort = pd.DataFrame({
        "subject": ["s1", "s1"],
        "spell_identifier": ["A1", "A2"],
        "admission_date": ["2025-01-01", "2025-06-01"],
        "discharge_date": ["2025-01-10", "2025-06-10"],
    })
    diagnoses = pd.DataFrame({
        "subject": ["s1", "s1", "s1"],
        "spell_identifier": ["A1", "A1", "A2"],
        # Two distinct codes for spell A1 both map to myocardial_infarction.
        "diagnosis_code_icd": ["I21.0", "I21.1", "I21.9"],
        "diagnosis_date": ["2024-12-01", "2024-12-15", "2025-05-01"],
    })
    result = build_comorbidity_table(cohort, diagnoses_df=diagnoses, cci_score=True).set_index("spell_identifier")
    assert result.loc["A1", "myocardial_infarction"] == 1
    assert result.loc["A1", "cci_score"] == 1
    assert result.loc["A2", "myocardial_infarction"] == 1
    assert result.loc["A2", "cci_score"] == 1


# --- date_fallback="discharge" (issue #8) -----------------------------------

def _two_spell_history():
    """Cohort spell B (June); earlier spell A (Jan) is outside the cohort."""
    cohort = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["B"],
        "admission_date": ["2025-06-01"], "discharge_date": ["2025-06-10"],
    })
    spells = pd.DataFrame({
        "subject": ["s1", "s1"], "spell_identifier": ["A", "B"],
        "admission_date": ["2025-01-01", "2025-06-01"],
        "discharge_date": ["2025-01-10", "2025-06-10"],
    })
    return cohort, spells


def test_discharge_fallback_dates_previous_spell_codes_at_its_discharge():
    cohort, spells = _two_spell_history()
    # Readmitted on the earlier spell's discharge day: the code is not yet
    # "before" this admission with a discharge fallback, but is with admission.
    cohort["admission_date"] = ["2025-01-10"]
    spells.loc[1, "admission_date"] = "2025-01-10"
    diagnoses = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["A"],
        "diagnosis_code_icd": ["I21"], "diagnosis_date": [None],
    })
    kwargs = dict(diagnoses_df=diagnoses, spells_df=spells, cutoff="admission")
    assert build_comorbidity_table(
        cohort, date_fallback="admission", **kwargs,
    ).loc[0, "myocardial_infarction"] == 1
    # Default is the discharge fallback.
    assert build_comorbidity_table(cohort, **kwargs).loc[0, "myocardial_infarction"] == 0


@pytest.mark.parametrize("cutoff, expected", [
    ("admission", 0), ("admission_24h", 0), ("discharge", 1),
])
def test_discharge_fallback_counts_own_spell_codes_only_at_discharge_cutoff(cutoff, expected):
    cohort, spells = _two_spell_history()
    diagnoses = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["B"],
        "diagnosis_code_icd": ["I21"], "diagnosis_date": [None],
    })
    result = build_comorbidity_table(
        cohort, diagnoses_df=diagnoses, spells_df=spells,
        cutoff=cutoff, date_fallback="discharge",
    )
    assert result.loc[0, "myocardial_infarction"] == expected


def test_discharge_fallback_does_not_count_later_spells():
    cohort, spells = _two_spell_history()
    cohort = spells.iloc[[0]].copy()  # score the January spell
    diagnoses = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["B"],  # coded in June
        "diagnosis_code_icd": ["I21"], "diagnosis_date": [None],
    })
    result = build_comorbidity_table(
        cohort, diagnoses_df=diagnoses, spells_df=spells, date_fallback="discharge",
    )
    assert result.loc[0, "myocardial_infarction"] == 0


def test_invalid_date_fallback_rejected(cohort_df, raw_problems_df):
    with pytest.raises(ValueError, match="date_fallback must be"):
        build_comorbidity_table(cohort_df, problems_df=raw_problems_df, date_fallback="other")


# --- cutoff="admission_24h" (issue #7) --------------------------------------

@pytest.mark.parametrize("evidence_time, cutoff, expected", [
    ("2025-06-01 20:00", "admission", 0),
    ("2025-06-01 20:00", "admission_24h", 1),
    ("2025-06-02 07:00", "admission_24h", 1),
    ("2025-06-02 09:00", "admission_24h", 0),
    ("2025-06-02 09:00", "discharge", 1),
])
def test_admission_24h_cutoff(evidence_time, cutoff, expected):
    cohort = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["A1"],
        "admission_date": ["2025-06-01 08:00"], "discharge_date": ["2025-06-10"],
    })
    prescriptions = pd.DataFrame({
        "subject": ["s1"], "medication_name_short": ["aclidinium"],
        "order_dt_tm": [evidence_time],
    })
    result = build_comorbidity_table(cohort, prescriptions_df=prescriptions, cutoff=cutoff)
    assert result.loc[0, "chronic_pulmonary_disease"] == expected


# --- spells_df: dates for all of the patients' spells (issue #6) -----------
def _cohort_with_earlier_noncohort_spell():
    cohort = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["ELECTIVE"],
        "admission_date": ["2025-06-01"], "discharge_date": ["2025-06-05"],
    })
    # An earlier emergency spell that is not in the cohort.
    all_spells = pd.DataFrame({
        "subject": ["s1", "s1"], "spell_identifier": ["EMERGENCY", "ELECTIVE"],
        "admission_date": ["2024-01-10", "2025-06-01"],
        "discharge_date": ["2024-01-15", "2025-06-05"],
    })
    diagnoses = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["EMERGENCY"],
        "diagnosis_code_icd": ["I21"], "diagnosis_date": [None],
    })
    return cohort, all_spells, diagnoses


def test_undated_diagnosis_from_noncohort_spell_is_dated_with_spells_df():
    cohort, all_spells, diagnoses = _cohort_with_earlier_noncohort_spell()
    without = build_comorbidity_table(cohort, diagnoses_df=diagnoses, cutoff="admission")
    with_spells = build_comorbidity_table(
        cohort, diagnoses_df=diagnoses, cutoff="admission", spells_df=all_spells,
    )
    assert without.loc[0, "myocardial_infarction"] == 0
    assert with_spells.loc[0, "myocardial_infarction"] == 1
    # Output still has one row per cohort spell, not per spell in spells_df.
    assert with_spells["spell_identifier"].tolist() == ["ELECTIVE"]


def test_spells_df_accepts_column_map():
    cohort, all_spells, diagnoses = _cohort_with_earlier_noncohort_spell()
    renamed = all_spells.rename(columns={"spell_identifier": "spell_id"})
    result = build_comorbidity_table(
        cohort, diagnoses_df=diagnoses, cutoff="admission", spells_df=renamed,
        column_map={"spells": {"spell_identifier": "spell_id"}},
    )
    assert result.loc[0, "myocardial_infarction"] == 1


def test_undated_diagnoses_are_reported(caplog):
    cohort, all_spells, diagnoses = _cohort_with_earlier_noncohort_spell()
    with caplog.at_level("WARNING", logger="comorbidicare.pipeline"):
        build_comorbidity_table(cohort, diagnoses_df=diagnoses)
    assert "1 of 1 diagnosis rows" in caplog.text
    assert "spells_df" in caplog.text
    caplog.clear()
    with caplog.at_level("WARNING", logger="comorbidicare.pipeline"):
        build_comorbidity_table(cohort, diagnoses_df=diagnoses, spells_df=all_spells)
    assert "no usable date" not in caplog.text


def test_spells_df_must_have_the_fallback_date_column():
    cohort, spells = _two_spell_history()
    diagnoses = pd.DataFrame({
        "subject": ["s1"], "spell_identifier": ["A"], "diagnosis_code_icd": ["I21"],
    })
    with pytest.raises(ValueError, match="spells_df needs a discharge_date"):
        build_comorbidity_table(
            cohort, diagnoses_df=diagnoses, spells_df=spells.drop(columns="discharge_date"),
        )
    # With the admission fallback, admission dates are enough.
    build_comorbidity_table(
        cohort, diagnoses_df=diagnoses, date_fallback="admission",
        spells_df=spells.drop(columns="discharge_date"),
    )
