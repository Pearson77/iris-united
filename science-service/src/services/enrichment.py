"""Conservative background lookup using the fields supplied on manual add."""

from sqlalchemy import select

from src.db.models import Publication, StaffIdentifiers, now_utc
from src.matching.fuzzy import (
    MIN_CONFIDENCE,
    CandidateProfile,
    ExternalAuthor,
    match_author,
)
from src.services.sources import ExternalWork, SourceError
from src.services.text_utils import (
    DOI_RE,
    author_count_of,
    clean_doi,
    norm_title_key,
    split_authors,
    truncate,
)


def names_match(expected: str, actual: str) -> bool:
    for left, right in ((expected, actual), (actual, expected)):
        parts = left.replace(",", " ").split()
        if len(parts) < 2:
            continue
        # Support both surname-first and given-name-first bibliography forms.
        for surname, given in ((parts[0], parts[1:]), (parts[-1], parts[:-1])):
            candidate = CandidateProfile(
                0,
                surname,
                given[0].rstrip("."),
                given[1].rstrip(".") if len(given) > 1 else "",
            )
            match = match_author(ExternalAuthor(right), [candidate])
            if match and match.confidence >= MIN_CONFIDENCE:
                return True
    return False


def accepts(work: ExternalWork, fields: dict) -> bool:
    if fields.get("doi") and clean_doi(work.doi) != clean_doi(fields["doi"]):
        return False
    if fields.get("title") and norm_title_key(work.title) != norm_title_key(
        fields["title"]
    ):
        return False
    if fields.get("year") and str(work.year) != str(fields["year"]):
        return False
    if fields.get("journal") and norm_title_key(work.journal) != norm_title_key(
        fields["journal"]
    ):
        return False
    for expected in split_authors(fields.get("authors") or ""):
        if not any(names_match(expected, actual) for actual in work.authors):
            return False
    # A citation-only query has no structured identity evidence: don't guess.
    return bool(fields.get("title") or fields.get("doi"))


async def enrich_publication(session, sources, params: dict) -> dict:
    pub = await session.get(Publication, int(params["publication_id"]))
    if pub is None:
        return {"updated": False, "reason": "deleted"}
    fields = params.get("fields") or {}
    query = " ".join(
        str(fields.get(k) or "")
        for k in ("title", "authors", "doi", "journal", "year", "full_citation")
    ).strip()
    matches = []
    errors = []
    succeeded = 0
    for name in ("openalex", "crossref", "cyberleninka"):
        try:
            client = getattr(sources, name)
            iterator = (
                client.search_publications(query)
                if name == "openalex"
                else client.search_works(query, author=False)
            )
            async for work in iterator:
                if accepts(work, fields):
                    matches.append((name, work))
            succeeded += 1
        except SourceError as exc:
            errors.append(str(exc))
    # Only use saved identifiers of the publication's linked staff authors.
    for author in pub.authors_links:
        identifiers = await session.get(StaffIdentifiers, author.profile_id)
        if identifiers is None or not identifiers.orcid:
            continue
        try:
            for item in await sources.orcid.fetch_works_summary(identifiers.orcid):
                work = ExternalWork(
                    item.title,
                    [author.full_name],
                    item.doi,
                    int(item.year) if item.year.isdigit() else None,
                    item.journal_title,
                )
                if accepts(work, fields):
                    matches.append(("orcid", work))
            succeeded += 1
        except SourceError as exc:
            errors.append(str(exc))
    if not succeeded and errors:
        raise SourceError("all publication lookups failed: " + "; ".join(errors))
    # Conflicting DOIs or distinct title/year pairs require human review.
    dois = {clean_doi(w.doi) for _, w in matches if w.doi}
    identities = {(norm_title_key(w.title), w.year) for _, w in matches}
    if not matches or len(dois) > 1 or len(identities) > 1:
        return {
            "updated": False,
            "matches": len(matches),
            "ambiguous": bool(matches),
            "errors": errors,
        }
    updated = False
    evidence = {}
    for source, work in matches:
        evidence[source] = {
            "title": work.title,
            "doi": work.doi,
            "year": work.year,
            "journal": work.journal,
            **work.raw,
        }
        for field, value in (
            ("title", truncate(work.title, 2000)),
            ("journal", truncate(work.journal, 500)),
            ("year", work.year),
        ):
            if not getattr(pub, field) and value:
                setattr(pub, field, value)
                updated = True
        doi = clean_doi(work.doi)
        if not pub.doi and doi and len(doi) <= 200 and DOI_RE.match(doi):
            duplicate = (
                await session.execute(
                    select(Publication.id).where(
                        Publication.doi == doi, Publication.id != pub.id
                    )
                )
            ).first()
            if duplicate is None:
                pub.doi = doi
                updated = True
        if params.get("fallback_authors") == pub.authors and work.authors:
            pub.authors = "; ".join(work.authors)
            pub.author_count = author_count_of(pub.authors)
            updated = True
    pub.raw_data = {**(pub.raw_data or {}), "external_lookup": evidence}
    pub.last_synced_at = now_utc()
    await session.flush()
    return {
        "updated": updated,
        "matches": len(matches),
        "sources": sorted(evidence),
        "errors": errors,
    }
