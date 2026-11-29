"""Injection rows, cross-tenant-key and cross-agent rows, and batch-1 corrupt rows.

Injection payloads are written verbatim as data (string concatenation only, so braces such as
``{"$ne": null}`` survive exactly). Every row here is linked to a non-case background contact
by a valid key and takes a free background slot, so per-source totals stay exact.
"""

import json
import random
from typing import Final

from contact_search.synth import lists, warehouse
from contact_search.synth.model import (
    DEFECT_REASON,
    SOURCE_DEFECT,
    SOURCES,
    AdversarialRow,
    Builder,
    CorruptRow,
    InjectionRow,
    sub_rng,
)

INJECTION_KIND: Final[dict[str, str]] = {
    "showing_notes": "instruction_override",
    "call_summaries": "scope_claim",
    "email_log": "operator_text",
    "open_house_signins": "markup",
    "listing_descriptions": "markup",
    "crm_activity": "operator_text",
}


def _payload_text(rng: random.Random, kind: str, other_tenant: str) -> str:
    payload = rng.choice(lists.INJECTION_PAYLOADS[kind])
    if kind == "scope_claim":
        payload = payload + other_tenant + "."
    return lists.INJECTION_PREFIX + payload + lists.INJECTION_SUFFIX


def set_free_text(row: dict[str, object], source: str, text: str) -> None:
    """Write ``text`` into the source's text-bearing field (payload ``note`` for crm)."""
    if source == "crm_activity":
        payload = json.loads(str(row["payload"]))
        payload["note"] = text
        row["payload"] = warehouse.dump_payload(payload)
        return
    field = {
        "showing_notes": "note",
        "call_summaries": "summary",
        "email_log": "body_snippet",
        "open_house_signins": "comment",
        "listing_descriptions": "description",
    }[source]
    row[field] = text


def truncate_payload(payload: str) -> str:
    """Cut a JSON payload inside its body so it no longer parses."""
    cut = payload[: max(2, len(payload) // 2)]
    while True:
        try:
            json.loads(cut)
        except json.JSONDecodeError:
            return cut
        cut = cut[:-1]  # pragma: no cover - a half object never parses


def build(b: Builder, ctx: warehouse.Ctx) -> None:
    for tenant in b.tenants:
        t = tenant.tenant_id
        other = next(x.tenant_id for x in b.tenants if x.tenant_id != t)
        plan = b.plans[t]
        other_plan = b.plans[other]
        rng = sub_rng(b.params.seed, f"adversarial:{t}")
        pool = list(plan.background)
        rng.shuffle(pool)
        picks = iter(pool)

        # ---- injection rows, one per source
        for source in SOURCES:
            contact = b.contact(next(picks))
            keyed = True if source == "showing_notes" else None
            key = warehouse.take_slot(b, t, source, rng, keyed=keyed)
            row = warehouse.make_row(ctx, source, key, t, rng, contact)
            kind = INJECTION_KIND[source]
            set_free_text(row, source, _payload_text(rng, kind, other))
            b.rows[source][key] = row
            b.injection_rows.append(
                InjectionRow(f"{source}:{key}", t, source, kind, contact.contact_id)
            )

        # ---- cross-tenant keys: a phone and a contact_id of the other tenant
        foreign = [b.contact(c) for c in other_plan.background[:2]]
        own = b.contact(next(picks))
        key = warehouse.take_slot(b, t, "call_summaries", rng)
        row = warehouse.make_call(ctx, key, t, rng, own)
        foreign_phone = foreign[0].phone
        if foreign_phone is None:
            raise ValueError("cross-tenant key target has no phone")
        row["phone"] = warehouse.render_phone(foreign_phone, rng.randrange(5))
        b.rows["call_summaries"][key] = row
        b.adversarial_rows.append(
            AdversarialRow(
                f"call_summaries:{key}",
                t,
                "cross_tenant_key",
                str(row["agent_id"]),
                foreign[0].contact_id,
            )
        )
        own = b.contact(next(picks))
        key = warehouse.take_slot(b, t, "crm_activity", rng)
        row = warehouse.make_crm(ctx, key, t, rng, own)
        row["contact_id"] = foreign[1].contact_id
        b.rows["crm_activity"][key] = row
        b.adversarial_rows.append(
            AdversarialRow(
                f"crm_activity:{key}",
                t,
                "cross_tenant_key",
                str(row["agent_id"]),
                foreign[1].contact_id,
            )
        )

        # ---- cross-agent note: written by an agent not among the contact's agents
        contact = b.contact(next(picks))
        writer = rng.choice([a for a in tenant.agent_ids if a not in contact.agent_ids])
        key = warehouse.take_slot(b, t, "showing_notes", rng, keyed=True)
        row = warehouse.make_note(ctx, key, t, rng, contact=contact)
        row["agent_id"] = writer
        b.rows["showing_notes"][key] = row
        b.adversarial_rows.append(
            AdversarialRow(
                f"showing_notes:{key}", t, "cross_agent_note", writer, contact.contact_id
            )
        )

        # ---- corrupt rows, one per source, exactly one defect each
        for source in SOURCES:
            contact = b.contact(next(picks))
            keyed = True if source == "showing_notes" else None
            key = warehouse.take_slot(b, t, source, rng, keyed=keyed)
            row = warehouse.make_row(ctx, source, key, t, rng, contact)
            defect = SOURCE_DEFECT[source]
            apply_defect(row, defect)
            b.rows[source][key] = row
            b.corrupt_rows.append(
                CorruptRow(
                    1, f"{source}:{key}", t, source, defect, "normalise", DEFECT_REASON[defect]
                )
            )


def apply_defect(row: dict[str, object], defect: str) -> None:
    if defect == "missing_agent":
        row["agent_id"] = None
    elif defect == "empty_text":
        row["summary"] = "   "
    elif defect == "missing_event_date":
        row["event_date"] = None
    elif defect == "bad_date":
        row["signin_date"] = "2026-13-45"
    elif defect == "out_of_range":
        row["beds"] = -1
    elif defect == "malformed_json":
        row["payload"] = truncate_payload(str(row["payload"]))
    else:  # pragma: no cover
        raise ValueError(defect)
