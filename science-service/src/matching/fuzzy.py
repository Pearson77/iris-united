"""Strict author matching: exact names/transliteration, all supplied initials, no typos."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.matching.translit import (
    GOST_MAP,
    ISO_R9_MAP,
    PASSPORT_MVD_MAP,
    generate_variants,
    normalize_name,
)

# --- Уровни уверенности -------------------------------------------------------
CONFIDENCE_ORCID = 1.00
CONFIDENCE_SCOPUS_AUTHOR_ID = 0.99

CONFIDENCE_AMBIGUOUS = 0.45

AUTO_CONFIRM_THRESHOLD = 0.90
MIN_CONFIDENCE = 0.75
AMBIGUITY_MARGIN = 0.06

DEFAULT_AFFILIATION_KEYWORDS: tuple[str, ...] = (
    "mirea",
    "rtu mirea",
    "мирэа",
    "рту мирэа",
    "russian technological university",
    "04qrtgy16",  # ROR ID
)


@dataclass(slots=True)
class CandidateProfile:
    id: int
    last_name: str
    first_name: str = ""
    patronymic: str = ""
    orcid: str = ""
    scopus_author_id: str = ""
    previous_last_name: str = ""

    @property
    def full_name(self) -> str:
        return " ".join(part for part in (self.last_name, self.first_name, self.patronymic) if part)


@dataclass(slots=True)
class MatchResult:
    candidate_id: int
    confidence: float
    match_method: str


@dataclass(slots=True)
class ExternalAuthor:
    name: str
    orcid: str = ""
    scopus_id: str = ""
    affiliations: list[str] = field(default_factory=list)


# --- Jaro-Winkler (как metrics.NewJaroWinkler из adrg/strutil) ---------------

def _jaro(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    len_a, len_b = len(a), len(b)
    window = max(max(len_a, len_b) // 2 - 1, 0)
    matched_a = [False] * len_a
    matched_b = [False] * len_b
    matches = 0
    for i, ch in enumerate(a):
        start = max(0, i - window)
        end = min(i + window + 1, len_b)
        for j in range(start, end):
            if matched_b[j] or b[j] != ch:
                continue
            matched_a[i] = matched_b[j] = True
            matches += 1
            break
    if matches == 0:
        return 0.0
    transpositions = 0
    k = 0
    for i in range(len_a):
        if not matched_a[i]:
            continue
        while not matched_b[k]:
            k += 1
        if a[i] != b[k]:
            transpositions += 1
        k += 1
    transpositions //= 2
    return (matches / len_a + matches / len_b + (matches - transpositions) / matches) / 3.0


def _jaro_winkler(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    jaro = _jaro(a, b)
    prefix = 0
    for ca, cb in zip(a, b):
        if ca != cb or prefix == 4:
            break
        prefix += 1
    scale = min(0.1, 1.0 / max(len(a), len(b)))
    return jaro + scale * prefix * (1.0 - jaro)


def jaro_winkler_similarity(a: str, b: str) -> float:
    return _jaro_winkler(normalize_name(a), normalize_name(b))


# --- Сопоставление ------------------------------------------------------------

def match_author(
    author: ExternalAuthor,
    candidates: list[CandidateProfile],
    affiliation_keywords: tuple[str, ...] = DEFAULT_AFFILIATION_KEYWORDS,
) -> MatchResult | None:
    """Лучший кандидат с защитой от неразличимых однофамильцев."""
    if not candidates:
        return None
    best: MatchResult | None = None
    second: MatchResult | None = None
    for candidate in candidates:
        result = _match_single(author, candidate, affiliation_keywords)
        if result is None:
            continue
        if best is None or result.confidence > best.confidence:
            second = best
            best = result
        elif second is None or result.confidence > second.confidence:
            second = result
    if best is None:
        return None
    if best.match_method in ("orcid", "scopus_id"):
        return best
    if (
        second is not None
        and best.confidence - second.confidence < AMBIGUITY_MARGIN
    ):
        return MatchResult(best.candidate_id, CONFIDENCE_AMBIGUOUS, "ambiguous_namesake")
    return best


def _match_single(
    author: ExternalAuthor, cand: CandidateProfile, affiliation_keywords: tuple[str, ...]
) -> MatchResult | None:
    if author.orcid and cand.orcid and normalize_orcid(author.orcid) == normalize_orcid(cand.orcid):
        return MatchResult(cand.id, CONFIDENCE_ORCID, "orcid")
    if author.orcid and cand.orcid:
        return None
    if author.scopus_id and cand.scopus_author_id and author.scopus_id == cand.scopus_author_id:
        return MatchResult(cand.id, CONFIDENCE_SCOPUS_AUTHOR_ID, "scopus_id")
    return _match_by_name(author, cand, affiliation_keywords)


def _match_by_name(
    author: ExternalAuthor, cand: CandidateProfile, affiliation_keywords: tuple[str, ...]
) -> MatchResult | None:
    # Punctuation separates initials; it never makes different full names equal.
    tokens = re.findall(r"[^\W\d_]+(?:[-'`][^\W\d_]+)*", author.name, re.UNICODE)
    surnames = {normalize_name(v) for v in generate_variants(cand.last_name)}
    positions = [i for i, token in enumerate(tokens) if normalize_name(token) in surnames]
    if len(positions) != 1 or positions[0] not in (0, len(tokens) - 1):
        return None
    given = tokens[1:] if positions[0] == 0 else tokens[:-1]
    expected = [v for v in (cand.first_name, cand.patronymic) if v]
    if not given or not expected or len(given) > len(expected):
        return None
    initials = False
    for token, name in zip(given, expected):
        variants = {normalize_name(v) for v in generate_variants(name)}
        if normalize_name(token) in variants:
            continue
        # Accept only actual initials, including transliterated digraphs.
        allowed = {normalize_name(v) for v in generate_variants(name[0])}
        if normalize_name(token) not in allowed:
            return None
        initials = True
    if initials and len(given) < len(expected):
        score = 0.60  # a single initial cannot identify someone with a patronymic
    elif initials:
        score = 0.80 if len(given) == 2 else 0.75
    else:
        score = 0.90 if len(given) == len(expected) else 0.78
    if check_affiliation(author.affiliations, affiliation_keywords):
        score += 0.03
    return MatchResult(cand.id, score, "strict_initials" if initials else "strict_full_name")


INITIAL_DIGRAPHS = frozenset({"yo", "zh", "kh", "ts", "ch", "sh", "yu", "ya", "iu", "ia", "cz"})


def first_letter_initials(ch: str) -> set[str]:
    out: set[str] = set()
    for char_map in (GOST_MAP, PASSPORT_MVD_MAP, ISO_R9_MAP):
        mapped = char_map.get(ch)
        if mapped is None:
            continue
        ini = mapped.lower()
        if not ini:
            continue
        if not ("a" <= ini[0] <= "z"):
            continue
        out.add(ini)
    return out


def initial_set(token: str) -> set[str]:
    token = token.strip().strip(".")
    out: set[str] = set()
    if not token:
        return out
    first = token[0]
    if first in GOST_MAP:
        return first_letter_initials(first)
    lower = first.lower()
    if lower and "a" <= lower[0] <= "z":
        out.add(lower)
    if len(token) >= 2:
        prefix = token[:2].lower()
        if prefix in INITIAL_DIGRAPHS:
            out.add(prefix)
    return out


def check_affiliation(
    affiliations: list[str], keywords: tuple[str, ...] = DEFAULT_AFFILIATION_KEYWORDS
) -> bool:
    for aff in affiliations:
        low = aff.lower()
        if any(kw in low for kw in keywords):
            return True
    return False


def normalize_orcid(orcid: str) -> str:
    orcid = orcid.strip()
    for prefix in ("https://orcid.org/", "http://orcid.org/"):
        orcid = orcid.removeprefix(prefix)
    return orcid
