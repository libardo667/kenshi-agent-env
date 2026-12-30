"""Whose things are whose, and what Kenshi's law makes of taking them.

Until 2026-12-30 the agent was never told that goods had an owner, that anybody
was wanted, or how long a jail sentence ran. Its transfers also slipped past
Kenshi's own checks, so nobody ever noticed a theft.

The rules are read from the installed game and written down in
game_sources/research/crime_and_ownership. This only explains them; breaking the
law stays a choice like any other.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

from .core.telemetry import (
    Bounty,
    CharacterState,
    InventorySlotItem,
    LawStanding,
    NearbyEntity,
    OpenInventory,
    Owner,
)

LAW_RULES = (
    "Goods marked `taking` belong to somebody else. Taking them is possible, and "
    "whoever receives them is the thief: `into_id` says for whom each chance holds. "
    "Kenshi rolls unnoticed_chance once for every slot they come from. When it "
    "fails the owner calls the guards, that item stays, and every inventory closes. "
    "Passing covers only the taking itself: for some seconds the thief still counts "
    "as stealing, and guards who see them then act on it. "
    "Taken goods stay marked as stolen even if nobody noticed, until they are "
    "handed back to their owner's side.",
    "Selling stolen goods rolls again for every slot, against the buyer, and a "
    "failure ends the trade in the same way. A buyer may also refuse goods that the "
    "law of the town bans.",
    "Against anybody the law protects it is also a crime to attack them, pick "
    "their locks, loot them while they are unconscious, eat from their farms, "
    "carry them off, free their slaves or prisoners, or break out of their jail. "
    "Outlaws are not protected. A crime only costs something if it is noticed. "
    "Nothing counts as a crime while whoever does it still sits in a cell.",
    "Every faction keeps its own bounties. One is forgotten after an hour for "
    "every 25 cats, and never from 10,000 cats up. The higher the bounty, the "
    "longer the jail sentence. Serving all of it opens the cell and settles the "
    "bounty.",
)

NOT_REPORTED = (
    "This version of the mod does not say who is wanted or whose goods are whose. "
    "Goods without a mark are unknown here, not innocent."
)

SHORT_NAME = 60


def told_chance(chance: float) -> str:
    """A chance in percent, never rounded into a certainty that it is not."""

    if 0.0 < chance < 0.01:
        return "less than 1%"
    if 0.99 < chance < 1.0:
        return "over 99%"
    return f"{chance:.0%}"


def taking_told(
    item: InventorySlotItem, *, source: OpenInventory, destination: OpenInventory
) -> str:
    """What taking this item into that inventory means, or nothing."""

    taking = next(
        (risk for risk in item.taking if risk.into_id == destination.owner_id), None
    )
    if taking is None:
        return ""
    chance = told_chance(taking.unnoticed_chance)
    if taking.crime is not None:
        return (
            f" That is {taking.crime.replace('_', ' ')} from "
            f"{source.owner_name[:SHORT_NAME]!r}, with a {chance} chance for each slot "
            "that the taking itself goes unnoticed."
        )
    if taking.unnoticed_chance < 1.0:
        return (
            " It is somebody else's, but taking it is no crime. There is a "
            f"{chance} chance for each slot that they do not notice."
        )
    return " It is somebody else's, but taking it is no crime and nobody would notice."


def stolen_told(item: InventorySlotItem) -> str:
    """Whom a stolen item was taken from, or nothing."""

    if item.stolen is not True:
        return ""
    whom = item.stolen_from or item.stolen_from_faction
    if not whom:
        return " It is stolen."
    side = (
        f" of {item.stolen_from_faction[:SHORT_NAME]}"
        if item.stolen_from and item.stolen_from_faction
        else ""
    )
    return f" It was stolen from {whom[:SHORT_NAME]!r}{side}."


def selling_told(item: InventorySlotItem, *, destination: OpenInventory) -> str:
    """What selling this item to that buyer risks, or nothing."""

    selling = next(
        (risk for risk in item.selling if risk.into_id == destination.owner_id), None
    )
    if selling is None:
        return ""
    risks = ""
    if selling.unnoticed_chance < 1.0:
        risks += (
            f" There is a {told_chance(selling.unnoticed_chance)} chance for each "
            "slot that the buyer does not notice."
        )
    if selling.refused_as_illegal:
        risks += " It is banned here: this buyer refuses it and ends the trade."
    return risks


def owner_told(owner: Owner | None) -> str:
    """Whose a thing is, where an order on it is chosen, or nothing."""

    if owner is None:
        return ""
    if owner.player_owned:
        return " It belongs to the squad."
    law = ", and the law protects them" if owner.protected_by_law else ""
    return f" It belongs to {owner.faction[:SHORT_NAME]}{law}."


def person_told(person: NearbyEntity) -> str:
    """What the law has to say about somebody, where they can be chosen."""

    told = ""
    if person.protected_by_law is True:
        told += " The law protects their faction."
    if person.law is None:
        return told
    if person.law.bounties:
        highest = max(person.law.bounties, key=lambda bounty: bounty.amount)
        wanted_by = (highest.faction or "somebody")[:SHORT_NAME]
        told += f" Wanted by {wanted_by} for {highest.amount} cats."
    if person.law.slavery is not None and person.law.slavery.state != "former":
        told += f" A slave of {(person.law.slavery.faction or 'somebody')[:SHORT_NAME]}."
    return told


def _is_blameless(law: LawStanding) -> bool:
    return not (
        law.bounties or law.crime or law.jail or law.slavery or law.escaped_prisoner
    )


def _bounty_digest(bounty: Bounty) -> dict[str, Any]:
    return {
        "faction": bounty.faction,
        "cats": bounty.amount,
        "for": list(bounty.crimes),
        "forgotten_in_hours": (
            "never" if bounty.hours_left is None else round(bounty.hours_left, 1)
        ),
    }


def standing_digest(member: CharacterState) -> dict[str, Any]:
    """How one person stands with the law, and what they carry that is not theirs."""

    law = member.law
    entry: dict[str, Any] = {"id": member.id, "name": member.name}
    if law is None:
        entry["record"] = "unknown"
    elif _is_blameless(law):
        entry["record"] = "clean"
    else:
        entry["record"] = {
            "wanted": [_bounty_digest(bounty) for bounty in law.bounties],
            "crime_right_now": (
                None if law.crime is None else law.crime.model_dump(mode="json")
            ),
            "jail": (
                None
                if law.jail is None
                else {
                    "of": law.jail.faction,
                    "hours_left": (
                        "no sentence with an end"
                        if law.jail.hours_left is None
                        else round(law.jail.hours_left, 1)
                    ),
                    "free_to_go": law.jail.free_to_go,
                }
            ),
            "slavery": (
                None if law.slavery is None else law.slavery.model_dump(mode="json")
            ),
            "escaped_prisoner": law.escaped_prisoner,
        }
    # A thief's loot can fill every slot with the same thing, so it is counted.
    stolen: Counter[tuple[str, str, str]] = Counter()
    banned: Counter[str] = Counter()
    for item in member.inventory:
        quantity = item.quantity if item.item_quantity is None else item.item_quantity
        if item.stolen is True:
            stolen[item.name, item.stolen_from, item.stolen_from_faction] += quantity
        if item.illegal_here is True:
            banned[item.name] += quantity
    if stolen:
        entry["carries_stolen"] = [
            {"item": name, "quantity": quantity, "from": person, "faction": faction}
            for (name, person, faction), quantity in stolen.items()
        ]
    if banned:
        entry["carries_banned_here"] = [
            {"item": name, "quantity": quantity} for name, quantity in banned.items()
        ]
    return entry


def roster_law_digest(roster: Sequence[CharacterState]) -> dict[str, Any]:
    """The law as the squad has to live with it."""

    if not roster:
        return {}
    rules = list(LAW_RULES)
    if any(member.law is None for member in roster):
        rules.append(NOT_REPORTED)
    return {
        "rules": rules,
        "members": [standing_digest(member) for member in roster],
    }


def law_state(member: CharacterState) -> object:
    """What about somebody's standing changes what they can do next.

    Hours run down by themselves and are left out.
    """

    law = member.law
    if law is None:
        return None
    return [
        sorted((bounty.faction or "", bounty.amount) for bounty in law.bounties),
        None if law.jail is None else law.jail.free_to_go,
        None if law.slavery is None else law.slavery.state,
        law.escaped_prisoner,
    ]


def law_changes(before: CharacterState, after: CharacterState) -> list[str]:
    """What one person did or suffered, as far as the law is concerned."""

    if before.law is None or after.law is None:
        return []
    old, new, name = before.law, after.law, after.name
    told: list[str] = []

    if new.crime is not None and (
        old.crime is None
        or (old.crime.what, old.crime.against) != (new.crime.what, new.crime.against)
    ):
        victim = new.crime.against or new.crime.against_faction or "somebody"
        told.append(f"{name} committed {new.crime.what.replace('_', ' ')} against {victim}")

    owed_before = {bounty.faction: bounty.amount for bounty in old.bounties}
    owed_after = {bounty.faction: bounty.amount for bounty in new.bounties}
    for faction in sorted(owed_before.keys() | owed_after.keys(), key=str):
        was, now = owed_before.get(faction, 0), owed_after.get(faction, 0)
        if was != now:
            told.append(f"{name}'s bounty with {faction or 'somebody'}: {was} -> {now} cats")

    if old.jail is None and new.jail is not None:
        told.append(f"{name} was locked up by {new.jail.faction or 'somebody'}")
    elif old.jail is not None and new.jail is None:
        told.append(f"{name} is out of the cell")
    elif old.jail is not None and new.jail is not None:
        if new.jail.free_to_go and not old.jail.free_to_go:
            served = "" if new.jail.hours_left is None else "has served the sentence and "
            told.append(f"{name} {served}is free to go")

    was_slave = old.slavery.state if old.slavery is not None else None
    is_slave = new.slavery.state if new.slavery is not None else None
    if was_slave != is_slave:
        told.append(f"{name} slavery: {was_slave!r} -> {is_slave!r}")
    if new.escaped_prisoner and not old.escaped_prisoner:
        told.append(f"{name} is now an escaped prisoner")
    return told


def leave_out_what_is_plain(telemetry: dict[str, Any]) -> None:
    """Shorten the planner's copy of the facts that ``roster_law`` explains.

    Most goods are nobody else's and most people are not wanted, and saying so
    for each of them would crowd out the few that matter.
    """

    for character in telemetry.get("roster") or ():
        character.pop("law", None)
        for item in character.get("inventory") or ():
            _drop_plain_item_facts(item)
            # `carries_stolen` says from whom, once for all of them.
            item.pop("stolen_from", None)
            item.pop("stolen_from_faction", None)
    ui = telemetry.get("ui") or {}
    for inventory in ui.get("open_inventories") or ():
        for section in inventory.get("sections") or ():
            for item in section.get("items") or ():
                _drop_plain_item_facts(item)
    for person in telemetry.get("nearby_entities") or ():
        law = person.get("law")
        if law is not None and not any(law.values()):
            person["law"] = "clean"


def _drop_plain_item_facts(item: dict[str, Any]) -> None:
    for key in (
        "stolen", "stolen_from", "stolen_from_faction", "illegal_here", "taking", "selling"
    ):
        if key in item and not item[key]:
            del item[key]
