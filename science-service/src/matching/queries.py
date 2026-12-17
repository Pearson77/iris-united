"""Coherent Russian / transliterated full names and initials for source queries."""

from src.matching.fuzzy import CandidateProfile
from src.matching.translit import translit_gost, translit_iso, translit_passport


def author_queries(candidate: CandidateProfile) -> list[str]:
    if not candidate.last_name or not candidate.first_name:
        return []
    queries = []
    for transform in (lambda s: s, translit_gost, translit_passport, translit_iso):
        surname = transform(candidate.last_name)
        given = [
            transform(v) for v in (candidate.first_name, candidate.patronymic) if v
        ]
        initials = [
            transform(v[0]) + "."
            for v in (candidate.first_name, candidate.patronymic)
            if v
        ]
        for query in (" ".join([surname, *given]), " ".join([surname, *initials])):
            if query not in queries:
                queries.append(query)
    return queries
