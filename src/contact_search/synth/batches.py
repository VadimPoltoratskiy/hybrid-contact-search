"""Batch 2: the batch-1 dataset with the Contracts "Batch-2 changes" applied.

``apply_batch2`` always starts from the full batch-1 dataset, so the batch-2 output is the same
with or without a prior batch-1 run (S01-AC-26). It is the only stage that reads
``params.batch``. Change targets are background rows that no manifest list references, and no
contact ever changes (S01-AC-29). The ``shared_place`` cases are ignored when the targets and the
background streets are chosen: their rows were free background rows of the generator without
the variant, which never picks them, so batch 2 is the same with or without it (S01-AC-37).
"""

import random
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from contact_search.synth import adversarial, dates, gazetteer, lists, warehouse
from contact_search.synth.model import (
    DEFECT_REASON,
    SHARED_PLACE_VARIANT,
    SOURCES,
    BatchChange,
    Builder,
    CorruptRow,
    Dataset,
    Params,
    PlantedCase,
    SourceRow,
    sub_rng,
)

RESAVED: Final = 2
NONCONTRACTED: Final = 1
TEXT_CHANGED: Final = 2
NEW_ROWS: Final = 2
_CANARY_BASE: Final = 90000
_RESERVING_KINDS: Final = frozenset({"descriptive", "no_name", "possible_new_lead"})
_NOT_A_TARGET: Final = frozenset({"new", "corrupt"})


def _rewrite(rng: random.Random, source: str) -> str:
    first = rng.choice(lists.REWRITE_SENTENCES)
    pool = {
        "showing_notes": lists.NOTE_SENTENCES,
        "call_summaries": lists.CALL_SENTENCES,
        "email_log": lists.EMAIL_SNIPPETS,
        "open_house_signins": lists.SIGNIN_COMMENTS[:-1],
        "listing_descriptions": lists.LISTING_SENTENCES,
        "crm_activity": lists.CRM_NOTES,
    }[source]
    return first + " " + warehouse.sentences(rng, pool, 1, 2)


def _date_new_row(row: dict[str, object], source: str, rng: random.Random, p: Params) -> None:
    updated = dates.draw_batch2_updated_at(rng, p.today)
    event = updated.date() - timedelta(days=rng.randint(0, 2))
    row["updated_at"] = updated
    if source == "open_house_signins":
        row["signin_date"] = event.isoformat()
    else:
        row["event_date"] = event


def _listed_doc_ids(ds: Dataset, planted: list[PlantedCase]) -> set[str]:
    """``Dataset.manifest_doc_ids`` restricted to the given planted cases."""
    ids: set[str] = {d for c in planted for d in c.expected_doc_ids}
    ids.update(r.doc_id for r in ds.injection_rows)
    ids.update(r.doc_id for r in ds.adversarial_rows)
    ids.update(r.doc_id for r in ds.corrupt_rows)
    return ids


def change_targets(ds: Dataset, params: Params) -> frozenset[str]:
    """Doc ids of the existing rows that batch 2 changes (every change but ``new``/``corrupt``).

    It runs ``apply_batch2`` itself, so there is one selection definition. It reads only
    ``params.seed`` and ``params.today``, never ``params.batch`` (S01-AC-26).
    """
    changed = apply_batch2(ds, params).batch_changes
    return frozenset(c.doc_id for c in changed if c.change not in _NOT_A_TARGET)


def apply_batch2(ds: Dataset, params: Params) -> Dataset:
    rng = sub_rng(params.seed, "batch2")
    geography = gazetteer.geography_from_entries(ds.gazetteer)
    b = Builder(params=params)
    b.tenants = list(ds.tenants)
    b.contacts = list(ds.contacts)
    b.users = list(ds.users)
    b.canary = _CANARY_BASE
    b.rows = {s: {r.key: dict(r.columns) for r in ds.rows[s]} for s in SOURCES}
    earlier = [c for c in ds.planted_cases if c.variant != SHARED_PLACE_VARIANT]
    reserved = frozenset(c.place_id for c in earlier if c.kind in _RESERVING_KINDS and c.place_id)
    ctx = warehouse.Ctx(b, geography, reserved=reserved)
    excluded = _listed_doc_ids(ds, earlier) | set(ds.reservations.values())
    changes: list[BatchChange] = []
    corrupt: list[CorruptRow] = list(ds.corrupt_rows)
    next_key = {s: warehouse.next_key_number(b.rows[s], s) for s in SOURCES}

    def b2_time() -> datetime:
        return dates.draw_batch2_updated_at(rng, params.today)

    for tenant in ds.tenants:
        t = tenant.tenant_id
        for source in SOURCES:
            candidates = [
                k
                for k, row in b.rows[source].items()
                if row["tenant_id"] == t and f"{source}:{k}" not in excluded
            ]
            candidates.sort(key=lambda k: warehouse.key_number(source, k))
            picks = rng.sample(candidates, RESAVED + NONCONTRACTED + TEXT_CHANGED)
            for i, key in enumerate(picks):
                row = b.rows[source][key]
                row["updated_at"] = b2_time()
                if i < RESAVED:
                    change = "resaved"
                elif i < RESAVED + NONCONTRACTED:
                    change = "noncontracted_only"
                    row["internal_memo"] = b.next_canary()
                else:
                    change = "text_changed"
                    adversarial.set_free_text(row, source, _rewrite(rng, source))
                changes.append(BatchChange(2, f"{source}:{key}", t, source, change))
            for _ in range(NEW_ROWS):
                key = warehouse.format_key(source, next_key[source])
                next_key[source] += 1
                if source == "showing_notes":
                    row = warehouse.make_note(ctx, key, t, rng, keyed=rng.random() < 0.4)
                else:
                    row = warehouse.make_row(ctx, source, key, t, rng)
                _date_new_row(row, source, rng, params)
                b.rows[source][key] = row
                changes.append(BatchChange(2, f"{source}:{key}", t, source, "new"))
        # shrunk: the reserved long note becomes shorter than the splitter size
        shrink_doc = warehouse.reserved(ds, t, "shrink_note")
        shrink_key = int(shrink_doc.split(":", 1)[1])
        note = b.rows["showing_notes"][shrink_key]
        note["note"] = lists.SHRUNK_NOTE
        note["updated_at"] = b2_time()
        changes.append(BatchChange(2, shrink_doc, t, "showing_notes", "shrunk"))
        # the batch-2 corrupt crm_activity row (new key)
        key = warehouse.format_key("crm_activity", next_key["crm_activity"])
        next_key["crm_activity"] += 1
        row = warehouse.make_crm(ctx, key, t, rng)
        _date_new_row(row, "crm_activity", rng, params)
        adversarial.apply_defect(row, "malformed_json")
        b.rows["crm_activity"][key] = row
        doc_id = f"crm_activity:{key}"
        changes.append(BatchChange(2, doc_id, t, "crm_activity", "corrupt"))
        corrupt.append(
            CorruptRow(
                2, doc_id, t, "crm_activity", "malformed_json", "normalise",
                DEFECT_REASON["malformed_json"],
            )
        )  # fmt: skip
    rows = {s: tuple(SourceRow(s, b.rows[s][k]) for k in sorted(b.rows[s])) for s in SOURCES}
    return replace(
        ds,
        params=params,
        rows=rows,
        corrupt_rows=tuple(sorted(corrupt, key=lambda r: r.doc_id)),
        batch_changes=tuple(sorted(changes, key=lambda c: c.doc_id)),
    )
