"""What has happened to the squad that the agent has not been told yet.

An order can take minutes and a wait up to one, and nothing asks the agent
anything meanwhile. On the first run a fight broke out on a walk, it kept walking
for two minutes, all three were knocked out, and it never got to choose.

Thinking takes seconds too. On a later run a fight began just as a walk ended;
the question already showed it, the world ran on while the agent thought about
the answer, and all three were down before it came. So the clock stops first, and
an answer or a step from before the news is not acted on.

What the agent may be waiting for counts too: somebody running out of orders,
somebody coming to, a fight being over. Nobody has to be interrupted for those, but a
wait has no reason to go on past them. It used to run its full 10, 30 or 60 seconds,
with the patient bandaged and everybody standing about.

This only decides when to ask. It forbids nothing: the order stays with Kenshi,
and the agent may well decide to carry on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import hypot

from .core.observation import Observation
from .core.telemetry import CharacterState

FIGHT_OVER_AFTER_SECONDS = 10.0
"""People drift in and out of combat from second to second in one fight."""

SAME_FIGHT_UNITS = 200.0
"""About twenty metres: somebody joining in this near is not a second fight."""

ORDERS_OVER_AFTER_SECONDS = 1.0
"""Between one order and the next there can be a moment without any."""


@dataclass(slots=True)
class _Member:
    name: str
    alive: bool | None
    conscious: bool | None
    taken: bool | None = None
    """Whether somebody outside the squad has them on their shoulder."""
    fought_at: float | None = None
    last_order: str | None = None
    """What they were last seen doing for the player, until its end has been noted."""
    idle_since: tuple[int, float] | None = None
    """The snapshot, and the time played, at which that order was first gone."""
    x: float | None = None
    z: float | None = None


@dataclass(slots=True)
class _News:
    sequence: int
    member_id: str
    name: str
    what: str
    shown: bool = False
    welcome: bool = False
    """Something to wait for, rather than something to interrupt anybody for."""


_FIGHT = "got into a fight"
_TAKEN = "got picked up by somebody outside the squad"
_CAME_TO = "came to"
_FIGHT_OVER = "stopped fighting"
_OUT_OF_ORDERS = "ran out of orders"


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
        self._news: list[_News] = []
        self._played = 0.0
        self._last: tuple[datetime, bool] | None = None
        self._told_sequence = -1
        self._fighters: set[str] = set()

    @property
    def news(self) -> str | None:
        """What went wrong that no question to the agent has shown yet, as one clause."""

        return self._clause(
            [item for item in self._news if not item.shown and not item.welcome]
        )

    @property
    def worth_waiting_for(self) -> str | None:
        """What a wait may have been for and the agent has not seen yet, as one clause."""

        return self._clause([item for item in self._news if not item.shown and item.welcome])

    @property
    def unanswered(self) -> str | None:
        """What went wrong since the agent last decided, as one clause.

        A question can be dropped, or answered with something unusable. What it
        showed is then no longer news, but the agent has still not dealt with it.
        """

        return self._clause([item for item in self._news if not item.welcome])

    @staticmethod
    def _clause(items: list[_News]) -> str | None:
        by_event: dict[str, list[str]] = {}
        for item in items:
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

        carried_by_us = {member.carrying_id for member in telemetry.roster}
        known_fights = [item for item in self._members.values() if self._fighting(item)]
        for member in telemetry.roster:
            self._see_member(member, telemetry.sequence, known_fights)
            self._see_carrier(member, telemetry.sequence, carried_by_us)
            self._see_orders(member, telemetry.sequence)
        self._see_fight_end(telemetry.sequence)

    def _see_member(
        self,
        member: CharacterState,
        sequence: int,
        known_fights: list[_Member],
    ) -> None:
        seen = self._members.get(member.id)
        if seen is None:
            # Somebody new is not news; what happens to them from here on is.
            seen = _Member(member.name, alive=member.alive, conscious=member.conscious)
            self._members[member.id] = seen
            if member.in_combat is True:
                seen.fought_at = self._played
        if member.alive is False and seen.alive is True:
            self._news.append(_News(sequence, member.id, member.name, "died"))
            self._no_longer(member.id, _CAME_TO, _FIGHT_OVER, _OUT_OF_ORDERS)
        elif member.conscious is False and seen.conscious is True:
            self._news.append(_News(sequence, member.id, member.name, "lost consciousness"))
            self._no_longer(member.id, _CAME_TO, _FIGHT_OVER, _OUT_OF_ORDERS)
        elif member.conscious is True and seen.conscious is False:
            self._welcome(sequence, member.id, _CAME_TO)
        if member.alive is not None:
            seen.alive = member.alive
        if member.conscious is not None:
            seen.conscious = member.conscious
        if member.position is not None:
            seen.x, seen.z = member.position.x, member.position.z
        if member.in_combat is True:
            if (
                not self._fighting(seen)
                and not any(_near(seen, other) for other in known_fights)
            ):
                self._news.append(_News(sequence, member.id, member.name, _FIGHT))
            seen.fought_at = self._played
            self._fighters.add(member.id)
            self._no_longer(member.id, _FIGHT_OVER)

    def _see_carrier(
        self, member: CharacterState, sequence: int, carried_by_us: set[str | None]
    ) -> None:
        if member.carried is None:
            return
        seen = self._members[member.id]
        taken = member.carried and member.id not in carried_by_us
        if taken and seen.taken is False and member.alive is not False:
            self._news.append(_News(sequence, member.id, member.name, _TAKEN))
        seen.taken = taken

    def _see_orders(self, member: CharacterState, sequence: int) -> None:
        seen = self._members[member.id]
        if member.is_helpless:
            # They did not finish anything, and why is news of its own.
            seen.last_order = seen.idle_since = None
            return
        if member.work is None:
            return
        # Kenshi's own answer: getting up off the ground is in the queue too, and
        # nobody ordered that.
        if member.work.has_player_orders:
            orders = member.work.ordinary_orders.items
            named = orders[0].description or orders[0].task_name if orders else None
            seen.last_order = named or seen.last_order or "unnamed"
            seen.idle_since = None
            self._no_longer(member.id, _OUT_OF_ORDERS)
        elif seen.last_order is not None:
            if seen.idle_since is None:
                seen.idle_since = (sequence, self._played)
            gone_in, gone_at = seen.idle_since
            if self._played - gone_at >= ORDERS_OVER_AFTER_SECONDS:
                self._welcome(
                    gone_in, member.id, f"{_OUT_OF_ORDERS} (the last was {seen.last_order!r})"
                )
                seen.last_order = seen.idle_since = None

    def _see_fight_end(self, sequence: int) -> None:
        if any(self._fighting(item) for item in self._members.values()):
            return
        for member_id in sorted(self._fighters):
            member = self._members[member_id]
            if member.conscious is not False and member.alive is not False:
                self._welcome(sequence, member_id, _FIGHT_OVER)
        self._fighters.clear()

    def _no_longer(self, member_id: str, *whats: str) -> None:
        """Forget what has stopped being true, so that no later wait ends over it."""

        self._news = [
            item
            for item in self._news
            if not (
                item.welcome and item.member_id == member_id and item.what.startswith(whats)
            )
        ]

    def _welcome(self, sequence: int, member_id: str, what: str) -> None:
        self._news.append(
            _News(
                sequence,
                member_id,
                self._members[member_id].name,
                what,
                # It can take a moment to be sure of, and the agent may have been
                # shown it already by then.
                shown=sequence <= self._told_sequence,
                welcome=True,
            )
        )

    def _fighting(self, member: _Member) -> bool:
        return (
            member.fought_at is not None
            and self._played - member.fought_at <= FIGHT_OVER_AFTER_SECONDS
        )

    def told(self, observation: Observation) -> None:
        """The agent is being asked about this observation, so it can see that much."""

        telemetry = observation.telemetry
        if telemetry is not None:
            self._told_sequence = telemetry.sequence
            for item in self._news:
                item.shown = item.shown or item.sequence <= telemetry.sequence

    def answered(self) -> None:
        """The agent has decided, knowing what it was shown."""

        self._news = [item for item in self._news if not item.shown]

    def fight_was_answered(self, actor_id: str) -> None:
        """This person's response to their fight has run, whoever joined them.

        A fight somewhere else is still news.
        """

        actor = self._members.get(actor_id)
        if actor is None:
            return
        self._news = [
            item
            for item in self._news
            if item.what != _FIGHT or not _near(self._members[item.member_id], actor)
        ]


def _near(one: _Member, other: _Member) -> bool:
    if one is other:
        return True
    if one.x is None or one.z is None or other.x is None or other.z is None:
        return False
    return hypot(one.x - other.x, one.z - other.z) <= SAME_FIGHT_UNITS


def _joined(parts: list[str]) -> str:
    if len(parts) < 2:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"
