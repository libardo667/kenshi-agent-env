from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.observation import Observation
from ..core.operation import Action
from ..core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    Transition,
)
from ..core.world import WorldStateRevision
from .base import AgentEnvironment, Recording

if TYPE_CHECKING:
    from ..input_boundary import ExecutionToken


class ReplayOperationPort:
    """Exact dry-run operation surface for replayed evidence."""

    def __init__(self, environment: ReplayEnvironment) -> None:
        self._environment = environment

    async def _execute(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        transition, _ = self._environment.rehearse(action, command=command)
        return transition

    approach_dialogue_target = _execute
    activate_ui_control = _execute
    close_active_interface = _execute
    confirm_character_editor = _execute
    exit_current_building = _execute
    move_in_direction = _execute
    move_to_character = _execute
    pause = _execute
    perform_context_action = _execute
    perform_character_order = _execute
    perform_object_order = _execute
    produce_resource_output = _execute
    regroup_with_squad_member = _execute
    respond_to_immediate_threat = _execute
    select_dialogue_option = _execute
    select_squad_member_exact = _execute
    add_squad_member_to_selection = _execute
    remove_squad_member_from_selection = _execute
    select_platoon = _execute
    assign_character_to_platoon = _execute
    split_character_to_new_platoon = _execute
    clear_character_jobs = _execute
    set_speed = _execute
    shift_into_body = _execute
    travel_to_map_destination = _execute
    go_to_place = _execute
    transfer_item = _execute
    open_trade_window = _execute
    survey_local_resources = _execute
    wait = _execute

    async def control_pause(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
    ) -> Transition:
        return await self._execute(action, command=command, token=None)


class ReplayEnvironment(AgentEnvironment):
    """Play a recorded run back to an agent that chooses for itself.

    The recorded world cannot answer the agent's orders, and it holds still while
    the agent thinks. Each choice moves it on to where the recorded agent made its
    next one, however long that took: a walk is over at once, and the agent is
    asked again where the recorded one was.
    """

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self._observations, self._choices = _load(log_path)
        self.control_mode = self._observations[0].control_mode
        self._index = 0
        self._chosen = 0
        self._mechanics = ReplayOperationPort(self)

    @property
    def operation_mechanics(self) -> ReplayOperationPort:
        return self._mechanics

    @property
    def recording(self) -> Recording:
        return self

    async def reset(self, *, seed: int | None = None) -> Observation:
        del seed
        self._index = self._choices[0] if self._choices else 0
        self._chosen = 0
        return self._current()

    async def observe(self) -> Observation:
        return self._current()

    def _current(self) -> Observation:
        return self._observations[self._index].model_copy(update={"mode": "replay"})

    def to_next_choice(self, *, later: bool) -> list[Observation]:
        """Move on to where the recorded agent chose next.

        It may have chosen twice in one moment, as when it looked something up
        and then gave an order. ``later`` passes over such a choice: an order
        takes time, whatever the recorded agent was doing.
        """

        self._chosen += 1
        while (
            later
            and self._chosen < len(self._choices)
            and self._choices[self._chosen] <= self._index
        ):
            self._chosen += 1
        target = (
            self._choices[self._chosen]
            if self._chosen < len(self._choices)
            else len(self._observations) - 1
        )
        passed: list[Observation] = []
        while self._index < target:
            self._index += 1
            passed.append(self._current())
        return passed

    def rehearse(
        self, action: Action, *, command: CommandDispatchContext
    ) -> tuple[Transition, list[Observation]]:
        started = datetime.now(UTC)
        passed = self.to_next_choice(later=True)
        observation = self._current()
        receipt = ActionReceipt(
            action=action,
            control_mode=observation.control_mode,
            accepted=True,
            executed=False,
            dry_run=True,
            started_at=started,
            finished_at=datetime.now(UTC),
            primitive_actions=0,
            message=(
                "This is a recording, so nobody carried the order out. "
                + (
                    "The recording ends here."
                    if self.at_end
                    else "It moved on to where the recorded agent chose next."
                )
            ),
            command_id=command.command_id,
            started_after_revision=command.based_on_revision,
            completed_at_revision=observation.world_revision,
            causal_revision_advanced=observation.world_revision.is_later_than(
                command.based_on_revision
            ),
        )
        transition = Transition(
            receipt=receipt,
            observation=observation,
            terminated=self.at_end,
            success=None,
        )
        return transition, passed

    async def advance(self) -> Observation:
        """Advance the recorded observations by one, without anybody choosing."""

        if self._index + 1 < len(self._observations):
            self._index += 1
        return self._current()

    @property
    def choices_passed(self) -> int:
        return self._chosen

    @property
    def at_end(self) -> bool:
        """Whether every choice the recorded agent made has been offered."""

        return self._chosen >= len(self._choices)

    async def close(self) -> None:
        return None


def _load(path: Path) -> tuple[list[Observation], list[int]]:
    """Read what the recorded agent saw, and at which of those moments it chose.

    It chooses whenever it is asked, even if nothing can be done with the answer,
    and again at each further step of its plan. Not every step was its own: a
    reflex may have stopped the clock.
    """

    observations: list[Observation] = []
    choices: list[int] = []
    answered = True
    reflex = False
    taken: tuple[object, ...] | None = None
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            event = record.get("event_type")
            payload = record.get("payload")
            if event == "observation":
                if isinstance(payload, dict) and payload.get("digest"):
                    raise ValueError(
                        f"{path} was recorded with observation digests, which omit "
                        "most of the observation and cannot be replayed. Re-record "
                        "the run with runtime.log_full_observations: true."
                    )
                observations.append(Observation.model_validate(payload))
            elif not observations or not isinstance(payload, dict):
                continue
            elif event == "strategic_planner_call":
                # Plans made ahead, while an order runs, are not asked for by it.
                if not str(payload.get("source")).startswith("concurrent_option"):
                    choices.append(_seen_at(observations, payload.get("world_revision")))
                    answered = reflex = False
            elif event == "decision":
                reflex = payload.get("source") == "reflex"
            elif event == "plan_step_started":
                step = tuple(
                    payload.get(key) for key in ("plan_id", "plan_version", "step_id")
                )
                if reflex:
                    reflex = False
                elif answered and step != taken:
                    choices.append(len(observations) - 1)
                # Otherwise it is what the agent just answered, or the same step
                # tried again.
                answered, taken = True, step
    if not observations:
        raise ValueError(f"No observation events found in {path}.")
    # A log of nothing but observations says nothing about choices.
    return observations, choices or list(range(len(observations) - 1))


def _seen_at(observations: list[Observation], revision: object) -> int:
    """Which observation the agent was shown; by the time it answers there are more."""

    if isinstance(revision, dict):
        shown = WorldStateRevision.model_validate(revision)
        for index in range(len(observations) - 1, -1, -1):
            if observations[index].world_revision.same_snapshot_as(shown):
                return index
    return len(observations) - 1
