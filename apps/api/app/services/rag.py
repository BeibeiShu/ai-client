from collections.abc import Iterator
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import DocumentChunk, File
from app.providers.azure_foundry import AzureFoundryAdapter
from app.providers.base import EnvCredentialResolver, ProviderConfig
from app.schemas.messages import Citation


async def embed_texts(settings: Settings, texts: list[str]) -> list[list[float]]:
    adapter = AzureFoundryAdapter(
        ProviderConfig(
            id="document-embeddings", name="Document embeddings", type="azure_foundry",
            base_url=settings.azure_foundry_base_url, credential_ref="AZURE_FOUNDRY_API_KEY",
        ),
        EnvCredentialResolver(),
    )
    return await adapter.embed(settings.azure_foundry_embedding_deployment, texts)


def split_document(content: str, pages: list[str] | None) -> Iterator[tuple[int | None, str]]:
    sections = enumerate(pages, 1) if pages is not None else [(None, content)]
    for page, section in sections:
        section = section.replace("\x00", "\ufffd").strip()
        for start in range(0, len(section), 680):
            chunk = section[start:start + 800].strip()
            if chunk:
                yield page, chunk
            if start + 800 >= len(section):
                break


async def retrieve_chunks(
    session: AsyncSession, user_id: UUID, files: dict[UUID, File], embedding: list[float],
) -> tuple[str, list[dict]]:
    # Rank the scoped rows exactly so HNSW post-filtering cannot drop branch matches.
    distance = DocumentChunk.embedding.cosine_distance(embedding)
    rows = await session.execute(
        select(
            DocumentChunk.attachment_id, DocumentChunk.page_number,
            DocumentChunk.chunk_index, DocumentChunk.content, distance.label("distance"),
        )
        .where(DocumentChunk.user_id == user_id, DocumentChunk.attachment_id.in_(files))
        .order_by(distance + 0, DocumentChunk.attachment_id, DocumentChunk.chunk_index)
        .limit(6)
    )
    context = []
    citations = []
    for attachment_id, page, index, content, distance in rows:
        filename = files[attachment_id].original_name
        page_label = f", Page {page}" if page is not None else ""
        label = f"[Source: {filename}{page_label}, Chunk {index}]"
        context.append(f"{label}\n{content}")
        citations.append(Citation(
            attachment_id=attachment_id, filename=filename, page_number=page,
            chunk_index=index, snippet=content[:240], score=1 - distance,
        ).model_dump(mode="json"))
    return "\n\n".join(context), citations
