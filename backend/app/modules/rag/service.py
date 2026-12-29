"""RAG Module (plan Section H.2, D). Phase 3, owner: Prince."""

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.modules.rag.embeddings import EmbeddingsClient, get_embeddings_client
from app.modules.rag.fault_lookup import FaultQuery, models_listing, parse_in_conversation
from app.modules.rag.load_fault_codes import MANUALS
from app.modules.rag.models import Document, DocumentChunk


@dataclass
class RetrievedChunk:
    chunk_id: str
    text: str
    score: float  # cosine similarity (1 - cosine distance); higher is better
    source_uri: str
    document_id: str
    title: str


@dataclass
class FaultLookup:
    chunks: list[RetrievedChunk]
    notes: list[str]  # facts about the lookup the LLM must respect (code not in the data, drive unknown, ...)


class RAGService:
    def __init__(self, *, db: Session | None = None, embeddings: EmbeddingsClient | None = None) -> None:
        self._db = db
        self._embeddings = embeddings or get_embeddings_client()

    async def retrieve(
        self, *, tenant_id: str, query: str, top_k: int = 5, models: tuple[str, ...] = ()
    ) -> list[RetrievedChunk]:
        """models limits the search to those drives' fault cards."""
        vectors = await self._embeddings.embed([query])
        if not vectors:
            return []
        query_vector = vectors[0]

        db = self._db or SessionLocal()
        try:
            distance = DocumentChunk.embedding.cosine_distance(query_vector)
            stmt = (
                select(DocumentChunk, Document.title, Document.source_uri, distance.label("distance"))
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(DocumentChunk.tenant_id == tenant_id, Document.status == "ready")
                .order_by(distance)
                .limit(top_k)
            )
            if models:
                stmt = stmt.where(DocumentChunk.chunk_metadata["model"].as_string().in_(models))
            rows = db.execute(stmt).all()
        finally:
            if self._db is None:
                db.close()

        return [
            RetrievedChunk(
                chunk_id=chunk.id,
                text=chunk.chunk_text,
                score=1.0 - dist,
                source_uri=source_uri,
                document_id=chunk.document_id,
                title=title,
            )
            for chunk, title, source_uri, dist in rows
        ]

    async def lookup_faults(self, *, tenant_id: str, query: str, history: list[dict]) -> FaultLookup:
        """Exact fault-card lookup by code/type number and drive; vector
        search only when the message names no code at all."""
        fault = parse_in_conversation(query, history)
        notes: list[str] = []
        chunks: list[RetrievedChunk] = []

        if fault.other_models:
            notes.append(
                f"There is no data for {', '.join(fault.other_models)}. The data covers only "
                f"{', '.join(MANUALS)}. Say so, and ask whether the drive is really one of those."
            )
        if fault.models or not fault.other_models:
            if fault.has_code:
                chunks, found = self._fault_cards(tenant_id=tenant_id, fault=fault)
                notes.extend(_missing_notes(fault, found))
            else:
                chunks = await self.retrieve(tenant_id=tenant_id, query=query, models=fault.models)
                notes.append(
                    "The user gave no fault code. These cards are only the closest matches by meaning, not a "
                    "diagnosis: use those that fit, say so if none do, and ask which code the display shows."
                    if chunks
                    else "Nothing in the fault-code data matches this question. Say so clearly."
                )
        if {"STo", "STO"} <= set(fault.codes):
            notes.append(
                "STo (maladjustment, a motor-control fault) and STO (Safe Torque Off, a safety stop) are "
                "different faults that look alike on the display. Explain the difference and ask which one it is."
            )
        if not fault.has_drive:
            notes.append(
                "The user has not said which drive it is. Give the answer for each drive in the cards, "
                "then ask which model they have."
            )
        return FaultLookup(chunks=chunks, notes=notes)

    def _fault_cards(self, *, tenant_id: str, fault: FaultQuery) -> tuple[list[RetrievedChunk], list[dict]]:
        """Returns the cards and their metadata."""
        meta = DocumentChunk.chunk_metadata
        stmt = (
            select(DocumentChunk, Document.title, Document.source_uri)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                Document.tenant_id == tenant_id,
                Document.status == "ready",
                meta["kind"].as_string() == "fault_code",
                or_(
                    meta["code"].as_string().in_(fault.codes),
                    meta["fault_type_no"].as_integer().in_(fault.type_numbers),
                ),
            )
            .order_by(meta["model"].as_string(), meta["code"].as_string())
        )
        if fault.models:
            stmt = stmt.where(meta["model"].as_string().in_(fault.models))

        db = self._db or SessionLocal()
        try:
            rows = db.execute(stmt).all()
        finally:
            if self._db is None:
                db.close()

        chunks = [
            RetrievedChunk(
                chunk_id=chunk.id,
                text=chunk.chunk_text,
                score=1.0,
                source_uri=source_uri,
                document_id=chunk.document_id,
                title=title,
            )
            for chunk, title, source_uri in rows
        ]
        return chunks, [chunk.chunk_metadata for chunk, _, _ in rows]


def _missing_notes(fault: FaultQuery, found: list[dict]) -> list[str]:
    notes = [f'"{code}" is not in the fault-code data for any drive. Say so clearly.' for code in fault.unknown_codes]
    for model in fault.models or (None,):
        where = f"the {model} data" if model else "the fault-code data"
        cards = [m for m in found if model in (None, m["model"])]
        for code in fault.codes:
            if all(m["code"] != code for m in cards):
                others = [m for m in models_listing(code) if m not in fault.models] if model else []
                listed = f" (it is listed for {', '.join(others)})" if others else ""
                notes.append(f'"{code}" is not in {where}{listed}. Say so clearly.')
        for number in fault.type_numbers:
            if all(m["fault_type_no"] != number for m in cards):
                notes.append(f"Fault type number {number} is not in {where}. Say so clearly.")
    return notes


def get_rag_service() -> RAGService:
    return RAGService()
