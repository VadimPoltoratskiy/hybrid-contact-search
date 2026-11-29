"""In-process LRU cache of validated parses (DESIGN B2, S04-AC-13, S04-Q13).

Keyed by ``(normalized_query, today)``. Only successful, non-malformed validated parses are
stored; the caller never puts a failure, a timeout or a malformed parse here.
"""

from collections import OrderedDict
from datetime import date
from typing import Final

from contact_search.domain.models import ParsedQuery

PARSE_CACHE_SIZE: Final = 1024


class ParseCache:
    def __init__(self, max_entries: int = PARSE_CACHE_SIZE) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self._max = max_entries
        self._entries: OrderedDict[tuple[str, date], ParsedQuery] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return key in self._entries

    def get(self, normalized: str, today: date) -> ParsedQuery | None:
        key = (normalized, today)
        parsed = self._entries.get(key)
        if parsed is not None:
            self._entries.move_to_end(key)
        return parsed

    def put(self, normalized: str, today: date, parsed: ParsedQuery) -> None:
        key = (normalized, today)
        self._entries[key] = parsed
        self._entries.move_to_end(key)
        while len(self._entries) > self._max:
            self._entries.popitem(last=False)
