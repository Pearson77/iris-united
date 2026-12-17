"""Сопоставление авторов: ключевые случаи из тестов портала.

Полная эквивалентность с Go-реализацией портала проверялась отдельно
дифференциальным прогоном; здесь -- регрессии, которые важно не потерять.
"""

import pytest

from src.matching.fuzzy import (
    AUTO_CONFIRM_THRESHOLD,
    CandidateProfile,
    ExternalAuthor,
    jaro_winkler_similarity,
    match_author,
)
from src.matching.samename import same_author_as_profile
from src.services.text_utils import clean_doi, norm_title_key, sanitize_title


def test_jaro_winkler_reference_values():
    assert jaro_winkler_similarity("ivanof", "ivanov") == pytest.approx(0.9333, abs=1e-4)
    assert jaro_winkler_similarity("popoff", "popov") == pytest.approx(0.8933, abs=1e-4)


@pytest.mark.parametrize(
    ("name", "affiliations", "method", "confidence"),
    [
        ("Ivan Ivanov", ["RTU MIREA, Moscow"], "strict_full_name", 0.93),
        ("I. Ivanov", [], "strict_initials", 0.75),
    ],
)
def test_confidence_levels(name, affiliations, method, confidence):
    cand = CandidateProfile(id=1, last_name="Иванов", first_name="Иван")
    res = match_author(ExternalAuthor(name=name, affiliations=affiliations), [cand])
    assert res is not None and res.match_method == method
    assert res.confidence == pytest.approx(confidence)


def test_orcid_beats_names():
    cand = CandidateProfile(id=1, last_name="Иванов", first_name="Иван", orcid="0000-0002-1825-0097")
    res = match_author(ExternalAuthor(name="Boris Petrov", orcid="https://orcid.org/0000-0002-1825-0097"), [cand])
    assert res.match_method == "orcid" and res.confidence == 1.0


def test_indistinguishable_namesakes_go_to_review():
    a = CandidateProfile(id=1, last_name="Иванов", first_name="Иван")
    b = CandidateProfile(id=2, last_name="Иванов", first_name="Игорь")
    res = match_author(ExternalAuthor(name="I. Ivanov", affiliations=["RTU MIREA"]), [a, b])
    assert res.match_method == "ambiguous_namesake"
    assert res.confidence < AUTO_CONFIRM_THRESHOLD


def test_yu_initial_is_not_i():
    cand = CandidateProfile(id=1, last_name="Петров", first_name="Юрий")
    assert match_author(ExternalAuthor(name="I. Petrov"), [cand]) is None
    assert match_author(ExternalAuthor(name="Yu. Petrov"), [cand]).match_method == "strict_initials"


def test_far_surname_is_not_a_match():
    cand = CandidateProfile(id=1, last_name="Хазиков", first_name="Алексей")
    assert match_author(ExternalAuthor(name="Boris Antonovich Kytmanov"), [cand]) is None


def test_same_author_as_profile():
    assert same_author_as_profile("Муханов С.А.", "Муханов", "", "Сергей", "Александрович")
    assert same_author_as_profile("S. A. Mukhanov", "Муханов", "", "Сергей", "Александрович")
    assert not same_author_as_profile("Mukhanov", "Муханов", "", "Сергей", "Александрович")
    assert not same_author_as_profile("А.А. Кытманов", "Кытманов", "", "Алексей", "Михайлович")


def test_text_helpers():
    assert sanitize_title("H<sub>2</sub>O and Tb<sup>3+</sup>") == "H₂O and Tb³⁺"
    assert sanitize_title("P < 0.05 (n > 30)") == "P < 0.05 (n > 30)"
    assert clean_doi(" https://doi.org/10.1000/ABC ") == "10.1000/abc"
    assert norm_title_key("Ёлка: H<sub>2</sub>O!") == "елка h₂o"
