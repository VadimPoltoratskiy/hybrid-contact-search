"""Planted-case assembly: ids, query class, sorted expectations and visibility (S01-AC-18)."""

from collections.abc import Iterable, Mapping

from contact_search.synth.model import KIND_CLASS, Builder, PlantedCase


def norm_name(text: str) -> str:
    """Synth's own name normalisation for expectations: casefold, collapse whitespace."""
    return " ".join(text.casefold().split())


def same_name_contacts(b: Builder, tenant_id: str, full_name: str) -> list[str]:
    key = norm_name(full_name)
    return sorted(
        c.contact_id
        for c in b.contacts
        if c.tenant_id == tenant_id and norm_name(c.full_name) == key
    )


def visible_users(b: Builder, tenant_id: str, agent_ids: Iterable[str]) -> tuple[str, ...]:
    agents = set(agent_ids)
    return tuple(
        sorted(
            u.user_id
            for u in b.users
            if u.tenant_id == tenant_id and agents & set(u.visible_agent_ids)
        )
    )


def case_id(tenant_id: str, kind: str, nn: int) -> str:
    return f"pc_{tenant_id}_{kind}_{nn:02d}"


def make_case(
    b: Builder,
    tenant_id: str,
    kind: str,
    nn: int,
    query: str,
    expected_contact_ids: Iterable[str],
    expected_doc_ids: Iterable[str] = (),
    *,
    variant: str | None = None,
    place_id: str | None = None,
    attributes: Mapping[str, object] | None = None,
    base: PlantedCase | None = None,
    row_agents: Iterable[str] = (),
) -> PlantedCase:
    contacts = tuple(sorted(set(expected_contact_ids)))
    if kind == "possible_new_lead":
        agents: set[str] = set(row_agents)
    else:
        agents = {a for cid in contacts for a in b.contact(cid).agent_ids}
    query_class = base.query_class if base is not None else KIND_CLASS[kind]
    case = PlantedCase(
        case_id=case_id(tenant_id, kind, nn),
        tenant_id=tenant_id,
        kind=kind,
        query_class=query_class,
        query=query,
        expected_contact_ids=contacts,
        expected_doc_ids=tuple(sorted(set(expected_doc_ids))),
        visible_to_user_ids=visible_users(b, tenant_id, agents),
        variant=variant,
        place_id=place_id,
        attributes=dict(attributes) if attributes is not None else None,
        base_case_id=base.case_id if base is not None else None,
    )
    b.planted_cases.append(case)
    return case
