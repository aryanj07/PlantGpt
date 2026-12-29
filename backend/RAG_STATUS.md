# Fault-code RAG status (branch fault-rag, local commits only, no push)

## Done
- Data: 144 cards in app/modules/rag/data/fault_codes.json (never print it), load_fault_codes.py, tests/test_fault_codes_data.py.
- Step 1: tests/conftest.py forces a temp SQLite DB and blank LLM/Tavily keys. 111 tests pass; Postgres row counts unchanged.

## Next
- Step 2: migration dropping the ivfflat index.
