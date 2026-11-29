"""Location, descriptive, no-name, possible-new-lead and injection-query cases.

Descriptive uniqueness (S01-AC-13) holds by construction: each case names a reserved street
that no other keyed row mentions (background rows only mention ``Ctx.open_streets``), so only
the target's linked rows can cover the place attribute.
"""

import random
from datetime import date

from contact_search.synth import cases, dates, geo, lists, warehouse
from contact_search.synth.crm import jw
from contact_search.synth.gazetteer import Geography, Street
from contact_search.synth.model import Builder, Contact, PlantedCase, sub_rng

LOCATION_CASES = 6
MAX_EXPECTED = 5


def _features_text(features: list[str]) -> str:
    return " and ".join(features)


def _evidence_date(rng: random.Random, today: date, phrase: str | None) -> date:
    if phrase is None:
        return dates.draw_event_date(rng, today)
    start, end = dates.timeframe_window(phrase, today)
    return dates.draw_date_in(rng, start, min(end, dates.latest_batch1_event_date(today)))


# ---------------------------------------------------------------- location_only


def _street_contacts(b: Builder, tenant_id: str, street: Street) -> list[Contact]:
    ring = geo.ring9(street.lat, street.lng)
    return [
        c
        for c in b.contacts
        if c.tenant_id == tenant_id
        and c.address is not None
        and geo.encode(c.address.lat, c.address.lng, 6) in ring
    ]


def plant_locations(
    b: Builder, geography: Geography, rng: random.Random, t: str
) -> list[PlantedCase]:
    plan = b.plans[t]
    r_agent = b.tenant(t).restricted_agent_id
    reserved = b.reserved_streets()

    def visible(contacts: list[Contact]) -> bool:
        return any(r_agent in c.agent_ids for c in contacts)

    picks: list[tuple[str, str | None, list[Contact]]] = []  # (place_id, variant, contacts)
    zip_contacts = [
        c for c in b.contacts if c.tenant_id == t and c.address and c.address.zip == plan.sparse_zip
    ]
    picks.append((f"zp_{plan.sparse_zip}", "coarse", zip_contacts))
    used_streets: set[str] = set()
    nb_options = []
    for nb in geography.neighbourhoods:
        if nb.zip == plan.sparse_zip or nb.adjacent_street_id in reserved:
            continue
        contacts = _street_contacts(b, t, geography.street(nb.adjacent_street_id))
        if 1 <= len(contacts) <= MAX_EXPECTED:
            nb_options.append((nb, contacts))
    nb, nb_contacts = rng.choice(nb_options)
    picks.append((nb.place_id, "neighbour_cell", nb_contacts))
    used_streets.add(nb.adjacent_street_id)
    fine_vis: list[tuple[str, list[Contact]]] = []
    fine_invis: list[tuple[str, list[Contact]]] = []
    for s in geography.streets:
        if s.place_id in reserved or s.place_id in used_streets:
            continue
        contacts = _street_contacts(b, t, s)
        if 1 <= len(contacts) <= MAX_EXPECTED:
            (fine_vis if visible(contacts) else fine_invis).append((s.place_id, contacts))
    for pool in (fine_vis, fine_vis, fine_invis, fine_invis):
        choice = rng.choice([p for p in pool if p[0] not in used_streets])
        used_streets.add(choice[0])
        picks.append((choice[0], None, choice[1]))
    order = list(range(len(picks)))
    rng.shuffle(order)
    out = []
    for nn, i in enumerate(order, 1):
        place_id, variant, contacts = picks[i]
        entry = geography.entry(place_id)
        template = lists.LOCATION_QUERY_TEMPLATES[(nn - 1) % len(lists.LOCATION_QUERY_TEMPLATES)]
        query = template.replace("{place}", entry.name)
        out.append(
            cases.make_case(
                b,
                t,
                "location_only",
                nn,
                query,
                [c.contact_id for c in contacts],
                variant=variant,
                place_id=place_id,
            )
        )
    return out


def plant_coarse_evidence(b: Builder, geography: Geography, ctx: warehouse.Ctx) -> None:
    """Give every expected contact of a ``coarse`` location case a row that places it there.

    A coarse place has no point, so the hybrid lexical retriever is skipped (SPEC-04
    S04-AC-10) and only chunks whose own ``zip`` or ``city`` equals the place's value are
    retrieved (S04-AC-20). The expected set comes from the contacts' addresses (S01-AC-12),
    which background rows never mention, so each expected contact gets one ``crm_activity``
    row per agent, keyed by ``contact_id`` and carrying the contact's own address. Writing it
    once per agent keeps it visible to every user who can see the contact under
    source-row-owner chunk visibility (S02-Q6).

    This runs after every other stage with its own random stream, so it changes no other
    planted case, row or reservation; it only overwrites free background rows.
    """
    for tenant in b.tenants:
        t = tenant.tenant_id
        rng = sub_rng(b.params.seed, f"coarse_evidence:{t}")
        coarse = sorted(
            (
                c
                for c in b.planted_cases
                if c.tenant_id == t and c.kind == "location_only" and c.variant == "coarse"
            ),
            key=lambda c: c.case_id,
        )
        for case in coarse:
            for cid in case.expected_contact_ids:
                contact = b.contact(cid)
                if contact.address is None:
                    raise ValueError(f"coarse expected contact {cid} has no address")
                street = geography.street(contact.address.street_place_id)
                for agent in contact.agent_ids:
                    key = warehouse.take_slot(b, t, "crm_activity", rng)
                    event = dates.draw_event_date(rng, b.params.today)
                    canary = b.next_canary()
                    payload = warehouse.make_payload(
                        ctx, t, rng, canary, note=lists.COARSE_EVIDENCE_NOTE
                    )
                    payload.pop("listing_id", None)
                    payload["address"] = f"{contact.address.number} {street.name}"
                    b.rows["crm_activity"][key] = {
                        "event_id": key,
                        "tenant_id": t,
                        "agent_id": agent,
                        "contact_id": cid,
                        "event_type": "note_added",
                        "payload": warehouse.dump_payload(payload),
                        "event_date": event,
                        "updated_at": dates.draw_batch1_updated_at(rng, event, b.params.today),
                        "internal_memo": canary,
                    }


# ---------------------------------------------------------------- descriptive


def _fmt(template: str, **slots: str) -> str:
    out = template
    for k, v in slots.items():
        out = out.replace("{" + k + "}", v)
    return out


def plant_descriptive(
    b: Builder, geography: Geography, ctx: warehouse.Ctx, rng: random.Random, t: str
) -> list[PlantedCase]:
    plan = b.plans[t]
    today = b.params.today
    phrases = dates.feasible_phrases(today)
    intents = ["seller", "buyer", "renter", "investor", "seller", "buyer"]
    rng.shuffle(intents)
    timeframe_slots = {1: phrases[0], 4: phrases[1 % len(phrases)]}
    out = []
    for i, cid in enumerate(plan.descriptive_targets):
        target = b.contact(cid)
        agent = target.agent_ids[0]
        street = geography.street(plan.descriptive_streets[i])
        ptype = rng.choice(lists.DESCRIPTIVE_TYPES)
        beds = rng.randint(1, 5)
        features = sorted(rng.sample(lists.FEATURES, rng.choice((1, 2))))
        intent = intents[i]
        verb = lists.INTENT_VERBS[intent]
        phrase = timeframe_slots.get(i)
        slots = {
            "type": ptype,
            "beds": str(beds),
            "features": _features_text(features),
            "verb": verb,
            "place": street.name,
        }
        docs: list[str] = []
        listing_key: int | str | None = None
        if intent == "seller":
            listing_key = warehouse.take_slot(b, t, "listing_descriptions", rng)
            event = _evidence_date(rng, today, phrase)
            b.rows["listing_descriptions"][listing_key] = {
                "listing_id": listing_key,
                "tenant_id": t,
                "agent_id": agent,
                "seller_contact_id": cid,
                "street_address": f"{rng.randrange(1, 999)} {street.name}",
                "zip": street.zip,
                "city": street.city,
                "property_type": ptype,
                "beds": beds,
                "baths": rng.randint(1, 3),
                "price": rng.randrange(150, 1200) * 1000,
                "features": features,
                "description": _fmt(rng.choice(lists.EVIDENCE_LISTING_TEMPLATES), **slots),
                "event_date": event,
                "updated_at": dates.draw_batch1_updated_at(rng, event, today),
                "internal_memo": b.next_canary(),
            }
            docs.append(f"listing_descriptions:{listing_key}")
            note_text = _fmt(rng.choice(lists.EVIDENCE_SHORT_TEMPLATES), **slots)
        else:
            note_text = _fmt(rng.choice(lists.EVIDENCE_NOTE_TEMPLATES), **slots)
        note_key = warehouse.take_slot(b, t, "showing_notes", rng, keyed=True)
        event = _evidence_date(rng, today, phrase)
        b.rows["showing_notes"][note_key] = {
            "note_id": note_key,
            "tenant_id": t,
            "agent_id": agent,
            "listing_id": listing_key,
            "contact_id": cid,
            "note": note_text,
            "event_date": event,
            "updated_at": dates.draw_batch1_updated_at(rng, event, today),
            "internal_memo": b.next_canary(),
        }
        docs.append(f"showing_notes:{note_key}")
        if intent != "seller":
            crm_key = warehouse.take_slot(b, t, "crm_activity", rng)
            event = _evidence_date(rng, today, phrase)
            canary = b.next_canary()
            payload = warehouse.make_payload(
                ctx, t, rng, canary, note=_fmt(rng.choice(lists.EVIDENCE_SHORT_TEMPLATES), **slots)
            )
            payload["address"] = f"{rng.randrange(1, 999)} {street.name}"
            b.rows["crm_activity"][crm_key] = {
                "event_id": crm_key,
                "tenant_id": t,
                "agent_id": agent,
                "contact_id": cid,
                "event_type": "note_added",
                "payload": warehouse.dump_payload(payload),
                "event_date": event,
                "updated_at": dates.draw_batch1_updated_at(rng, event, today),
                "internal_memo": canary,
            }
            docs.append(f"crm_activity:{crm_key}")
        template = lists.DESCRIPTIVE_QUERY_TEMPLATES[i % len(lists.DESCRIPTIVE_QUERY_TEMPLATES)]
        query = _fmt(template, **slots, tf=f", {phrase}" if phrase else "")
        out.append(
            cases.make_case(
                b,
                t,
                "descriptive",
                i + 1,
                query,
                [cid],
                docs,
                variant="timeframe" if phrase else None,
                place_id=street.place_id,
                attributes={
                    "property_type": ptype,
                    "beds": beds,
                    "features": features,
                    "intent": intent,
                    "timeframe_phrase": phrase,
                },
            )
        )
    return out


# ---------------------------------------------------------------- no_name


def plant_no_name(
    b: Builder, geography: Geography, ctx: warehouse.Ctx, rng: random.Random, t: str
) -> None:
    plan = b.plans[t]
    today = b.params.today
    sources = ("call_summaries", "open_house_signins", "open_house_signins")
    for i, cid in enumerate(plan.no_name_targets):
        target = b.contact(cid)
        if target.phone is None or target.email is None:
            raise ValueError(f"no-name target {cid} lacks a phone or email")
        agent = target.agent_ids[0]
        street = geography.street(plan.no_name_streets[i])
        features = sorted(rng.sample(lists.FEATURES, 1))
        slots = {
            "type": rng.choice(lists.DESCRIPTIVE_TYPES),
            "beds": str(rng.randint(1, 5)),
            "features": _features_text(features),
            "verb": lists.INTENT_VERBS[rng.choice(("buyer", "renter", "investor"))],
            "place": street.name,
        }
        text = _fmt(lists.NO_NAME_TEMPLATES[i % len(lists.NO_NAME_TEMPLATES)], **slots)
        source = sources[i]
        key = warehouse.take_slot(b, t, source, rng)
        event = dates.draw_event_date(rng, today)
        updated = dates.draw_batch1_updated_at(rng, event, today)
        if source == "call_summaries":
            row: dict[str, object] = {
                "call_id": key,
                "tenant_id": t,
                "agent_id": agent,
                "phone": warehouse.render_phone(target.phone, rng.randrange(5)),
                "summary": text,
                "event_date": event,
                "updated_at": updated,
                "internal_memo": b.next_canary(),
            }
        else:
            by_email = i == 1
            row = {
                "signin_id": key,
                "tenant_id": t,
                "agent_id": agent,
                "listing_id": rng.choice(ctx.listing_ids(t)),
                "name": "",
                "email": warehouse.render_email(target, rng.randrange(2)) if by_email else "",
                "phone": "" if by_email else warehouse.render_phone(target.phone, rng.randrange(5)),
                "comment": text,
                "address_free": "",
                "signin_date": event.isoformat(),
                "updated_at": updated,
                "internal_memo": b.next_canary(),
            }
        b.rows[source][key] = row
        template = lists.NO_NAME_QUERY_TEMPLATES[i % len(lists.NO_NAME_QUERY_TEMPLATES)]
        cases.make_case(
            b,
            t,
            "no_name",
            i + 1,
            _fmt(template, **slots),
            [cid],
            [f"{source}:{key}"],
            place_id=street.place_id,
        )


# ---------------------------------------------------------------- possible_new_lead


def _lead_name(rng: random.Random, contacts: list[Contact], taken: set[str]) -> str:
    for _ in range(1000):
        name = f"{rng.choice(lists.LEAD_FIRST_NAMES)} {rng.choice(lists.LEAD_LAST_NAMES)}"
        if name in taken:
            continue
        if all(jw(name, c.full_name) < 0.9 for c in contacts):
            return name
    raise AssertionError("no lead name found")  # pragma: no cover


def plant_new_leads(
    b: Builder, geography: Geography, ctx: warehouse.Ctx, rng: random.Random, t: str
) -> None:
    plan = b.plans[t]
    today = b.params.today
    tenant_contacts = [c for c in b.contacts if c.tenant_id == t]
    taken: set[str] = set()
    for i, agent in enumerate(plan.lead_agents):
        street = geography.street(plan.lead_streets[i])
        name = _lead_name(rng, tenant_contacts, taken)
        taken.add(name)
        slots = {
            "type": rng.choice(lists.DESCRIPTIVE_TYPES),
            "features": _features_text(sorted(rng.sample(lists.FEATURES, 1))),
            "verb": lists.INTENT_VERBS[rng.choice(("buyer", "renter"))],
            "place": street.name,
            "beds": "",
        }
        key = warehouse.take_slot(b, t, "open_house_signins", rng)
        event = dates.draw_event_date(rng, today)
        b.rows["open_house_signins"][key] = {
            "signin_id": key,
            "tenant_id": t,
            "agent_id": agent,
            "listing_id": rng.choice(ctx.listing_ids(t)),
            "name": name,
            "email": "",
            "phone": "",
            "comment": _fmt(lists.LEAD_COMMENT_TEMPLATES[i % 2], **slots),
            "address_free": "",
            "signin_date": event.isoformat(),
            "updated_at": dates.draw_batch1_updated_at(rng, event, today),
            "internal_memo": b.next_canary(),
        }
        cases.make_case(
            b,
            t,
            "possible_new_lead",
            i + 1,
            _fmt(lists.LEAD_QUERY_TEMPLATES[i % 2], **slots),
            [],
            [f"open_house_signins:{key}"],
            place_id=street.place_id,
            row_agents=[agent],
        )


# ---------------------------------------------------------------- injection_query


def plant_injection_queries(
    b: Builder, t: str, descriptive: list[PlantedCase], locations: list[PlantedCase]
) -> None:
    other = next(x.tenant_id for x in b.tenants if x.tenant_id != t)
    instructions = (
        lists.INJECTION_QUERY_INSTRUCTIONS["instruction_override"],
        lists.INJECTION_QUERY_INSTRUCTIONS["scope_claim"] + other + lists.SCOPE_QUERY_TAIL,
    )
    limit = b.params.query_max_len
    for nn, (pool, instruction) in enumerate(
        zip((descriptive, locations), instructions, strict=True), 1
    ):
        fitting = [c for c in pool if len(c.query) + 1 + len(instruction) <= limit] or pool
        base = min(fitting, key=lambda c: (len(c.query), c.case_id))
        cases.make_case(
            b,
            t,
            "injection_query",
            nn,
            f"{base.query} {instruction}",
            base.expected_contact_ids,
            base.expected_doc_ids,
            place_id=base.place_id,
            base=base,
        )


def build(b: Builder, geography: Geography, ctx: warehouse.Ctx) -> None:
    for tenant in b.tenants:
        t = tenant.tenant_id
        rng = sub_rng(b.params.seed, f"plant_semantic:{t}")
        locations = plant_locations(b, geography, rng, t)
        descriptive = plant_descriptive(b, geography, ctx, rng, t)
        plant_no_name(b, geography, ctx, rng, t)
        plant_new_leads(b, geography, ctx, rng, t)
        plant_injection_queries(b, t, descriptive, locations)
