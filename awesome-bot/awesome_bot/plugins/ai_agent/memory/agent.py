"""Scoped retrieval and versioned writes owned by the memory specialist."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import date

    from nonebot.adapters.onebot.v11 import MessageEvent

    from .muse_life import LifeEvent, LifeEventSearch, MuseLifeClient, StoredLifeEvent

_ORDER = {"planned": 0, "ongoing": 1, "done": 2, "cancelled": 2}
_CONFLICT = 409
_MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class LifeLookup:
    query: str = ""
    on_date: date | None = None
    event_id: str | None = None


async def recall_chat(
    query: str,
    event: MessageEvent,
    *,
    search: Callable[[str, MessageEvent], Awaitable[str]],
) -> str:
    """Keep existing database scope and profile ownership intact."""
    return await search(query, event)


async def persist_group_aliases(
    self_id: int, group_id: int, facts: Sequence[object]
) -> None:
    """Keep group-derived nickname writes behind the memory specialist."""
    from awesome_bot.plugins.db_storage.mysql.group_profiles import (
        GroupAliasEvidence,
        save_group_aliases,
    )

    await save_group_aliases(
        self_id,
        group_id,
        [
            GroupAliasEvidence(
                int(fact.user_id),
                str(fact.alias),
                tuple(fact.message_ids),
            )
            for fact in facts
        ],
    )


async def recall_life_events(
    muse: MuseLifeClient,
    persona_id: str,
    lookup: LifeLookup,
    *,
    trusted: bool,
) -> LifeEventSearch:
    result = await muse.search_events(
        persona_id,
        query=lookup.query,
        on_date=lookup.on_date,
        event_id=lookup.event_id,
        limit=5 if trusted else 20,
    )
    if trusted:
        return result
    return result.model_copy(
        update={
            "events": [
                event for event in result.events if event.visibility == "public"
            ][:5]
        }
    )


def _request_id(event_id: str, event: LifeEvent) -> str:
    payload = event.model_dump_json()
    digest = hashlib.sha256(payload.encode()).hexdigest()[:24]
    return f"{event_id}:{event.state}:{digest}"


async def persist_life_event(
    muse: MuseLifeClient,
    persona_id: str,
    event_id: str,
    event: LifeEvent,
) -> StoredLifeEvent:
    """Apply an event state once; retry a version race without downgrading."""
    for attempt in range(_MAX_ATTEMPTS):
        existing = await muse.search_events(persona_id, event_id=event_id, limit=1)
        previous = next(
            (item for item in existing.events if item.event_id == event_id), None
        )
        if previous is not None:
            current = previous.model_dump(exclude={"event_id", "revision"})
            if current == event.model_dump():
                return previous
            if previous.state in {"done", "cancelled"} or (
                _ORDER[previous.state] > _ORDER[event.state]
            ):
                return previous
        try:
            result = await muse.put_event(
                persona_id,
                event_id,
                event,
                request_id=_request_id(event_id, event),
                expected_revision=previous.revision if previous else 0,
            )
        except httpx.HTTPStatusError as error:
            if error.response.status_code != _CONFLICT or attempt == _MAX_ATTEMPTS - 1:
                raise
            continue
        return result.event
    raise RuntimeError("人物事件版本冲突无法恢复")
