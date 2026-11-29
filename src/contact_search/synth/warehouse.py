"""Background warehouse rows for the six sources, contact-key renderings and the slot API.

The warehouse stage fills every source to its exact batch-1 total per tenant (Contracts
"Dataset sizes"). Later stages (planted cases, injection, adversarial and corrupt rows) take
free background slots with ``take_slot`` and overwrite them, so totals stay exact. Reserved
rows (long documents, the shrink note) are never free.

Background text names no person, no place and no contact key; address columns mention only
streets outside ``Builder.reserved_streets()`` (descriptive uniqueness, S01-AC-13).
"""

import json
import random
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import Final

from contact_search.synth import dates, lists
from contact_search.synth.gazetteer import Geography, Street
from contact_search.synth.model import (
    SOURCES,
    Builder,
    Contact,
    Dataset,
    sub_rng,
)

TOTALS: Final[dict[str, int]] = {
    "showing_notes": 300,
    "call_summaries": 200,
    "email_log": 250,
    "open_house_signins": 120,
    "listing_descriptions": 60,
    "crm_activity": 300,
}
UNKEYED_NOTES: Final = 180  # showing_notes rows with a null contact_id, per tenant
KEY_BASE: Final[dict[str, int]] = {
    "showing_notes": 84001,
    "call_summaries": 5001,
    "email_log": 7001,
    "open_house_signins": 1,
    "listing_descriptions": 1001,
    "crm_activity": 9001,
}
LONG_TEXT: Final = 1600
SHRINK_MIN: Final = 3200
# Generation order: listings first, so other rows can reference a same-tenant listing.
GEN_ORDER: Final[tuple[str, ...]] = (
    "listing_descriptions",
    "showing_notes",
    "call_summaries",
    "email_log",
    "open_house_signins",
    "crm_activity",
)


def format_key(source: str, n: int) -> int | str:
    if source == "open_house_signins":
        return f"OH-{n:05d}"
    if source == "listing_descriptions":
        return f"L-{n:04d}"
    return n


def key_number(source: str, key: int | str) -> int:
    if isinstance(key, int):
        return key
    return int(key.split("-", 1)[1])


# ---------------------------------------------------------------- key renderings


def render_phone(canonical: str, fmt: int) -> str:
    d = canonical[2:]
    npa, exch, sub = d[0:3], d[3:6], d[6:10]
    return (
        f"+1 {npa}-{exch}-{sub}",
        f"({npa}) {exch}-{sub}",
        f"{npa}.{exch}.{sub}",
        f"{npa}{exch}{sub}",
        f"+1{npa}{exch}{sub}",
    )[fmt]


def mixed_case_email(canonical: str) -> str:
    local, domain = canonical.split("@", 1)
    return (
        ".".join(p[:1].upper() + p[1:] for p in local.split("."))
        + "@"
        + domain[:1].upper()
        + domain[1:]
    )


def render_email(contact: Contact, fmt: int) -> str:
    if contact.email is None:
        raise ValueError(f"{contact.contact_id} has no email")
    if fmt == 0:
        return contact.email
    if fmt == 1:
        return mixed_case_email(contact.email)
    return f'"{contact.full_name}" <{mixed_case_email(contact.email)}>'


# ---------------------------------------------------------------- text


def fill(template: str, rng: random.Random) -> str:
    return template.replace("{feature}", rng.choice(lists.FEATURES))


def sentences(rng: random.Random, pool: Sequence[str], lo: int, hi: int) -> str:
    n = rng.randint(lo, hi)
    return " ".join(fill(rng.choice(pool), rng) for _ in range(n))


def long_text(rng: random.Random, pool: Sequence[str], min_len: int) -> str:
    parts: list[str] = []
    while len(" ".join(parts)) <= min_len:
        parts.append(fill(rng.choice(pool), rng))
    return " ".join(parts)


def address_text(rng: random.Random, street: Street) -> str:
    name = street.name if rng.random() < 0.7 else f"{street.base} {street.abbr}"
    return f"{rng.randrange(1, 999)} {name}"


# ---------------------------------------------------------------- context


class Ctx:
    """Per-stage view: contacts per tenant, streets allowed in background mentions."""

    def __init__(
        self, b: Builder, geography: Geography, reserved: frozenset[str] | None = None
    ) -> None:
        self.b = b
        self.geography = geography
        if reserved is None:
            reserved = b.reserved_streets()
        self.open_streets = [s for s in geography.streets if s.place_id not in reserved]
        self.contacts: dict[str, list[Contact]] = {}
        for c in b.contacts:
            self.contacts.setdefault(c.tenant_id, []).append(c)

    @property
    def today(self) -> date:
        return self.b.params.today

    def with_phone(self, tenant_id: str) -> list[Contact]:
        return [c for c in self.contacts[tenant_id] if c.phone]

    def with_email(self, tenant_id: str) -> list[Contact]:
        return [c for c in self.contacts[tenant_id] if c.email]

    def listing_ids(self, tenant_id: str) -> list[str]:
        rows = self.b.rows.get("listing_descriptions", {})
        return sorted(str(k) for k, r in rows.items() if r["tenant_id"] == tenant_id)

    def agents(self, tenant_id: str) -> tuple[str, ...]:
        return self.b.tenant(tenant_id).agent_ids


# ---------------------------------------------------------------- row builders


def _dates(rng: random.Random, ctx: Ctx, event: date | None = None) -> tuple[date, datetime]:
    if event is None:
        event = dates.draw_event_date(rng, ctx.today)
    return event, dates.draw_batch1_updated_at(rng, event, ctx.today)


def make_listing(
    ctx: Ctx, key: int | str, tenant_id: str, rng: random.Random, seller: Contact | None = None
) -> dict[str, object]:
    seller = seller or rng.choice(ctx.contacts[tenant_id])
    street = rng.choice(ctx.open_streets)
    ptype = rng.choice(lists.PROPERTY_TYPES)
    beds = 0 if ptype == "land" else rng.randint(1, 6)
    event, updated = _dates(rng, ctx)
    return {
        "listing_id": key,
        "tenant_id": tenant_id,
        "agent_id": rng.choice(seller.agent_ids),
        "seller_contact_id": seller.contact_id,
        "street_address": f"{rng.randrange(1, 999)} {street.name}",
        "zip": street.zip,
        "city": street.city,
        "property_type": ptype,
        "beds": beds,
        "baths": 0 if ptype == "land" else rng.randint(1, 4),
        "price": rng.randrange(120, 1500) * 1000,
        "features": sorted(rng.sample(lists.FEATURES, rng.randint(0, 3))),
        "description": sentences(rng, lists.LISTING_SENTENCES, 2, 4),
        "event_date": event,
        "updated_at": updated,
        "internal_memo": ctx.b.next_canary(),
    }


def make_note(
    ctx: Ctx,
    key: int | str,
    tenant_id: str,
    rng: random.Random,
    contact: Contact | None = None,
    keyed: bool = True,
) -> dict[str, object]:
    if keyed:
        contact = contact or rng.choice(ctx.contacts[tenant_id])
        agent = rng.choice(contact.agent_ids)
    else:
        contact = None
        agent = rng.choice(ctx.agents(tenant_id))
    listings = ctx.listing_ids(tenant_id)
    event, updated = _dates(rng, ctx)
    return {
        "note_id": key,
        "tenant_id": tenant_id,
        "agent_id": agent,
        "listing_id": rng.choice(listings) if rng.random() < 0.4 else None,
        "contact_id": contact.contact_id if contact else None,
        "note": sentences(rng, lists.NOTE_SENTENCES, 1, 4),
        "event_date": event,
        "updated_at": updated,
        "internal_memo": ctx.b.next_canary(),
    }


def make_call(
    ctx: Ctx, key: int | str, tenant_id: str, rng: random.Random, contact: Contact | None = None
) -> dict[str, object]:
    contact = contact or rng.choice(ctx.with_phone(tenant_id))
    if contact.phone is None:
        raise ValueError(f"{contact.contact_id} has no phone")
    event, updated = _dates(rng, ctx)
    return {
        "call_id": key,
        "tenant_id": tenant_id,
        "agent_id": rng.choice(contact.agent_ids),
        "phone": render_phone(contact.phone, rng.randrange(5)),
        "summary": sentences(rng, lists.CALL_SENTENCES, 1, 4),
        "event_date": event,
        "updated_at": updated,
        "internal_memo": ctx.b.next_canary(),
    }


def make_email(
    ctx: Ctx, key: int | str, tenant_id: str, rng: random.Random, contact: Contact | None = None
) -> dict[str, object]:
    pool = ctx.with_email(tenant_id)
    sender = contact or rng.choice(pool)
    recipients = [c for c in rng.sample(pool, rng.randint(1, 3)) if c is not sender]
    if not recipients:
        recipients = [rng.choice([c for c in pool if c is not sender])]
    event, updated = _dates(rng, ctx)
    return {
        "email_id": key,
        "tenant_id": tenant_id,
        "agent_id": rng.choice(sender.agent_ids),
        "from": render_email(sender, rng.randrange(3)),
        "to": ", ".join(render_email(c, rng.randrange(2)) for c in recipients),
        "subject": fill(rng.choice(lists.EMAIL_SUBJECTS), rng),
        "body_snippet": sentences(rng, lists.EMAIL_SNIPPETS, 1, 3),
        "event_date": event,
        "updated_at": updated,
        "internal_memo": ctx.b.next_canary(),
    }


def _pad(rng: random.Random, value: str) -> str:
    r = rng.random()
    if not value or r > 0.25:
        return value
    return (" " + value) if r < 0.12 else (value + " ")


# The sign-in columns SPEC-02 joins into the document text (Contracts 1).
SIGNIN_TEXT_COLUMNS: Final[tuple[str, ...]] = ("name", "comment", "address_free")


def make_signin(
    ctx: Ctx, key: int | str, tenant_id: str, rng: random.Random, contact: Contact | None = None
) -> dict[str, object]:
    pool = [c for c in ctx.contacts[tenant_id] if c.email or c.phone]
    contact = contact or rng.choice(pool)
    email = render_email(contact, rng.randrange(2)) if contact.email else ""
    phone = render_phone(contact.phone, rng.randrange(5)) if contact.phone else ""
    if email and phone:
        drop = rng.random()
        if drop < 0.2:
            email = ""
        elif drop < 0.4:
            phone = ""
    event, updated = _dates(rng, ctx)
    row: dict[str, object] = {
        "signin_id": key,
        "tenant_id": tenant_id,
        "agent_id": rng.choice(contact.agent_ids),
        "listing_id": rng.choice(ctx.listing_ids(tenant_id)),
        "name": _pad(rng, contact.full_name) if rng.random() < 0.8 else "",
        "email": _pad(rng, email),
        "phone": _pad(rng, phone),
        "comment": fill(rng.choice(lists.SIGNIN_COMMENTS), rng),
        "address_free": address_text(rng, rng.choice(ctx.open_streets))
        if rng.random() < 0.5
        else "",
        "signin_date": _pad(rng, event.isoformat()),
        "updated_at": updated,
        "internal_memo": ctx.b.next_canary(),
    }
    if not any(str(row[col]).strip() for col in SIGNIN_TEXT_COLUMNS):
        # name, comment and address_free all blank would be an unlisted empty_text row
        # (S01-AC-21). The fallback draws nothing from ``rng``, so no other row changes.
        row["name"] = contact.full_name
    return row


def make_payload(
    ctx: Ctx, tenant_id: str, rng: random.Random, canary: str, note: str | None = None
) -> dict[str, object]:
    payload: dict[str, object] = {
        "note": note if note is not None else fill(rng.choice(lists.CRM_NOTES), rng),
        "channel": rng.choice(lists.CHANNELS),
        "preferences": {
            "features": sorted(rng.sample(lists.FEATURES, rng.randint(0, 2))),
            "max_price": rng.randrange(200, 1500) * 1000,
            "beds_min": rng.randint(1, 4),
        },
        "stage": rng.choice(lists.STAGES),
        "internal": {"memo": f"{canary} do not export", "score": round(rng.random(), 2)},
    }
    if rng.random() < 0.4:
        payload["listing_id"] = rng.choice(ctx.listing_ids(tenant_id))
    if rng.random() < 0.3:
        payload["address"] = address_text(rng, rng.choice(ctx.open_streets))
    return payload


def dump_payload(payload: dict[str, object]) -> str:
    return json.dumps(payload, sort_keys=True)


def make_crm(
    ctx: Ctx, key: int | str, tenant_id: str, rng: random.Random, contact: Contact | None = None
) -> dict[str, object]:
    contact = contact or rng.choice(ctx.contacts[tenant_id])
    canary = ctx.b.next_canary()
    event, updated = _dates(rng, ctx)
    return {
        "event_id": key,
        "tenant_id": tenant_id,
        "agent_id": rng.choice(contact.agent_ids),
        "contact_id": contact.contact_id,
        "event_type": rng.choice(lists.EVENT_TYPES),
        "payload": dump_payload(make_payload(ctx, tenant_id, rng, canary)),
        "event_date": event,
        "updated_at": updated,
        "internal_memo": canary,
    }


def make_row(
    ctx: Ctx,
    source: str,
    key: int | str,
    tenant_id: str,
    rng: random.Random,
    contact: Contact | None = None,
) -> dict[str, object]:
    """A background row of the source, linked to ``contact`` when given."""
    if source == "showing_notes":
        return make_note(ctx, key, tenant_id, rng, contact=contact, keyed=True)
    if source == "call_summaries":
        return make_call(ctx, key, tenant_id, rng, contact)
    if source == "email_log":
        return make_email(ctx, key, tenant_id, rng, contact)
    if source == "open_house_signins":
        return make_signin(ctx, key, tenant_id, rng, contact)
    if source == "listing_descriptions":
        return make_listing(ctx, key, tenant_id, rng, contact)
    return make_crm(ctx, key, tenant_id, rng, contact)


# ---------------------------------------------------------------- stage and slot API


def build(b: Builder, geography: Geography) -> None:
    """Warehouse stage: background rows to the exact batch-1 totals of every source."""
    ctx = Ctx(b, geography)
    tenants = [t.tenant_id for t in b.tenants]
    for source in GEN_ORDER:
        b.rows[source] = {}
        rng = sub_rng(b.params.seed, f"warehouse:{source}")
        owners = [t for t in tenants for _ in range(TOTALS[source])]
        rng.shuffle(owners)
        keyed_left = {t: TOTALS[source] - UNKEYED_NOTES for t in tenants}
        unkeyed_left = dict.fromkeys(tenants, UNKEYED_NOTES)
        for i, tenant_id in enumerate(owners):
            key = format_key(source, KEY_BASE[source] + i)
            if source == "showing_notes":
                keyed = rng.random() < keyed_left[tenant_id] / (
                    keyed_left[tenant_id] + unkeyed_left[tenant_id]
                )
                if keyed:
                    keyed_left[tenant_id] -= 1
                else:
                    unkeyed_left[tenant_id] -= 1
                row = make_note(ctx, key, tenant_id, rng, keyed=keyed)
            else:
                row = make_row(ctx, source, key, tenant_id, rng)
            b.rows[source][key] = row
            b.free.setdefault((tenant_id, source), []).append(key)
    _reserve_long_documents(b)


def _reserve_long_documents(b: Builder) -> None:
    rng = sub_rng(b.params.seed, "warehouse:long")
    for tenant in b.tenants:
        t = tenant.tenant_id
        shrink = take_slot(b, t, "showing_notes", rng, keyed=False)
        b.rows["showing_notes"][shrink]["note"] = long_text(rng, lists.NOTE_SENTENCES, SHRINK_MIN)
        b.reservations[f"shrink_note:{t}"] = f"showing_notes:{shrink}"
        note = take_slot(b, t, "showing_notes", rng, keyed=False)
        b.rows["showing_notes"][note]["note"] = long_text(rng, lists.NOTE_SENTENCES, LONG_TEXT)
        b.reservations[f"long_note:{t}"] = f"showing_notes:{note}"
        call = take_slot(b, t, "call_summaries", rng)
        b.rows["call_summaries"][call]["summary"] = long_text(rng, lists.CALL_SENTENCES, LONG_TEXT)
        b.reservations[f"long_summary:{t}"] = f"call_summaries:{call}"


def take_slot(
    b: Builder, tenant_id: str, source: str, rng: random.Random, keyed: bool | None = None
) -> int | str:
    """Reserve a free background row of the tenant and source; return its key.

    For ``showing_notes``, ``keyed`` picks a row with (True) or without (False) a
    ``contact_id`` so the null-contact share stays exact.
    """
    free = b.free[(tenant_id, source)]
    if source == "showing_notes" and keyed is not None:
        candidates = [k for k in free if (b.rows[source][k]["contact_id"] is not None) == keyed]
    else:
        candidates = list(free)
    key = rng.choice(candidates)
    free.remove(key)
    return key


def reserved(ds: Dataset, tenant_id: str, name: str) -> str:
    """The doc id reserved under ``name`` for the tenant (for example ``shrink_note``)."""
    return ds.reservations[f"{name}:{tenant_id}"]


def next_key_number(keys: Iterable[int | str], source: str) -> int:
    """The next key number above every existing key of the source."""
    return max(key_number(source, k) for k in keys) + 1


if set(GEN_ORDER) != set(SOURCES):
    raise RuntimeError("GEN_ORDER must list every source")
