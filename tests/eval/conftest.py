"""Session data build for the ``-m eval`` golden-set run against Docker Atlas (P05-T9).

The session fixture builds the seed-42 dataset in a dedicated ``HCS_DB=hcs_eval_pytest`` with the
fake provider, in a temporary root with the cwd moved there so no developer ``.env`` is read
(TEST-01). Session fixtures run before the function-scoped autouse ``_hermetic_env``, so this
fixture applies the provider rules itself. ``eval_run_env`` re-applies the env before each test,
after ``_hermetic_env`` (autouse fixtures are set up first). If Atlas is unreachable the
``atlas_uri`` fixture fails with "run `docker compose up -d --wait`"; it never skips.
"""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymongo
import pytest

from contact_search import cli

EVAL_DB = "hcs_eval_pytest"
_CLEARED = (
    "OPENAI_API_KEY",
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "LANGSMITH_API_KEY",
    "LANGCHAIN_API_KEY",
)
_BUILD = (
    ["synth", "--seed", "42"],
    ["indexes", "apply", "--wait"],
    ["seed", "contacts"],
    ["ingest", "--all"],
    ["indexes", "wait"],
)


@pytest.fixture(scope="session")
def eval_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("eval_root")


@pytest.fixture(scope="session")
def eval_env(eval_root: Path, atlas_uri: str) -> Iterator[dict[str, str]]:
    env = {
        "HCS_DB": EVAL_DB,
        "HCS_DATA_DIR": str(eval_root / "data"),
        "HCS_TODAY": "2026-06-01",
        "HCS_MODEL_PROVIDER": "fake",
        "HCS_MONGODB_URI": atlas_uri,
    }
    client: pymongo.MongoClient[dict[str, Any]] = pymongo.MongoClient(
        atlas_uri, serverSelectionTimeoutMS=3000
    )
    try:
        client.drop_database(EVAL_DB)
        with pytest.MonkeyPatch.context() as mp:
            for name in _CLEARED:
                mp.delenv(name, raising=False)
            for name in [n for n in os.environ if n.startswith("HCS_")]:
                mp.delenv(name)
            for key, value in env.items():
                mp.setenv(key, value)
            mp.chdir(eval_root)
            for argv in _BUILD:
                assert cli.main(argv) == 0, f"hcs {' '.join(argv)} failed"
        yield env
    finally:
        client.drop_database(EVAL_DB)
        client.close()


@pytest.fixture
def eval_run_env(
    eval_env: dict[str, str], eval_root: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    for name in _CLEARED:
        monkeypatch.delenv(name, raising=False)
    for key, value in eval_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(eval_root)
    assert os.environ["HCS_DB"] == EVAL_DB
    return eval_env


@pytest.fixture(scope="session")
def eval_runs() -> dict[str, Any]:
    """Cache of full ``hcs eval`` runs, keyed by name, shared by the tests of one session."""
    return {}
