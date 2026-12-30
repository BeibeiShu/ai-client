"""Build bounded, path-aware context from selected ZIP entries."""

import math
import re
import unicodedata
from dataclasses import dataclass
from heapq import nlargest
from logging import getLogger
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.db.models import ArchiveEntry, File
from app.providers.errors import ProviderError
from app.schemas.messages import Citation
from app.services.rag import embed_texts, split_document

MAX_ARCHIVES = 8
MAX_RETRIEVED_ENTRIES = 12
MAX_SEMANTIC_CANDIDATES = 24
MAX_EXCERPTS = 6
MAX_CONTEXT_CHARS = 8_000
QUERY_WORD = re.compile(r"[^\W_]{2,}(?:_[^\W_]+)*")
STOP_WORDS = {
    "about", "and", "are", "can", "code", "does", "explain", "file", "from", "how", "into",
    "please", "show", "that", "the", "this", "what", "where", "which", "with", "would",
}
logger = getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    id: UUID
    file_id: UUID
    path: str
    selected: bool


@dataclass(frozen=True)
class Excerpt:
    entry: Entry
    index: int
    text: str
    relevance: float


def _paths_in_query(entries: list[Entry], query: str) -> set[UUID]:
    boundary = r"[a-z0-9_./-]"
    query = unicodedata.normalize("NFC", query).casefold().replace("\\", "/")
    query = re.sub(rf"(?<!{boundary})(?:\./)+", "", query)
    matched = set()
    for entry in entries:
        for path in dict.fromkeys((entry.path, entry.path.rsplit("/", 1)[-1])):
            path = unicodedata.normalize("NFC", path).casefold()
            if path in query and re.search(rf"(?<!{boundary}){re.escape(path)}(?![a-z0-9_/-]|\.[a-z0-9.])", query):
                matched.add(entry.id)
                break
    return matched


def _terms(query: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        word for word in QUERY_WORD.findall(query.lower()) if len(word) <= 64 and word not in STOP_WORDS
    ))[:8]


async def _search_entries(session: AsyncSession, files: dict[UUID, File], terms: tuple[str, ...]) -> list[UUID]:
    query = func.to_tsquery(literal_column("'simple'"), " | ".join(f"{term}:*" for term in terms))
    vector = ArchiveEntry.search_vector
    return list(await session.scalars(select(ArchiveEntry.id).where(
        ArchiveEntry.file_id.in_(files), ArchiveEntry.selected.is_(True), vector.bool_op("@@")(query),
    ).order_by(func.ts_rank(vector, query).desc(), ArchiveEntry.id).limit(MAX_RETRIEVED_ENTRIES)))


def _candidate_excerpts(rows, entries: dict[UUID, Entry], terms: tuple[str, ...]) -> list[Excerpt]:
    excerpts = []
    for entry_id, text in rows:
        entry = entries[entry_id]
        path = entry.path.lower()
        content_terms = tuple(term for term in terms if term not in path)
        path_score = (len(terms) - len(content_terms)) / 2

        chunks = (
            (index, chunk, chunk.lower()) for index, (_, chunk) in enumerate(split_document(text, None))
        )
        excerpts.extend(nlargest(4, (
            Excerpt(entry, index, chunk, path_score + sum(term in lower for term in content_terms))
            for index, chunk, lower in chunks
        ), key=lambda excerpt: (excerpt.relevance, -excerpt.index)))
    # Prefer one excerpt per file when scores are tied.
    return sorted(excerpts, key=lambda excerpt: (-excerpt.relevance, excerpt.index))[:MAX_SEMANTIC_CANDIDATES]


async def retrieve_archive_context(
    session: AsyncSession, files: dict[UUID, File], query: str, settings: Settings | None,
) -> tuple[str, list[dict]]:
    query = query[:8_000]
    file_order = {file_id: index for index, file_id in enumerate(files)}
    rows = await session.execute(select(
        ArchiveEntry.id, ArchiveEntry.file_id, ArchiveEntry.path, ArchiveEntry.selected,
    ).where(ArchiveEntry.file_id.in_(files)).order_by(ArchiveEntry.path, ArchiveEntry.id))
    entries = [Entry(*row) for row in rows]
    explicit_ids = _paths_in_query(entries, query)
    terms = _terms(query)
    selected = sorted(
        (entry for entry in entries if entry.selected and (not explicit_ids or entry.id in explicit_ids)),
        key=lambda entry: (-sum(word in entry.path.lower() for word in terms), file_order[entry.file_id]),
    )
    if not selected:
        return "", []
    selected_by_id = {entry.id: entry for entry in selected}
    matching_ids = []
    if terms and not explicit_ids:
        path_matches = [entry.id for entry in selected if any(term in entry.path.lower() for term in terms)]
        matching_ids = path_matches[:3] + await _search_entries(session, files, terms)
    nominated_ids = [entry_id for entry_id in matching_ids if entry_id in selected_by_id]
    candidate_ids = list(dict.fromkeys([*nominated_ids, *selected_by_id]))[:MAX_RETRIEVED_ENTRIES]
    texts = dict((await session.execute(select(ArchiveEntry.id, ArchiveEntry.text_content).where(
        ArchiveEntry.id.in_(candidate_ids), ArchiveEntry.selected.is_(True),
    ))).all())
    rows = [(entry_id, texts[entry_id]) for entry_id in candidate_ids if entry_id in texts]
    ranked = await run_in_threadpool(_candidate_excerpts, rows, selected_by_id, terms)
    if not ranked:
        return "", []
    scores = [excerpt.relevance / max(1, len(terms)) for excerpt in ranked]
    if settings is not None and settings.azure_foundry_embedding_deployment:
        try:
            query_vector, *vectors = await embed_texts(settings, [query, *[excerpt.text for excerpt in ranked]])
        except ProviderError:
            logger.warning("Archive embedding retrieval failed; using lexical ranking.")
        else:
            query_norm = math.sqrt(sum(value * value for value in query_vector))
            for index, vector in enumerate(vectors):
                scores[index] += sum(a * b for a, b in zip(query_vector, vector, strict=True)) / (
                    query_norm * math.sqrt(sum(value * value for value in vector))
                )

    sources, citations = [], []
    used_chars = 0
    for excerpt, score in sorted(zip(ranked, scores, strict=True), key=lambda item: -item[1]):
        entry = excerpt.entry
        filename = files[entry.file_id].original_name
        safe_filename = " ".join(filename.splitlines())
        label = f"[Source: {safe_filename} / {entry.path}, Chunk {excerpt.index}]"
        source = f"{label}\n{excerpt.text}"
        if used_chars + len(source) + 2 > MAX_CONTEXT_CHARS:
            continue
        sources.append(source)
        used_chars += len(source) + 2
        citations.append(Citation(
            attachment_id=entry.file_id, filename=filename, path=entry.path, page_number=None,
            chunk_index=excerpt.index, snippet=excerpt.text[:240], score=score,
        ).model_dump(mode="json"))
        if len(sources) == MAX_EXCERPTS:
            break
    return "\n\n".join(sources), citations
