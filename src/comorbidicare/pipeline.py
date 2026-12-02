import logging
from typing import Literal

import pandas as pd

from .cleaning.clean_diagnoses import clean_diagnoses
from .cleaning.clean_prescriptions import clean_prescriptions
from .cleaning.clean_problems import clean_problems
from .mapping.map_code_to_comorbidity import map_codes_to_comorbidities
from .cleaning._utils import _parse_dates
from .features import build_comorbidity_features
from .schema import standardise_columns

logger = logging.getLogger(__name__)


def _warn_undated_diagnoses(clean_diagnoses_df: pd.DataFrame, all_spells: bool) -> None:
    """Log a warning when diagnoses are dropped because they have no usable date."""
    n_undated = int(clean_diagnoses_df["comorbidity_date"].isna().sum())
    if n_undated == 0:
        return
    share = n_undated / len(clean_diagnoses_df)
    hint = "" if all_spells else (
        " Pass spells_df with all of the patients' spells to date diagnoses "
        "from admissions outside the cohort."
    )
    logger.warning(
        "%d of %d diagnosis rows (%.0f%%) have no usable date and are ignored.%s",
        n_undated, len(clean_diagnoses_df), 100 * share, hint,
    )

def build_comorbidity_table(
    cohort_df: pd.DataFrame,
    diagnoses_df: pd.DataFrame | None = None,
    prescriptions_df: pd.DataFrame | None = None,
    problems_df: pd.DataFrame | None = None,
    cci_score: bool = False,
    column_map: dict | None = None,
    cutoff: Literal["admission", "admission_24h", "discharge"] = "discharge",
    spells_df: pd.DataFrame | None = None,
    date_fallback: Literal["admission", "discharge"] = "discharge",
) -> pd.DataFrame:
    """Build spell-level comorbidity flags and optional CCI scores from raw tables.

    Parameters
    ----------
    cohort_df : pd.DataFrame
        Cohort with subject, spell_identifier, admission_date and discharge_date.
    diagnoses_df, prescriptions_df, problems_df : pd.DataFrame, optional
        Raw iCARE evidence. At least one non-empty source is required.
        Diagnoses require subject and at least one of diagnosis_code_icd or
        diagnosis_code_snomed. Optional spell_identifier enables admission-date
        fallback when diagnosis dates are missing.
    cci_score : bool, default=False
        Include the weighted CCI score.
    column_map : dict, optional
        Partial mappings keyed by cohort, diagnoses, prescriptions or problems,
        then canonical name -> input name. Unspecified fields use iCARE defaults.
        See comorbidicare.schema.DEFAULT_COLUMN_MAP for supported fields.
        Input DataFrames are copied; column names are stripped and lowercased.

    cutoff : {"admission", "admission_24h", "discharge"}, default="discharge"
        Evidence must be dated strictly before the cutoff:
        "admission" uses admission_date, "admission_24h" uses admission_date
        plus 24 hours (to include conditions recorded early in the stay), and
        "discharge" uses discharge_date. With a date-only admission_date,
        "admission_24h" means "on or before the admission day".
    spells_df : pd.DataFrame, optional
        All of the patients' spells (not only the cohort's), with subject,
        spell_identifier and discharge_date (or admission_date with
        date_fallback="admission"). Used only to date diagnoses that
        have no diagnosis_date. If omitted, the cohort's spells are used, so
        undated diagnoses from spells outside the cohort are dropped.
        Pull these from the same source as the cohort (e.g. iCARE
        icare_episodes_anon) for every spell of the cohort's patients.
    date_fallback : {"admission", "discharge"}, default="discharge"
        Which spell date fills a missing diagnosis_date. ICD-10 codes are
        usually assigned at the end of the stay, so "discharge" is closer to
        when they were recorded. With cutoff="discharge", undated codes from
        the cohort spell itself are still counted. "admission" was the
        behaviour before version 0.2.0.

    Returns
    -------
    pd.DataFrame
        One row per subject and spell with 17 binary flags and optional cci_score.
        Output names are canonical. Evidence must predate each spell's
        selected cutoff.
    """

    if cutoff not in ("admission", "admission_24h", "discharge"):
        raise ValueError("cutoff must be 'admission', 'admission_24h' or 'discharge'.")
    if date_fallback not in ("admission", "discharge"):
        raise ValueError("date_fallback must be 'admission' or 'discharge'.")

    logger.info('Validating input dataframes and required columns...')
    # check at least one comorbidity evidence table is provided
    if all(
        df is None or df.empty
        for df in [diagnoses_df, prescriptions_df, problems_df]
    ):
        raise ValueError("At least one comorbidity evidence table is required.")

    # check that cohort_df is provided and not empty
    if cohort_df is None or cohort_df.empty:
        raise ValueError("Cohort dataframe is required and cannot be empty.")

    cohort_df = standardise_columns(cohort_df, "cohort", column_map)
    if spells_df is not None:
        spells_df = standardise_columns(spells_df, "spells", column_map)
        if f"{date_fallback}_date" not in spells_df.columns:
            raise ValueError(
                f"spells_df needs a {date_fallback}_date column for "
                f"date_fallback={date_fallback!r}."
            )
    diagnoses_df = standardise_columns(diagnoses_df, "diagnoses", column_map) if diagnoses_df is not None else None
    prescriptions_df = standardise_columns(prescriptions_df, "prescriptions", column_map) if prescriptions_df is not None else None
    problems_df = standardise_columns(problems_df, "problems", column_map) if problems_df is not None else None

    logger.info('Cleaning comorbidity evidence tables...')

    clean_diagnoses_df = None
    if diagnoses_df is not None:
        # Date undated diagnoses from all spells if given, else the cohort's.
        spell_source = spells_df if spells_df is not None else cohort_df
        spell_dates = (
            spell_source[["subject", "spell_identifier", f"{date_fallback}_date"]].copy()
            if "spell_identifier" in diagnoses_df.columns else None
        )
        clean_diagnoses_df = clean_diagnoses(
            diagnoses_df, spell_dates_df=spell_dates, date_fallback=date_fallback,
        )
        _warn_undated_diagnoses(clean_diagnoses_df, all_spells=spells_df is not None)

    clean_prescriptions_df = clean_prescriptions(prescriptions_df) if prescriptions_df is not None else None
    clean_problems_df = clean_problems(problems_df) if problems_df is not None else None

    logger.info('Mapping comorbidities to CCI conditions...')

    mapped_evidence_tables = []
    if clean_diagnoses_df is not None:
        for code_col, code_type in (("diagnosis_code_icd", "icd"), ("diagnosis_code_snomed", "snomed")):
            if code_col in clean_diagnoses_df.columns:
                mapped_evidence_tables.append(map_codes_to_comorbidities(
                    clean_diagnoses_df, code_col, code_type, "comorbidity_date", source="diagnoses",
                ))
    if clean_prescriptions_df is not None:
        mapped_evidence_tables.append(map_codes_to_comorbidities(
            clean_prescriptions_df, "medication_name_short", "medication", "order_dt_tm", source="prescriptions",
        ))
    if clean_problems_df is not None:
        mapped_evidence_tables.append(map_codes_to_comorbidities(
            clean_problems_df, "problem_code", "snomed", "problem_dt_tm", source="problems",
        ))

    logger.info('Building spell-level binary comorbidity features...')

    if cutoff == "admission_24h":
        cohort_df = cohort_df.copy()
        cohort_df["admission_24h_date"] = (
            _parse_dates(cohort_df["admission_date"]) + pd.Timedelta(hours=24)
        )

    # A discharge fallback dates the stay's own codes on the discharge day,
    # which a strict discharge cutoff would exclude, so count them by spell.
    features_df = build_comorbidity_features(
        cohort_df=cohort_df,
        evidence_tables=mapped_evidence_tables,
        cci_score=cci_score,
        cutoff_col=f"{cutoff}_date",
        include_same_spell=(cutoff == "discharge" and date_fallback == "discharge"),
    )

    logger.info('Comorbidity feature building complete.')

    return features_df
