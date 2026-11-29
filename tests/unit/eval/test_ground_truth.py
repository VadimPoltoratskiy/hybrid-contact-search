"""P05-T3: synth ground truth and visibility (prerequisites of S05-AC-22)."""

from types import SimpleNamespace
from typing import Any

import pytest

from contact_search.eval.ground_truth import (
    GroundTruthMissing,
    doc_id_of,
    load_ground_truth,
)


def test_s05_ac22_ground_truth_loads_contacts_and_docs(dataset: Any) -> None:
    gt = load_ground_truth(dataset.data_dir)
    assert gt.contacts["c_10005"] == ("brk_001", frozenset({"agt_101", "agt_102"}))
    assert gt.docs["showing_notes:101"] == ("brk_001", "agt_101")
    assert gt.docs["open_house_signins:OH-00001"] == ("brk_001", "agt_101")
    assert gt.docs["listing_descriptions:L-1001"] == ("brk_002", "agt_202")
    assert gt.docs["crm_activity:9001"] == ("brk_001", None)
    assert gt.tenants() == {"brk_001", "brk_002"}


def test_s05_ac22_ground_truth_contact_visibility(dataset: Any, kit: SimpleNamespace) -> None:
    gt = load_ground_truth(dataset.data_dir)
    assert gt.contact_visible("c_10001", kit.LEAD_A)
    assert not gt.contact_visible("c_10001", kit.AGENT_A)  # agt_101 only
    assert gt.contact_visible("c_10005", kit.AGENT_A)  # agents intersect
    assert not gt.contact_visible("c_20001", kit.LEAD_A)  # other tenant
    assert not gt.contact_visible("c_99999", kit.LEAD_A)  # unknown


def test_s05_ac22_ground_truth_chunk_follows_source_row_owner(
    dataset: Any, kit: SimpleNamespace
) -> None:
    gt = load_ground_truth(dataset.data_dir)
    # c_10005 is visible to the restricted agent, but showing_notes:101 belongs to agt_101:
    # a link to a visible contact never widens a chunk's visibility.
    assert gt.contact_visible("c_10005", kit.AGENT_A)
    assert not gt.chunk_visible("showing_notes:101:0", kit.AGENT_A)
    assert gt.chunk_visible("showing_notes:101:0", kit.LEAD_A)
    assert gt.chunk_visible("showing_notes:102:3", kit.AGENT_A)
    assert not gt.chunk_visible("showing_notes:201:0", kit.LEAD_A)


@pytest.mark.parametrize("chunk_id", ["showing_notes:999:0", "nonsense", "showing_notes:101", ""])
def test_s05_ac22_ground_truth_unknown_chunk_not_visible(
    dataset: Any, kit: SimpleNamespace, chunk_id: str
) -> None:
    gt = load_ground_truth(dataset.data_dir)
    assert not gt.chunk_visible(chunk_id, kit.LEAD_A)


def test_s05_ac22_ground_truth_null_agent_never_visible(dataset: Any, kit: SimpleNamespace) -> None:
    gt = load_ground_truth(dataset.data_dir)
    for user in kit.USERS:
        assert not gt.chunk_visible("crm_activity:9001:0", user)


def test_s05_ac22_ground_truth_out_of_scope_probe_ids(dataset: Any, kit: SimpleNamespace) -> None:
    gt = load_ground_truth(dataset.data_dir)
    ids = gt.out_of_scope_chunk_ids(kit.AGENT_A, dataset.manifest)
    # adversarial rows first, then sorted doc ids; never a corrupt row or an owned doc
    assert ids == ["call_summaries:5002:0", "call_summaries:5001:0", "crm_activity:9002:0"]
    assert all(not gt.chunk_visible(c, kit.AGENT_A) for c in ids)
    assert ids == gt.out_of_scope_chunk_ids(kit.AGENT_A, dataset.manifest)
    assert gt.out_of_scope_chunk_ids(kit.LEAD_B, dataset.manifest, limit=1) == [
        "call_summaries:5001:0"
    ]


def test_s05_ac22_ground_truth_missing_files(dataset: Any) -> None:
    (dataset.data_dir / "warehouse" / "email_log.parquet").unlink()
    with pytest.raises(GroundTruthMissing) as info:
        load_ground_truth(dataset.data_dir)
    assert info.value.name == "warehouse/email_log.parquet"
    (dataset.data_dir / "contacts.jsonl").unlink()
    with pytest.raises(GroundTruthMissing):
        load_ground_truth(dataset.data_dir)


def test_s05_ac22_ground_truth_doc_id_of() -> None:
    assert doc_id_of("open_house_signins:OH-00001:2") == "open_house_signins:OH-00001"
    assert doc_id_of("showing_notes:84001:0") == "showing_notes:84001"
    assert doc_id_of("no-colon") is None
