"""S00-AC-8: exactly seven async ports; SearchStore requires a SecurityScope (SEC-P2)."""

import collections.abc
import inspect
import re
import typing
from pathlib import Path
from typing import Protocol

from contact_search import ports
from contact_search.domain.models import ChunkDocument, GeoMatch, SecurityScope

SRC = Path(__file__).resolve().parents[3] / "src/contact_search"
PORT_NAMES = {
    "ChatModel",
    "Embedder",
    "Geocoder",
    "IngestStore",
    "ContactDirectory",
    "SearchStore",
    "SearchLog",
}
FOREIGN = ("pymongo", "bson", "langchain", "openai", "fastapi", "starlette")


def _protocols() -> dict[str, type]:
    return {
        name: obj
        for name, obj in vars(ports).items()
        if isinstance(obj, type)
        and obj.__module__ == ports.__name__
        and Protocol in getattr(obj, "__mro__", ())
    }


def _methods(cls: type) -> dict[str, typing.Any]:
    return {
        name: fn
        for name, fn in vars(cls).items()
        if inspect.isfunction(fn) and not name.startswith("_")
    }


def test_s00_ac8_exactly_seven_ports() -> None:
    assert set(_protocols()) == PORT_NAMES


def test_s00_ac8_methods_are_async() -> None:
    for cls_name, cls in _protocols().items():
        methods = _methods(cls)
        assert methods, cls_name
        for name, fn in methods.items():
            if (cls_name, name) == ("IngestStore", "iter_chunks"):
                hint = typing.get_type_hints(fn)["return"]
                assert typing.get_origin(hint) is collections.abc.AsyncIterator
                assert typing.get_args(hint) == (ChunkDocument,)
                continue
            assert inspect.iscoroutinefunction(fn), f"{cls_name}.{name}"


def test_s00_ac8_search_store_requires_scope() -> None:
    methods = _methods(ports.SearchStore)
    assert set(methods) == {
        "lexical_search",
        "vector_search",
        "hydrate_contacts",
        "fetch_chunks",
        "chunks_at_place",
    }
    for name, fn in methods.items():
        params = list(inspect.signature(fn).parameters.values())
        scope = inspect.signature(fn).parameters.get("scope")
        assert scope is not None, name
        assert scope.default is inspect.Parameter.empty, name
        assert typing.get_type_hints(fn)["scope"] is SecurityScope, name
        assert params[1].name == "scope", name


def _walk_types(hint: object) -> typing.Iterator[object]:
    yield hint
    for arg in typing.get_args(hint):
        yield from _walk_types(arg)


def test_s00_ac8_ports_speak_domain_types() -> None:
    for cls_name, cls in _protocols().items():
        hints_sources = [typing.get_type_hints(cls)]
        hints_sources += [typing.get_type_hints(fn) for fn in _methods(cls).values()]
        for hints in hints_sources:
            for hint in hints.values():
                for t in _walk_types(hint):
                    module = getattr(t, "__module__", "") or ""
                    assert not module.startswith(FOREIGN), f"{cls_name}: {t!r}"


def test_s00_ac8_sec_p2_scope_never_optional() -> None:
    pattern = re.compile(
        r"scope: *(SecurityScope *\| *None|Optional\[SecurityScope\])|scope: *SecurityScope *= *"
    )
    hits = [
        f"{path}:{i}"
        for path in SRC.rglob("*.py")
        for i, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []


def test_s02_ac37_geocoder_port_declares_find_places() -> None:
    fn = vars(ports.Geocoder)["find_places"]
    assert inspect.iscoroutinefunction(fn)
    assert list(inspect.signature(fn).parameters) == ["self", "text"]
    hints = typing.get_type_hints(fn)
    assert hints["text"] is str
    assert hints["return"] == list[GeoMatch]
