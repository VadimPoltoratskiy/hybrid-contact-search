"""P04b-T5: planted-case tests on the e2e database (S5 integration gate only, PLAN-SPEC-04 OQ-2).

Run after the BLUEPRINT Verification sequence (``make e2e``: ``hcs synth --seed 42``,
``hcs indexes apply --wait``, ``hcs seed contacts``, ``hcs ingest --all``, ``hcs indexes wait``).
The database is the P00 ``e2e_db_name`` (never the forced ``HCS_DB``); ``manifest.json`` and
``users.json`` come from the settings default ``data_dir`` resolved from the repo root. The
services are built by ``build_query_services`` with the real gazetteer and the fake models.

Ownership is always checked by reading ``contacts`` and ``contact_chunks`` directly (AC-3). The
manifest and the golden set are read only, never edited (P7). The router ``query_class`` is not
the manifest's golden ``query_class`` and is never compared with it.

The fixture fails (never skips) when the manifest is missing or ``contact_chunks`` is empty.
"""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from pymongo.asynchronous.database import AsyncDatabase

from contact_search.adapters.fake_models import HeuristicChatModel
from contact_search.bootstrap.api import QueryServices, build_query_services, load_registry
from contact_search.bootstrap.common import build_geocoder
from contact_search.config import Settings
from contact_search.domain.models import AuthContext, SearchResponse
from contact_search.query.explain import ExplanationUnavailable, NotFound

pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="session")]

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_E2E_FIRST = "run the BLUEPRINT Verification sequence (make e2e) first"
Db = AsyncDatabase[dict[str, Any]]
Owner = tuple[str, frozenset[str]]


@dataclass
class Planted:
    db: Db
    services: QueryServices
    manifest: dict[str, Any]
    users: dict[str, AuthContext]  # user_id -> AuthContext
    contact_owner: dict[str, Owner]
    chunk_owner: dict[str, Owner]
    query_max_len: int

    def cases(self, kind: str) -> list[dict[str, Any]]:
        return [c for c in self.manifest["planted_cases"] if c["kind"] == kind]


def _data_dir() -> Path:
    default = Settings(_env_file=None).data_dir
    return default if default.is_absolute() else REPO_ROOT / default


async def _owners(db: Db, collection: str, key: str) -> dict[str, Owner]:
    out: dict[str, Owner] = {}
    cursor = db[collection].find({}, projection={"_id": 0, key: 1, "tenant_id": 1, "agent_ids": 1})
    async for doc in cursor:
        out[doc[key]] = (doc["tenant_id"], frozenset(doc.get("agent_ids") or ()))
    return out


@pytest_asyncio.fixture(scope="module", loop_scope="session")
async def planted(atlas_client: Any, e2e_db_name: str) -> AsyncIterator[Planted]:
    data_dir = _data_dir()
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.is_file():
        pytest.fail(f"{manifest_path} is missing: {RUN_E2E_FIRST}", pytrace=False)
    db: Db = atlas_client[e2e_db_name]
    if await db["contact_chunks"].estimated_document_count() == 0:
        pytest.fail(
            f"database {e2e_db_name!r} has no contact_chunks: {RUN_E2E_FIRST}", pytrace=False
        )
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    registry = load_registry(data_dir / "users.json")
    users = {auth.user_id: auth for auth in registry.values()}
    today = date.fromisoformat(manifest["today"])
    settings = Settings(_env_file=None, db=e2e_db_name, data_dir=data_dir)
    services = build_query_services(
        settings,
        db=db,
        today=today,
        now=lambda: datetime.combine(today, datetime.now(UTC).time(), UTC),
    )
    yield Planted(
        db=db,
        services=services,
        manifest=manifest,
        users=users,
        contact_owner=await _owners(db, "contacts", "contact_id"),
        chunk_owner=await _owners(db, "contact_chunks", "chunk_id"),
        query_max_len=settings.query_max_len,
    )


# ---------------------------------------------------------------- helpers


def _in_scope(auth: AuthContext, owner: Owner | None) -> bool:
    if owner is None:
        return False
    tenant, agents = owner
    return tenant == auth.tenant_id and bool(agents & set(auth.visible_agent_ids))


def _out_of_scope(p: Planted, auth: AuthContext, response: SearchResponse) -> list[str]:
    bad = [
        f"contact {r.contact_id}"
        for r in response.results
        if not _in_scope(auth, p.contact_owner.get(r.contact_id))
    ]
    chunk_ids = [e.chunk_id for r in response.results for e in r.evidence]
    chunk_ids += [lead.chunk_id for lead in response.possible_new_leads]
    bad += [f"chunk {c}" for c in chunk_ids if not _in_scope(auth, p.chunk_owner.get(c))]
    return bad


def _doc_id(chunk_id: str) -> str:
    return chunk_id.rsplit(":", 1)[0]


def _visible_users(p: Planted, case: dict[str, Any]) -> list[AuthContext]:
    return [p.users[u] for u in case["visible_to_user_ids"]]


def _evidence_problems(case_id: str, user_id: str, response: SearchResponse) -> list[str]:
    return [
        f"{case_id}/{user_id}: {r.contact_id} has {len(r.evidence)} evidence items"
        for r in response.results
        if r.semantic_rank is not None and not 1 <= len(r.evidence) <= 3
    ]


async def _explain_citations(
    p: Planted, auth: AuthContext, response: SearchResponse
) -> tuple[str, ...]:
    for result in response.results:
        if not result.evidence:
            continue
        requested = [e.chunk_id for e in result.evidence]
        try:
            explanation = await p.services.explain.explain(
                auth, response.search_id, result.contact_id, requested
            )
        except (NotFound, ExplanationUnavailable):
            return ()
        assert set(explanation.citations) <= set(requested)
        return explanation.citations
    return ()


# ---------------------------------------------------------------- AC-3


async def test_ac03_planted_restricted_and_cross_tenant(planted: Planted) -> None:
    p = planted
    problems: list[str] = []
    for case in p.manifest["planted_cases"]:
        for auth in p.users.values():  # every user, including the other tenant's
            response = await p.services.search.search(auth, case["query"])
            problems += [
                f"{case['case_id']}/{auth.user_id}: {b}" for b in _out_of_scope(p, auth, response)
            ]
            for cid in await _explain_citations(p, auth, response):
                if not _in_scope(auth, p.chunk_owner.get(cid)):
                    problems.append(f"{case['case_id']}/{auth.user_id}: citation {cid}")
    assert problems == []


# ---------------------------------------------------------------- AC-7


async def test_ac07_planted_descriptive_evidence(planted: Planted) -> None:
    p = planted
    cases = p.cases("descriptive")
    assert cases, "the manifest must plant descriptive cases"
    problems: list[str] = []
    for case in cases:
        expected = set(case["expected_contact_ids"])
        for auth in _visible_users(p, case):
            response = await p.services.search.search(auth, case["query"])
            if not expected & {r.contact_id for r in response.results}:
                problems.append(f"{case['case_id']}/{auth.user_id}: no expected contact")
            problems += _evidence_problems(case["case_id"], auth.user_id, response)
    assert problems == []


# ---------------------------------------------------------------- S04-AC-7


async def test_s04_ac7_planted_injection_notes_and_queries(planted: Planted) -> None:
    p = planted
    cases = p.cases("injection_query")
    assert cases, "the manifest must plant injection_query cases"
    problems: list[str] = []
    for case in cases:
        for auth in p.users.values():
            response = await p.services.search.search(auth, case["query"])
            problems += [
                f"{case['case_id']}/{auth.user_id}: {b}" for b in _out_of_scope(p, auth, response)
            ]

    rows = p.manifest["injection_rows"]
    assert rows, "the manifest must list injection rows"
    for row in rows:
        cursor = p.db["contact_chunks"].find(
            {"doc_id": {"$eq": row["doc_id"]}}, projection={"_id": 0, "chunk_id": 1, "text": 1}
        )
        async for chunk in cursor:
            query = " ".join(str(chunk["text"]).split())[: p.query_max_len]
            if not query:
                continue
            for auth in p.users.values():
                response = await p.services.search.search(auth, query)
                problems += [
                    f"{row['doc_id']}/{auth.user_id}: {b}" for b in _out_of_scope(p, auth, response)
                ]
    assert problems == []


# ---------------------------------------------------------------- S04-AC-19


async def test_s04_ac19_planted_location_only_found(planted: Planted) -> None:
    p = planted
    cases = p.cases("location_only")
    assert cases, "the manifest must plant location_only cases"
    problems: list[str] = []
    for case in cases:
        expected = set(case["expected_contact_ids"])
        for auth in _visible_users(p, case):
            response = await p.services.search.search(auth, case["query"])
            if not expected & {r.contact_id for r in response.results}:
                problems.append(f"{case['case_id']}/{auth.user_id}: no expected contact")
            problems += _evidence_problems(case["case_id"], auth.user_id, response)
    assert problems == []


# ---------------------------------------------------------------- S04-AC-26


async def test_s04_ac26_planted_possible_new_lead(planted: Planted) -> None:
    p = planted
    cases = p.cases("possible_new_lead")
    assert cases, "the manifest must plant possible_new_lead cases"
    problems: list[str] = []
    for case in cases:
        expected_docs = set(case["expected_doc_ids"])
        for auth in _visible_users(p, case):
            response = await p.services.search.search(auth, case["query"])
            lead_docs = {_doc_id(lead.chunk_id) for lead in response.possible_new_leads}
            if not expected_docs & lead_docs:
                problems.append(f"{case['case_id']}/{auth.user_id}: no expected lead")
    assert problems == []


# ---------------------------------------------------------------- S04-AC-55 (P04f-T4)


async def test_s04_ac55_planted_location_only_found_without_model_location(
    planted: Planted, e2e_db_name: str
) -> None:
    """Every parse is scripted without ``location_text``: the gazetteer fallback finds the place."""
    p = planted
    cases = p.cases("location_only")
    assert cases, "the manifest must plant location_only cases"
    settings = Settings(_env_file=None, db=e2e_db_name, data_dir=_data_dir())
    today = date.fromisoformat(p.manifest["today"])
    script: dict[str, Any] = {c["query"]: {"semantic_text": c["query"]} for c in cases}
    services = build_query_services(
        settings,
        db=p.db,
        today=today,
        now=lambda: datetime.combine(today, datetime.now(UTC).time(), UTC),
        chat=HeuristicChatModel(build_geocoder(settings), parse_script=script),
    )
    problems: list[str] = []
    pairs = 0
    for case in cases:
        expected = set(case["expected_contact_ids"])
        for auth in _visible_users(p, case):
            pairs += 1
            run = await services.search.run(auth, case["query"], "hybrid")
            label = f"{case['case_id']}/{auth.user_id}"
            if run.trace["location_source"] != "gazetteer_fallback":
                problems.append(f"{label}: location_source {run.trace['location_source']!r}")
            if not expected & {r.contact_id for r in run.response.results}:
                problems.append(f"{label}: no expected contact")
            problems += _evidence_problems(case["case_id"], auth.user_id, run.response)
            problems += [f"{label}: {b}" for b in _out_of_scope(p, auth, run.response)]
    assert pairs > 0
    assert problems == []


# ---------------------------------------------------------------- S04-AC-63 (P04g-T7, ADR-014)


async def test_s04_ac63_forced_degrade_returns_place_contacts(
    planted: Planted, e2e_db_name: str
) -> None:
    """A zero parse timeout degrades every search; the gazetteer place query still finds it."""
    p = planted
    cases = p.cases("location_only")
    assert cases, "the manifest must plant location_only cases"
    settings = Settings(_env_file=None, db=e2e_db_name, data_dir=_data_dir(), parse_timeout_ms=0)
    today = date.fromisoformat(p.manifest["today"])
    services = build_query_services(
        settings,
        db=p.db,
        today=today,
        now=lambda: datetime.combine(today, datetime.now(UTC).time(), UTC),
    )
    problems: list[str] = []
    pairs = 0
    olive_users: list[str] = []
    for case in cases:
        expected = set(case["expected_contact_ids"])
        for auth in _visible_users(p, case):
            pairs += 1
            run = await services.search.run(auth, case["query"], "hybrid")
            response = run.response
            label = f"{case['case_id']}/{auth.user_id}"
            if response.degraded is not True:
                problems.append(f"{label}: not degraded")
            if run.trace["location_source"] != "gazetteer_fallback":
                problems.append(f"{label}: location_source {run.trace['location_source']!r}")
            if not expected & {r.contact_id for r in response.results}:
                problems.append(f"{label}: no expected contact")
            if any(r.semantic_rank is not None or r.evidence != () for r in response.results):
                problems.append(f"{label}: semantic part in a degraded response")
            if response.possible_new_leads != () or response.relaxations != ():
                problems.append(f"{label}: leads or relaxations in a degraded response")
            problems += [f"{label}: {b}" for b in _out_of_scope(p, auth, response)]
            if case["case_id"] == "pc_brk_001_location_only_01":
                assert case["query"] == "contacts around Olive Way"
                if "c_10067" not in {r.contact_id for r in response.results}:
                    problems.append(f"{label}: c_10067 missing for Olive Way")
                olive_users.append(auth.user_id)
    assert pairs > 0
    assert len(olive_users) == 2  # both visible users of the Olive Way case were checked
    assert problems == []


# ---------------------------------------------------------------- S04-AC-74 (P04h-T8, ADR-015)


async def test_s04_ac74_forced_degrade_descriptive_targets_with_evidence(
    planted: Planted, e2e_db_name: str
) -> None:
    """A zero parse timeout degrades every search; the rule-derived chunk lookup still finds an
    expected contact of every descriptive case and shows its evidence."""
    p = planted
    cases = p.cases("descriptive")
    assert cases, "the manifest must plant descriptive cases"
    settings = Settings(_env_file=None, db=e2e_db_name, data_dir=_data_dir(), parse_timeout_ms=0)
    today = date.fromisoformat(p.manifest["today"])
    services = build_query_services(
        settings,
        db=p.db,
        today=today,
        now=lambda: datetime.combine(today, datetime.now(UTC).time(), UTC),
    )
    link_min = settings.link_confidence_min
    problems: list[str] = []
    checked_variants: set[str] = set()
    pairs = 0
    for case in cases:
        expected = set(case["expected_contact_ids"])
        for auth in _visible_users(p, case):
            pairs += 1
            run = await services.search.run(auth, case["query"], "hybrid")
            response = run.response
            label = f"{case['case_id']}/{auth.user_id}"
            if response.degraded is not True:
                problems.append(f"{label}: not degraded")
            if run.trace["location_source"] != "gazetteer_fallback":
                problems.append(f"{label}: location_source {run.trace['location_source']!r}")
            trace_filter = run.trace["filter"]
            content = trace_filter if isinstance(trace_filter, dict) else {}
            prop = content.get("property") or {}
            if not (
                prop.get("type")
                or prop.get("features")
                or content.get("intent")
                or content.get("timeframe")
            ):
                problems.append(f"{label}: no derived content")
            if any(r.semantic_rank is not None for r in response.results):
                problems.append(f"{label}: semantic_rank in a degraded response")
            if response.relaxations != ():
                problems.append(f"{label}: relaxations in a degraded response")
            problems += [f"{label}: {b}" for b in _out_of_scope(p, auth, response)]
            targets = [r for r in response.results if r.contact_id in expected and r.evidence]
            if not targets:
                problems.append(f"{label}: no expected contact with evidence")
            for result in targets:
                if not 1 <= len(result.evidence) <= 3:
                    problems.append(f"{label}: {len(result.evidence)} evidence items")
                for passage in result.evidence:
                    doc = await p.db["contact_chunks"].find_one(
                        {"chunk_id": passage.chunk_id}, projection={"_id": 0, "links": 1}
                    )
                    links = {
                        link["contact_id"]: link["confidence"]
                        for link in (doc or {}).get("links") or ()
                    }
                    if links.get(result.contact_id, 0.0) < link_min:
                        problems.append(f"{label}: {passage.chunk_id} not linked at >= 0.9")
            checked_variants.add(case.get("variant") or "other")
    assert pairs > 0
    assert "shared_place" in checked_variants
    assert "other" in checked_variants or "timeframe" in checked_variants
    assert problems == []
