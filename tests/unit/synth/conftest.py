"""Session-scoped synth fixtures. They call the synth API with explicit parameters and never
read the environment (the root conftest forces ``HCS_TODAY`` for everything else)."""

from datetime import date
from pathlib import Path

import pytest

from contact_search.synth import render, writer
from contact_search.synth.generate import generate
from contact_search.synth.model import Dataset, Params

SEED = 42
TODAY = date(2026, 6, 1)
QUERY_MAX_LEN = 300


def params(batch: int = 1, seed: int = SEED) -> Params:
    return Params(seed=seed, today=TODAY, batch=batch, query_max_len=QUERY_MAX_LEN)


@pytest.fixture(scope="session")
def ds_b1() -> Dataset:
    return generate(params(1))


@pytest.fixture(scope="session")
def ds_b2() -> Dataset:
    return generate(params(2))


@pytest.fixture(scope="session")
def art_b1(ds_b1: Dataset) -> dict[str, bytes]:
    return render.render(ds_b1)


@pytest.fixture(scope="session")
def art_b2(ds_b2: Dataset) -> dict[str, bytes]:
    return render.render(ds_b2)


@pytest.fixture(scope="session")
def written_b1(tmp_path_factory: pytest.TempPathFactory, art_b1: dict[str, bytes]) -> Path:
    data_dir = tmp_path_factory.mktemp("written_b1") / "data"
    writer.write_atomically(data_dir, art_b1)
    return data_dir
