"""Date boundary for staff publication discovery (manual additions are unrestricted)."""

SEARCH_START_DATE = "2026-01-01"
SEARCH_START_YEAR = 2026
CYBERLENINKA_PERSON_LIMIT = 20
CROSSREF_PERSON_LIMIT = 25
OPENALEX_AUTHOR_MIN_CONFIDENCE = 0.90


def is_searchable_year(year: int | str | None) -> bool:
    # Unknown dates cannot prove that a work falls within the discovery window.
    if isinstance(year, bool) or year is None:
        return False
    try:
        return int(str(year)) >= SEARCH_START_YEAR
    except ValueError:
        return False
