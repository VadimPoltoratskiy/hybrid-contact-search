"""``shared_place`` descriptive cases (Decision S01-Q14; S01-AC-35..S01-AC-38).

Per tenant, six ``descriptive`` cases whose street is also named by the linked documents of
distractor contacts that each lack one attribute of the full combination, plus a distractor on a
neighbouring street (same geohash5 cell, different geohash6 cell) that carries every attribute
but never names the case street. Uniqueness therefore holds for the full combination only,
never for the place alone (S01-AC-35, S01-AC-36).

Isolation (S01-AC-37): this is the last batch-1 stage. It draws only from
``sub_rng(seed, "shared_place:<tenant>")``, a label no other stage uses, and only overwrites the
content of free background rows: never a row a manifest list or a reservation names, never a row
batch 2 changes, and never a row linked to an expected contact of an earlier case. Each
overwritten row keeps its key, ``tenant_id`` and ``internal_memo`` canary, and its new
``updated_at`` stays in the batch-1 window. Every "linked documents carry X" decision uses the
checker's own profiles (``invariants.Index``), so generator and checker share one definition.

If the cases cannot be built, ``SharedPlaceInfeasible`` names the invariant (S01-AC-38);
``generate`` turns it into a ``SynthInvariantError`` before anything is written.
"""

import functools
import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final

from contact_search.synth import batches, cases, dates, geo, invariants, lists, warehouse
from contact_search.synth.gazetteer import Geography, Street
from contact_search.synth.model import (
    SHARED_PLACE_VARIANT,
    Builder,
    Contact,
    Dataset,
    Params,
    PlantedCase,
    SourceRow,
    sub_rng,
)

# The label of the variant's own random stream; ``f"{STREAM_LABEL}:{tenant_id}"``.
STREAM_LABEL = "shared_place"
MAX_ATTEMPTS: Final = 25
TIMEFRAME_SLOTS: Final = frozenset({1, 4})  # cases 2 and 5 of each tenant carry a phrase
INTENT_PLAN: Final[tuple[str, ...]] = ("seller", "buyer", "renter", "investor", "seller", "buyer")
USED_SOURCES: Final[tuple[str, ...]] = ("showing_notes", "crm_activity", "listing_descriptions")
PATTERNS: Final[tuple[str, ...]] = ("A", "B", "C", "D")
SECOND_ROW_SHARE: Final = 0.5
_B2_TEXT_CHANGES: Final = frozenset({"text_changed", "new", "shrunk"})


class SharedPlaceInfeasible(Exception):
    """The variant cannot be built for this seed (S01-AC-38).

    ``code`` is ``S01-AC-35``, ``S01-AC-36`` or ``S01-AC-37``; ``detail`` names the tenant, the
    case number and the missing item, never row text or a token.
    """

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code} {detail}")


class _Retry(Exception):
    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code} {detail}")


# ---------------------------------------------------------------- candidate seams


def free_rows(
    b: Builder, tenant_id: str, source: str, excluded: frozenset[str], blocked: frozenset[str]
) -> list[int | str]:
    """Free background keys of the tenant and source the variant may overwrite, in key order.

    ``excluded`` holds the listed, reserved and batch-2 doc ids; ``blocked`` the expected
    contacts of earlier cases. Only keyed ``showing_notes`` rows qualify, so the keyed and
    unkeyed shares stay exact.
    """
    out: list[int | str] = []
    keys = sorted(
        b.free.get((tenant_id, source), []), key=lambda k: warehouse.key_number(source, k)
    )
    for key in keys:
        if f"{source}:{key}" in excluded:
            continue
        row = b.rows[source][key]
        owner = row["seller_contact_id"] if source == "listing_descriptions" else row["contact_id"]
        if owner is None:
            if source == "showing_notes":
                continue
        elif str(owner) in blocked:
            continue
        out.append(key)
    return out


def eligible_streets(geography: Geography, earlier: Iterable[PlantedCase]) -> list[Street]:
    """Streets that are no earlier case's place, outside every earlier fine place's 9-cell
    ring and outside every earlier coarse place's zip or city, sorted by place id."""
    places = {c.place_id for c in earlier if c.place_id}
    ring: set[str] = set()
    zips: set[str] = set()
    cities: set[str] = set()
    for place_id in sorted(places):
        e = geography.entry(place_id)
        if e.precision == "fine":
            ring |= geo.ring9(e.lat, e.lng)
        elif e.kind == "zip" and e.zip:
            zips.add(e.zip)
        elif e.city:
            cities.add(e.city)
    return sorted(
        (
            s
            for s in geography.streets
            if s.place_id not in places
            and geo.encode(s.lat, s.lng, 6) not in ring
            and s.zip not in zips
            and s.city not in cities
        ),
        key=lambda s: s.place_id,
    )


@functools.cache
def _cells(lat: float, lng: float) -> tuple[str, str]:
    return geo.encode(lat, lng, 5), geo.encode(lat, lng, 6)


def neighbour_streets(street: Street, pool: Sequence[Street]) -> list[Street]:
    """Streets of ``pool`` in the same geohash5 cell and a different geohash6 cell."""
    g5, g6 = _cells(street.lat, street.lng)
    return [
        s
        for s in pool
        if s.place_id != street.place_id
        and _cells(s.lat, s.lng)[0] == g5
        and _cells(s.lat, s.lng)[1] != g6
    ]


# ---------------------------------------------------------------- profiles


class _Profiles:
    """Contact profiles while rows are overwritten: the stage-start rows minus overwritten
    ones, plus written ones, plus every batch-2 row that changes text (a superset of both
    batches, so "lacks X" here means it lacks X in batch 1 and in batch 2)."""

    def __init__(self, ix: invariants.Index, extra: Mapping[str, list[SourceRow]]) -> None:
        self.ix = ix
        self.extra = extra
        self.touched: set[str] = set()
        self.written: dict[str, list[SourceRow]] = defaultdict(list)
        self._cache: dict[str, invariants.AttributeProfile] = {}

    def rows(self, cid: str) -> list[SourceRow]:
        base = [r for r in self.ix.linked.get(cid, []) if r.doc_id not in self.touched]
        return [*base, *self.written.get(cid, []), *self.extra.get(cid, [])]

    def of(self, cid: str) -> invariants.AttributeProfile:
        found = self._cache.get(cid)
        if found is None:
            found = self.ix.profile_of_rows(cid, self.rows(cid))
            self._cache[cid] = found
        return found

    def with_rows(self, cid: str, rows: Sequence[SourceRow]) -> invariants.AttributeProfile:
        return self.ix.profile_of_rows(cid, [*self.rows(cid), *rows])

    def touch(self, doc_id: str) -> None:
        self.touched.add(doc_id)
        old = self.ix.rows.get(doc_id)
        if old is not None:
            for cid in self.ix.link(old):
                self._cache.pop(cid, None)

    def write(self, cid: str, row: SourceRow) -> None:
        self.written[cid].append(row)
        self._cache.pop(cid, None)

    def snapshot(self) -> tuple[set[str], dict[str, list[SourceRow]]]:
        return set(self.touched), {k: list(v) for k, v in self.written.items()}

    def restore(self, snap: tuple[set[str], dict[str, list[SourceRow]]]) -> None:
        self.touched = set(snap[0])
        self.written = defaultdict(list, {k: list(v) for k, v in snap[1].items()})
        self._cache.clear()


def _batch2_rows(ds: Dataset, params: Params) -> dict[str, list[SourceRow]]:
    """Per contact, the batch-2 rows whose text differs from (or is absent in) batch 1."""
    b2 = batches.apply_batch2(ds, params)
    changed = {c.doc_id for c in b2.batch_changes if c.change in _B2_TEXT_CHANGES}
    ix = invariants.Index(b2)
    return {
        cid: [r for r in rows if r.doc_id in changed]
        for cid, rows in sorted(ix.linked.items())
        if any(r.doc_id in changed for r in rows)
    }


# ---------------------------------------------------------------- per-tenant run


@dataclass
class _Run:
    b: Builder
    profiles: _Profiles
    tenant_id: str
    rng: random.Random
    streets: list[Street]
    contacts: list[Contact]
    free: dict[str, list[int | str]]
    intents: list[str]
    original: dict[tuple[str, int | str], dict[str, object]] = field(default_factory=dict)
    used_contacts: set[str] = field(default_factory=set)
    case_streets: set[str] = field(default_factory=set)
    neighbour_ids: set[str] = field(default_factory=set)

    @property
    def today(self) -> date:
        return self.b.params.today

    # ------------------------------------------------------------ rows

    def take(self, source: str, nn: int) -> int | str:
        pool = self.free[source]
        if not pool:
            raise _Retry("S01-AC-37", f"{self.tenant_id} case {nn:02d} free {source} rows")
        key = self.rng.choice(pool)
        pool.remove(key)
        shared = self.b.free[(self.tenant_id, source)]
        if key in shared:
            shared.remove(key)
        row = self.b.rows[source][key]
        self.original.setdefault((source, key), dict(row))
        self.profiles.touch(f"{source}:{key}")
        return key

    def dates_for(self, phrase: str | None) -> tuple[date, datetime]:
        if phrase is None:
            event = dates.draw_event_date(self.rng, self.today)
        else:
            start, end = dates.timeframe_window(phrase, self.today)
            event = dates.draw_date_in(
                self.rng, start, min(end, dates.latest_batch1_event_date(self.today))
            )
        return event, dates.draw_batch1_updated_at(self.rng, event, self.today)

    def _payload(self, canary: str, note: str, address: str, features: list[str]) -> str:
        payload: dict[str, object] = {
            "note": note,
            "channel": self.rng.choice(lists.CHANNELS),
            "preferences": {
                "features": list(features),
                "max_price": self.rng.randrange(200, 1500) * 1000,
                "beds_min": self.rng.randint(1, 4),
            },
            "stage": self.rng.choice(lists.STAGES),
            "internal": {"memo": f"{canary} do not export", "score": round(self.rng.random(), 2)},
            "address": address,
        }
        return warehouse.dump_payload(payload)

    def note_values(
        self, text: str, phrase: str | None, listing_id: object = None
    ) -> dict[str, object]:
        event, updated = self.dates_for(phrase)
        return {"listing_id": listing_id, "note": text, "event_date": event, "updated_at": updated}

    def crm_values(
        self, key: int | str, note: str, street: Street, features: list[str], phrase: str | None
    ) -> dict[str, object]:
        canary = str(self.b.rows["crm_activity"][key]["internal_memo"])
        address = f"{self.rng.randrange(1, 999)} {street.name}"
        payload = self._payload(canary, note, address, features)
        event, updated = self.dates_for(phrase)
        return {
            "event_type": "note_added",
            "payload": payload,
            "event_date": event,
            "updated_at": updated,
        }

    def overwrite(
        self, source: str, key: int | str, cid: str, agent: str, values: Mapping[str, object]
    ) -> None:
        row = self.b.rows[source][key]
        row["agent_id"] = agent
        row["seller_contact_id" if source == "listing_descriptions" else "contact_id"] = cid
        for col, value in values.items():
            if col not in row:
                raise KeyError(f"{source} has no column {col}")
            row[col] = value
        self.profiles.write(cid, SourceRow(source, dict(row)))

    # ------------------------------------------------------------ state

    def snapshot(self) -> "_Snapshot":
        return _Snapshot(
            free={s: list(v) for s, v in self.free.items()},
            builder_free={s: list(self.b.free[(self.tenant_id, s)]) for s in USED_SOURCES},
            original=dict(self.original),
            profiles=self.profiles.snapshot(),
            n_cases=len(self.b.planted_cases),
            used_contacts=set(self.used_contacts),
            case_streets=set(self.case_streets),
            neighbour_ids=set(self.neighbour_ids),
        )

    def restore(self, snap: "_Snapshot") -> None:
        """Put back every row overwritten since ``snap`` and the free lists and cases."""
        for (source, key), row in self.original.items():
            if (source, key) not in snap.original:
                self.b.rows[source][key] = dict(row)
        self.original = dict(snap.original)
        self.free = {s: list(v) for s, v in snap.free.items()}
        for s, v in snap.builder_free.items():
            self.b.free[(self.tenant_id, s)] = list(v)
        self.profiles.restore(snap.profiles)
        del self.b.planted_cases[snap.n_cases :]
        self.used_contacts = set(snap.used_contacts)
        self.case_streets = set(snap.case_streets)
        self.neighbour_ids = set(snap.neighbour_ids)


@dataclass(frozen=True)
class _Snapshot:
    free: dict[str, list[int | str]]
    builder_free: dict[str, list[int | str]]
    original: dict[tuple[str, int | str], dict[str, object]]
    profiles: tuple[set[str], dict[str, list[SourceRow]]]
    n_cases: int
    used_contacts: set[str]
    case_streets: set[str]
    neighbour_ids: set[str]


def _slots(
    ptype: str, beds: int, features: Sequence[str], intent: str, place: str
) -> dict[str, str]:
    return {
        "type": ptype,
        "beds": str(beds),
        "features": " and ".join(features),
        "verb": lists.INTENT_VERBS[intent],
        "place": place,
    }


def _fmt(template: str, **slots: str) -> str:
    out = template
    for k, v in slots.items():
        out = out.replace("{" + k + "}", v)
    return out


@dataclass(frozen=True)
class _Spec:
    ptype: str
    beds: int
    features: tuple[str, ...]
    intent: str
    phrase: str | None
    street: Street
    neighbour: Street


def _pick_street(run: _Run, nn: int) -> tuple[Street, Street]:
    options: list[tuple[Street, list[Street]]] = []
    for s in run.streets:
        if s.place_id in run.case_streets or s.place_id in run.neighbour_ids:
            continue
        nbs = [n for n in neighbour_streets(s, run.streets) if n.place_id not in run.case_streets]
        if nbs:
            options.append((s, nbs))
    if not options:
        raise _Retry("S01-AC-36", f"{run.tenant_id} case {nn:02d} neighbouring street")
    street, nbs = run.rng.choice(options)
    return street, run.rng.choice(nbs)


def _plant_target(run: _Run, spec: _Spec, nn: int) -> tuple[Contact, list[str]]:
    rng = run.rng
    pool = [
        c for c in run.contacts if len(c.agent_ids) == 1 and c.contact_id not in run.used_contacts
    ]
    if not pool:
        raise _Retry("S01-AC-35", f"{run.tenant_id} case {nn:02d} target")
    target = rng.choice(pool)
    run.used_contacts.add(target.contact_id)
    agent = target.agent_ids[0]
    slots = _slots(spec.ptype, spec.beds, spec.features, spec.intent, spec.street.name)
    docs: list[str] = []
    if spec.intent == "seller":
        lkey = run.take("listing_descriptions", nn)
        event, updated = run.dates_for(spec.phrase)
        values: dict[str, object] = {
            "street_address": f"{rng.randrange(1, 999)} {spec.street.name}",
            "zip": spec.street.zip,
            "city": spec.street.city,
            "property_type": spec.ptype,
            "beds": spec.beds,
            "baths": rng.randint(1, 3),
            "price": rng.randrange(150, 1200) * 1000,
            "features": list(spec.features),
            "description": _fmt(rng.choice(lists.EVIDENCE_LISTING_TEMPLATES), **slots),
            "event_date": event,
            "updated_at": updated,
        }
        run.overwrite("listing_descriptions", lkey, target.contact_id, agent, values)
        docs.append(f"listing_descriptions:{lkey}")
        nkey = run.take("showing_notes", nn)
        text = _fmt(rng.choice(lists.EVIDENCE_SHORT_TEMPLATES), **slots)
        run.overwrite(
            "showing_notes",
            nkey,
            target.contact_id,
            agent,
            run.note_values(text, spec.phrase, listing_id=lkey),
        )
        docs.append(f"showing_notes:{nkey}")
    else:
        nkey = run.take("showing_notes", nn)
        text = _fmt(rng.choice(lists.EVIDENCE_NOTE_TEMPLATES), **slots)
        run.overwrite(
            "showing_notes", nkey, target.contact_id, agent, run.note_values(text, spec.phrase)
        )
        docs.append(f"showing_notes:{nkey}")
        ckey = run.take("crm_activity", nn)
        note = _fmt(rng.choice(lists.EVIDENCE_SHORT_TEMPLATES), **slots)
        run.overwrite(
            "crm_activity",
            ckey,
            target.contact_id,
            agent,
            run.crm_values(ckey, note, spec.street, list(spec.features), spec.phrase),
        )
        docs.append(f"crm_activity:{ckey}")
    return target, docs


def _pattern_values(
    rng: random.Random, spec: _Spec, pattern: str
) -> tuple[str, int, tuple[str, ...], str, Street, str]:
    """The pattern's (type, beds, features, intent, street) and what it lacks (S01-AC-36)."""
    ptype, beds, features, intent, street = (
        spec.ptype,
        spec.beds,
        spec.features,
        spec.intent,
        spec.street,
    )
    if pattern == "A":
        dropped = rng.choice(features)
        other = rng.choice([f for f in lists.FEATURES if f not in features])
        features = tuple(sorted({*(f for f in features if f != dropped), other}))
        lacks = f"feature:{dropped}"
    elif pattern == "B":
        if rng.random() < 0.5:
            ptype = rng.choice([t for t in lists.DESCRIPTIVE_TYPES if t != spec.ptype])
            lacks = f"type:{spec.ptype}"
        else:
            intent = rng.choice([i for i in lists.INTENTS if i != spec.intent])
            lacks = f"intent:{spec.intent}"
    elif pattern == "C":
        beds = rng.choice([n for n in range(1, 6) if n != spec.beds])
        lacks = f"beds:{spec.beds}"
    else:
        street = spec.neighbour
        lacks = f"place:{spec.street.place_id}"
    return ptype, beds, features, intent, street, lacks


def _lacks(p: invariants.AttributeProfile, lacks: str) -> bool:
    what, value = lacks.split(":", 1)
    if what == "feature":
        return not invariants.has_feature(p, value)
    if what == "type":
        return not invariants.has_type(p, value)
    if what == "intent":
        return not invariants.has_intent(p, value)
    if what == "beds":
        return not invariants.has_beds(p, int(value))
    return not invariants.names_place(p, value)


def _plant_distractor(
    run: _Run, spec: _Spec, attrs: Mapping[str, object], pattern: str, nn: int
) -> None:
    rng = run.rng
    ptype, beds, features, intent, street, lacks = _pattern_values(rng, spec, pattern)
    slots = _slots(ptype, beds, features, intent, street.name)
    nkey = run.take("showing_notes", nn)
    note_vals = run.note_values(
        _fmt(rng.choice(lists.SHARED_DISTRACTOR_NOTE_TEMPLATES), **slots), None
    )
    crm: tuple[int | str, dict[str, object]] | None = None
    if rng.random() < SECOND_ROW_SHARE:
        ckey = run.take("crm_activity", nn)
        crm_note = _fmt(rng.choice(lists.SHARED_DISTRACTOR_CRM_NOTES), **slots)
        crm = (ckey, run.crm_values(ckey, crm_note, street, list(features), None))
    preview = [SourceRow("showing_notes", {"note": note_vals["note"]})]
    if crm is not None:
        preview.append(SourceRow("crm_activity", {"payload": crm[1]["payload"]}))
    pool = [c for c in run.contacts if c.contact_id not in run.used_contacts]
    rng.shuffle(pool)
    for cand in pool:
        p = run.profiles.with_rows(cand.contact_id, preview)
        if _lacks(p, lacks) and not invariants.covers(p, attrs, spec.street.place_id):
            break
    else:
        raise _Retry("S01-AC-36", f"{run.tenant_id} case {nn:02d} pattern {pattern} distractor")
    run.used_contacts.add(cand.contact_id)
    run.overwrite("showing_notes", nkey, cand.contact_id, rng.choice(cand.agent_ids), note_vals)
    if crm is not None:
        run.overwrite("crm_activity", crm[0], cand.contact_id, rng.choice(cand.agent_ids), crm[1])


def _plant_case(run: _Run, i: int, nn: int) -> None:
    rng = run.rng
    street, neighbour = _pick_street(run, nn)
    phrases = dates.feasible_phrases(run.today)
    phrase = rng.choice(phrases) if i in TIMEFRAME_SLOTS and phrases else None
    spec = _Spec(
        ptype=rng.choice(lists.DESCRIPTIVE_TYPES),
        beds=rng.randint(1, 5),
        features=tuple(sorted(rng.sample(lists.FEATURES, rng.choice((1, 2))))),
        intent=run.intents[i],
        phrase=phrase,
        street=street,
        neighbour=neighbour,
    )
    run.case_streets.add(street.place_id)
    run.neighbour_ids.add(neighbour.place_id)
    attrs: dict[str, object] = {
        "property_type": spec.ptype,
        "beds": spec.beds,
        "features": list(spec.features),
        "intent": spec.intent,
        "timeframe_phrase": phrase,
    }
    target, docs = _plant_target(run, spec, nn)
    for pattern in PATTERNS:
        _plant_distractor(run, spec, attrs, pattern, nn)
    matching = [
        c.contact_id
        for c in run.b.contacts
        if c.tenant_id == run.tenant_id
        and invariants.covers(run.profiles.of(c.contact_id), attrs, street.place_id)
    ]
    if matching != [target.contact_id]:
        raise _Retry("S01-AC-35", f"{run.tenant_id} case {nn:02d} uniqueness")
    slots = _slots(spec.ptype, spec.beds, spec.features, spec.intent, street.name)
    template = lists.SHARED_PLACE_QUERY_TEMPLATES[i % len(lists.SHARED_PLACE_QUERY_TEMPLATES)]
    query = _fmt(template, **slots, tf=f", {phrase}" if phrase else "")
    cases.make_case(
        run.b,
        run.tenant_id,
        "descriptive",
        nn,
        query,
        [target.contact_id],
        docs,
        variant=SHARED_PLACE_VARIANT,
        place_id=street.place_id,
        attributes=attrs,
    )


# ---------------------------------------------------------------- verification and stage


def _verify(b: Builder, params: Params) -> tuple[str, str] | None:
    """The checker's variant invariants on the dataset so far, in batch 1 and in batch 2."""
    frozen = b.freeze()
    for ds in (frozen, batches.apply_batch2(frozen, params)):
        found = invariants.shared_place_violations(ds, invariants.Index(ds))
        if found:
            return found[0].code, found[0].detail
    return None


def _next_number(b: Builder, tenant_id: str) -> int:
    numbers = [
        int(c.case_id.rsplit("_", 1)[1])
        for c in b.planted_cases
        if c.tenant_id == tenant_id and c.kind == "descriptive"
    ]
    return max(numbers, default=0) + 1


def _plant_tenant(
    b: Builder,
    profiles: _Profiles,
    tenant_id: str,
    streets: list[Street],
    excluded: frozenset[str],
    blocked: frozenset[str],
) -> None:
    rng = sub_rng(b.params.seed, f"{STREAM_LABEL}:{tenant_id}")
    intents = list(INTENT_PLAN)
    rng.shuffle(intents)
    run = _Run(
        b=b,
        profiles=profiles,
        tenant_id=tenant_id,
        rng=rng,
        streets=streets,
        contacts=sorted(
            (c for c in b.contacts if c.tenant_id == tenant_id and c.contact_id not in blocked),
            key=lambda c: c.contact_id,
        ),
        free={s: free_rows(b, tenant_id, s, excluded, blocked) for s in USED_SOURCES},
        intents=intents,
    )
    first = _next_number(b, tenant_id)
    last = ("S01-AC-35", f"{tenant_id} case {first:02d}")
    for _ in range(MAX_ATTEMPTS):
        snap = run.snapshot()
        try:
            for i in range(invariants.SHARED_PLACE_CASES):
                _plant_case(run, i, first + i)
            problem = _verify(b, b.params)
            if problem is None:
                return
            last = problem
        except _Retry as exc:
            last = (exc.code, exc.detail)
        run.restore(snap)
    raise SharedPlaceInfeasible(*last)


def build(
    b: Builder,
    geography: Geography,
    ctx: warehouse.Ctx,
    *,
    batch2_targets: frozenset[str],
) -> None:
    """Plant the ``shared_place`` cases of every tenant (the last batch-1 stage).

    ``batch2_targets`` are the rows batch 2 changes (``batches.change_targets``); they are
    never overwritten. Raises ``SharedPlaceInfeasible`` (S01-AC-38).
    """
    if ctx.b is not b:
        raise ValueError("ctx belongs to another builder")
    frozen = b.freeze()
    earlier = [c for c in b.planted_cases if c.variant != SHARED_PLACE_VARIANT]
    blocked = frozenset(cid for c in earlier for cid in c.expected_contact_ids)
    excluded = frozen.manifest_doc_ids() | frozenset(frozen.reservations.values()) | batch2_targets
    streets = eligible_streets(geography, earlier)
    profiles = _Profiles(invariants.Index(frozen), _batch2_rows(frozen, b.params))
    for tenant in b.tenants:
        _plant_tenant(b, profiles, tenant.tenant_id, streets, excluded, blocked)
