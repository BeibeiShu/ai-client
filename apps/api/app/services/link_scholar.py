"""Public academic fallback for ResearchGate links."""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import quote

import httpx
from starlette.concurrency import run_in_threadpool

from app.services.link_sources import (
    ACCESS_NOTICE,
    FETCH_ERRORS,
    AcademicSource,
    LinkSource,
    PageText,
    RetrievalOptions,
    checked_response,
    decode_page,
    read_prefix,
    researchgate_page_type,
)

CROSSREF = "https://api.crossref.org/works"
OPENALEX = "https://api.openalex.org/works"
EUROPE_PMC = "https://www.ebi.ac.uk/EuropePMC/webservices/rest/search"
ORCID = "https://pub.orcid.org/v3.0"
DOI = re.compile(r"10\.\d{4,9}/[^\s<>?#\x00-\x1f]+", re.IGNORECASE)


@dataclass
class Publication:
    title: str
    doi: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    venue: str = ""
    abstract: str = ""
    open_access_url: str = ""
    pdf_url: str = ""


def normalize_doi(value: str | None) -> str:
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (value or "").strip(), flags=re.IGNORECASE)
    return value.lower() if len(value) <= 255 and DOI.fullmatch(value) else ""


def url_doi(url: httpx.URL) -> str:
    if url.host in {"doi.org", "dx.doi.org"}:
        return normalize_doi(url.path.lstrip("/"))
    explicit = normalize_doi(url.params.get("doi"))
    match = re.search(r"/doi/(?:abs/|full/|epdf/|pdf/)?(10\..+)$", url.path, re.IGNORECASE)
    return explicit or (normalize_doi(match[1]) if match else "")


def publication_slug(url: httpx.URL) -> str:
    if researchgate_page_type(url) != "publication":
        return ""
    match = re.fullmatch(r"/publication/\d+_(.+?)/?", url.path)
    return " ".join(match[1].replace("_", " ").split())[:300] if match and "/" not in match[1] else ""


async def supplement_author_profile(url: httpx.URL, result: LinkSource, options: RetrievalOptions) -> None:
    path = url.path.rstrip("/")
    slug = re.fullmatch(r"/profile/([^/]+)/?", path)
    names = re.sub(r"-\d+$", "", slug[1]).split("-") if slug else []
    if not 2 <= len(names) <= 5 or not all(name.isalpha() and len(name) <= 40 for name in names):
        return
    search = httpx.URL(ORCID + "/search/", params={
        "q": f'given-names:"{" ".join(names[:-1])}" AND family-name:"{names[-1]}"', "rows": 10,
    })

    async def linked_record(identifier: str) -> str | None:
        data, source = await academic_json(httpx.URL(f"{ORCID}/{identifier}/researcher-urls"), options)
        for entry in data.get("researcher-url") or []:
            linked = httpx.URL((entry.get("url") or {}).get("value") or "")
            if (
                researchgate_page_type(linked) == "author_profile" and linked.path.rstrip("/") == path
                and linked.scheme in {"http", "https"} and not linked.userinfo and linked.port is None
            ):
                return source
        return None

    try:
        async with asyncio.timeout(options.timeout):
            data, _ = await academic_json(search, options)
            identifiers = list(dict.fromkeys(
                (item.get("orcid-identifier") or {}).get("path") or "" for item in (data.get("result") or [])[:10]
            ))
            identifiers = [value for value in identifiers if re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", value)]
            sources = await asyncio.gather(*(linked_record(value) for value in identifiers))
            matches = [(value, source) for value, source in zip(identifiers, sources, strict=True) if source]
            if len(matches) != 1:
                result["warnings"].append("No unique public ORCID record explicitly linked to this ResearchGate profile.")
                return
            identifier, profile_source = matches[0]
            works, works_source = await academic_json(httpx.URL(f"{ORCID}/{identifier}/works"), options)
    except TimeoutError:
        result["warnings"].append("Public ORCID profile verification timed out.")
        return

    titles = []
    for group in (works.get("group") or [])[:10]:
        for summary in group.get("work-summary") or []:
            title = ((summary.get("title") or {}).get("title") or {}).get("value")
            if title:
                titles.append(marked_text(title)[:300])
                break
    result.update(
        method="academic", outcome="partial", title=" ".join(names),
        academic_sources=[{"provider": "ORCID", "url": profile_source, "kind": "metadata"}],
    )
    if titles:
        result["text"] = ("Work titles listed in the verified ORCID record:\n" + "\n".join(titles))[:options.max_chars]
        result["academic_sources"].append({"provider": "ORCID", "url": works_source, "kind": "metadata"})
    result["warnings"].append("The ResearchGate profile was verified through a public ORCID link.")


def normalized_title(value: str) -> str:
    value = unicodedata.normalize("NFKD", unescape(value)).casefold()
    return "".join(char for char in value if char.isalnum())


def plain_text(value: str) -> str:
    parser = PageText()
    parser.feed(value)
    parser.close()
    return " ".join("".join(parser.body).split())


def marked_text(value: str) -> str:
    return plain_text(re.sub(r"</?(?:jats:)?[\w-]+(?:\s[^<>]*)?>", " ", value))


async def academic_json(url: httpx.URL, options: RetrievalOptions) -> tuple[dict, str]:
    try:
        async with checked_response(url, "application/json", options=options) as (final_url, response, mime):
            if not response.is_success or mime != "application/json":
                return {}, str(final_url)
            data, truncated = await read_prefix(response, options.max_bytes)
            decoded = json.loads(data) if not truncated else None
            return (decoded if isinstance(decoded, dict) else {}), str(final_url)
    except FETCH_ERRORS:
        return {}, str(url)


def crossref_publication(item: dict) -> Publication:
    names = [
        " ".join(filter(None, (author.get("given"), author.get("family"))))
        for author in item.get("author", [])
    ]
    date_parts = item.get("published", {}).get("date-parts") or [[]]
    year = next(iter(date_parts[0]), None)
    return Publication(
        title=marked_text(next(iter(item.get("title") or []), "")),
        doi=normalize_doi(item.get("DOI")),
        authors=[name for name in names if name],
        year=year if isinstance(year, int) else None,
        venue=marked_text(next(iter(item.get("container-title") or []), "")),
        abstract=marked_text(item.get("abstract") or ""),
    )


def openalex_publication(item: dict) -> Publication:
    positions = sorted(
        (position, word)
        for word, offsets in (item.get("abstract_inverted_index") or {}).items()
        for position in offsets
    )
    location = item.get("best_oa_location") or {}
    oa = item.get("open_access") or {}
    primary = item.get("primary_location") or {}
    return Publication(
        title=marked_text(item.get("title") or ""),
        doi=normalize_doi(item.get("doi")),
        authors=[
            entry["author"]["display_name"] for entry in item.get("authorships", [])
            if (entry.get("author") or {}).get("display_name")
        ],
        year=item.get("publication_year"),
        venue=(primary.get("source") or {}).get("display_name") or "",
        abstract=" ".join(word for _, word in positions),
        open_access_url=(location.get("landing_page_url") or oa.get("oa_url") or "") if oa.get("is_oa") else "",
        pdf_url=(location.get("pdf_url") or "") if location.get("is_oa") and oa.get("is_oa") else "",
    )


def title_matches(candidates: list[Publication], title: str, authors: list[str]) -> list[Publication]:
    title_key = normalized_title(title)
    author_keys = {normalized_title(name.split()[-1]) for name in authors if name.split()}
    matches = {
        work.doi: work for work in candidates if work.doi and normalized_title(work.title) == title_key
        and (not author_keys or any(normalized_title(name.split()[-1]) in author_keys
                                    for name in work.authors if name.split()))
    }
    return list(matches.values())


async def find_publication(
    doi: str, title: str, authors: list[str], options: RetrievalOptions,
) -> tuple[Publication | None, str, str]:
    corroboration = None
    if doi:
        data, source = await academic_json(httpx.URL(f"{CROSSREF}/{quote(doi, safe='/')}"), options)
        work = crossref_publication(data.get("message") or {})
        if work.title and work.doi == doi and title_matches([work], title or work.title, authors):
            return work, "Crossref", source
    elif title:
        query = {"query.bibliographic": " ".join([title, *authors[:3]]), "rows": 5}
        data, source = await academic_json(httpx.URL(CROSSREF, params=query), options)
        matches = title_matches(
            [crossref_publication(item) for item in (data.get("message") or {}).get("items", [])], title, authors,
        )
        if len(matches) == 1:
            return matches[0], "Crossref", source
        if matches:
            authored_matches = [work for work in matches if work.authors]
            if len(authored_matches) != 1:
                return None, "", ""
            corroboration = authored_matches[0]
    else:
        return None, "", ""

    if doi:
        data, source = await academic_json(httpx.URL(f"{OPENALEX}/https://doi.org/{quote(doi, safe='/')}"), options)
        work = openalex_publication(data)
        matches = title_matches([work], title or work.title, authors) if work.title and work.doi == doi else []
        return (matches[0] if matches else None), "OpenAlex", source
    data, source = await academic_json(httpx.URL(OPENALEX, params={"search": title, "per-page": 5}), options)
    matches = title_matches([openalex_publication(item) for item in data.get("results", [])], title, authors)
    if len(matches) == 1 and corroboration:
        work = matches[0]
        surnames = [normalized_title(name.split()[-1]) for name in work.authors if name.split()]
        expected = [normalized_title(name.split()[-1]) for name in corroboration.authors if name.split()]
        if work.doi != corroboration.doi or not expected or surnames != expected or work.year != corroboration.year:
            return None, "", ""
    return (matches[0] if len(matches) == 1 else None), "OpenAlex", source


async def fetch_open_text(
    url: str, title: str, doi: str, options: RetrievalOptions,
) -> tuple[str, str] | None:
    try:
        candidate = httpx.URL(url)
        if candidate.scheme != "https" or candidate.userinfo or researchgate_page_type(candidate):
            return None
        async with checked_response(candidate, "application/pdf,text/html,application/xhtml+xml", options=options) as (
            final_url, response, mime,
        ):
            if (
                not response.is_success or researchgate_page_type(final_url)
                or response.headers.get("cf-mitigated") == "challenge"
                or response.headers.get("content-encoding", "identity").lower() != "identity"
                or mime not in {"application/pdf", "text/html", "application/xhtml+xml"}
            ):
                return None
            limit = max(options.max_bytes, 4 * 1024 * 1024) if mime == "application/pdf" else options.max_bytes
            data, truncated = await read_prefix(response, limit)
            if truncated:
                return None
            if mime == "application/pdf" and data.startswith(b"%PDF-"):
                from app.services.documents import DocumentError, index_document

                try:
                    extracted, _, _ = await run_in_threadpool(index_document, data, "application/pdf")
                except DocumentError:
                    return None
                text = " ".join(extracted.split())
            elif mime in {"text/html", "application/xhtml+xml"}:
                html = decode_page(data, response, mime)
                parser = PageText(capture_article_body=True)
                parser.feed(html)
                parser.close()
                page_doi = normalize_doi(parser.metadata.get("citation_doi"))
                page_title = parser.metadata.get("citation_title") or parser.metadata.get("og:title") or ""
                if (page_doi and page_doi != doi) or (
                    not page_doi and normalized_title(page_title) != normalized_title(title)
                ):
                    return None
                text = " ".join("".join(parser.article_body).split())
            else:
                return None
            if text and not ACCESS_NOTICE.match(text):
                return text[:options.max_chars], str(final_url)
    except FETCH_ERRORS:
        return None
    return None


async def supplement_publication(
    url: httpx.URL, final_url: httpx.URL, result: LinkSource, options: RetrievalOptions,
) -> None:
    doi = result.get("doi") or url_doi(final_url) or url_doi(url)
    title = publication_slug(final_url) or publication_slug(url)
    authors = result.get("authors", [])
    if result["title"] and result["title"] not in {url.host, final_url.host} and (authors or not title) and result["http_status"] in {200, 206}:
        title = result["title"]
    work, provider, source_url = await find_publication(doi, title, authors, options)
    if not work:
        result["warnings"].append("No verified matching publication was found in public scholarly sources.")
        return
    source: AcademicSource = {"provider": provider, "url": source_url, "kind": "metadata"}
    sources = [source]
    result.update(
        method="academic", outcome="partial", title=work.title[:200], doi=work.doi, academic_sources=sources,
    )
    if work.authors:
        result["authors"] = [name[:300] for name in work.authors[:100]]
    if work.year:
        result["year"] = work.year
    if work.venue:
        result["venue"] = work.venue[:300]
    if work.abstract:
        result["abstract"] = work.abstract[:options.max_chars]
        sources.append({**source, "kind": "abstract"})

    if provider == "OpenAlex":
        enriched, abstract_url = work, source_url
    else:
        data, abstract_url = await academic_json(
            httpx.URL(f"{OPENALEX}/https://doi.org/{quote(work.doi, safe='/')}"), options,
        )
        enriched = openalex_publication(data)
    if enriched.doi != work.doi:
        enriched = Publication("", "")
    if enriched.authors and not result.get("authors"):
        result["authors"] = [name[:300] for name in enriched.authors[:100]]
    if enriched.year and not result.get("year"):
        result["year"] = enriched.year
    if enriched.venue and not result.get("venue"):
        result["venue"] = enriched.venue[:300]
    if provider != "OpenAlex" and (
        (enriched.authors and not work.authors) or (enriched.year and not work.year) or (enriched.venue and not work.venue)
    ):
        sources.append({"provider": "OpenAlex", "url": abstract_url, "kind": "metadata"})
    if not result.get("abstract") and enriched.abstract:
        result["abstract"] = enriched.abstract[:options.max_chars]
        sources.append({"provider": "OpenAlex", "url": abstract_url, "kind": "abstract"})
    if not result.get("abstract"):
        data, abstract_url = await academic_json(httpx.URL(EUROPE_PMC, params={
            "query": f'DOI:"{work.doi}"', "format": "json", "resultType": "core", "pageSize": 3,
        }), options)
        for record in (data.get("resultList") or {}).get("result", []):
            if normalize_doi(record.get("doi")) == work.doi and record.get("abstractText"):
                result["abstract"] = marked_text(record["abstractText"])[:options.max_chars]
                sources.append({"provider": "Europe PMC", "url": abstract_url, "kind": "abstract"})
                break

    for link in dict.fromkeys(filter(None, (enriched.pdf_url, enriched.open_access_url))):
        try:
            candidate = httpx.URL(link)
        except httpx.InvalidURL:
            continue
        if candidate.scheme != "https" or not candidate.host or candidate.userinfo or researchgate_page_type(candidate):
            continue
        result.setdefault("open_access_url", str(candidate))
        try:
            async with asyncio.timeout(options.timeout):
                excerpt = await fetch_open_text(link, work.title, work.doi, options)
        except TimeoutError:
            excerpt = None
        if excerpt:
            result["full_text_excerpt"], full_text_url = excerpt
            sources.append({"provider": "OpenAlex open-access location", "url": full_text_url, "kind": "full_text_excerpt"})
            break
    result["warnings"].append(
        "Public scholarly sources supplied supplementary material."
        if result["text"] else "Public scholarly sources were used in place of the ResearchGate page."
    )
    if result.get("open_access_url") and not result.get("full_text_excerpt"):
        result["warnings"].append("An open-access location was reported, but no full text could be extracted.")
