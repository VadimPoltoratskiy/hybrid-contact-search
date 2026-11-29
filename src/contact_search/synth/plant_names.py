"""Name-class and typo-class planted cases (S01-AC-10, 11, 16).

Targets come from the CRM reservations, so the invariants hold by construction. Misspelt
evidence is an unkeyed open-house sign-in carrying the planned variant and the target's street
address, written by the target's only agent (S01-AC-34).
"""

from contact_search.synth import cases, dates, lists, warehouse
from contact_search.synth.model import Builder, sub_rng


def build(b: Builder, ctx: warehouse.Ctx) -> None:
    for tenant in b.tenants:
        t = tenant.tenant_id
        plan = b.plans[t]
        rng = sub_rng(b.params.seed, f"plant_names:{t}")
        for nn, cid in enumerate(plan.exact_targets, 1):
            target = b.contact(cid)
            cases.make_case(
                b,
                t,
                "exact_name",
                nn,
                target.full_name,
                cases.same_name_contacts(b, t, target.full_name),
            )
        for nn, (a, _) in enumerate(plan.duplicate_pairs, 1):
            name = b.contact(a).full_name
            cases.make_case(
                b, t, "duplicate_contact", nn, name, cases.same_name_contacts(b, t, name)
            )
        twin = b.contact(plan.twin)
        cases.make_case(
            b,
            t,
            "cross_tenant_twin",
            1,
            twin.full_name,
            cases.same_name_contacts(b, t, twin.full_name),
        )
        for nn, cid in enumerate(plan.typo_targets, 1):
            target = b.contact(cid)
            if target.address is None or len(target.agent_ids) != 1:
                raise ValueError(f"typo target {cid} is not a single-agent addressed contact")
            variant = plan.typo_variants[cid]
            key = warehouse.take_slot(b, t, "open_house_signins", rng)
            event = dates.draw_event_date(rng, b.params.today)
            b.rows["open_house_signins"][key] = {
                "signin_id": key,
                "tenant_id": t,
                "agent_id": target.agent_ids[0],
                "listing_id": rng.choice(ctx.listing_ids(t)),
                "name": variant,
                "email": "",
                "phone": "",
                "comment": rng.choice(lists.MISSPELT_COMMENT_TEMPLATES),
                "address_free": target.address.street,
                "signin_date": event.isoformat(),
                "updated_at": dates.draw_batch1_updated_at(rng, event, b.params.today),
                "internal_memo": b.next_canary(),
            }
            cases.make_case(
                b,
                t,
                "misspelt_name",
                nn,
                variant,
                cases.same_name_contacts(b, t, target.full_name),
                [f"open_house_signins:{key}"],
                variant="decoy" if cid in plan.decoys else None,
            )
