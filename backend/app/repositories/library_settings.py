"""Library rules as SQL expressions, for other contexts' queries (Library Policy).

Services read the rules with ``app.services.library_settings.get_library_settings()``; queries
that compare dates with a rule use these expressions instead of selecting the settings row.
"""

from __future__ import annotations

from sqlalchemy import ScalarSelect, select

from app.models import LibrarySettings
from app.models.library_settings import SETTINGS_ROW_ID


def loan_period_days() -> ScalarSelect[int]:
    """How many days a loan lasts."""
    return (
        select(LibrarySettings.loan_period_days)
        .where(LibrarySettings.id == SETTINGS_ROW_ID)
        .scalar_subquery()
    )
