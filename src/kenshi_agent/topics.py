"""The guide to the game: what is worth knowing, one topic at a time.

Kenshi has far more to know than belongs in front of every single decision. Until
2026-12-30 that was kept short by a limit on the length of the instructions,
which stopped a run when it was exceeded. Now each side of the game has a topic
of its own, as long as it needs to be, in ``prompts/topics``.

A topic is open while the game itself makes it matter, and the model can open any
other for the rest of the run. Everything else is one line saying what it is about.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml
from pydantic import Field

from .core.base import StrictModel
from .core.observation import Observation
from .core.operation import ControlMode, OpenTopicAction
from .core.telemetry import (
    CharacterState,
    ContextActionKind,
    Disposition,
    MachineState,
    TelemetrySnapshot,
)
from .core.topics import ClosedTopic, OpenTopic, TopicGuide
from .core.transport import ActionReceipt
from .law import standing_is_clean
from .nutrition import NutritionStatus, nutrition_status
from .session_log import SessionLogger
from .wounds import worsening_wounds

ASKED_FOR = "You opened it."

# Kenshi calls beds, chairs and cages usable too. These make goods.
PRODUCTIVE_MACHINES = frozenset(
    {
        "mine",
        "natural_mine",
        "refinery",
        "generator",
        "crafting",
        "rain_collector",
        "item_furnace",
    }
)
# These only keep goods, though Kenshi describes them like machines. Every shop is
# full of them: its weapon cabinets and display boards count as storage.
KEEPS_GOODS = frozenset({"resource_storage", "general_storage", "liquid_tank"})


def _named(names: Iterable[str]) -> str:
    """A few names and how many more, short enough for any squad."""

    listed = [name[:40] for name in names]
    more = f" and {len(listed) - 3} more" if len(listed) > 3 else ""
    return ", ".join(listed[:3]) + more


def _those(
    telemetry: TelemetrySnapshot, applies: Callable[[CharacterState], bool]
) -> str:
    return _named(member.name for member in telemetry.roster if applies(member))


def _law_and_jail(telemetry: TelemetrySnapshot) -> str | None:
    if names := _those(
        telemetry, lambda member: member.law is not None and not standing_is_clean(member.law)
    ):
        return f"The law has something on {names}, or holds them."
    if names := _those(
        telemetry, lambda member: member.imprisoned is True or member.enslaved is True
    ):
        return f"Held captive: {names}."
    return None


def _stealing_and_sneaking(telemetry: TelemetrySnapshot) -> str | None:
    owners = [
        inventory.owner_name or "somebody"
        for inventory in telemetry.ui.open_inventories
        if inventory.taken_into
    ]
    if owners:
        return f"An open inventory belongs to somebody else: {_named(owners)}."
    if names := _those(
        telemetry, lambda member: any(item.stolen is True for item in member.inventory)
    ):
        return f"Carrying stolen goods: {names}."
    if names := _those(telemetry, lambda member: member.stealth is True):
        return f"Sneaking: {names}."
    return None


def _trade_and_money(telemetry: TelemetrySnapshot) -> str | None:
    if any(inventory.asks_payment for inventory in telemetry.ui.open_inventories):
        return "A shop is open."
    traders = [
        person.name
        for person in telemetry.nearby_entities
        if person.conscious is not False and person.is_confirmed_vendor()
    ]
    return f"Trading nearby: {_named(traders)}." if traders else None


def _makes_goods(machine: MachineState | None) -> bool:
    if machine is None or machine.function in KEEPS_GOODS:
        return False
    return machine.production is not None or machine.function in PRODUCTIVE_MACHINES


def _machines_and_mining(telemetry: TelemetrySnapshot) -> str | None:
    found = [
        target.name
        for target in telemetry.world_targets
        if _makes_goods(target.machine)
        # An older mod says that something can be operated, but not what it is.
        or (target.machine is None and ContextActionKind.OPERATE in target.context_actions)
    ] + [
        thing.name or thing.category
        for thing in telemetry.discovered_objects
        if _makes_goods(thing.machine)
    ]
    return f"Within reach: {_named(dict.fromkeys(found))}." if found else None


def _health_and_food(telemetry: TelemetrySnapshot) -> str | None:
    if names := _those(telemetry, lambda member: bool(worsening_wounds(member))):
        return f"Untreated wounds: {names}."
    if names := _those(
        telemetry,
        lambda member: member.alive is not False
        and (member.conscious is False or member.crippled is True),
    ):
        return f"Knocked out or crippled: {names}."
    if names := _those(
        telemetry,
        lambda member: nutrition_status(member.hunger)
        in {NutritionStatus.MALNOURISHED, NutritionStatus.STARVATION_FAINTING_RISK},
    ):
        return f"Hungry: {names}."
    return None


def _fighting(telemetry: TelemetrySnapshot) -> str | None:
    if names := _those(telemetry, lambda member: member.in_combat is True):
        return f"In a fight: {names}."
    hostile = [
        person.name
        for person in telemetry.nearby_entities
        if person.disposition is Disposition.HOSTILE and person.conscious is not False
    ]
    return f"Hostile nearby: {_named(hostile)}." if hostile else None


def _towns_and_people(telemetry: TelemetrySnapshot) -> str | None:
    if telemetry.game.inside_town_walls is True:
        return f"In {(telemetry.game.location_name or 'a town')[:60]}."
    return None


def _travel_and_the_wilds(telemetry: TelemetrySnapshot) -> str | None:
    if telemetry.game.loaded and telemetry.game.inside_town_walls is False:
        return "Outside any town."
    return None


def _working_as_a_squad(telemetry: TelemetrySnapshot) -> str | None:
    if len(telemetry.roster) > 1:
        return f"The squad has {len(telemetry.roster)} people."
    return None


OPENS_BY_ITSELF: Mapping[str, Callable[[TelemetrySnapshot], str | None]] = {
    "law_and_jail": _law_and_jail,
    "stealing_and_sneaking": _stealing_and_sneaking,
    "trade_and_money": _trade_and_money,
    "machines_and_mining": _machines_and_mining,
    "health_and_food": _health_and_food,
    "fighting": _fighting,
    "towns_and_people": _towns_and_people,
    "travel_and_the_wilds": _travel_and_the_wilds,
    "working_as_a_squad": _working_as_a_squad,
}
"""When the game itself opens a topic, and what to give as the reason."""


class TopicSources(StrictModel):
    """Where a topic's claims come from, so that they can be checked again."""

    research: list[str] = Field(default_factory=list)
    wiki: list[str] = Field(default_factory=list)


class _TopicHeader(StrictModel):
    about: str = Field(min_length=1, max_length=300)
    sources: TopicSources


@dataclass(frozen=True, slots=True)
class Topic:
    name: str
    about: str
    sources: TopicSources
    text: str


def read_topic(path: Path) -> Topic:
    """Read one topic: a header between two lines of dashes, then its text."""

    opening, header, text = path.read_text(encoding="utf-8").split("---\n", 2)
    if opening or not text.strip():
        raise ValueError(f"{path} needs a header between two lines of ---, then its text")
    known = _TopicHeader.model_validate(yaml.safe_load(header))
    return Topic(name=path.stem, about=known.about, sources=known.sources, text=text.strip())


class TopicBook:
    """Every topic there is."""

    def __init__(self, topics: Iterable[Topic]) -> None:
        self.topics = {topic.name: topic for topic in topics}
        if missing := sorted(OPENS_BY_ITSELF.keys() - self.topics.keys()):
            raise ValueError(f"these topics open by themselves but do not exist: {missing}")

    @classmethod
    def load(cls, directory: Path) -> TopicBook:
        if not directory.is_dir():
            raise ValueError(f"the guide to the game is not at {directory}")
        return cls(read_topic(path) for path in sorted(directory.glob("*.md")))

    def guide(
        self,
        telemetry: TelemetrySnapshot | None,
        *,
        asked_for: Collection[str] = (),
    ) -> TopicGuide:
        """The guide as it lies open in this situation."""

        guide = TopicGuide()
        for topic in self.topics.values():
            matters = OPENS_BY_ITSELF.get(topic.name)
            because = matters(telemetry) if matters and telemetry is not None else None
            asked = topic.name in asked_for
            if because is None and asked:
                because = ASKED_FOR
            if because is None:
                guide.closed.append(ClosedTopic(name=topic.name, about=topic.about))
            else:
                guide.open.append(
                    OpenTopic(
                        name=topic.name, because=because, text=topic.text, asked_for=asked
                    )
                )
        return guide


class TopicShelf:
    """Which topics lie open during one run."""

    def __init__(
        self,
        book: TopicBook,
        *,
        logger: SessionLogger,
        control_mode: ControlMode,
    ) -> None:
        self._book = book
        self._logger = logger
        self._control_mode = control_mode
        self._asked_for: set[str] = set()

    def guide(self, telemetry: TelemetrySnapshot | None) -> TopicGuide:
        """The guide now, with everything the model asked for still open."""

        return self._book.guide(telemetry, asked_for=self._asked_for)

    def open_topic(
        self,
        action: OpenTopicAction,
        observation: Observation,
        *,
        plan_id: str,
        plan_version: int,
        step_id: str,
    ) -> ActionReceipt:
        """Keep one topic open from now on. Emits nothing into the game."""

        started_at = datetime.now(UTC)
        known = action.topic in self._book.topics
        if known:
            self._asked_for.add(action.topic)
        receipt = ActionReceipt(
            action=action,
            control_mode=self._control_mode,
            accepted=known,
            executed=known,
            dry_run=False,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            primitive_actions=0,
            message=(
                f"The topic {action.topic!r} is open for the rest of the run."
                if known
                else f"There is no topic {action.topic!r}."
            ),
        )
        self._logger.write(
            "topic_opened",
            step_index=observation.step_index,
            payload={
                "topic": action.topic,
                "exists": known,
                "plan_id": plan_id,
                "plan_version": plan_version,
                "step_id": step_id,
            },
        )
        self._logger.write("action_receipt", step_index=observation.step_index, payload=receipt)
        return receipt


__all__ = [
    "OPENS_BY_ITSELF",
    "Topic",
    "TopicBook",
    "TopicShelf",
    "read_topic",
]
