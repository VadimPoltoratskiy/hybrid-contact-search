"""Timeframe windows, batch windows and seeded date draws. ``today`` is always an argument.

Synth never reads the clock (A.10); bootstrap resolves ``today`` and passes it in.
"""

import calendar
import random
from datetime import UTC, date, datetime, time, timedelta
from typing import Final

TIMEFRAME_PHRASES: Final[tuple[str, ...]] = (
    "last spring",
    "last summer",
    "last year",
    "last month",
)

# Preferred order when a case needs a phrase (Open question 7 of PLAN-SPEC-01).
PHRASE_PREFERENCE: Final[tuple[str, ...]] = (
    "last spring",
    "last year",
    "last summer",
    "last month",
)

_SEASON_START: Final = {"spring": 3, "summer": 6}

BATCH1_GAP_DAYS: Final = 30  # batch-1 updated_at < today - 30 days 00:00Z
BATCH2_DAYS: Final = 7  # batch-2 updated_at in [today - 7 days, today) 00:00Z
SPREAD_DAYS: Final = 3 * 365  # event dates spread over the 3 years before today


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def timeframe_window(phrase: str, today: date) -> tuple[date, date]:
    """Inclusive window of a Contracts "Timeframe phrases" phrase."""
    if phrase == "last year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    if phrase == "last month":
        year, month = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        return date(year, month, 1), _month_end(year, month)
    if phrase in ("last spring", "last summer"):
        start_month = _SEASON_START[phrase.split()[1]]
        for year in (today.year, today.year - 1, today.year - 2):
            start = date(year, start_month, 1)
            end = _month_end(year, start_month + 2)
            if end < today:
                return start, end
    raise ValueError(f"unknown timeframe phrase: {phrase}")


def latest_batch1_event_date(today: date) -> date:
    """The latest event date a batch-1 row can carry (its updated_at must fit the window)."""
    return today - timedelta(days=BATCH1_GAP_DAYS + 1)


def feasible_phrases(today: date) -> tuple[str, ...]:
    """Phrases whose window can hold a batch-1 event date, in preference order."""
    limit = latest_batch1_event_date(today)
    return tuple(p for p in PHRASE_PREFERENCE if timeframe_window(p, today)[0] <= limit)


def batch1_window(today: date) -> tuple[datetime, datetime]:
    """``[start, end)`` of batch-1 updated_at values (start is the 10-year bound)."""
    end = datetime.combine(today - timedelta(days=BATCH1_GAP_DAYS), time(0, 0), tzinfo=UTC)
    start = datetime.combine(today - timedelta(days=10 * 365), time(0, 0), tzinfo=UTC)
    return start, end


def batch2_window(today: date) -> tuple[datetime, datetime]:
    """``[start, end)`` of batch-2 updated_at values."""
    end = datetime.combine(today, time(0, 0), tzinfo=UTC)
    return end - timedelta(days=BATCH2_DAYS), end


def draw_event_date(rng: random.Random, today: date) -> date:
    """An event date in the 3 years before today that still fits batch 1."""
    latest = latest_batch1_event_date(today)
    return latest - timedelta(days=rng.randrange(0, SPREAD_DAYS - BATCH1_GAP_DAYS))


def draw_date_in(rng: random.Random, start: date, end: date) -> date:
    """A date in the inclusive window ``[start, end]``."""
    return start + timedelta(days=rng.randrange(0, (end - start).days + 1))


def draw_batch1_updated_at(rng: random.Random, event: date | None, today: date) -> datetime:
    """A batch-1 updated_at no earlier than the event date (whole seconds)."""
    _, end = batch1_window(today)
    if event is None:
        event = draw_event_date(rng, today)
    start = datetime.combine(event, time(0, 0), tzinfo=UTC)
    span = int(min((end - start).total_seconds(), 20 * 86400))
    return start + timedelta(seconds=rng.randrange(0, span))


def draw_batch2_updated_at(rng: random.Random, today: date) -> datetime:
    start, end = batch2_window(today)
    return start + timedelta(seconds=rng.randrange(0, int((end - start).total_seconds())))


def iso_z(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
