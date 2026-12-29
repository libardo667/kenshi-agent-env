"""What has happened to the squad that the agent has not been told yet.

An order can take minutes and a wait up to one, and nothing asks the agent
anything meanwhile. On the first run a fight broke out on a walk, it kept walking
for two minutes, all three were knocked out, and it never got to choose.

This only decides when to ask. It forbids nothing: the order stays with Kenshi,
and the agent may well decide to carry on.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from math import hypot

from .core.observation import Observation
from .core.telemetry import CharacterState

FIGHT_OVER_AFTER_SECONDS = 10.0
"""People drift in and out of combat from second to second in one fight."""

SAME_FIGHT_UNITS = 200.0
"""About twenty metres: somebody joining in this near is not a second fight."""

ORDERED_FIGHT_SECONDS = 60.0
"""How long somebody sent to attack may take to get there."""

_VIOLENT_ORDER_WORDS = ("attack", "knockout", "kill", "kidnap", "arrest", "shoot")


def order_starts_a_fight(order: str) -> bool:
    """Whether a fight is what this character order asks for."""

    return any(word in order for word in _VIOLENT_ORDER_WORDS)


@dataclass(slots=True)
class _Member:
    alive: bool | None
    conscious: bool | None
    fought_at: float | None = None
    x: float | None = None
    z: float | None = None


@dataclass(frozen=True, slots=True)
class _News:
    sequence: int
    name: str
    what: str


_FIGHT = "got into a fight"


class SquadWatch:
    """Follow the squad from one snapshot to the next.

    It has to see every snapshot rather than compare two moments: a fight the
    agent knew about can end and another begin, and somebody can come round and
    be knocked out again, all during one walk.

    Time counts only while the world runs. Otherwise a fight would seem to end
    whenever the agent stopped the clock to think about it.
    """

    def __init__(self) -> None:
        self._members: dict[str, _Member] = {}
        self._ordered_to_fight: dict[str, float] = {}
        self._news: list[_News] = []
        self._played = 0.0
        self._last: tuple[datetime, bool] | None = None

    @property
    def news(self) -> str | None:
        """What went wrong since the agent last decided, as one clause."""

        by_event: dict[str, list[str]] = {}
        for item in self._news:
            names = by_event.setdefault(item.what, [])
            if item.name not in names:
                names.append(item.name)
        return _joined([f"{_joined(names)} {what}" for what, names in by_event.items()]) or None

    def see(self, observation: Observation) -> None:
        telemetry = observation.telemetry
        if telemetry is None or observation.telemetry_stale:
            return
        if self._last is not None and self._last[1]:
            self._played += max(
                0.0, (telemetry.captured_at - self._last[0]).total_seconds()
            )
        self._last = (telemetry.captured_at, telemetry.game.paused is False)

        known_fights = [item for item in self._members.values() if self._fighting(item)]
        for member in telemetry.roster:
            self._see_member(member, telemetry.sequence, known_fights)

    def _see_member(
        self,
        member: CharacterState,
        sequence: int,
        known_fights: list[_Member],
    ) -> None:
        seen = self._members.get(member.id)
        if seen is None:
            # Somebody new is not news; what happens to them from here on is.
            seen = _Member(alive=member.alive, conscious=member.conscious)
            self._members[member.id] = seen
            if member.in_combat is True:
                seen.fought_at = self._played
        if member.alive is False and seen.alive is True:
            self._news.append(_News(sequence, member.name, "died"))
        elif member.conscious is False and seen.conscious is True:
            self._news.append(_News(sequence, member.name, "lost consciousness"))
        if member.alive is not None:
            seen.alive = member.alive
        if member.conscious is not None:
            seen.conscious = member.conscious
        if member.position is not None:
            seen.x, seen.z = member.position.x, member.position.z
        if member.in_combat is True:
            if (
                not self._fighting(seen)
                and self._played > self._ordered_to_fight.pop(member.id, -1.0)
                and not any(_near(seen, other) for other in known_fights)
            ):
                self._news.append(_News(sequence, member.name, _FIGHT))
            seen.fought_at = self._played

    def _fighting(self, member: _Member) -> bool:
        return (
            member.fought_at is not None
            and self._played - member.fought_at <= FIGHT_OVER_AFTER_SECONDS
        )

    def told(self, observation: Observation) -> None:
        """The agent is deciding from this observation, so it knows that much."""

        telemetry = observation.telemetry
        if telemetry is not None:
            self._news = [item for item in self._news if item.sequence > telemetry.sequence]

    def fight_was_ordered(self, member_ids: Iterable[str]) -> None:
        """These people were sent to attack somebody, so their fight is no news."""

        for member_id in member_ids:
            self._ordered_to_fight[member_id] = self._played + ORDERED_FIGHT_SECONDS

    def fight_was_answered(self) -> None:
        """The agent's response to the fight has run, whoever was drawn in."""

        self._news = [item for item in self._news if item.what != _FIGHT]


def _near(one: _Member, other: _Member) -> bool:
    if one.x is None or one.z is None or other.x is None or other.z is None:
        return False
    return hypot(one.x - other.x, one.z - other.z) <= SAME_FIGHT_UNITS


def _joined(parts: list[str]) -> str:
    if len(parts) < 2:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"
