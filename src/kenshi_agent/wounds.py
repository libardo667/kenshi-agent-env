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
from .nutrition import NutritionStatus, nutrition_status

UNTREATED_SHARE_THAT_WORSENS = 0.2
"""Up to this share of a part's health, Kenshi leaves an open wound as it is."""

WOUND_RULES = (
    "Only the treated part of a wound heals. A part with more than "
    f"{UNTREATED_SHARE_THAT_WORSENS:.0%} of its health untreated keeps losing "
    "health while the world runs, except in a bed. First aid treats flesh, and "
    "robotic parts need robotic repair.",
    "Stun damage counts against health and wears off. Somebody passes out when a "
    "vital part's health minus stun falls below their knockout point, when their "
    "blood falls below 0, or from starvation. They wake once the knockout time has "
    "run out and whatever put them down is over: knocked out by a wound, every "
    "vital part has to be back above 0.",
    "Somebody dies when a vital part, or their blood, falls as far below 0 as its "
    "maximum is above, or when they starve completely.",
)

TOLD_AT_MOST = 400
"""An offer's whole description has a limit, and going over it ends the run."""


def health_left(part: BodyPartState) -> float | None:
    """Health as Kenshi counts it for standing or falling."""

    if part.current_hp is None:
        return None
    return part.current_hp - (part.stun_damage or 0.0) + (part.splinted_hp or 0.0)


def untreated(part: BodyPartState) -> float | None:
    """How much of this part's damage nobody has treated."""

    if part.current_hp is None or part.max_hp is None or part.treated_hp is None:
        return None
    return max(0.0, part.max_hp - part.current_hp - part.treated_hp)


def is_open_wound(part: BodyPartState) -> bool:
    """Whether this part gets worse by itself until it is treated.

    Kenshi spares a robotic part only when it is not vital. A Skeleton's chest
    deteriorates like anybody's.
    """

    open_damage = untreated(part)
    return (
        open_damage is not None
        and part.max_hp is not None
        and part.max_hp > 0
        and (part.vital is True or part.robotic is not True)
        and part.missing is not True
        and open_damage > part.max_hp * UNTREATED_SHARE_THAT_WORSENS
    )


def _worsens(member: CharacterState, part: BodyPartState) -> bool:
    return (
        member.alive is not False
        and member.in_bed is not True
        and not (part.self_healing is True and member.conscious is True)
        and is_open_wound(part)
    )


def worsening_wounds(member: CharacterState) -> list[BodyPartState]:
    """The parts losing health right now, the lowest first."""

    return sorted(
        (part for part in member.body_parts if _worsens(member, part)),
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


def _state(member: CharacterState, part: BodyPartState) -> str:
    if part.missing is True:
        return "missing"
    if part.treated_hp is None:
        return "unknown"
    if _worsens(member, part):
        return "getting worse until treated"
    if is_open_wound(part):
        return "needs treatment"
    if part.treated_hp > 0:
        return "treated and healing"
    return "slight" if part.robotic is not True else "needs repair, not getting worse"


def wound_digest(member: CharacterState) -> list[dict[str, Any]]:
    """Every hurt part, with what is happening to it."""

    return [
        {
            "name": part.name,
            "state": _state(member, part),
            "vital": part.vital,
            "robotic": part.robotic,
            "health_after_stun": _rounded(health_left(part)),
            "current_hp": _rounded(part.current_hp),
            "max_hp": _rounded(part.max_hp),
            "stun_damage": _rounded(part.stun_damage),
            "splinted_hp": _rounded(part.splinted_hp),
            "untreated_hp": _rounded(untreated(part)),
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
    if member.held_down_by_wounds is True:
        for part in member.body_parts:
            left = health_left(part)
            if part.vital is True and left is not None and left < 0:
                reasons.append(f"{part.name} at {left:.0f}, has to get back to 0")
    if member.blood is not None and member.blood < 0:
        reasons.append(f"blood at {member.blood:.0f}, has to get back to 0")
    if nutrition_status(member.hunger) is NutritionStatus.STARVATION_FAINTING_RISK:
        reasons.append("starving, and faints again and again until fed")
    return reasons or ["nothing Kenshi reported explains it"]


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
    """One sentence naming whose wounds are getting worse, or nothing.

    The worst come first, and it says how many people it had no room for.
    """

    hurt = [(member, wounds) for member in members if (wounds := worsening_wounds(member))]
    if not hurt:
        return ""
    hurt.sort(key=lambda entry: health_left(entry[1][0]) or 0.0)
    told: list[str] = []
    for member, wounds in hurt:
        worst = ", ".join(
            f"{part.name[:30]} {part.current_hp:.0f}/{part.max_hp:.0f}" for part in wounds[:3]
        )
        more = f" and {len(wounds) - 3} more" if len(wounds) > 3 else ""
        entry = f"{member.name[:40]} ({worst}{more})"
        if told and sum(map(len, told)) + len(entry) > TOLD_AT_MOST:
            break
        told.append(entry)
    left_out = len(hurt) - len(told)
    rest = f"; and {left_out} more people, listed in roster_wounds" if left_out else ""
    return f" Getting worse until treated: {'; '.join(told)}{rest}."


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)
