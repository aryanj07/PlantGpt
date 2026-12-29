# Fault-code RAG status (branch fault-rag, local commits only, no push)

Phase 1 is complete (all 7 steps). CLAUDE.md is updated but deliberately uncommitted.

## Done, and why
- Data: app/modules/rag/data/fault_codes.json (144 cards, never print it), load_fault_codes.py, tests/test_fault_codes_data.py.
- 1 tests/conftest.py: temp SQLite DB and blank LLM/Tavily keys, set before any app import.
- 2 alembic 0004: drops the ivfflat index (lists=100 missed rows on a small table). Applied to local Postgres.
- 3 rag/fault_lookup.py (text parsing only) and RAGService.lookup_faults in rag/service.py (tenant + ready filter).
- 4 router/classifier.py: fault question -> NEEDS_RAG, sensor simulator suppressed, explicit web search kept.
- 5 chat/service.py: _FAULT_RULES and _build_fault_block, called from _augment_context (shared by both paths).
- 6 tests/test_fault_lookup.py: real cards in SQLite, vector search faked.

## Decisions
- Drive memory reads only the USER's messages (last 16 messages); assistant replies list several drives.
- User answers "which model?" with just a drive: the earlier code is looked up again.
- Unknown code (OL9): no vector search, so similar cards cannot be passed off as the answer.
- INVT drive without data (GD300, also plain "GD200") named with the code: no cards from other drives; ask if it is a
  covered one. Named only in an earlier message: every drive's card is shown and the user is asked which model.
- Lowercase word-like codes (end, ce...) must be right next to a drive/fault word.
- UV, PCE, SPI, PIDE, dEu also need context or a message of 5 words or fewer (UV lamp, PCE cement additive).
- "OL 2" = OL2 for numbered codes. Lowercase "out 2"/"oh 2" need a drive, fault word or "shows"/"about" beside them; "PE 2" is not joined (protective earth).
- Bare "type N" needs a drive or an adjacent fault word ("type 1 cement").
- Lookup failure: the LLM is told to say it is unavailable, not to guess.
- No card has a capacitor discharge time, so the rules forbid stating a number.

## Commands (from backend/)
- .venv/Scripts/python.exe -m pytest
- .venv/Scripts/python.exe -m alembic upgrade head
- .venv/Scripts/python.exe -m app.modules.rag.load_fault_codes [tenant_id]

- Run: ../start_plantgpt.bat (one level above the repo) starts database + backend; run_local_backend.bat starts the client.

## Errors met
- "GD200A showing OL2" missed OL2 before migration 0004; it is the top hit after.
- Live reply hung: reasoning chunks and keep-alives kept resetting httpx's timeout. openrouter_adapter.py now allows 30 s
  to the first answer text, then retries; reasoning is disabled (first word in ~1 s instead of 20-50 s).
- openrouter/free picks random models of mixed quality. .env pins OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
  (priced $0 in cost/tracker.py). GLM 5.3, Gemma 4 and Intellect 4 free returned 429 when tried.
- "what does gd200 mean?" earlier in a chat blocked every later code: unsupported drives are no longer carried over.
- Small models skip conditional rules: rules now come after the cards, and code decides the safety/reviewer-note lines.

## Known limits
- Symptom search is weak: "low supply voltage" on GD200A does not return UV in the top 5.
- Follow-ups with no code or fault word ("how do I fix it?") get no cards, only the chat history.
- The free model does not always obey: in live checks it added a check to the STO answer, wrote a reviewer note for STo
  that has none, and answered a Spanish bCE question in English without the safety warning.

## Next
- Consider a stronger (paid) model for the known limits above. Production database still needs migration 0004 and the card load.
