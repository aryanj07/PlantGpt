"""Keeps the test suite away from real data and paid providers. pytest imports
this before any test module, so these win over backend/.env (environment
variables beat the env file in pydantic-settings).
"""

import os
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.TemporaryDirectory(prefix="plantgpt-tests-", ignore_cleanup_errors=True)
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_tmp.name) / 'test.db').as_posix()}"
for _key in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "TAVILY_API_KEY"):
    os.environ[_key] = ""

from app.db import Base, engine  # noqa: E402 - must come after the environment is set
from app.modules.auth import models as _auth  # noqa: E402, F401 - registers tables on Base.metadata
from app.modules.chat import models as _chat  # noqa: E402, F401
from app.modules.cost import models as _cost  # noqa: E402, F401
from app.modules.rag import models as _rag  # noqa: E402, F401

if engine.url.get_backend_name() != "sqlite":
    pytest.exit("Refusing to run: tests delete rows and must use the temporary SQLite database.", returncode=1)

Base.metadata.create_all(engine)


def pytest_unconfigure() -> None:
    engine.dispose()  # Windows cannot delete an open SQLite file
    _tmp.cleanup()
