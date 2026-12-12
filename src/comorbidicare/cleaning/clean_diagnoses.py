from typing import Literal

import pandas as pd

from ._utils import (
    _clean_identifier,
    _clean_optional_string,
    _clean_snomed_codes,
    _parse_dates,
    _warn_if_float_codes_lost_digits,
)


REQUIRED_COLUMNS = frozenset({"subject"})

CODE_COLUMNS = {
    "diagnosis_code_icd",
    "diagnosis_code_snomed",
}


def clean_diagnoses(
    diagnoses_df: pd.DataFrame,
    spell_dates_df: pd.DataFrame | None = None,
    *,
    date_fallback: Literal["admission", "discharge"] = "discharge",
) -> pd.DataFrame:
    """Clean an iCARE diagnoses table for downstream comorbidity mapping.

    This function performs the following operations:
    1. Normalises column names.
    2. Validates the input schema.
    3. Cleans available codes, descriptions and spell identifiers.
    4. Coerces invalid or absent diagnosis dates to NaT.
    5. Uses spell admission or discharge dates as an optional fallback.

    Parameters
    ----------
    diagnoses_df : pd.DataFrame
        Raw iCARE diagnoses table.

    spell_dates_df : pd.DataFrame, optional
        Spell dates used to fill missing diagnosis dates. It must contain
        "subject", "spell_identifier" and the date column chosen by
        ``date_fallback`` ("admission_date" or "discharge_date"). Include all
        of the patients' spells, not only the ones you are analysing. When
        provided, this table replaces any existing column of that name in
        diagnoses_df. Unmatched spells have a missing date.

    date_fallback : {"admission", "discharge"}, default="discharge"
        Which spell date fills a missing diagnosis date. ICD-10 codes are
        usually assigned at the end of the stay, so "discharge" is closer to
        when the code was recorded; "admission" is the earlier estimate.

    Returns
    -------
    pd.DataFrame
        Cleaned diagnoses table with the original diagnosis fields plus:

        - ``comorbidity_date``: best available date for the diagnosis evidence.
        - ``comorbidity_date_source``: source used to derive ``comorbidity_date``.
        - ``admission_date`` or ``discharge_date`` (whichever
          ``date_fallback`` selects): the spell's date, only when
          ``spell_dates_df`` is provided.

    Notes
    -----
    At least one of ``diagnosis_code_icd`` or ``diagnosis_code_snomed``
    must be present.

    Invalid dates are converted to ``NaT``.

    If spell dates are supplied, ``comorbidity_date`` is populated using
    ``diagnosis_date`` where available and the spell's admission or discharge
    date as a fallback.

    The ``comorbidity_date_source`` column indicates which source was used.

    A valid comorbidity date is not required and can be returned as NaT if both diagnosis and admission dates are missing.

    Warns
    -----
    UserWarning
        If ``diagnosis_code_snomed`` holds floats above 2**53, which have already lost
        digits. Load the column as text instead, e.g. ``::VARCHAR`` in SQL.
    """

    if date_fallback not in ("admission", "discharge"):
        raise ValueError("date_fallback must be 'admission' or 'discharge'.")

    fallback_col = f"{date_fallback}_date"

    # Normalise column names on a copy.
    df = diagnoses_df.copy()
    df.columns = df.columns.astype(str).str.strip().str.lower()

    # Validate the input schema.
    if df.columns.duplicated().any():
        duplicates = sorted(df.columns[df.columns.duplicated()].unique())
        raise ValueError(
            f"Duplicate diagnosis columns after normalisation: {duplicates}"
        )

    missing_columns = sorted(REQUIRED_COLUMNS - set(df.columns))
    if missing_columns:
        raise ValueError(
            f"Missing required diagnosis columns: {missing_columns}"
        )

    # Require at least one coding system.
    if not CODE_COLUMNS.intersection(df.columns):
        raise ValueError(
            "diagnoses_df must contain at least one of: "
            "'diagnosis_code_icd', 'diagnosis_code_snomed'."
        )

    # Require a usable subject identifier.
    df["subject"] = _clean_identifier(df["subject"])
    if df["subject"].isna().any():
        raise ValueError("Diagnosis records contain missing subject identifiers.")

    # Check before codes are turned into text, while floats are still floats.
    if "diagnosis_code_snomed" in df.columns:
        _warn_if_float_codes_lost_digits(df["diagnosis_code_snomed"], "diagnoses", "diagnosis_code_snomed")

    # Clean available codes, descriptions and spell identifiers.
    for column in (
        "diagnosis_code_icd",
        "diagnosis_code_snomed",
        "diagnosis_desc_icd",
        "diagnosis_desc_snomed",
    ):
        if column in df.columns:
            df[column] = _clean_optional_string(df[column])

    if "spell_identifier" in df.columns:
        df["spell_identifier"] = _clean_identifier(df["spell_identifier"])

    if "diagnosis_code_snomed" in df.columns:
        df["diagnosis_code_snomed"] = _clean_snomed_codes(df["diagnosis_code_snomed"])

    # Keep ICD codes uppercase and remove dots.
    if "diagnosis_code_icd" in df.columns:
        df["diagnosis_code_icd"] = _clean_optional_string(
            df["diagnosis_code_icd"].str.upper().str.replace(".", "", regex=False)
        )

    # Coerce invalid or absent diagnosis dates to NaT.
    if "diagnosis_date" in df.columns:
        df["diagnosis_date"] = _parse_dates(df["diagnosis_date"])
    else:
        df["diagnosis_date"] = pd.NaT

    # Use spell dates as an optional fallback.
    if spell_dates_df is not None:
        spell_dates = spell_dates_df.copy()

        spell_dates.columns = spell_dates.columns.astype(str).str.strip().str.lower()

        if spell_dates.columns.duplicated().any():
            duplicates = sorted(
                spell_dates.columns[spell_dates.columns.duplicated()].unique()
            )
            raise ValueError(
                f"Duplicate spell date columns after normalisation: {duplicates}"
            )

        required_spell_columns = {
            "subject",
            "spell_identifier",
            fallback_col,
        }

        missing = required_spell_columns - set(spell_dates.columns)

        if missing:
            raise ValueError(
                f"spell_dates_df is missing required columns: "
                f"{sorted(missing)}"
            )

        # Check spell id column exists in diagnoses_df if spell_dates_df is provided.
        if "spell_identifier" not in df.columns:
            raise ValueError(
                "diagnoses_df must contain 'spell_identifier' when "
                "spell_dates_df is provided."
            )

        spell_dates["spell_identifier"] = _clean_identifier(spell_dates["spell_identifier"])
        df['spell_identifier'] = _clean_identifier(df['spell_identifier'])
        spell_dates["subject"] = _clean_identifier(spell_dates["subject"])

        # Prevent missing spell identifiers from matching.
        spell_dates = spell_dates.dropna(subset=['subject',"spell_identifier"])

        # Coerce invalid spell dates to NaT.
        spell_dates[fallback_col] = _parse_dates(spell_dates[fallback_col])

        # Remove any duplicate records for the same spell IDs.
        spell_dates = spell_dates.drop_duplicates(
            subset=["subject", "spell_identifier", fallback_col]
        )

        if spell_dates.duplicated(subset=["subject", "spell_identifier"]).any():
            raise ValueError(
                "spell_dates_df contains multiple records "
                "for the same spell_identifier."
            )

        # Use the supplied spell table as the source of spell dates.
        # Remove any existing column to prevent merge suffixes (_x and _y).
        df = df.drop(columns=[fallback_col], errors="ignore")

        # Attach spell dates by subject and spell.
        df = df.merge(
            spell_dates[['subject', 'spell_identifier', fallback_col]],
            on=["subject", "spell_identifier"],
            how="left",
        )

        # Prefer diagnosis dates and record the chosen source.
        df["comorbidity_date"] = df["diagnosis_date"].fillna(
            df[fallback_col]
        )

        df["comorbidity_date_source"] = "diagnosis_date"
        df.loc[
            df["diagnosis_date"].isna()
            & df[fallback_col].notna(),
            "comorbidity_date_source",
        ] = f"spell_{fallback_col}"

        df.loc[
            df["comorbidity_date"].isna(),
            "comorbidity_date_source",
        ] = pd.NA

    else:
        df["comorbidity_date"] = df["diagnosis_date"]

        df["comorbidity_date_source"] = (
            df["diagnosis_date"]
            .notna()
            .map({True: "diagnosis_date", False: pd.NA})
        )

    # Keep records with at least one diagnosis code.
    comorbidity_columns = [
        column
        for column in ("diagnosis_code_icd", "diagnosis_code_snomed")
        if column in df.columns
    ]
    df = df.dropna(subset=comorbidity_columns, how="all")

    # Remove duplicate records and reset the index.
    return df.drop_duplicates().reset_index(drop=True)
