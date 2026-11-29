"""Tenants, agents, CRM contacts, users and the per-tenant target reservations.

Targets are reserved here so later stages construct cases instead of searching for them:
duplicate pairs, the cross-tenant twin, typo targets with their planned variants and decoys,
single-agent targets for cases with evidence (S01-AC-34), and the restricted agent's share of
every query class (S01-AC-18).
"""

import base64
import random
import string
from dataclasses import dataclass, field
from typing import Final

from rapidfuzz.distance import JaroWinkler, Levenshtein

from contact_search.synth import lists
from contact_search.synth.gazetteer import Geography
from contact_search.synth.model import (
    Address,
    Builder,
    Contact,
    Tenant,
    TenantPlan,
    User,
    sub_rng,
)

TENANT_COUNT: Final = 2
AGENTS_PER_TENANT: Final = 4
CONTACTS_PER_TENANT: Final = 150
SHARED_CONTACTS: Final = 15
NO_ADDRESS: Final = 8
NO_EMAIL: Final = 15
NO_PHONE: Final = 15
STREET_CAP: Final = 4  # tenant contacts per street, so a 9-cell ring holds at most 4
SPARSE_ZIP_CONTACTS: Final = 2
DECOYS: Final = 2


def jw(a: str, b: str) -> float:
    return float(JaroWinkler.normalized_similarity(a.lower(), b.lower()))


def edits(a: str, b: str) -> int:
    return int(Levenshtein.distance(a.lower(), b.lower()))


def build_tenants() -> list[Tenant]:
    out = []
    for t in range(1, TENANT_COUNT + 1):
        out.append(
            Tenant(
                tenant_id=f"brk_{t:03d}",
                agent_ids=tuple(f"agt_{t}0{a}" for a in range(1, AGENTS_PER_TENANT + 1)),
                team_lead_user_id=f"usr_{t:03d}_lead",
                restricted_user_id=f"usr_{t:03d}_agent",
            )
        )
    return out


def token(rng: random.Random) -> str:
    return "hcs_" + base64.urlsafe_b64encode(rng.randbytes(32)).rstrip(b"=").decode("ascii")


def build_users(seed: int, tenants: list[Tenant]) -> list[User]:
    rng = sub_rng(seed, "users")
    users = []
    for t in tenants:
        users.append(User(token(rng), t.team_lead_user_id, t.tenant_id, t.agent_ids, "team_lead"))
        users.append(
            User(token(rng), t.restricted_user_id, t.tenant_id, (t.restricted_agent_id,), "agent")
        )
    return users


def _edit_once(rng: random.Random, word: str) -> str:
    """One character edit after the first two letters (keeps the Jaro-Winkler prefix)."""
    pos = rng.randrange(2, len(word))
    op = rng.choice(("sub", "del", "ins"))
    letters = string.ascii_lowercase
    if op == "sub":
        ch = rng.choice([c for c in letters if c != word[pos].lower()])
        return word[:pos] + ch + word[pos + 1 :]
    if op == "del" and len(word) > 4:
        return word[:pos] + word[pos + 1 :]
    return word[:pos] + rng.choice(letters) + word[pos:]


def make_variant(
    rng: random.Random, first: str, last: str, forbidden: set[str], near: str | None = None
) -> str:
    """A full-name variant 1-2 edits away in the last name, with Jaro-Winkler >= 0.9.

    ``near`` (a second full name) must also stay within Jaro-Winkler 0.9 of the result.
    """
    target = f"{first} {last}"
    for _ in range(500):
        variant_last = last
        for _ in range(1 if rng.random() < 0.6 else 2):
            variant_last = _edit_once(rng, variant_last)
        if edits(variant_last, last) not in (1, 2) or not variant_last.isalpha():
            continue
        full = f"{first} {variant_last}"
        if full.lower() in forbidden or jw(full, target) < 0.9:
            continue
        if near is not None and (jw(full, near) < 0.9 or full.lower() == near.lower()):
            continue
        return full
    raise AssertionError("no name variant found")  # pragma: no cover


@dataclass
class _Draft:
    contact_id: str
    agent_ids: tuple[str, ...] = ()
    first: str = ""
    last: str = ""
    email: str | None = None
    phone: str | None = None
    street_id: str | None = None
    number: int = 0
    flags: set[str] = field(default_factory=set)


def build(b: Builder, geography: Geography) -> None:
    """CRM stage: tenants, contacts, users and plans (in that order)."""
    seed = b.params.seed
    rng = sub_rng(seed, "crm")
    b.tenants = build_tenants()

    pairs = [(f, la) for f in lists.FIRST_NAMES for la in lists.LAST_NAMES]
    rng.shuffle(pairs)
    pair_iter = iter(pairs)
    used_names: set[str] = set()

    def next_name() -> tuple[str, str]:
        for f, la in pair_iter:
            full = f"{f} {la}".lower()
            if full not in used_names:
                used_names.add(full)
                return f, la
        raise AssertionError("name pool exhausted")  # pragma: no cover

    twin_name = next_name()
    phones = [f"+1{npa}55501{xx:02d}" for npa in lists.NPAS for xx in range(100)]
    rng.shuffle(phones)
    email_locals: set[str] = set()

    street_ids = [s.place_id for s in geography.streets]
    shuffled_streets = list(street_ids)
    rng.shuffle(shuffled_streets)
    sparse_nbs = rng.sample(range(len(geography.neighbourhoods)), TENANT_COUNT)

    contacts: list[Contact] = []
    for t_index, tenant in enumerate(b.tenants):
        t_num = t_index + 1
        r_agent = tenant.restricted_agent_id
        others = tenant.agent_ids[1:]
        drafts = [_Draft(f"c_{t_num}{n + 1:04d}") for n in range(CONTACTS_PER_TENANT)]
        order = list(range(CONTACTS_PER_TENANT))
        rng.shuffle(order)
        pick = [drafts[i] for i in order]
        dup_a, dup_b = pick[0:2], pick[2:4]
        twin = pick[4]
        exact = pick[5:9]
        typo = pick[9:15]
        decoys = pick[15 : 15 + DECOYS]
        desc = pick[17:23]
        no_name = pick[23:26]
        background = pick[26:]

        # ---- agents
        exact_agents = [(r_agent, others[0]), (r_agent,), (others[1],), (others[2],)]
        for d, agents in zip(exact, exact_agents, strict=True):
            d.agent_ids = agents
        for d in dup_a:
            d.agent_ids = (r_agent,)
        dup_b[0].agent_ids = (others[0],)
        dup_b[1].agent_ids = (others[1],)
        twin.agent_ids = (rng.choice(tenant.agent_ids),)
        split = [r_agent, r_agent, r_agent, *others]
        for d, agent in zip(typo, split, strict=True):
            d.agent_ids = (agent,)
        for d, agent in zip(desc, split, strict=True):
            d.agent_ids = (agent,)
        for d, agent in zip(no_name, (r_agent, others[0], others[1]), strict=True):
            d.agent_ids = (agent,)
        for d in decoys:
            d.agent_ids = (rng.choice(tenant.agent_ids),)
        for d in background:
            d.agent_ids = (rng.choice(tenant.agent_ids),)
        # exact[0] is shared too, so the tenant has exactly SHARED_CONTACTS shared contacts.
        for d in rng.sample(background, SHARED_CONTACTS - 1):
            second = rng.choice([a for a in tenant.agent_ids if a != d.agent_ids[0]])
            d.agent_ids = tuple(sorted((d.agent_ids[0], second)))
            d.flags.add("shared")

        # ---- missing fields (disjoint sets of background contacts)
        missing = rng.sample(background, NO_ADDRESS + NO_EMAIL + NO_PHONE)
        for d in missing[:NO_ADDRESS]:
            d.flags.add("no_address")
        for d in missing[NO_ADDRESS : NO_ADDRESS + NO_EMAIL]:
            d.flags.add("no_email")
        for d in missing[NO_ADDRESS + NO_EMAIL :]:
            d.flags.add("no_phone")

        # ---- names
        for d in pick:
            if d in dup_a or d in dup_b or d is twin or d in decoys:
                continue
            d.first, d.last = next_name()
        for pair in (dup_a, dup_b):
            pair[0].first, pair[0].last = next_name()
            pair[1].first, pair[1].last = pair[0].first, pair[0].last
        twin.first, twin.last = twin_name
        tenant_names = {f"{d.first} {d.last}".lower() for d in pick if d.first}
        variants: dict[str, str] = {}
        forbidden = set(tenant_names) | used_names
        for d in typo:
            v = make_variant(rng, d.first, d.last, forbidden)
            variants[d.contact_id] = v
            forbidden.add(v.lower())
        decoy_of: dict[str, str] = {}
        for d, target in zip(decoys, typo, strict=False):
            variant = variants[target.contact_id]
            name = make_variant(rng, target.first, target.last, forbidden, near=variant)
            d.first, d.last = name.split(" ", 1)
            forbidden.add(name.lower())
            used_names.add(name.lower())
            decoy_of[target.contact_id] = d.contact_id

        # ---- keys
        for d in pick:
            if "no_phone" not in d.flags:
                d.phone = phones.pop()
            if "no_email" not in d.flags:
                local = f"{d.first}.{d.last}".lower()
                n = 1
                candidate = local
                while candidate in email_locals:
                    n += 1
                    candidate = f"{local}{n}"
                email_locals.add(candidate)
                d.email = f"{candidate}@{rng.choice(lists.EMAIL_DOMAINS)}"
        dup_a[1].phone = dup_a[0].phone
        dup_b[1].email = dup_b[0].email

        # ---- addresses
        sparse = geography.neighbourhoods[sparse_nbs[t_index]]
        sparse_streets = set(sparse.street_ids)
        counts: dict[str, int] = dict.fromkeys(street_ids, 0)
        placeable = [d for d in background if "no_address" not in d.flags]
        sparse_members = rng.sample(placeable, SPARSE_ZIP_CONTACTS)
        open_streets = [s for s in street_ids if s not in sparse_streets]
        for d in sparse_members:
            d.street_id = rng.choice(sorted(sparse_streets))
            counts[d.street_id] += 1
        for d in pick:
            if "no_address" in d.flags or d.street_id is not None:
                continue
            choices = [s for s in open_streets if counts[s] < STREET_CAP]
            if d in decoys:
                target = typo[decoys.index(d)]
                choices = [s for s in choices if s != target.street_id]
            d.street_id = rng.choice(choices)
            counts[d.street_id] += 1
        for d in pick:
            d.number = rng.randrange(1, 999)

        reserved = shuffled_streets[t_index * 12 : t_index * 12 + 12]
        plan = TenantPlan(
            tenant_id=tenant.tenant_id,
            exact_targets=[d.contact_id for d in exact],
            duplicate_pairs=[(p[0].contact_id, p[1].contact_id) for p in (dup_a, dup_b)],
            twin=twin.contact_id,
            typo_targets=[d.contact_id for d in typo],
            typo_variants=variants,
            decoys=decoy_of,
            descriptive_targets=[d.contact_id for d in desc],
            no_name_targets=[d.contact_id for d in no_name],
            lead_agents=[r_agent, others[0], others[1]],
            background=sorted(
                d.contact_id
                for d in background
                if not d.flags & {"no_address", "no_email", "no_phone"}
            ),
            descriptive_streets=reserved[0:6],
            no_name_streets=reserved[6:9],
            lead_streets=reserved[9:12],
            sparse_zip=sparse.zip,
        )
        b.plans[tenant.tenant_id] = plan

        for d in drafts:
            address = None
            if d.street_id is not None:
                s = geography.street(d.street_id)
                address = Address(
                    number=d.number,
                    street_place_id=s.place_id,
                    street_name=s.name,
                    neighbourhood=s.neighbourhood,
                    zip=s.zip,
                    city=s.city,
                    lat=s.lat,
                    lng=s.lng,
                )
            contacts.append(
                Contact(
                    contact_id=d.contact_id,
                    tenant_id=tenant.tenant_id,
                    agent_ids=d.agent_ids,
                    first_name=d.first,
                    last_name=d.last,
                    email=d.email,
                    phone=d.phone,
                    address=address,
                )
            )
    b.contacts = sorted(contacts, key=lambda c: c.contact_id)
    b.users = build_users(seed, b.tenants)
