"""Loads data/fault_codes.json into documents/document_chunks: one document
per drive manual, one chunk per fault card, so a fault's causes are never
split from its fixes. Safe to re-run: it replaces the cards it loaded before.

Run from backend/:  python -m app.modules.rag.load_fault_codes [tenant_id]
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select

from app.db import SessionLocal
from app.modules.auth.users import DEFAULT_TENANT_ID
from app.modules.rag.embeddings import get_embeddings_client
from app.modules.rag.models import Document, DocumentChunk

DATA_FILE = Path(__file__).parent / "data" / "fault_codes.json"

# model -> (citation title, manual URL)
MANUALS = {
    "GD200A": (
        "INVT GD200A Operation Manual V3.1 - fault codes",
        "https://www.invt.com/uploads/file1/20260805/GD200A_Manual_EN_V3.1.pdf",
    ),
    "GD20": (
        "INVT GD20 Operation Manual V2.1 - fault codes",
        "https://www.invt.com/uploads/file1/20250902/GD20%20VFD%20Manual_V2.1.pdf",
    ),
    "GD350": (
        "INVT GD350 User Manual V2.1 - fault codes",
        "https://www.invt.com/uploads/file1/20260327/GD350%20Manual_V2.1.pdf",
    ),
}


def load_cards() -> list[dict]:
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))


def card_text(card: dict) -> str:
    """The text that is both embedded and shown to the LLM."""
    lines = [f"INVT {card['model']} fault code {card['code']}: {card['name']}"]
    if card["fault_type_no"] is not None:
        lines.append(f"Fault type number: {card['fault_type_no']}")
    lines.append(f"Family: {card['family']}")
    lines.append(f"Severity: {card['severity']}")
    lines.append("Possible causes:")
    lines.extend(f"- {cause}" for cause in card["possible_causes"])
    lines.append("What to do:")
    lines.extend(f"- {fix}" for fix in card["solutions"])
    if card["related_parameters"]:
        lines.append("Related parameters: " + "; ".join(card["related_parameters"]))
    if "review_note" in card:
        lines.append(f"Reviewer note (not from the manual): {card['review_note']}")
    lines.append(f"Manual page: {card['source_pages']}")
    return "\n".join(lines)


async def load(tenant_id: str) -> int:
    cards = load_cards()
    texts = [card_text(card) for card in cards]
    vectors = await get_embeddings_client().embed(texts)

    # One transaction: a failure part-way leaves the previously loaded cards in place.
    with SessionLocal.begin() as db:
        document_ids = {}
        for model, (title, url) in MANUALS.items():
            document = db.scalar(
                select(Document).where(Document.tenant_id == tenant_id, Document.source_uri == url)
            )
            if document is None:
                document = Document(tenant_id=tenant_id, source_uri=url, title=title)
                db.add(document)
            document.title = title
            document.status = "ready"
            document.ingested_at = datetime.now(UTC)
            db.flush()
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
            document_ids[model] = document.id

        for card, text, vector in zip(cards, texts, vectors, strict=True):
            db.add(
                DocumentChunk(
                    document_id=document_ids[card["model"]],
                    tenant_id=tenant_id,
                    chunk_text=text,
                    embedding=vector,
                    chunk_metadata={
                        "kind": "fault_code",
                        "code": card["code"],
                        "model": card["model"],
                        "fault_type_no": card["fault_type_no"],
                    },
                )
            )
    return len(cards)


if __name__ == "__main__":
    tenant = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TENANT_ID
    print(f"Loaded {asyncio.run(load(tenant))} fault cards for tenant '{tenant}'")
