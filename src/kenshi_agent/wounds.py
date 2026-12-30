"""What Kenshi's wound numbers mean for the person who has them.

On 2026-12-30 an agent let two unconscious people "recover" while the third
stood by with an untreated stomach wound. Nothing it was shown said that such a
wound keeps getting worse, or that stun counts against health, and all three
ended up on the ground.

The rules are read from the installed game and written down in
game_sources/research/wounds. This only explains them; it forbids nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .core.telemetry import BodyPartState, CharacterState

UNBANDAGED_SHARE_THAT_WORSENS = 0.2
"""Up to this share of a part's health, Kenshi leaves an open wound as it is."""

WOUND_RULES = (
    "Only the bandaged part of a wound heals. A part with more than "
    f"{UNBANDAGED_SHARE_THAT_WORSENS:.0%} of its health unbandaged keeps losing "
    "health while the world runs, except in a bed. First aid bandages it.",
    "Stun damage counts against health and wears off. Somebody passes out when a "
    "vital part's health minus stun falls below their knockout point, and wakes "
    "once every vital part is back above 0 and the knockout time has run out.",
    "Somebody dies when a vital part falls as far below 0 as its maximum is above.",
)


def health_left(part: BodyPartState) -> float | None:
    """Health as Kenshi counts it for standing or falling."""

    if part.current_hp is None:
        return None
    return part.current_hp - (part.stun_damage or 0.0) + (part.splinted_hp or 0.0)


def unbandaged(part: BodyPartState) -> float | None:
    """How much of this part's damage nobody has bandaged."""

    if part.current_hp is None or part.max_hp is None or part.bandaged_hp is None:
        return None
    return max(0.0, part.max_hp - part.current_hp - part.bandaged_hp)


def is_open_wound(part: BodyPartState) -> bool:
    """Whether this part gets worse by itself until it is bandaged."""

    open_damage = unbandaged(part)
    return (
        open_damage is not None
        and part.max_hp is not None
        and part.max_hp > 0
        and part.robotic is not True
        and part.missing is not True
        and open_damage > part.max_hp * UNBANDAGED_SHARE_THAT_WORSENS
    )


def worsening_wounds(member: CharacterState) -> list[BodyPartState]:
    """The parts losing health right now, the lowest first."""

    if member.alive is False or member.in_bed is True:
        return []
    return sorted(
        (part for part in member.body_parts if is_open_wound(part)),
        key=lambda part: health_left(part) or 0.0,
    )


def _is_hurt(part: BodyPartState) -> bool:
    return (
        part.missing is True
        or (part.current_hp is not None and part.max_hp is not None
            and part.current_hp < part.max_hp)
        or any(
            value is not None and value > 0
            for value in (
                part.stun_damage,
                part.cut_damage,
                part.wear_damage,
                part.bleeding_rate,
            )
        )
    )


def _state(part: BodyPartState, *, in_bed: bool) -> str:
    if part.missing is True:
        return "missing"
    if part.robotic is True:
        return "robotic"
    if part.bandaged_hp is None:
        return "unknown"
    if is_open_wound(part):
        return "needs bandaging" if in_bed else "getting worse until bandaged"
    if part.bandaged_hp > 0:
        return "bandaged and healing"
    return "slight"


def wound_digest(member: CharacterState) -> list[dict[str, Any]]:
    """Every hurt part, with what is happening to it."""

    return [
        {
            "name": part.name,
            "state": _state(part, in_bed=member.in_bed is True),
            "vital": part.vital,
            "health_after_stun": _rounded(health_left(part)),
            "current_hp": _rounded(part.current_hp),
            "max_hp": _rounded(part.max_hp),
            "stun_damage": _rounded(part.stun_damage),
            "unbandaged_hp": _rounded(unbandaged(part)),
            "cut_damage": _rounded(part.cut_damage),
            "wear_damage": _rounded(part.wear_damage),
            "bleeding_rate": part.bleeding_rate,
            "missing": part.missing,
        }
        for part in member.body_parts
        if _is_hurt(part)
    ]


def _knocked_out_by(member: CharacterState) -> list[str]:
    reasons = []
    if member.knockout_seconds:
        reasons.append(f"out for {member.knockout_seconds:.0f} more game seconds")
    for part in member.body_parts:
        left = health_left(part)
        if part.vital is True and left is not None and left < 0:
            reasons.append(f"{part.name} at {left:.0f}, has to get back to 0")
    if member.blood is not None and member.blood < 0:
        reasons.append(f"blood at {member.blood:.0f}, has to get back to 0")
    return reasons


def _closest_to_falling(member: CharacterState) -> dict[str, Any] | None:
    if member.knockout_point is None:
        return None
    margins = [
        (left - member.knockout_point, part.name)
        for part in member.body_parts
        if part.vital is True and (left := health_left(part)) is not None
    ]
    if not margins:
        return None
    margin, name = min(margins)
    return {"part": name, "points_before_passing_out": _rounded(margin)}


def roster_wound_digest(roster: Sequence[CharacterState]) -> dict[str, Any]:
    """Who is hurt, what is getting worse, and why somebody is out."""

    if not roster:
        return {}
    members = []
    for member in roster:
        entry: dict[str, Any] = {
            "id": member.id,
            "name": member.name,
            "in_bed": member.in_bed,
            "getting_worse": [part.name for part in worsening_wounds(member)],
            "wounds": wound_digest(member),
        }
        if member.conscious is False and member.alive is not False:
            entry["knocked_out_by"] = _knocked_out_by(member)
        elif member.conscious is True:
            entry["closest_to_passing_out"] = _closest_to_falling(member)
        members.append(entry)
    return {"rules": list(WOUND_RULES), "members": members}


def open_wounds_told(members: Sequence[CharacterState]) -> str:
    """One sentence naming everybody whose wounds are getting worse, or nothing."""

    told = []
    for member in members:
        parts = [
            f"{part.name} {part.current_hp:.0f}/{part.max_hp:.0f}"
            for part in worsening_wounds(member)
        ]
        if parts:
            told.append(f"{member.name} ({', '.join(parts)})")
    if not told:
        return ""
    return f" Getting worse until bandaged: {'; '.join(told)}."


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)
