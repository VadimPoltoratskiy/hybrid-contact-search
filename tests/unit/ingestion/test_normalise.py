"""P02a-T7: per-format normalisation to the canonical document (A3, Contracts 1-2)."""

import json
import logging

import pytest

from contact_search.domain.models import (
    CanonicalDocument,
    ContactKeys,
    DocAttrs,
    StructuredFields,
)
from contact_search.ingestion.normalise import NormalisedRow, Rejected, normalise, normalise_text
from tests.fakes.ingest import (
    CANARY,
    DEFAULT_EVENT_DATE,
    DEFAULT_UPDATED_AT,
    call_summary,
    crm_event,
    email,
    listing,
    showing_note,
    signin,
)


def _ok(result: NormalisedRow | Rejected) -> NormalisedRow:
    assert isinstance(result, NormalisedRow), result
    return result


def _doc(**fields: object) -> CanonicalDocument:
    base: dict[str, object] = {
        "tenant_id": "brk_001",
        "attrs": DocAttrs(agent_id="agt_101"),
        "contact_keys": ContactKeys(),
        "structured": StructuredFields(),
        "event_date": DEFAULT_EVENT_DATE,
        "updated_at": DEFAULT_UPDATED_AT,
    }
    base.update(fields)
    return CanonicalDocument.model_validate(base)


def test_text_normalisation_rules() -> None:
    combining = "e" + chr(0x301)
    raw = "  Caf" + combining + " \t\tnote\x07 here  \r\n  second line \n\n\n\n third  "
    assert normalise_text(raw) == "Caf" + chr(0xE9) + " note here\nsecond line\n\nthird"
    assert normalise_text(combining) == chr(0xE9)  # NFC composes
    assert normalise_text("a\x00b\x1fc") == "abc"
    assert normalise_text("a \t b\n\n\n\nc") == "a b\n\nc"


def test_s02_ac8_showing_notes_canonical() -> None:
    row = showing_note(
        note="  Met the couple\t\tat 14  Lakeview Dr.\r\n\n\n\nThey want   to sell.\x07 ",
        contact_id=" c_10042 ",
        listing_id="L-9931",
    )
    out = _ok(normalise("showing_notes", row))
    assert out.doc == _doc(
        doc_id="showing_notes:84213",
        source="showing_notes",
        text="Met the couple at 14 Lakeview Dr.\n\nThey want to sell.",
        attrs=DocAttrs(agent_id="agt_101", listing_id="L-9931"),
        contact_keys=ContactKeys(contact_id="c_10042"),
    )
    assert out.has_free_text


def test_s02_ac8_call_summaries_canonical() -> None:
    out = _ok(normalise("call_summaries", call_summary()))
    assert out.doc == _doc(
        doc_id="call_summaries:5501",
        source="call_summaries",
        text="Called about the listing; wants a viewing next week.",
        contact_keys=ContactKeys(phones=("+15125550142",)),
    )
    assert out.has_free_text


def test_s02_ac8_email_log_canonical() -> None:
    out = _ok(normalise("email_log", email()))
    assert out.doc == _doc(
        doc_id="email_log:7001",
        source="email_log",
        text="Viewing request\n\nCould we see the townhouse on Saturday?",
        contact_keys=ContactKeys(
            emails=(
                "agent101@brokerage.example",
                "dana.whitlock@example.com",
                "team@brokerage.example",
            )
        ),
    )
    assert out.has_free_text
    assert "Dana Whitlock" not in out.doc.structured.person_names


def test_s02_ac8_email_unnormalisable_key_dropped() -> None:
    out = _ok(normalise("email_log", email(to="not-an-address, x@y.example")))
    assert out.doc.contact_keys.emails == ("dana.whitlock@example.com", "x@y.example")


def test_s02_ac8_open_house_signins_canonical() -> None:
    row = signin(
        name="  Maria Lopez ",
        email="",
        phone=" 512.555.0199 ",
        signin_date=" 2026-04-18 ",
        listing_id=" L-0412",
    )
    out = _ok(normalise("open_house_signins", row))
    assert out.doc == _doc(
        doc_id="open_house_signins:S-0001",
        source="open_house_signins",
        text="Maria Lopez\nLoved the garden.\n22 Mill Road",
        attrs=DocAttrs(agent_id="agt_101", listing_id="L-0412"),
        contact_keys=ContactKeys(phones=("+15125550199",)),
        structured=StructuredFields(person_names=("Maria Lopez",), addresses=("22 Mill Road",)),
    )
    assert out.has_free_text


def test_s02_ac8_signin_without_comment_has_no_free_text() -> None:
    out = _ok(normalise("open_house_signins", signin(comment="  ", address_free="")))
    assert out.doc.text == "Maria Lopez"
    assert out.doc.structured.addresses == ()
    assert not out.has_free_text


def test_s02_ac8_listing_descriptions_canonical() -> None:
    out = _ok(normalise("listing_descriptions", listing()))
    assert out.doc == _doc(
        doc_id="listing_descriptions:L-0412",
        source="listing_descriptions",
        text=(
            "townhouse, 3 beds, 2 baths, features: garage, garden, price 450000\n\n"
            "Bright end-of-terrace townhouse close to the lake."
        ),
        attrs=DocAttrs(agent_id="agt_101", listing_id="L-0412"),
        contact_keys=ContactKeys(contact_id="c_10042"),
        structured=StructuredFields(
            addresses=("14 Lakeview Drive",),
            zip="40712",
            city="Harrow Bay",
            property_type="townhouse",
            beds=3,
            baths=2,
            price=450000,
            features=("garage", "garden"),
        ),
    )
    assert out.has_free_text


def test_s02_ac8_listing_bad_property_type_is_absent_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="contact_search")
    out = _ok(normalise("listing_descriptions", listing(property_type="castle")))
    assert out.doc.structured.property_type is None
    assert "field=property_type reason=not_allowed" in caplog.text
    assert "castle" not in caplog.text


def test_s02_ac8_crm_activity_canonical() -> None:
    out = _ok(normalise("crm_activity", crm_event()))
    assert out.doc == _doc(
        doc_id="crm_activity:55102",
        source="crm_activity",
        text=(
            "note_added\nnote: Asked about the garage.\nchannel: phone\n"
            "listing_id: L-0412\naddress: 22 Mill Road"
        ),
        attrs=DocAttrs(agent_id="agt_101", listing_id="L-0412", event_type="note_added"),
        contact_keys=ContactKeys(contact_id="c_10042"),
        structured=StructuredFields(addresses=("22 Mill Road",)),
    )
    assert out.has_free_text


def test_s02_ac8_crm_non_string_scalars_and_no_note() -> None:
    payload = json.dumps({"channel": True, "listing_id": 7, "stage": "touring"})
    out = _ok(normalise("crm_activity", crm_event(payload=payload, event_type="stage_change")))
    assert out.doc.text == "stage_change\nchannel: true\nlisting_id: 7"
    assert out.doc.attrs.listing_id is None
    assert not out.has_free_text


def test_s02_ac1_payload_allow_list() -> None:
    payload = json.dumps(
        {
            "note": "Asked about the garage.",
            "preferences": {"features": ["pool"], "memo": CANARY},
            "internal": {"memo": CANARY},
            "address": {"street": CANARY},
            "stage": CANARY,
        }
    )
    out = _ok(normalise("crm_activity", crm_event(payload=payload)))
    dumped = out.doc.model_dump_json()
    assert CANARY not in dumped
    assert "preferences" not in dumped
    assert out.doc.structured.addresses == ()
    assert out.doc.text == "note_added\nnote: Asked about the garage."


def test_s02_ac1_internal_memo_column_ignored() -> None:
    out = _ok(normalise("showing_notes", showing_note(internal_memo=CANARY)))
    assert CANARY not in out.doc.model_dump_json()


@pytest.mark.parametrize(
    ("source", "row", "reason"),
    [
        ("showing_notes", showing_note(note_id=None), "missing_id"),
        ("open_house_signins", signin(signin_id="   "), "missing_id"),
        ("call_summaries", call_summary(tenant_id="  "), "missing_tenant_id"),
        ("email_log", email(event_date=None), "invalid_event_date"),
        ("open_house_signins", signin(signin_date="  "), "invalid_event_date"),
        ("crm_activity", crm_event(payload='{"note": "trunc'), "malformed_payload"),
        ("crm_activity", crm_event(payload="[1, 2]"), "malformed_payload"),
        ("crm_activity", crm_event(payload=None), "malformed_payload"),
        ("open_house_signins", signin(signin_date="2026-13-45"), "invalid_csv_value"),
        ("open_house_signins", signin(signin_date="three"), "invalid_csv_value"),
        ("open_house_signins", signin(signin_date="20260418"), "invalid_csv_value"),
        ("listing_descriptions", listing(beds=-1), "invalid_structured_value"),
        ("listing_descriptions", listing(beds=13), "invalid_structured_value"),
        ("listing_descriptions", listing(beds=None), "invalid_structured_value"),
        ("call_summaries", call_summary(summary="   \t "), "empty_text"),
        ("showing_notes", showing_note(note="\x07\x08"), "empty_text"),
    ],
)
def test_s02_ac9_reason_codes(source: str, row: dict[str, object], reason: str) -> None:
    out = normalise(source, row)  # type: ignore[arg-type]
    assert isinstance(out, Rejected)
    assert out.reason == reason
    key = {
        "showing_notes": "note_id",
        "open_house_signins": "signin_id",
        "call_summaries": "call_id",
        "email_log": "email_id",
        "crm_activity": "event_id",
        "listing_descriptions": "listing_id",
    }[source]
    expected_id = None if reason == "missing_id" else f"{source}:{str(row[key]).strip()}"
    assert out.doc_id == expected_id


def test_s02_ac9_missing_id() -> None:
    assert normalise("showing_notes", showing_note(note_id=None)) == Rejected("missing_id", None)


def test_s02_ac9_missing_tenant_id() -> None:
    out = normalise("crm_activity", crm_event(tenant_id=None, agent_id=None))
    assert out == Rejected("missing_tenant_id", "crm_activity:55102")


def test_s02_ac9_invalid_event_date() -> None:
    assert normalise("email_log", email(event_date=None)) == Rejected(
        "invalid_event_date", "email_log:7001"
    )


def test_s02_ac9_malformed_payload() -> None:
    out = normalise("crm_activity", crm_event(payload='{"note": "Asked'))
    assert out == Rejected("malformed_payload", "crm_activity:55102")


def test_s02_ac9_invalid_csv_value() -> None:
    out = normalise("open_house_signins", signin(signin_date="2026-13-45"))
    assert out == Rejected("invalid_csv_value", "open_house_signins:S-0001")


def test_s02_ac9_invalid_structured_value() -> None:
    out = normalise("listing_descriptions", listing(beds=-1))
    assert out == Rejected("invalid_structured_value", "listing_descriptions:L-0412")


def test_s02_ac9_empty_text() -> None:
    assert normalise("call_summaries", call_summary(summary="  ")) == Rejected(
        "empty_text", "call_summaries:5501"
    )


def test_s02_ac9_check_order_first_failure_wins() -> None:
    # Missing tenant and agent: the tenant check runs first.
    assert normalise("email_log", email(tenant_id=None, agent_id=None, event_date=None)) == (
        Rejected("missing_tenant_id", "email_log:7001")
    )
    # Missing agent and bad date: the agent check runs first.
    assert normalise("email_log", email(agent_id=None, event_date=None)).reason == (  # type: ignore[union-attr]
        "missing_agent_id"
    )
    # Bad date and malformed payload: the date check runs first.
    out = normalise("crm_activity", crm_event(event_date=None, payload="{"))
    assert out == Rejected("invalid_event_date", "crm_activity:55102")
    # Rejections carry codes, never row text.
    assert "trunc" not in repr(normalise("crm_activity", crm_event(payload='{"trunc')))


@pytest.mark.parametrize("agent_id", [None, "", "   "])
def test_s02_ac10_missing_agent_id(agent_id: str | None) -> None:
    out = normalise("showing_notes", showing_note(agent_id=agent_id))
    assert out == Rejected("missing_agent_id", "showing_notes:84213")
