"""Shared helpers for cleaning source tables."""

import warnings
from numbers import Real, Integral

import pandas as pd


MISSING_TEXT_VALUES = frozenset({"", "none", "null", "nan", "n/a", "na"})


def _clean_optional_string(
    values: pd.Series,
    *,
    lowercase: bool = False,
) -> pd.Series:
    """Normalise whitespace and case-insensitive missing-value markers.

    Preserve actual missing values and return nullable strings. Text retains
    its case unless ``lowercase`` is requested.
    """

    # Collapse whitespace while preserving missing values.
    cleaned = (
        values.astype("string")
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )
    if lowercase:
        cleaned = cleaned.str.lower()

    # Match missing markers without changing the output case.
    return cleaned.mask(cleaned.str.lower().isin(MISSING_TEXT_VALUES), pd.NA)


def _parse_dates(values: pd.Series) -> pd.Series:
    """Parse mixed date formats to UTC, returning timezone-naive UTC timestamps.

    Naive inputs are treated as UTC; local timestamps must be localised by callers
    before input. Invalid values become NaT, as in the public cleaners.
    """
    return pd.to_datetime(values, errors="coerce", format="mixed", utc=True).dt.tz_localize(None)


# Largest whole number a float64 is guaranteed to hold exactly (about 9 x 10^15).
_FLOAT_EXACT_LIMIT = 2**53


def _warn_if_float_codes_lost_digits(values: pd.Series, table: str, column: str) -> None:
    """Warn when SNOMED codes stored as floats are too long to be exact.

    A numeric code column with missing values loads into pandas as float64.
    Codes above 2**53 can't be stored exactly, so their last digits are
    already wrong and they won't match. Shorter float codes are exact and
    are converted safely by ``_clean_snomed_codes``.
    """
    # Works for float columns and for object columns holding Python floats.
    floats = [v for v in values if isinstance(v, float) and v == v]  # v == v drops NaN
    if not any(abs(v) > _FLOAT_EXACT_LIMIT for v in floats):
        return
    warnings.warn(
        f"{table} column '{column}' is stored as floats. Floats only hold whole "
        "numbers exactly up to 2**53 (about 16 digits), so longer SNOMED codes "
        "have already lost digits and won't match. Load the column as text, "
        f"e.g. in SQL:\n    SELECT {column}::VARCHAR AS {column}, ...\n"
        f"or when reading a file in pandas: dtype={{'{column}': str}}. "
        "Converting the floats afterwards can't recover the lost digits.",
        UserWarning,
        stacklevel=3,
    )


def _clean_snomed_codes(values: pd.Series) -> pd.Series:
    """Remove integer-valued decimal suffixes without converting codes to floats."""
    return _clean_optional_string(values).str.replace(r"^(\d+)\.0+$", r"\1", regex=True)


def _clean_identifier(values: pd.Series) -> pd.Series:
    """Normalise numeric IDs consistently without changing textual leading zeros."""
    values = values.map(
        lambda value: str(int(value))
        if isinstance(value, Real) and not isinstance(value, Integral)
        and pd.notna(value) and float(value).is_integer()
        else value
    )
    return _clean_optional_string(values)
