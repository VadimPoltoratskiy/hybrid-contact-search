"""P05-T8: ``bootstrap.eval`` wiring, preflight mapping and ``main`` (hermetic, no client).

P04g-T6: the model warm-up runs after a passing preflight when ``semantic`` or ``hybrid`` is
selected (S04-AC-59..S04-AC-62).
"""

import logging
import shutil
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from contact_search.adapters.fake_models import HashingEmbedder, HeuristicChatModel
from contact_search.adapters.gazetteer import Gazetteer
from contact_search.adapters.mongo import client as mongo_client_module
from contact_search.adapters.mongo import indexes, ingest_store
from contact_search.bootstrap import api as api_boot
from contact_search.bootstrap import eval as eval_boot
from contact_search.config import Settings
from contact_search.domain.security import scope_from_auth
from contact_search.eval import golden
from contact_search.eval.ground_truth import load_ground_truth
from contact_search.query.warmup import WARMUP_EMBED_TEXT, WARMUP_QUERY
from tests.fakes.search import scenario as scn
from tests.fakes.search.geocoder import FakeGeocoder
from tests.fakes.search.models import FaultyEmbedder, RecordingChatModel
from tests.fakes.search.stores import InMemorySearchLog, InMemorySearchStore

REINDEX = "HCS_DB=hcs_<provider> hcs indexes apply --wait && hcs ingest --all"


class _StubCollection:
    def __init__(self, name: str) -> None:
        self.name = name


class _StubDb:
    def __getitem__(self, name: str) -> _StubCollection:
        return _StubCollection(name)


class _StubClient:
    def __init__(self) -> None:
        self.closed = False

    def __getitem__(self, name: str) -> _StubDb:
        return _StubDb()

    async def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------- preflight scripts


def _line(collection: str, expected: int) -> indexes.SearchableLine:
    return indexes.SearchableLine(collection, "idx", "brk_001", expected, expected)


def _script(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    async def wait_for_search_service(db: Any, **kw: Any) -> None:
        if case == "unreachable":
            raise indexes.SearchServiceUnavailable(30)

    async def read_vector_dims(db: Any) -> int | None:
        return {"index_missing": None, "dims_mismatch": 256}.get(case, 512)

    async def wait_ready(coll: Any, name: str, **kw: Any) -> float:
        assert isinstance(coll, _StubCollection)
        if case == "not_queryable":
            raise indexes.IndexNotReady(name, "BUILDING", "")
        return 0.0

    async def wait_searchable(db: Any, *, dims: int, **kw: Any) -> list[indexes.SearchableLine]:
        if case == "not_converged":
            raise indexes.NotSearchable("contact_chunks_vec", "brk_001", 10, 3)
        if case == "chunks_empty":
            return [_line("contacts", 150), _line("contact_chunks", 0)]
        return [_line("contacts", 150), _line("contact_chunks", 40)]

    async def find_foreign(self: Any, expected: str) -> str | None:
        return "text-embedding-3-small@512" if case == "embedding_model_mismatch" else None

    monkeypatch.setattr(indexes, "wait_for_search_service", wait_for_search_service)
    monkeypatch.setattr(indexes, "read_vector_dims", read_vector_dims)
    monkeypatch.setattr(indexes, "wait_ready", wait_ready)
    monkeypatch.setattr(indexes, "wait_searchable", wait_searchable)
    monkeypatch.setattr(ingest_store.MongoIngestStore, "find_foreign_embedding_model", find_foreign)


CASES = [
    ("unreachable", "unreachable", "docker compose up -d --wait"),
    ("index_missing", "index_missing", "hcs indexes apply --wait"),
    ("not_queryable", "not_queryable", "hcs indexes wait"),
    ("dims_mismatch", "dims_mismatch", REINDEX),
    ("embedding_model_mismatch", "embedding_model_mismatch", REINDEX),
    ("not_converged", "not_converged", "hcs indexes wait"),
    ("chunks_empty", "chunks_empty", "hcs ingest --all"),
]


@pytest.mark.parametrize(("case", "name", "fix"), CASES, ids=[c[0] for c in CASES])
async def test_s05_ac26_run_preflight_mapping(
    monkeypatch: pytest.MonkeyPatch, case: str, name: str, fix: str
) -> None:
    _script(monkeypatch, case)
    settings = Settings(_env_file=None, embed_dims=512)
    failure = await eval_boot.run_preflight(_StubDb(), settings, HashingEmbedder(512))
    assert failure is not None
    assert (failure.name, failure.fix) == (name, fix)
    assert "mongodb://" not in failure.detail


async def test_s05_ac26_run_preflight_all_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    _script(monkeypatch, "pass")
    settings = Settings(_env_file=None, embed_dims=512)
    assert await eval_boot.run_preflight(_StubDb(), settings, HashingEmbedder(512)) is None


# ---------------------------------------------------------------- main([])


@pytest.fixture
def wired(
    dataset: Any, kit: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> SimpleNamespace:
    """``main`` pointed at the tiny dataset, with a stub client and the search-fake spies."""
    stores: list[InMemorySearchStore] = []
    logs: list[InMemorySearchLog] = []
    clients: list[_StubClient] = []
    registry_calls: list[Path] = []

    def make_store(db: Any) -> InMemorySearchStore:
        stores.append(InMemorySearchStore.from_scenario())
        return stores[-1]

    def make_log(db: Any) -> InMemorySearchLog:
        logs.append(InMemorySearchLog())
        return logs[-1]

    def make_client(uri: str, **kw: Any) -> _StubClient:
        clients.append(_StubClient())
        return clients[-1]

    real_load_registry = api_boot.load_registry

    def load_registry(path: Path) -> Any:
        registry_calls.append(path)
        return real_load_registry(path)

    monkeypatch.setenv("HCS_DATA_DIR", str(dataset.data_dir))
    monkeypatch.setenv("HCS_TODAY", "2026-06-01")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(golden, "default_golden_path", lambda: dataset.golden_path)
    monkeypatch.setattr(mongo_client_module, "create_client", make_client)
    monkeypatch.setattr(api_boot, "MongoSearchStore", make_store)
    monkeypatch.setattr(api_boot, "MongoSearchLog", make_log)
    monkeypatch.setattr(api_boot, "load_registry", load_registry)
    return SimpleNamespace(stores=stores, logs=logs, clients=clients, registry_calls=registry_calls)


def _assert_clean_fixture(dataset: Any, kit: SimpleNamespace) -> None:
    meta, hand, defects = golden.load_hand(dataset.golden_path, query_max_len=300)
    planted = golden.derive_planted(golden.load_manifest(dataset.data_dir))
    gt = load_ground_truth(dataset.data_dir)
    assert defects == []
    assert golden.validate_rows([*planted, *hand], gt, {"brk_001", "brk_002"}) == []
    assert meta is not None
    sha = golden.planted_fingerprint(planted)
    assert (
        golden.check_freeze(meta, manifest_seed=42, evaluation_date=kit.TODAY, planted_sha256=sha)
        == []
    )


@pytest.mark.parametrize(("case", "name", "fix"), CASES, ids=[c[0] for c in CASES])
def test_s05_ac26_main_preflight_failure_exits_3(
    dataset: Any,
    kit: SimpleNamespace,
    wired: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    name: str,
    fix: str,
) -> None:
    _assert_clean_fixture(dataset, kit)
    _script(monkeypatch, case)
    assert eval_boot.main([]) == 3
    out = capsys.readouterr().out
    lines = out.splitlines()
    precondition = [x for x in lines if x.startswith("invalid  precondition")]
    assert len(precondition) == 1
    assert name in precondition[0]
    assert fix in precondition[0]
    assert not any(x.startswith(("invalid  defect", "invalid  mismatch")) for x in lines)
    assert lines[-1] == "exit 3 (invalid run)"
    assert all(s.calls == [] for s in wired.stores)
    assert all(log.calls == [] for log in wired.logs)
    assert wired.clients
    assert all(c.closed for c in wired.clients)
    assert wired.registry_calls == [dataset.data_dir / "users.json"]
    for token in kit.TOKENS:
        assert token not in out
    assert (dataset.data_dir / "eval_report.json").is_file()


def test_s05_ac26_main_config_error_exits_3(
    dataset: Any,
    kit: SimpleNamespace,
    wired: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    copy = tmp_path / "nogaz"
    shutil.copytree(dataset.data_dir, copy)
    (copy / "gazetteer.json").unlink()
    monkeypatch.setenv("HCS_DATA_DIR", str(copy))
    _script(monkeypatch, "pass")
    assert eval_boot.main([]) == 3
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if x.startswith("invalid  precondition"))
    assert "config_invalid" in line
    assert "gazetteer.json" in line
    assert "hcs synth --seed 42" in line
    assert wired.stores == []
    assert wired.logs == []
    assert wired.clients == []


def test_s05_ac26_main_registry_missing_names_synth(
    dataset: Any, wired: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    (dataset.data_dir / "users.json").unlink()
    assert eval_boot.main([]) == 3
    out = capsys.readouterr().out
    assert "users.json: missing_or_malformed; fix: hcs synth --seed 42" in out
    assert wired.clients == []


# ---------------------------------------------------------------- S05-AC-16 / S05-AC-17


@pytest.mark.parametrize(
    "argv", [["--modes", "semantic", "--gate"], ["--modes", "foo"], ["--k", "5"], ["-h"]]
)
def test_s05_ac16_usage_error_before_any_client(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    def explode(*a: Any, **kw: Any) -> Any:
        raise AssertionError("no client may be built on a usage error")

    def no_settings(*a: Any, **kw: Any) -> Any:
        raise AssertionError("no settings may be read on a usage error")

    monkeypatch.setattr(mongo_client_module, "create_client", explode)
    monkeypatch.setattr(eval_boot.common, "load_settings", no_settings)
    assert eval_boot.main(argv) == 2
    out = capsys.readouterr().out.splitlines()
    assert any("lexical, semantic, hybrid" in line for line in out)
    assert out[-1] == "exit 2 (usage error)"


def test_s05_ac17_usage_error_exit_line_is_last(capsys: pytest.CaptureFixture[str]) -> None:
    assert eval_boot.main(["--modes", "lexical,lexical"]) == 2
    out = capsys.readouterr()
    assert out.out.splitlines()[-1] == "exit 2 (usage error)"
    assert out.err == ""


# ---------------------------------------------------------------- S05-AC-11


def _scenario_models() -> tuple[FakeGeocoder, RecordingChatModel, FaultyEmbedder]:
    geocoder = FakeGeocoder(scn.gazetteer_entries())
    chat = RecordingChatModel(HeuristicChatModel(Gazetteer.from_entries(scn.gazetteer_entries())))
    return geocoder, chat, FaultyEmbedder(HashingEmbedder(512))


async def test_s05_ac11_semantic_flag_forced_on(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemorySearchStore.from_scenario()
    monkeypatch.setattr(api_boot, "MongoSearchStore", lambda db: store)
    monkeypatch.setattr(api_boot, "MongoSearchLog", lambda db: InMemorySearchLog())
    calls: list[Settings] = []
    real = api_boot.build_query_services

    def spy(settings: Settings, **kw: Any) -> Any:
        calls.append(settings)
        return real(settings, **kw)

    monkeypatch.setattr(api_boot, "build_query_services", spy)
    settings = Settings(_env_file=None, semantic_enabled=False, rrf_k=17, parse_timeout_ms=900)
    geocoder, chat, embedder = _scenario_models()
    services = eval_boot.build_services(
        settings,
        db=object(),
        today=scn.TODAY,
        now=lambda: scn.NOW,
        geocoder=geocoder,
        chat=chat,
        embedder=embedder,
    )
    run = await services.search.run(scn.LEAD_A, "house with a pool near Lakeview Drive", "hybrid")
    assert run.response.degraded is False
    assert [c[0] for c in embedder.calls] == ["embed_query"]
    assert len(calls) == 1
    assert calls[0].semantic_enabled is True
    assert calls[0].model_dump(exclude={"semantic_enabled"}) == settings.model_dump(
        exclude={"semantic_enabled"}
    )
    assert {c.scope for c in store.calls} == {scope_from_auth(scn.LEAD_A)}


def test_s05_ac21_context_holds_no_tokens(
    dataset: Any,
    kit: SimpleNamespace,
    wired: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[Any] = []

    async def fake_run_eval(opts: Any, ctx: Any, open_runtime: Any, echo: Any) -> int:
        seen.append(ctx)
        echo("done")
        return 0

    monkeypatch.setattr(eval_boot, "run_eval", fake_run_eval)
    assert eval_boot.main(["--modes", "lexical,hybrid"]) == 0
    (ctx,) = seen
    assert [u.user_id for u in ctx.users] == sorted(u.user_id for u in kit.USERS)
    assert ctx.chat_model == "heuristic-v1"
    assert ctx.embedding_model == "hashing-v1@512"
    assert ctx.out == dataset.data_dir / "eval_report.json"
    assert ctx.golden_path == dataset.golden_path
    text = repr(ctx) + capsys.readouterr().out
    for token in kit.TOKENS:
        assert token not in text
    assert wired.registry_calls == [dataset.data_dir / "users.json"]


# ---------------------------------------------------------------- S04-AC-59..S04-AC-62 (P04g-T6)


_REAL_BUILD_CHAT = eval_boot.common.build_chat_model
_REAL_BUILD_EMBEDDER = eval_boot.common.build_embedder


class _FailingWarmupChat(RecordingChatModel):
    """Raises on the warm-up text only; every other parse goes to the heuristic model."""

    async def parse_query(self, query: str, *, today: date) -> object:
        self.parse_calls.append((query, today))
        if query == WARMUP_QUERY:
            raise RuntimeError("sk-test warm-up secret")
        return await self.inner.parse_query(query, today=today)


def _eval_spies(
    monkeypatch: pytest.MonkeyPatch, chat_type: type[RecordingChatModel] = RecordingChatModel
) -> SimpleNamespace:
    spies = SimpleNamespace(chats=[], embedders=[])

    def _chat(settings: Settings, *, gazetteer: Gazetteer) -> RecordingChatModel:
        inner = _REAL_BUILD_CHAT(settings, gazetteer=gazetteer)
        assert isinstance(inner, HeuristicChatModel)
        spies.chats.append(chat_type(inner))
        return spies.chats[-1]

    def _embedder(settings: Settings) -> FaultyEmbedder:
        inner = _REAL_BUILD_EMBEDDER(settings)
        assert isinstance(inner, HashingEmbedder)
        spies.embedders.append(FaultyEmbedder(inner))
        return spies.embedders[-1]

    monkeypatch.setattr(eval_boot.common, "build_chat_model", _chat)
    monkeypatch.setattr(eval_boot.common, "build_embedder", _embedder)
    return spies


def test_s04_ac59_eval_hybrid_warms_up_before_first_query(
    wired: SimpleNamespace, kit: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, "pass")
    # a presence check that passes, so the golden queries run after the warm-up
    monkeypatch.setattr(
        eval_boot.contact_directory, "MongoContactDirectory", lambda db: kit.StubDirectory()
    )
    spies = _eval_spies(monkeypatch)
    eval_boot.main(["--modes", "lexical,hybrid"])
    [chat] = spies.chats
    [embedder] = spies.embedders
    assert len(chat.parse_calls) > 1  # golden queries were parsed after the warm-up
    assert len(embedder.calls) > 1
    assert chat.parse_calls[0] == (WARMUP_QUERY, date(2026, 6, 1))
    assert embedder.calls[0] == ("embed_query", WARMUP_EMBED_TEXT)
    assert [q for q, _ in chat.parse_calls].count(WARMUP_QUERY) == 1
    assert [t for _, t in embedder.calls].count(WARMUP_EMBED_TEXT) == 1
    assert eval_boot.wants_warm_up(["semantic"]) is True
    assert eval_boot.wants_warm_up(["lexical", "hybrid"]) is True


def test_s04_ac62_eval_lexical_only_no_warm_up(
    wired: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, "pass")
    spies = _eval_spies(monkeypatch)
    eval_boot.main(["--modes", "lexical"])
    assert eval_boot.wants_warm_up(["lexical"]) is False
    assert all(c.calls == [] for c in spies.chats)
    assert all(e.calls == [] for e in spies.embedders)


def test_s04_ac60_eval_preflight_failure_no_warm_up(
    wired: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(monkeypatch, "unreachable")
    spies = _eval_spies(monkeypatch)
    assert eval_boot.main(["--modes", "lexical,hybrid"]) == 3
    assert all(c.calls == [] for c in spies.chats)
    assert all(e.calls == [] for e in spies.embedders)


def test_s04_ac60_eval_warm_up_failure_not_fatal(
    wired: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="contact_search")
    _script(monkeypatch, "pass")
    _eval_spies(monkeypatch)
    without_failure = eval_boot.main(["--modes", "lexical,hybrid"])
    caplog.clear()

    spies = _eval_spies(monkeypatch, _FailingWarmupChat)
    assert eval_boot.main(["--modes", "lexical,hybrid"]) == without_failure
    [chat] = spies.chats
    assert chat.parse_calls[0] == (WARMUP_QUERY, date(2026, 6, 1))
    failed = [r for r in caplog.records if getattr(r, "event", None) == "model_warmup_failed"]
    assert len(failed) == 1
    assert (failed[0].__dict__["call"], failed[0].__dict__["cause"]) == ("parse", "error")
    for record in caplog.records:
        assert "sk-test" not in record.getMessage() + repr(record.__dict__)
