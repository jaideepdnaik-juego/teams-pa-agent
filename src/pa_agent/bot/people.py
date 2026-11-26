"""Finding the Teams user a message refers to ("@Ravi", "Ravi", "me")."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from microsoft_teams.api import Account

from ..db import repo

log = logging.getLogger(__name__)

# Looks up a conversation member by Bot Framework id (29:...) and returns an account with aad_object_id.
# In the bot: ctx.api.conversations.members(conversation_id).get(member_id)
MemberLookup = Callable[[str], Awaitable[Account | None]]


async def enrich_mentions(accounts: list[Account], lookup: MemberLookup | None) -> list[Account]:
    """Fill in missing Entra ids (Teams often leaves them out of mentions) and remember the people."""
    out: list[Account] = []
    for acc in accounts:
        if not acc.aad_object_id:
            known = repo.get_person_by_teams_id(acc.id)
            if known:
                acc = acc.model_copy(update={"aad_object_id": known.aad_id})
            elif lookup is not None:
                try:
                    member = await lookup(acc.id)
                except Exception:
                    log.warning("Member lookup for %s failed", acc.id, exc_info=True)
                    member = None
                if member is not None and member.aad_object_id:
                    acc = acc.model_copy(update={"aad_object_id": member.aad_object_id, "name": acc.name or member.name})
        if acc.aad_object_id:
            repo.upsert_person(acc.aad_object_id, acc.name or "", teams_id=acc.id)
        out.append(acc)
    return out


@dataclass(frozen=True)
class PersonRef:
    aad_id: str
    name: str


def resolve_person(who: str, speaker: Account, mentioned: list[Account]) -> PersonRef | str:
    """Resolve "me" / an @mention / a known name. Returns a PersonRef, or an error message for the user."""
    name = " ".join(who.strip().lstrip("@").split())
    needle = name.lower()
    if needle in {"me", "myself"}:
        if not speaker.aad_object_id:
            return "I couldn't tell who you are. Try again from Teams."
        return PersonRef(speaker.aad_object_id, speaker.name or "")

    for acc in mentioned:
        acc_name = (acc.name or "").lower()
        if needle and (needle == acc_name or needle in acc_name or acc_name in needle):
            if not acc.aad_object_id:
                return f"I couldn't look up {acc.name}'s Teams account. Ask them to send me **hi** once, then try again."
            return PersonRef(acc.aad_object_id, acc.name or name)

    people = repo.find_people_by_name(needle) if needle else []
    exact = [p for p in people if p.name.lower() == needle]
    if len(exact) == 1:
        people = exact
    if len(people) == 1:
        return PersonRef(people[0].aad_id, people[0].name)
    if len(people) > 1:
        names = ", ".join(sorted(p.name for p in people))
        return f"I know several people matching \"{name}\" ({names}). @mention the right one."
    return f"I don't know \"{name}\" yet. @mention them so I can find them."
