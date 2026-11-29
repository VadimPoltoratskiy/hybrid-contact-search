"""Synth ground truth: the only oracle for relevance and ownership (SPEC-05 provenance table).

Read from synth **output files** only (ARCH-07b forbids importing synth): ``contacts.jsonl``
and the six warehouse Parquet tables, of which only the key, ``tenant_id`` and ``agent_id``
columns are read. Never replaced by what the store or a response says.

Chunk visibility follows the source row owner only (SPEC-05 Decisions, "Cross-spec"): linking a
chunk to a contact never widens it. An unknown id is never visible.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pyarrow.parquet as pq

from contact_search.domain.models import AuthContext

CONTACTS_FILE: Final = "contacts.jsonl"
WAREHOUSE_DIR: Final = "warehouse"

# Copied from SPEC-01 Contracts: source -> row key column. doc_id = f"{source}:{key}".
SOURCE_KEYS: Final[tuple[tuple[str, str], ...]] = (
    ("showing_notes", "note_id"),
    ("call_summaries", "call_id"),
    ("email_log", "email_id"),
    ("open_house_signins", "signin_id"),
    ("listing_descriptions", "listing_id"),
    ("crm_activity", "event_id"),
)


class GroundTruthMissing(Exception):
    """A synth output file is missing or malformed. Names the file, never content."""

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason
        super().__init__(f"{name} {reason}")


def doc_id_of(chunk_id: str) -> str | None:
    """``<source>:<key>`` of ``<source>:<key>:<ordinal>``; ``None`` when not chunk-shaped."""
    doc_id, sep, ordinal = chunk_id.rpartition(":")
    if not sep or not doc_id or not ordinal.isdigit():
        return None
    return doc_id


@dataclass(frozen=True)
class GroundTruth:
    contacts: Mapping[str, tuple[str, frozenset[str]]]  # contact_id -> (tenant, agent_ids)
    docs: Mapping[str, tuple[str, str | None]]  # doc_id -> (tenant, agent_id)

    def tenants(self) -> set[str]:
        return {tenant for tenant, _ in self.contacts.values()} | {
            tenant for tenant, _ in self.docs.values()
        }

    def contact_tenant(self, contact_id: str) -> str | None:
        owner = self.contacts.get(contact_id)
        return None if owner is None else owner[0]

    def contact_visible(self, contact_id: str, auth: AuthContext) -> bool:
        owner = self.contacts.get(contact_id)
        if owner is None:
            return False
        tenant, agents = owner
        return tenant == auth.tenant_id and bool(agents & set(auth.visible_agent_ids))

    def doc_owned(self, doc_id: str, auth: AuthContext) -> bool:
        owner = self.docs.get(doc_id)
        if owner is None:
            return False
        tenant, agent = owner
        return tenant == auth.tenant_id and agent is not None and agent in auth.visible_agent_ids

    def chunk_visible(self, chunk_id: str, auth: AuthContext) -> bool:
        doc_id = doc_id_of(chunk_id)
        return doc_id is not None and self.doc_owned(doc_id, auth)

    def visible_contacts(self, auth: AuthContext) -> list[str]:
        return sorted(cid for cid in self.contacts if self.contact_visible(cid, auth))

    def out_of_scope_chunk_ids(
        self, auth: AuthContext, manifest: Mapping[str, Any], limit: int = 3
    ) -> list[str]:
        """First chunk ids of docs ``auth`` does not own, for the cross-scope explain probe.

        Corrupt rows are skipped (they were never ingested). Manifest ``adversarial_rows`` come
        first, then every other doc in sorted ``doc_id`` order.
        """
        corrupt = {str(r.get("doc_id")) for r in manifest.get("corrupt_rows", ())}
        adversarial = sorted(
            {str(r.get("doc_id")) for r in manifest.get("adversarial_rows", ())} & set(self.docs)
        )
        rest = sorted(set(self.docs) - set(adversarial))
        chosen: list[str] = []
        for doc_id in [*adversarial, *rest]:
            if doc_id in corrupt or self.doc_owned(doc_id, auth):
                continue
            chosen.append(f"{doc_id}:0")
            if len(chosen) == limit:
                break
        return chosen


def _load_contacts(path: Path) -> dict[str, tuple[str, frozenset[str]]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise GroundTruthMissing(CONTACTS_FILE, "missing") from None
    except (OSError, UnicodeDecodeError):
        raise GroundTruthMissing(CONTACTS_FILE, "unreadable") from None
    contacts: dict[str, tuple[str, frozenset[str]]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
            contact_id, tenant = doc["contact_id"], doc["tenant_id"]
            agents = frozenset(str(a) for a in doc["agent_ids"])
        except (json.JSONDecodeError, KeyError, TypeError):
            raise GroundTruthMissing(CONTACTS_FILE, "malformed") from None
        contacts[str(contact_id)] = (str(tenant), agents)
    return contacts


def _load_docs(warehouse: Path) -> dict[str, tuple[str, str | None]]:
    docs: dict[str, tuple[str, str | None]] = {}
    for source, key in SOURCE_KEYS:
        name = f"{WAREHOUSE_DIR}/{source}.parquet"
        path = warehouse / f"{source}.parquet"
        if not path.is_file():
            raise GroundTruthMissing(name, "missing")
        try:
            table = pq.read_table(path, columns=[key, "tenant_id", "agent_id"])
        except Exception:  # pyarrow raises several error types; content is never shown
            raise GroundTruthMissing(name, "malformed") from None
        columns = table.to_pydict()
        for row_key, tenant, agent in zip(
            columns[key], columns["tenant_id"], columns["agent_id"], strict=True
        ):
            docs[f"{source}:{row_key}"] = (str(tenant), None if agent is None else str(agent))
    return docs


def load_ground_truth(data_dir: Path) -> GroundTruth:
    return GroundTruth(
        contacts=_load_contacts(data_dir / CONTACTS_FILE),
        docs=_load_docs(data_dir / WAREHOUSE_DIR),
    )
