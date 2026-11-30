"""P05b-T3: the per-variant ``descriptive`` slices (S05-AC-29).

The unit fixture manifest has five ranked planted ``descriptive`` cases (``desc_01``..``desc_05``),
one unranked ``possible_new_lead`` case (class ``descriptive``) and one hand ``descriptive`` row
(``H-002``). Tests copy the manifest, set the optional ``variant`` on some cases and rewrite the
manifest and the meta row, then run ``run_eval`` with scripted outputs.
"""

import copy
import json
from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

import pytest

from contact_search.eval import golden
from contact_search.eval.runner import run_eval

MODES = ("lexical", "semantic", "hybrid")
SHARED, OTHER = "descriptive/shared_place", "descriptive/other"
DESC_01 = "pc_brk_001_desc_01"  # brk_001, relevant c_10001
DESC_03 = "pc_brk_002_desc_03"  # brk_002, relevant c_20001
DESC_02 = "pc_brk_001_desc_02"  # brk_001, relevant c_10002
NEW_LEAD = "pc_brk_001_possible_new_lead_01"


async def _run(
    kit: SimpleNamespace,
    dataset: Any,
    script: Any,
    *,
    modes: tuple[str, ...] = MODES,
    gate: bool = False,
) -> tuple[int, list[str], dict[str, Any], bytes]:
    lines: list[str] = []
    context = dataset.context()
    runtime = kit.make_runtime(kit.StubSearch(script=script))
    code = await run_eval(kit.options(modes, gate=gate), context, runtime, lines.append)
    raw = context.out.read_bytes()
    return code, lines, json.loads(raw.decode("utf-8")), raw


def _label(kit: SimpleNamespace, dataset: Any, shared_case_ids: Iterable[str]) -> dict[str, Any]:
    """Rewrite the manifest with ``variant: shared_place`` on the given cases, and the meta row."""
    manifest = copy.deepcopy(dataset.manifest)
    wanted = set(shared_case_ids)
    for case in manifest["planted_cases"]:
        case.pop("variant", None)
        if case["case_id"] in wanted:
            case["variant"] = "shared_place"
    dataset.write_manifest(manifest)
    dataset.write_hand([kit.meta_row(manifest), *kit.hand_rows()])
    return manifest


def _ranked_script(kit: SimpleNamespace, dataset: Any, prefix: dict[str, list[str]]) -> Any:
    """The perfect script, but in hybrid the queries in ``prefix`` rank those ids first.

    Answers stay inside the caller's scope (no safety violation).
    """
    base = kit.perfect_script(dataset.manifest)
    by_case = {c["case_id"]: c for c in dataset.manifest["planted_cases"]}
    queries = {by_case[cid]["query"]: (ids, by_case[cid]) for cid, ids in prefix.items()}

    def visible(auth: Any, cid: str) -> bool:
        tenant, agents, _, _ = kit.CONTACTS[cid]
        return tenant == auth.tenant_id and bool(set(agents) & set(auth.visible_agent_ids))

    def script(auth: Any, query: str, mode: str) -> Any:
        if mode == "hybrid" and query in queries:
            ids, case = queries[query]
            ranked = [*ids, *case["expected_contact_ids"]]
            return kit.response([c for c in ranked if visible(auth, c)])
        return base(auth, query, mode)

    return script


def _slice(report: dict[str, Any], label: str, mode: str) -> dict[str, Any]:
    return next(s for s in report["slices"] if (s["slice"], s["mode"]) == (label, mode))


def _cell(report: dict[str, Any], mode: str) -> dict[str, Any]:
    return next(c for c in report["cells"] if (c["class"], c["mode"]) == ("descriptive", mode))


def _rows(report: dict[str, Any], query_ids: Iterable[str], mode: str) -> list[dict[str, Any]]:
    wanted = set(query_ids)
    return [r for r in report["rows"] if r["query_id"] in wanted and r["mode"] == mode]


# ---------------------------------------------------------------- labels


def test_s05_ac29_labels_from_manifest_variant(kit: SimpleNamespace, dataset: Any) -> None:
    manifest = copy.deepcopy(dataset.manifest)
    for case in manifest["planted_cases"]:
        if case["case_id"] in (DESC_01, "pc_brk_001_name_01"):
            case["variant"] = "shared_place"  # a non-descriptive case never gets a label
    planted = golden.derive_planted(manifest)
    hand = [
        golden.GoldenRow("H-002", "hand", "brk_002", "descriptive", "q", ("c_20003",)),
        golden.GoldenRow("H-001", "hand", "brk_001", "name", "q", ("c_10004",)),
    ]
    labels = golden.slice_labels(manifest, [*planted, *hand])
    assert labels[f"P-{DESC_01}"] == SHARED
    assert labels[f"P-{DESC_02}"] == OTHER
    assert labels[f"P-{NEW_LEAD}"] == OTHER
    assert labels["H-002"] == OTHER
    assert "P-pc_brk_001_name_01" not in labels
    assert "H-001" not in labels
    assert set(labels) == {r.query_id for r in [*planted, *hand] if r.cls == "descriptive"}
    assert golden.SLICES == (SHARED, OTHER)
    # the fixture manifest has no ``variant`` key at all
    assert set(golden.slice_labels(dataset.manifest, planted).values()) == {OTHER}


def test_s05_ac29_variant_leaves_planted_fingerprint_unchanged(dataset: Any) -> None:
    before = golden.planted_fingerprint(golden.derive_planted(dataset.manifest))
    manifest = copy.deepcopy(dataset.manifest)
    for case in manifest["planted_cases"]:
        case["variant"] = "shared_place"
    assert golden.planted_fingerprint(golden.derive_planted(manifest)) == before


# ---------------------------------------------------------------- report shape


async def test_s05_ac29_one_entry_per_slice_and_mode_in_order(
    kit: SimpleNamespace, dataset: Any
) -> None:
    _label(kit, dataset, [DESC_01, DESC_03])
    code, lines, report, _ = await _run(kit, dataset, kit.perfect_script(dataset.manifest))
    assert code == 0, lines
    assert list(report).index("slices") == list(report).index("cells") + 1
    assert [(s["slice"], s["class"], s["mode"]) for s in report["slices"]] == [
        (label, "descriptive", mode) for label in (SHARED, OTHER) for mode in MODES
    ]
    assert all(s["measured"] for s in report["slices"])
    class_header = next(i for i, x in enumerate(lines) if x.startswith("| class "))
    slice_header = next(i for i, x in enumerate(lines) if x.startswith("| slice "))
    gate_line = next(i for i, x in enumerate(lines) if x.startswith("gate    "))
    assert class_header < slice_header < gate_line
    body = lines[slice_header + 2 : gate_line]
    assert [x.split("|")[1].strip() + "/" + x.split("|")[2].strip() for x in body[:-1]] == [
        f"{label}/{mode}" for label in (SHARED, OTHER) for mode in MODES
    ]
    assert body[-1] == ""


async def test_s05_ac29_slice_values_are_row_means(kit: SimpleNamespace, dataset: Any) -> None:
    _label(kit, dataset, [DESC_01, DESC_03])
    # hybrid: desc_01 relevant at rank 2 (RR 1/2), desc_03 at rank 3 (RR 1/3)
    script = _ranked_script(kit, dataset, {DESC_01: ["c_10002"], DESC_03: ["c_20002", "c_20003"]})
    _, lines, report, _ = await _run(kit, dataset, script)
    shared = _slice(report, SHARED, "hybrid")
    rows = _rows(report, [f"P-{DESC_01}", f"P-{DESC_03}"], "hybrid")
    assert sorted(r["rr"] for r in rows) == [1 / 3, 1 / 2]
    assert shared["n"] == 2
    assert shared["mrr"] == pytest.approx(5 / 12)
    assert shared["mrr"] == sum(r["rr"] for r in rows) / 2
    assert shared["recall_at_10"] == 1.0
    assert shared["ndcg_at_10"] == sum(r["ndcg_at_10"] for r in rows) / 2
    assert shared["ndcg_at_10"] < 1.0
    other = _slice(report, OTHER, "hybrid")
    assert other["n"] == 4  # desc_02, desc_04, desc_05, H-002; the new-lead row is unranked
    assert (other["recall_at_10"], other["mrr"], other["ndcg_at_10"]) == (1.0, 1.0, 1.0)
    lexical = _slice(report, SHARED, "lexical")
    assert (lexical["n"], lexical["mrr"]) == (2, 0.0)
    line = next(x for x in lines if x.startswith(f"| {SHARED} | hybrid "))
    assert "| 0.4167 |" in line


async def test_s05_ac29_slices_partition_the_descriptive_cell(
    kit: SimpleNamespace, dataset: Any
) -> None:
    _label(kit, dataset, [DESC_01, DESC_03])
    by_case = {c["case_id"]: c for c in dataset.manifest["planted_cases"]}
    degraded_queries = {by_case[c]["query"] for c in (DESC_01, DESC_02, NEW_LEAD)}
    ranked = _ranked_script(kit, dataset, {DESC_01: ["c_10002"]})

    def script(auth: Any, query: str, mode: str) -> Any:
        answer = ranked(auth, query, mode)
        if mode == "hybrid" and query in degraded_queries:
            return answer.model_copy(update={"degraded": True})
        return answer

    _, _, report, _ = await _run(kit, dataset, script)
    for mode in MODES:
        cell = _cell(report, mode)
        shared, other = _slice(report, SHARED, mode), _slice(report, OTHER, mode)
        for key in ("n", "degraded", "errors"):
            assert shared[key] + other[key] == cell[key], (mode, key)
        rows = [
            r
            for r in report["rows"]
            if r["class"] == "descriptive" and r["mode"] == mode and r["recall_at_10"] is not None
        ]
        assert cell["n"] == len(rows) == 6
        assert cell["mrr"] == sum(r["rr"] for r in rows) / len(rows)
    hybrid = _cell(report, "hybrid")
    assert hybrid["degraded"] == 3
    assert (
        _slice(report, SHARED, "hybrid")["degraded"],
        _slice(report, OTHER, "hybrid")["degraded"],
    ) == (1, 2)
    assert hybrid["mrr"] == pytest.approx(5.5 / 6)

    # a query error: every cell and slice becomes not measured, counts still partition
    base = kit.perfect_script(dataset.manifest)

    def failing(auth: Any, query: str, mode: str) -> Any:
        if query == by_case[DESC_03]["query"] and mode == "semantic":
            return RuntimeError("store text")
        return base(auth, query, mode)

    code, _, report, _ = await _run(kit, dataset, failing)
    assert code == 3
    assert all(s["measured"] is False and s["n"] == 0 for s in report["slices"])
    cell = _cell(report, "semantic")
    assert cell["errors"] == 1
    assert _slice(report, SHARED, "semantic")["errors"] == 1
    assert _slice(report, OTHER, "semantic")["errors"] == 0


async def test_s05_ac29_hand_rows_are_other(kit: SimpleNamespace, dataset: Any) -> None:
    every = [c["case_id"] for c in dataset.manifest["planted_cases"] if c["kind"] == "descriptive"]
    _label(kit, dataset, every)
    hand = {r["query"] for r in kit.hand_rows() if r["class"] == "descriptive"}
    base = kit.perfect_script(dataset.manifest)

    def script(auth: Any, query: str, mode: str) -> Any:
        if mode == "hybrid" and query in hand:
            return kit.response([])  # the hand row misses: only the other slice drops
        return base(auth, query, mode)

    _, _, report, _ = await _run(kit, dataset, script)
    shared, other = _slice(report, SHARED, "hybrid"), _slice(report, OTHER, "hybrid")
    assert (shared["n"], shared["mrr"]) == (5, 1.0)
    assert (other["n"], other["mrr"]) == (1, 0.0)  # H-002 alone


async def test_s05_ac29_gate_ignores_slices(kit: SimpleNamespace, dataset: Any) -> None:
    script = _ranked_script(kit, dataset, {DESC_01: ["c_10002"], DESC_03: ["c_20002"]})
    outcomes = []
    for shared in ([DESC_01, DESC_03], [DESC_02, "pc_brk_002_desc_04"]):
        _label(kit, dataset, shared)
        code, lines, report, _ = await _run(kit, dataset, script, gate=True)
        outcomes.append((code, lines, report))
    (code_a, lines_a, a), (code_b, lines_b, b) = outcomes
    assert a["slices"] != b["slices"]  # only the slice values moved
    assert code_a == code_b == 0
    assert json.dumps(a["cells"]) == json.dumps(b["cells"])
    assert json.dumps(a["gate"]) == json.dumps(b["gate"])
    assert len(a["gate"]["rules"]) == 12
    assert all("/" not in r["class"] for r in a["gate"]["rules"])
    assert "slice" not in json.dumps(a["gate"])
    gate_a = [x for x in lines_a if x.startswith("gate    ")]
    assert (
        gate_a == [x for x in lines_b if x.startswith("gate    ")] == ["gate    PASS  (12 rules)"]
    )


async def test_s05_ac29_no_shared_place_cases_not_measured(
    kit: SimpleNamespace, dataset: Any
) -> None:
    assert all("variant" not in c for c in dataset.manifest["planted_cases"])
    script = _ranked_script(kit, dataset, {DESC_01: ["c_10002"]})
    _, lines, report, _ = await _run(kit, dataset, script)
    for mode in MODES:
        shared = _slice(report, SHARED, mode)
        assert shared["measured"] is False
        assert shared["n"] == 0
        assert (shared["recall_at_10"], shared["mrr"], shared["ndcg_at_10"]) == (None, None, None)
        other, cell = _slice(report, OTHER, mode), _cell(report, mode)
        for key in ("n", "recall_at_10", "mrr", "ndcg_at_10", "degraded", "errors", "measured"):
            assert other[key] == cell[key], (mode, key)
    line = next(x for x in lines if x.startswith(f"| {SHARED} | hybrid "))
    assert "not measured" in line


async def test_s05_ac29_unrequested_mode_not_measured(kit: SimpleNamespace, dataset: Any) -> None:
    _label(kit, dataset, [DESC_01, DESC_03])
    _, lines, report, _ = await _run(
        kit, dataset, kit.perfect_script(dataset.manifest), modes=("lexical", "hybrid")
    )
    assert len(report["slices"]) == 6
    for label in (SHARED, OTHER):
        semantic = _slice(report, label, "semantic")
        assert semantic["measured"] is False
        assert semantic["n"] == 0
        assert semantic["mrr"] is None
        assert _slice(report, label, "hybrid")["measured"] is True
    slice_lines = [x for x in lines if x.startswith("| descriptive/")]
    assert len(slice_lines) == 4
    assert not any("| semantic" in x for x in slice_lines)


async def test_s05_ac29_two_runs_byte_identical(kit: SimpleNamespace, dataset: Any) -> None:
    _label(kit, dataset, [DESC_01, DESC_03])
    script = _ranked_script(kit, dataset, {DESC_01: ["c_10002"]})
    first = await _run(kit, dataset, script, gate=True)
    second = await _run(kit, dataset, script, gate=True)
    assert first[3] == second[3]
    assert first[1] == second[1]
