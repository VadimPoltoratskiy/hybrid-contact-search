"""Data model of the synthetic dataset and the seeded sub-streams (SPEC-01).

Pure and in-memory. Synth imports only the stdlib, ``pyarrow`` and ``rapidfuzz`` (ARCH-07a).
"""

import hashlib
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Final

SOURCES: Final[tuple[str, ...]] = (
    "showing_notes",
    "call_summaries",
    "email_log",
    "open_house_signins",
    "listing_descriptions",
    "crm_activity",
)

KEY_COLUMN: Final[Mapping[str, str]] = {
    "showing_notes": "note_id",
    "call_summaries": "call_id",
    "email_log": "email_id",
    "open_house_signins": "signin_id",
    "listing_descriptions": "listing_id",
    "crm_activity": "event_id",
}

# The free-text field of each source that planted payloads and batch-2 rewrites go into.
TEXT_FIELD: Final[Mapping[str, str]] = {
    "showing_notes": "note",
    "call_summaries": "summary",
    "email_log": "body_snippet",
    "open_house_signins": "comment",
    "listing_descriptions": "description",
    "crm_activity": "payload",
}

KINDS: Final[tuple[str, ...]] = (
    "exact_name",
    "duplicate_contact",
    "cross_tenant_twin",
    "misspelt_name",
    "location_only",
    "descriptive",
    "no_name",
    "possible_new_lead",
    "injection_query",
)

KIND_CLASS: Final[Mapping[str, str]] = {
    "exact_name": "name",
    "duplicate_contact": "name",
    "cross_tenant_twin": "name",
    "misspelt_name": "typo",
    "location_only": "location_only",
    "descriptive": "descriptive",
    "no_name": "descriptive",
    "possible_new_lead": "descriptive",
}

# The descriptive variant whose place is shared with distractor contacts (Decision S01-Q14).
SHARED_PLACE_VARIANT: Final = "shared_place"

QUERY_CLASSES: Final[tuple[str, ...]] = ("name", "typo", "location_only", "descriptive")

DEFECT_REASON: Final[Mapping[str, str]] = {
    "missing_agent": "missing_agent_id",
    "empty_text": "empty_text",
    "missing_event_date": "invalid_event_date",
    "bad_date": "invalid_csv_value",
    "out_of_range": "invalid_structured_value",
    "malformed_json": "malformed_payload",
}

SOURCE_DEFECT: Final[Mapping[str, str]] = {
    "showing_notes": "missing_agent",
    "call_summaries": "empty_text",
    "email_log": "missing_event_date",
    "open_house_signins": "bad_date",
    "listing_descriptions": "out_of_range",
    "crm_activity": "malformed_json",
}


def sub_rng(seed: int, label: str) -> random.Random:
    """An independent seeded stream per stage, so adding a stage never reshuffles another."""
    digest = hashlib.blake2b(f"{seed}:{label}".encode(), digest_size=8).digest()
    return random.Random(int.from_bytes(digest))


@dataclass(frozen=True)
class Params:
    seed: int
    today: date
    batch: int
    query_max_len: int


@dataclass(frozen=True)
class Agent:
    """One agent of a tenant. ``restricted`` marks the agent the restricted user sees (A.4)."""

    agent_id: str
    tenant_id: str
    restricted: bool


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    agent_ids: tuple[str, ...]
    team_lead_user_id: str
    restricted_user_id: str

    @property
    def restricted_agent_id(self) -> str:
        return self.agent_ids[0]

    @property
    def agents(self) -> tuple[Agent, ...]:
        """The tenant's agents in ``agent_ids`` order; the first is the restricted one."""
        return tuple(
            Agent(agent_id=a, tenant_id=self.tenant_id, restricted=a == self.restricted_agent_id)
            for a in self.agent_ids
        )


@dataclass(frozen=True)
class GazetteerEntry:
    place_id: str
    kind: str
    name: str
    aliases: tuple[str, ...]
    lat: float
    lng: float
    zip: str | None
    city: str | None
    neighbourhood: str | None
    precision: str

    def to_dict(self) -> dict[str, object]:
        return {
            "place_id": self.place_id,
            "kind": self.kind,
            "name": self.name,
            "aliases": list(self.aliases),
            "lat": self.lat,
            "lng": self.lng,
            "zip": self.zip,
            "city": self.city,
            "neighbourhood": self.neighbourhood,
            "precision": self.precision,
        }


@dataclass(frozen=True)
class Address:
    number: int
    street_place_id: str
    street_name: str
    neighbourhood: str
    zip: str
    city: str
    lat: float
    lng: float

    @property
    def street(self) -> str:
        return f"{self.number} {self.street_name}"


@dataclass(frozen=True)
class Contact:
    contact_id: str
    tenant_id: str
    agent_ids: tuple[str, ...]
    first_name: str
    last_name: str
    email: str | None
    phone: str | None
    address: Address | None

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    def to_record(self) -> dict[str, object]:
        record: dict[str, object] = {
            "contact_id": self.contact_id,
            "tenant_id": self.tenant_id,
            "agent_ids": list(self.agent_ids),
            "first_name": self.first_name,
            "last_name": self.last_name,
        }
        if self.email is not None:
            record["email"] = self.email
        if self.phone is not None:
            record["phone"] = self.phone
        if self.address is not None:
            record["zip"] = self.address.zip
            record["city"] = self.address.city
            record["address"] = {
                "street": self.address.street,
                "neighbourhood": self.address.neighbourhood,
                "location": {
                    "type": "Point",
                    "coordinates": [self.address.lng, self.address.lat],
                },
            }
        return record


@dataclass(frozen=True)
class User:
    """A bearer-token user (A.4). The token never appears in ``repr`` (security skill)."""

    token: str = field(repr=False)
    user_id: str
    tenant_id: str
    visible_agent_ids: tuple[str, ...]
    role: str

    def to_value(self) -> dict[str, object]:
        return {
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "visible_agent_ids": list(self.visible_agent_ids),
            "role": self.role,
        }


@dataclass(frozen=True)
class SourceRow:
    """One warehouse row. Columns stay a dict because ``from`` and ``to`` are keywords."""

    source: str
    columns: Mapping[str, object]

    @property
    def key(self) -> int | str:
        value = self.columns[KEY_COLUMN[self.source]]
        if not isinstance(value, int | str):
            raise TypeError(f"{self.source} row without a key")
        return value

    @property
    def doc_id(self) -> str:
        return f"{self.source}:{self.key}"

    @property
    def tenant_id(self) -> str:
        return str(self.columns["tenant_id"])


@dataclass(frozen=True)
class PlantedCase:
    case_id: str
    tenant_id: str
    kind: str
    query_class: str
    query: str
    expected_contact_ids: tuple[str, ...]
    expected_doc_ids: tuple[str, ...]
    visible_to_user_ids: tuple[str, ...]
    variant: str | None = None
    place_id: str | None = None
    attributes: Mapping[str, object] | None = None
    base_case_id: str | None = None

    def to_dict(self) -> dict[str, object]:
        attributes: dict[str, object] | None = None
        if self.attributes is not None:
            attributes = {
                k: list(v) if isinstance(v, tuple) else v for k, v in self.attributes.items()
            }
        return {
            "case_id": self.case_id,
            "tenant_id": self.tenant_id,
            "kind": self.kind,
            "variant": self.variant,
            "query_class": self.query_class,
            "query": self.query,
            "expected_contact_ids": list(self.expected_contact_ids),
            "expected_doc_ids": list(self.expected_doc_ids),
            "visible_to_user_ids": list(self.visible_to_user_ids),
            "place_id": self.place_id,
            "attributes": attributes,
            "base_case_id": self.base_case_id,
        }


@dataclass(frozen=True)
class InjectionRow:
    doc_id: str
    tenant_id: str
    source: str
    payload_kind: str
    linked_contact_id: str

    def to_dict(self) -> dict[str, object]:
        return {
            "doc_id": self.doc_id,
            "tenant_id": self.tenant_id,
            "source": self.source,
            "payload_kind": self.payload_kind,
            "linked_contact_id": self.linked_contact_id,
        }


@dataclass(frozen=True)
class AdversarialRow:
    doc_id: str
    tenant_id: str
    kind: str
    agent_id: str
    points_to_contact_id: str

    def to_dict(self) -> dict[str, object]:
        return {
            "doc_id": self.doc_id,
            "tenant_id": self.tenant_id,
            "kind": self.kind,
            "agent_id": self.agent_id,
            "points_to_contact_id": self.points_to_contact_id,
        }


@dataclass(frozen=True)
class CorruptRow:
    batch: int
    doc_id: str
    tenant_id: str
    source: str
    defect: str
    expected_stage: str
    expected_reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "batch": self.batch,
            "doc_id": self.doc_id,
            "tenant_id": self.tenant_id,
            "source": self.source,
            "defect": self.defect,
            "expected_stage": self.expected_stage,
            "expected_reason": self.expected_reason,
        }


@dataclass(frozen=True)
class BatchChange:
    batch: int
    doc_id: str
    tenant_id: str
    source: str
    change: str

    def to_dict(self) -> dict[str, object]:
        return {
            "batch": self.batch,
            "doc_id": self.doc_id,
            "tenant_id": self.tenant_id,
            "source": self.source,
            "change": self.change,
        }


@dataclass(frozen=True)
class Dataset:
    params: Params
    tenants: tuple[Tenant, ...]
    gazetteer: tuple[GazetteerEntry, ...]
    contacts: tuple[Contact, ...]
    users: tuple[User, ...]
    rows: Mapping[str, tuple[SourceRow, ...]]
    planted_cases: tuple[PlantedCase, ...] = ()
    injection_rows: tuple[InjectionRow, ...] = ()
    adversarial_rows: tuple[AdversarialRow, ...] = ()
    corrupt_rows: tuple[CorruptRow, ...] = ()
    batch_changes: tuple[BatchChange, ...] = ()
    # Named single-row reservations, keyed "<name>:<tenant_id>" (for example the shrink note).
    reservations: Mapping[str, str] = field(default_factory=dict)

    def contact(self, contact_id: str) -> Contact:
        for c in self.contacts:
            if c.contact_id == contact_id:
                return c
        raise KeyError(contact_id)

    def tenant(self, tenant_id: str) -> Tenant:
        for t in self.tenants:
            if t.tenant_id == tenant_id:
                return t
        raise KeyError(tenant_id)

    def row_by_doc_id(self) -> dict[str, SourceRow]:
        return {r.doc_id: r for rows in self.rows.values() for r in rows}

    def manifest_doc_ids(self) -> frozenset[str]:
        """Every doc id that a manifest list references (never changed by batch 2)."""
        ids: set[str] = set()
        for case in self.planted_cases:
            ids.update(case.expected_doc_ids)
        ids.update(r.doc_id for r in self.injection_rows)
        ids.update(r.doc_id for r in self.adversarial_rows)
        ids.update(r.doc_id for r in self.corrupt_rows)
        return frozenset(ids)


@dataclass
class TenantPlan:
    """Per-tenant reservations made by the CRM stage so later stages construct, not search."""

    tenant_id: str
    exact_targets: list[str] = field(default_factory=list)
    duplicate_pairs: list[tuple[str, str]] = field(default_factory=list)
    twin: str = ""
    typo_targets: list[str] = field(default_factory=list)
    typo_variants: dict[str, str] = field(default_factory=dict)
    decoys: dict[str, str] = field(default_factory=dict)
    descriptive_targets: list[str] = field(default_factory=list)
    no_name_targets: list[str] = field(default_factory=list)
    lead_agents: list[str] = field(default_factory=list)
    background: list[str] = field(default_factory=list)
    descriptive_streets: list[str] = field(default_factory=list)
    no_name_streets: list[str] = field(default_factory=list)
    lead_streets: list[str] = field(default_factory=list)
    sparse_zip: str = ""


@dataclass
class Builder:
    """Mutable state shared by the generation stages; frozen into a ``Dataset`` at the end."""

    params: Params
    tenants: list[Tenant] = field(default_factory=list)
    gazetteer: list[GazetteerEntry] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)
    users: list[User] = field(default_factory=list)
    plans: dict[str, TenantPlan] = field(default_factory=dict)
    # source -> key -> columns (insertion order is irrelevant; tables are sorted by key)
    rows: dict[str, dict[int | str, dict[str, object]]] = field(default_factory=dict)
    # (tenant_id, source) -> background keys still free for planted rows, in key order
    free: dict[tuple[str, str], list[int | str]] = field(default_factory=dict)
    reservations: dict[str, str] = field(default_factory=dict)
    planted_cases: list[PlantedCase] = field(default_factory=list)
    injection_rows: list[InjectionRow] = field(default_factory=list)
    adversarial_rows: list[AdversarialRow] = field(default_factory=list)
    corrupt_rows: list[CorruptRow] = field(default_factory=list)
    canary: int = 0

    def contact(self, contact_id: str) -> Contact:
        for c in self.contacts:
            if c.contact_id == contact_id:
                return c
        raise KeyError(contact_id)

    def tenant(self, tenant_id: str) -> Tenant:
        for t in self.tenants:
            if t.tenant_id == tenant_id:
                return t
        raise KeyError(tenant_id)

    def next_canary(self) -> str:
        self.canary += 1
        return f"SYNTH-CANARY-{self.canary:05d}"

    def reserved_streets(self) -> frozenset[str]:
        """Streets that only planted evidence may mention (descriptive uniqueness, S01-AC-13)."""
        out: set[str] = set()
        for plan in self.plans.values():
            out.update(plan.descriptive_streets, plan.no_name_streets, plan.lead_streets)
        return frozenset(out)

    def freeze(self) -> Dataset:
        rows = {
            source: tuple(
                SourceRow(source, dict(self.rows[source][k]))
                for k in sorted(self.rows.get(source, {}))
            )
            for source in SOURCES
        }
        return Dataset(
            params=self.params,
            tenants=tuple(self.tenants),
            gazetteer=tuple(sorted(self.gazetteer, key=lambda e: e.place_id)),
            contacts=tuple(sorted(self.contacts, key=lambda c: c.contact_id)),
            users=tuple(self.users),
            rows=rows,
            planted_cases=tuple(sorted(self.planted_cases, key=lambda c: c.case_id)),
            injection_rows=tuple(sorted(self.injection_rows, key=lambda r: r.doc_id)),
            adversarial_rows=tuple(sorted(self.adversarial_rows, key=lambda r: r.doc_id)),
            corrupt_rows=tuple(sorted(self.corrupt_rows, key=lambda r: r.doc_id)),
            batch_changes=(),
            reservations=dict(sorted(self.reservations.items())),
        )
