# INVT fault-code RAG: what we added and changed (phase 1)

The assistant can now answer questions about INVT drive (VFD) fault codes using data from the INVT PDF manuals.

- Branch: `fault-rag` (local commits, not pushed)
- Tests: 177 pass
- Not checked yet: the wording of real LLM replies

## Source manuals

| Drive | Manual | Fault cards |
|---|---|---|
| GD200A | Operation Manual V3.1 | 33 |
| GD20 | Operation Manual V2.1 | 34 |
| GD350 | User Manual V2.1 | 77 |

Total: 144 cards, 78 different codes. Only the fault codes are included, not the full manuals.

## How it works

1. The fault codes from the PDFs are stored as cards in a JSON file. Each card has the code, meaning, causes, fixes,
   related parameters and manual page.
2. The loader saves each card as one row in Postgres, with an embedding for search by meaning.
3. The user asks a question, for example "GD200A showing OL2".
4. The router sees that it is a fault question and sends it to the RAG.
5. The lookup finds the code and drive in the message and fetches the exact card. If there is no code, it searches by
   meaning instead.
6. The card and the answer rules go to the LLM, which writes the reply. The manual is attached as the source.

## Files added

All paths are inside `backend/`.

| File | What it does |
|---|---|
| `app/modules/rag/data/fault_codes.json` | The 144 fault cards |
| `app/modules/rag/load_fault_codes.py` | Loads the cards into the database; safe to run again |
| `app/modules/rag/fault_lookup.py` | Finds fault codes, type numbers and drive names in a message |
| `alembic/versions/0004_drop_ivfflat_index.py` | Removes a search index that was hiding correct results |
| `tests/conftest.py` | Makes tests use a temporary database, so they cannot delete real data |
| `tests/test_fault_codes_data.py` | Checks that the cards are complete |
| `tests/test_fault_lookup.py` | Checks lookup, routing and the instructions sent to the LLM |
| `RAG_STATUS.md` | Technical notes: decisions, known limits, next steps |

## Files changed

| File | What changed |
|---|---|
| `app/modules/rag/service.py` | Added exact card lookup; search by meaning can be limited to one drive |
| `app/modules/router/classifier.py` | Fault questions go to the RAG and no longer start the sensor simulator |
| `app/modules/chat/service.py` | Added the answer rules, used by both normal and streaming replies |
| `../CLAUDE.md` | Added a fault-code section and updated the test instructions (not committed) |

No Flutter files were changed for this work, and no new packages were added.

## Rules given to the LLM

- Use only the cards; do not invent causes, fixes or parameters.
- Say clearly when a code or drive is not in the data.
- Before wiring or hardware work, tell the user to switch off, isolate, and wait for the capacitors to discharge.
- Show reviewer notes as reviewer notes, not as the manual.
- Reply in the user's language.

## Set up on another database

Run from `backend/`, with `DATABASE_URL` in `.env` pointing to that database:

```powershell
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m app.modules.rag.load_fault_codes
```

This is already done on the local database. Any other database, such as production, still needs both commands.

Run the tests:

```powershell
.venv\Scripts\python.exe -m pytest
```

## Known limits

- Questions with only a symptom are less accurate than questions with a code.
- "How do I fix it?" without a code does not fetch a card; the LLM sees only the earlier chat.
- Plain "GD200" is not treated as GD200A; the assistant is told to ask.
- The cards do not give a capacitor discharge time, so the LLM is told not to state one.

## Not in this phase

LLM tool calling, agent loops, live drive readings and Flutter changes.
