"""What has happened to the squad that the agent would want to be told now.

An order can take minutes and a wait up to one, and nothing asks the agent
anything meanwhile. On the first run a fight broke out on a walk, it kept walking
for two minutes, all three were knocked out, and it never got to choose.

This only decides when to ask. It forbids nothing: the order stays with Kenshi,
and the agent may well decide to carry on.
"""

from __future__ import annotations

from .core.observation import Observation
from .core.telemetry import CharacterState


def _fighting(member: CharacterState) -> bool:
    return member.in_combat is True


def squad_alarm(decided_from: Observation, now: Observation) -> str | None:
    """Say what went wrong since the agent last decided, or None.

    Compared with what the agent saw when it decided, so walking away from a
    fight it already knew about is not interrupted. A fight is one piece of news
    for the whole squad: people drift in and out of it from second to second.
    Somebody losing consciousness is news each time. `down` is not used for that:
    it is also true of people who are crawling or only stumbled.
    """

    before = decided_from.telemetry
    after = now.telemetry
    if before is None or after is None or now.telemetry_stale:
        return None
    known = {member.id: member for member in before.roster}
    current = [member for member in after.roster if member.id in known]
    fallen = [
        member.name
        for member in current
        if member.conscious is False and known[member.id].conscious is not False
    ]
    if fallen:
        return f"{_names(fallen)} lost consciousness"
    if any(_fighting(member) for member in before.roster):
        return None
    fighting = [member.name for member in current if _fighting(member)]
    if fighting:
        return f"{_names(fighting)} got into a fight"
    return None


def _names(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"
