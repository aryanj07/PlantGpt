"""Fault-code RAG: parsing, routing, exact card lookup and the prompt both chat
paths send. The real cards are loaded into the temporary SQLite database with
fake vectors; only vector search (which needs pgvector) is faked.
"""

import asyncio
import json

import pytest
from sqlalchemy import delete

from app.db import SessionLocal
from app.modules.chat import service as chat_service
from app.modules.llm_gateway.gateway import GatewayReply
from app.modules.rag import load_fault_codes
from app.modules.rag.fault_lookup import is_fault_question, parse, parse_in_conversation
from app.modules.rag.models import Document, DocumentChunk
from app.modules.rag.service import RAGService, RetrievedChunk
from app.modules.router.classifier import Route, classify

TENANT = "fault-tenant"
ALL_DRIVES = {"GD200A", "GD20", "GD350"}


class _FakeEmbeddings:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 384 for _ in texts]


class _FakeVectorRAG(RAGService):
    def __init__(self) -> None:
        super().__init__(embeddings=_FakeEmbeddings())
        self.searches: list[tuple[str, ...]] = []

    async def retrieve(self, *, tenant_id, query, top_k=5, models=()):
        self.searches.append(models)
        return [RetrievedChunk("c1", "INVT GD20 fault code OL1: Motor overload", 0.7, "uri", "d1", "GD20 manual")]


class _FakeGateway:
    def __init__(self) -> None:
        self.system_prompt = ""

    async def generate(self, *, system_prompt, history, user_message):
        self.system_prompt = system_prompt
        return GatewayReply(content="reply", model_used="fake")

    async def generate_stream(self, *, system_prompt, history, user_message):
        self.system_prompt = system_prompt
        yield "reply"

    def get_last_call_info(self):
        return None


@pytest.fixture(scope="module", autouse=True)
def _cards():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(load_fault_codes, "get_embeddings_client", _FakeEmbeddings)
        asyncio.run(load_fault_codes.load(TENANT))
    yield
    with SessionLocal.begin() as db:
        db.execute(delete(DocumentChunk))
        db.execute(delete(Document))


def _lookup(message: str, *earlier: str, tenant_id: str = TENANT):
    """Returns ({(model, code)}, notes, vector searches)."""
    rag = _FakeVectorRAG()
    history = [{"role": "user", "content": m} for m in earlier]
    result = asyncio.run(rag.lookup_faults(tenant_id=tenant_id, query=message, history=history))
    cards = set()
    for chunk in result.chunks:
        head = chunk.text.splitlines()[0].removeprefix("INVT ").split(": ")[0]
        cards.add(tuple(head.split(" fault code ")))
    return cards, " ".join(result.notes), rag.searches


def _each(code: str, models=ALL_DRIVES) -> set:
    return {(m, code) for m in models}


LOOKUP_CASES = [
    # exact code with drive, and the spellings people really type
    ("GD200A showing OL2", {("GD200A", "OL2")}),
    ("gd200a ol2", {("GD200A", "OL2")}),
    ("0L2 on my GD20", {("GD20", "OL2")}),
    ("Goodrive 200A is showing OL2", {("GD200A", "OL2")}),
    ("GD350-7R5G-4 tripped on OUt1", {("GD350", "OUt1")}),
    ("GD350 EPN fault", {("GD350", "E-PN")}),
    ("GD350 p-e10", {("GD350", "P-E10")}),
    # a space inside the code
    ("GD200A showing OL 2.", {("GD200A", "OL2")}),
    ("gd20 0l 2", {("GD20", "OL2")}),
    ("GD350 P-E 10", {("GD350", "P-E10")}),
    ("GD350显示OC 1", {("GD350", "OC1")}),
    ("gd200a oh 2 fault", {("GD200A", "OH2")}),
    ("what does oh 1 mean?", _each("OH1")),
    ("GD20 OUt 1 and OV 3", {("GD20", "OUt1"), ("GD20", "OV3")}),
    # type numbers
    ("The GD20 has fault 12.", {("GD20", "OL2")}),
    ("GD200A type 12", {("GD200A", "OL2")}),
    ("fault 12 on GD20", {("GD20", "OL2")}),
    ("fault code 12", _each("OL2")),
    # word-like codes, with a drive or a fault word
    ("GD200A shows END", {("GD200A", "END")}),
    ("ce error on gd20", {("GD20", "CE")}),
    ("tE fault", _each("tE")),
    ("What does OT mean on GD350?", {("GD350", "OT")}),
    ("GD200A display shows /", {("GD200A", "/")}),
    # STo and STO
    ("GD350 STo", {("GD350", "STo")}),
    ("GD350 STO", {("GD350", "STo"), ("GD350", "STO")}),
    ("GD350 sto fault", {("GD350", "STo"), ("GD350", "STO")}),
    # no drive
    ("What does OL2 mean?", _each("OL2")),
    ("What does E-PN mean?", {("GD350", "E-PN")}),
    # several at once
    ("GD20 OC1 and OV2", {("GD20", "OC1"), ("GD20", "OV2")}),
]


@pytest.mark.parametrize("message,expected", LOOKUP_CASES, ids=[c[0] for c in LOOKUP_CASES])
def test_lookup_finds_exactly_the_right_cards(message: str, expected: set) -> None:
    cards, _, searches = _lookup(message)
    assert cards == expected
    assert searches == []  # exact lookup, no vector search
    assert classify(message) == Route.NEEDS_RAG


NOT_FAULTS = [
    "What should I check at the end of the shift?",
    "At the end of the month, send me the production summary.",
    "Why do errors go up at the end of the shift?",
    "Does the display turn off at the end?",
    "Is the drive end bearing hot?",
    "When will the trip end?",
    "Which CE marking applies to a crusher?",
    "What is the difference between type 1 cement and type 2 cement?",
    "The fault occurred 3 times and/or the error / warning light came on.",
    "How much PCE superplasticizer should go in this concrete mix design?",
    "How often should the UV lamps in the water treatment unit be replaced?",
    "Please send out 2 technicians to the kiln.",
    "Oh 2 conveyors stopped this morning.",
    "SEND OUT 2 TECHNICIANS",
    "Connect PE 2 to the earth bar.",
    "Can you tell me the steel grade for this shaft?",
]


@pytest.mark.parametrize("message", NOT_FAULTS)
def test_ordinary_sentences_are_not_fault_questions(message: str) -> None:
    assert not parse(message).has_code
    assert not is_fault_question(message)


def test_sto_both_explains_the_difference_but_exact_sto_does_not() -> None:
    assert "different faults" in _lookup("GD350 STO")[1]
    assert "different faults" not in _lookup("GD350 STo")[1]


def test_no_drive_asks_which_model() -> None:
    assert "ask which model" in _lookup("What does OL2 mean?")[1]
    assert "ask which model" not in _lookup("GD20 OL2")[1]


def test_follow_up_uses_the_latest_drive_the_user_named() -> None:
    cards, notes, _ = _lookup("And what about OL1?", "GD20 shows UV", "sorry, it is a GD200A")
    assert cards == {("GD200A", "OL1")}
    assert "ask which model" not in notes
    assert _lookup("what about type 12?", "GD20 shows UV")[0] == {("GD20", "OL2")}


@pytest.mark.parametrize("message,code,models", [("What does OC1 mean?", "OC1", ALL_DRIVES), ("CrCE", "CrCE", {"GD350"})])
def test_earlier_drive_without_data_does_not_block_later_codes(message: str, code: str, models: set) -> None:
    # the last drive named has no data, so the older GD20 must not be assumed either
    cards, notes, _ = _lookup(message, "GD20 shows UV", "what does gd200 mean?")
    assert cards == _each(code, models)
    assert "ask which model" in notes


def test_drive_listed_only_by_the_assistant_is_not_used() -> None:
    history = [{"role": "assistant", "content": "On GD20 it means VFD overload."}]
    assert parse_in_conversation("What does OL2 mean?", history).models == ()


def test_answering_which_model_brings_back_the_earlier_code() -> None:
    assert _lookup("It's a GD200A", "What does OL2 mean?")[0] == {("GD200A", "OL2")}
    # ...but a new symptom is a new question
    cards, _, searches = _lookup("The GD200A motor is overheating", "What does OL2 mean?")
    assert ("GD200A", "OL2") not in cards and searches == [("GD200A",)]


@pytest.mark.parametrize("message", ["GD200A shows OL9", "GD200A shows OL 9", "What is OL9?", "GD20 fault 99"])
def test_unknown_code_is_reported_and_never_searched(message: str) -> None:
    cards, notes, searches = _lookup(message)
    assert cards == set() and searches == []
    assert "not in the" in notes
    assert classify(message) == Route.NEEDS_RAG


def test_code_missing_on_this_drive_names_the_drive_that_has_it() -> None:
    cards, notes, _ = _lookup("GD20 shows E-PN")
    assert cards == set()
    assert "not in the GD20 data (it is listed for GD350)" in notes


def test_drive_without_data_is_not_answered_from_another_drive() -> None:
    cards, notes, searches = _lookup("GD300 shows OL2")
    assert cards == set() and searches == []
    assert "no data for GD300" in notes


def test_symptom_only_uses_vector_search_limited_to_a_known_drive() -> None:
    assert classify("motor is overheating") == Route.NEEDS_RAG
    _, notes, searches = _lookup("motor is overheating")
    assert searches == [()] and "not a diagnosis" in notes
    assert _lookup("motor is overheating", "I have a GD20")[2] == [("GD20",)]


def test_cards_are_limited_to_the_tenant_and_ready_documents() -> None:
    assert _lookup("GD200A OL2", tenant_id="someone-else")[0] == set()
    with SessionLocal() as db:
        db.query(Document).filter(Document.title.contains("GD200A")).update({"status": "failed"})
        db.commit()
        try:
            assert _lookup("GD200A OL2")[0] == set()
        finally:
            db.query(Document).update({"status": "ready"})
            db.commit()


def test_fault_question_never_starts_the_sensor_simulator() -> None:
    assert classify("drive is down with UV fault") == Route.NEEDS_RAG
    assert classify("Is the GD200A currently running or showing OL2 right now?") == Route.NEEDS_RAG
    # an explicit web search is still honoured
    assert classify("Search the web for GD200A OL2") == Route.NEEDS_RAG_AND_TOOL


def _ask(path: str, message: str, rag) -> tuple[str, list | None]:
    """Sends one message down one of the two chat paths; returns (system prompt, stored citations)."""
    conversation = chat_service.create_conversation(tenant_id=TENANT, user_id="u1")
    args = {
        "tenant_id": TENANT, "conversation_id": conversation.id, "content": message, "rag_service": rag,
    }
    gateway = _FakeGateway()

    async def run() -> None:
        if path == "post":
            await chat_service.post_user_message(llm_gateway=gateway, **args)
        else:
            events = [e async for e in chat_service.stream_assistant_reply(llm_gateway=gateway, **args)]
            assert json.loads(events[-1][len("data: ") :])["type"] == "done"

    asyncio.run(run())
    reply = chat_service.list_messages(tenant_id=TENANT, conversation_id=conversation.id)[-1]
    return gateway.system_prompt, reply.citations


def test_both_chat_paths_send_the_same_rules_and_card() -> None:
    post, stream = (_ask(path, "GD200A bCE fault", _FakeVectorRAG()) for path in ("post", "stream"))
    assert post == stream
    prompt, citations = post
    for expected in ("Use only the cards", "capacitors to discharge", "language of the user", "GD200A fault code bCE",
                     "Reviewer note (not from the manual)", "Manual page:", "Include each"):
        assert expected in prompt
    assert [c["title"] for c in citations] == ["INVT GD200A Operation Manual V3.1 - fault codes"]


def test_card_without_reviewer_note_forbids_writing_one() -> None:
    prompt, _ = _ask("post", "GD200A OL2", _FakeVectorRAG())
    assert "do not write one" in prompt and "Begin the answer with this safety warning" in prompt


@pytest.mark.parametrize("path", ["post", "stream"])
def test_failed_lookup_is_admitted_instead_of_guessed(path: str) -> None:
    class Broken(_FakeVectorRAG):
        async def lookup_faults(self, **_):
            raise RuntimeError("database down")

    prompt, citations = _ask(path, "GD200A OL2", Broken())
    assert "temporarily unavailable" in prompt and "Use only the cards" in prompt
    assert citations is None
