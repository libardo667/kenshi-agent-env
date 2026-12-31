"""What changed for one member of the squad between two looks at the game.

Everybody is told about in the same way, by name, and only ever compared with
themselves. In a live run of 2026-12-30 only whoever was selected counted: Ruka
bandaged Zill for half a minute while the agent was told three times that nothing
had changed, and it called the treatment off. After a change of selection the
report compared two different people, and somebody who stood still had "moved
2157 world units".
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import dist

from .core.telemetry import CharacterState, TaskCollection
from .law import law_changes
from .nutrition import nutrition_reserve_change, nutrition_status
from .wounds import body_changes

KINDS_NAMED = 6


@dataclass(frozen=True, slots=True)
class TelemetryChange:
    """One observed telemetry delta and whether it can count as progress.

    Actor displacement, the pause/speed transitions a monitored option performs
    to do its own work, and what time does to a body are *mechanical*: they come
    whether or not the world became any different to decide in. Treating them
    as change is what let live run `live-trade-surface-20260729-r1` report five
    blind directional hops as five successful world changes while the choice
    set never moved.

    The producer declares this, rather than a consumer re-deriving it by
    parsing the rendered label, so the two cannot drift apart.
    """

    label: str
    decision_relevant: bool = True


def moved(before: CharacterState | None, after: CharacterState | None) -> float | None:
    """How far somebody got, when both ends are known."""

    if before is None or after is None or before.position is None or after.position is None:
        return None
    return dist(
        (before.position.x, before.position.y, before.position.z),
        (after.position.x, after.position.y, after.position.z),
    )


def member_changes(before: CharacterState, after: CharacterState) -> list[TelemetryChange]:
    """Everything that changed for this person, apart from which building they are in."""

    name = after.name
    told: list[TelemetryChange] = []
    for what, old, new in (
        ("platoon", before.platoon_id, after.platoon_id),
        ("current goal", before.current_goal, after.current_goal),
        ("in combat", before.in_combat, after.in_combat),
        ("indoors", before.indoors, after.indoors),
        ("food items", before.food_items, after.food_items),
    ):
        if old != new:
            told.append(TelemetryChange(f"{name} {what}: {old!r} -> {new!r}"))
    if (before.carried, after.carried) == (False, True):
        told.append(TelemetryChange(f"{name} was picked up and is being carried"))
    elif (before.carried, after.carried) == (True, False):
        told.append(TelemetryChange(f"{name} is no longer being carried"))
    elif before.conscious is True and after.conscious is True and not after.carried:
        if (before.can_act, after.can_act) == (True, False):
            told.append(TelemetryChange(f"{name} is awake but lies limp or plays dead"))
        elif (before.can_act, after.can_act) == (False, True):
            told.append(TelemetryChange(f"{name} can act again"))
    # An older mod says nothing about loads, and nothing about `carried` either.
    if after.carried is not None and before.carrying_id != after.carrying_id:
        told.append(
            TelemetryChange(
                f"{name} no longer carries anybody"
                if after.carrying_id is None
                else f"{name} carries somebody now"
            )
        )
    told += [TelemetryChange(label) for label in _work_changes(before, after)]
    told += [TelemetryChange(label) for label in _inventory_changes(before, after)]
    told += [
        TelemetryChange(change.label, decision_relevant=not change.comes_with_time)
        for change in body_changes(before, after)
    ]
    reserve = nutrition_reserve_change(before.hunger, after.hunger)
    if reserve is not None:
        told.append(
            TelemetryChange(
                f"{name} {reserve}",
                # Everybody gets hungrier whatever is done, until it starts to matter.
                decision_relevant=(after.hunger or 0.0) > (before.hunger or 0.0)
                or nutrition_status(before.hunger) is not nutrition_status(after.hunger),
            )
        )
    told += [TelemetryChange(label) for label in law_changes(before, after)]
    distance = moved(before, after)
    if distance is not None and distance >= 0.5:
        told.append(
            TelemetryChange(
                f"{name} moved {distance:.2f} world units", decision_relevant=False
            )
        )
    return told


def _tasks(channel: TaskCollection) -> list[str]:
    return [entry.description or entry.task_name or "something" for entry in channel.items]


def _work_changes(before: CharacterState, after: CharacterState) -> list[str]:
    old, new = before.work, after.work
    if old == new:
        return []
    if old is None or new is None:
        return [f"{after.name} work state changed"]
    told = []
    for what, was, now in (
        ("orders", _tasks(old.ordinary_orders), _tasks(new.ordinary_orders)),
        (
            "jobs",
            _tasks(old.jobs) + _tasks(old.permanent_jobs),
            _tasks(new.jobs) + _tasks(new.permanent_jobs),
        ),
    ):
        if was != now:
            told.append(f"{after.name} {what}: {was!r} -> {now!r}")
    # The current goal already tells what an activity by itself would.
    if not told and before.current_goal == after.current_goal:
        told.append(f"{after.name} work state changed")
    return told


def _inventory_changes(before: CharacterState, after: CharacterState) -> list[str]:
    def rows(member: CharacterState) -> list[tuple[object, ...]]:
        return [
            (item.name, item.quantity, item.section, item.equipped, item.stolen)
            for item in member.inventory
        ]

    if rows(before) == rows(after):
        return []
    if before.inventory_complete is False or after.inventory_complete is False:
        return [f"{after.name} inventory changed, and the list of it is not complete"]
    had: Counter[str] = Counter()
    has: Counter[str] = Counter()
    for count, member in ((had, before), (has, after)):
        for item in member.inventory:
            count[item.name] += item.quantity
    gained, lost = has - had, had - has
    kinds = [f"+{many} {what}" for what, many in sorted(gained.items())]
    kinds += [f"-{many} {what}" for what, many in sorted(lost.items())]
    if not kinds:
        return [f"{after.name} has the same goods, worn, stored or stacked differently"]
    more = len(kinds) - KINDS_NAMED
    rest = f" and {more} other kinds" if more > 0 else ""
    return [f"{after.name} inventory: {', '.join(kinds[:KINDS_NAMED])}{rest}"]
