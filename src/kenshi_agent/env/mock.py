from __future__ import annotations

import asyncio
import hashlib
import random
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ..affordances import OPERATION_BINDING_AUTHORITY
from ..config import MockConfig
from ..core.evidence import SemanticActionReceipt
from ..core.observation import Observation
from ..core.operation import (
    GAME_SPEED_MULTIPLIER_BY_GEAR,
    Action,
    ApproachDialogueTargetAction,
    ControlMode,
    PauseAction,
    SetSpeedAction,
    WaitAction,
)
from ..core.telemetry import (
    CameraState,
    CharacterState,
    Disposition,
    GameState,
    InventoryItem,
    NativeCommandStatus,
    NativeControlState,
    NearbyEntity,
    NormalizedPointerBounds,
    TelemetrySnapshot,
    UIState,
    Vec3,
    VisibleUIControl,
)
from ..core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    Transition,
)
from ..core.world import WorldStateRevision
from ..operation_definitions import (
    BindingFailure,
    BoundActor,
    definition_for,
)
from .base import AgentEnvironment
from .mock_picture import draw_town
from .mock_town import (
    FIRST_AID_KIT,
    MEAL,
    NOTHING_ON_RECORD,
    WANDERER_ID,
    MockTown,
    Order,
    what_happened,
    what_is_happening,
)

if TYPE_CHECKING:
    from ..input_boundary import ExecutionToken

MINUTES_PER_LOOK = 1.0

# The orders the town can carry out. Everything else the mod can do is missing
# from this list, so nobody is offered it here.
TOWN_CONTROL_CAPABILITIES = (
    "control.close_active_interface",
    "control.exit_current_building",
    "control.go_to_place",
    "control.open_trade_window",
    "control.produce_resource_output",
    "control.transfer_item",
)


@dataclass(slots=True)
class MockWorld:
    location: str
    hunger: float
    health: float = 100.0
    bleeding_rate: float = 0.0
    elapsed_minutes: float = 0.0
    paused: bool = True
    speed: float = 1.0
    alive: bool = True
    conscious: bool = True
    hostile_nearby: bool = False
    distance_to_hostile: float | None = None


class MockOperationPort:
    """Exact operation surface for the deterministic mock adapter."""

    def __init__(self, environment: MockEnvironment) -> None:
        self._environment = environment

    async def pause(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        typed = cast(PauseAction, action)
        self._environment.world.paused = typed.paused
        return await self._finish(
            typed,
            command,
            message=f"Mock game paused={typed.paused}.",
        )

    async def control_pause(
        self,
        action: PauseAction,
        *,
        command: CommandDispatchContext,
    ) -> Transition:
        return await self.pause(action, command=command, token=None)

    async def set_speed(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        typed = cast(SetSpeedAction, action)
        self._environment.world.paused = False
        self._environment.world.speed = GAME_SPEED_MULTIPLIER_BY_GEAR[typed.speed]
        return await self._finish(
            typed,
            command,
            message=(
                f"Mock playback started at speed gear {typed.speed} "
                f"({self._environment.world.speed:g}x)."
            ),
        )

    async def wait(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        typed = cast(WaitAction, action)
        await asyncio.sleep(0)
        self._environment._advance_time(
            typed.seconds * self._environment.config.minutes_per_wait_second
        )
        return await self._finish(
            typed,
            command,
            message=f"Advanced mock time by {typed.seconds:.2f} minutes.",
        )

    async def approach_dialogue_target(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        return await self._semantic(action, command=command, token=token)

    async def _semantic(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        typed = cast(ApproachDialogueTargetAction, action)
        message, semantic = self._environment._apply_semantic_action(typed)
        return await self._finish(
            typed,
            command,
            message=message,
            primitive_actions=1,
            semantic=semantic,
        )

    async def _record(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        del token
        return await self._finish(
            action,
            command,
            message=f"Recorded UI primitive {action.kind}; mock world state did not change.",
        )

    async def _town_order(
        self,
        action: Action,
        *,
        command: CommandDispatchContext,
        token: ExecutionToken | None,
    ) -> Transition:
        """Hand one order to the town, which answers as the game mod would."""

        del token
        environment = self._environment
        order = environment.town.take_order(
            action,
            command_id=command.command_id,
            based_on=command.based_on_revision.telemetry_sequence or 0,
            sequence=environment._sequence + 1,
        )
        if order.ended_at is not None:
            environment._note(order)
        if order.status is NativeCommandStatus.ACCEPTED:
            # Giving somebody an order sets a paused game going again.
            environment.world.paused = False
        return await self._finish(
            action,
            command,
            message=f"The town answered {order.status.value}: {order.reason}.",
            order=order,
        )

    async def _finish(
        self,
        action: Action,
        command: CommandDispatchContext,
        *,
        message: str,
        primitive_actions: int = 1,
        semantic: SemanticActionReceipt | None = None,
        order: Order | None = None,
    ) -> Transition:
        started = datetime.now(UTC)
        environment = self._environment
        environment._step_index += 1
        terminated = False
        success: bool | None = None
        if not environment.world.alive:
            terminated = True
            success = False
            environment._events.append("The mock character died.")
        elif environment.world.elapsed_minutes >= 1440:
            terminated = True
            success = True
            environment._events.append("The mock character survived one in-game day.")
        observation = await environment.observe()
        taken = order is None or order.status is not NativeCommandStatus.REJECTED
        receipt = ActionReceipt(
            action=action,
            control_mode=environment.control_mode,
            accepted=taken,
            executed=taken,
            dry_run=False,
            started_at=started,
            finished_at=datetime.now(UTC),
            primitive_actions=primitive_actions,
            message=message,
            semantic=semantic,
            native_acknowledgement=order.acknowledgement() if order is not None else None,
            command_id=command.command_id,
            started_after_revision=command.based_on_revision,
            completed_at_revision=observation.world_revision,
            causal_revision_advanced=observation.world_revision.is_later_than(
                command.based_on_revision
            ),
        )
        return Transition(
            receipt=receipt,
            observation=observation,
            terminated=terminated,
            success=success,
            events=observation.events,
        )

    exit_current_building = _town_order
    go_to_place = _town_order
    produce_resource_output = _town_order
    open_trade_window = _town_order
    transfer_item = _town_order
    close_active_interface = _town_order
    # Nothing below changes the town, and it does not claim otherwise: none of
    # these is among the capabilities it reports, so none is ever offered.
    move_in_direction = _record
    move_to_character = _record
    perform_context_action = _record
    perform_character_order = _record
    perform_object_order = _record
    regroup_with_squad_member = _record
    respond_to_immediate_threat = _record
    activate_ui_control = _record
    confirm_character_editor = _record
    select_dialogue_option = _record
    select_squad_member_exact = _record
    add_squad_member_to_selection = _record
    remove_squad_member_from_selection = _record
    select_platoon = _record
    assign_character_to_platoon = _record
    split_character_to_new_platoon = _record
    clear_character_jobs = _record
    shift_into_body = _record
    survey_local_resources = _record
    travel_to_map_destination = _record


class MockEnvironment(AgentEnvironment):
    """Small deterministic world for testing the full agent loop off-game."""

    def __init__(
        self,
        config: MockConfig,
        run_dir: Path,
        run_id: str,
        control_mode: ControlMode = ControlMode.INTERFACE_ONLY,
    ) -> None:
        self.config = config
        self.run_dir = run_dir
        self.run_id = run_id
        self.control_mode = control_mode
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._rng = random.Random(config.seed)
        self._step_index = 0
        self._sequence = 0
        self._frame_sequence = 0
        self._events: list[str] = []
        self._last_observation: Observation | None = None
        self.world = self._new_world()
        self.town = self._new_town()
        self._diary: list[str] = []
        self._mechanics = MockOperationPort(self)

    @property
    def operation_mechanics(self) -> MockOperationPort:
        return self._mechanics

    def _new_world(self) -> MockWorld:
        return MockWorld(
            location=self.config.start_location,
            hunger=self.config.start_hunger,
        )

    def _new_town(self) -> MockTown:
        return MockTown(
            carrying=Counter(
                {
                    MEAL: self.config.start_food_items,
                    FIRST_AID_KIT: self.config.start_first_aid_kits,
                }
            ),
            money=self.config.start_cats,
        )

    @property
    def _minutes_into_the_day(self) -> int:
        return int(self.config.start_minute_of_day + self.world.elapsed_minutes) % 1440

    async def reset(self, *, seed: int | None = None) -> Observation:
        if seed is not None:
            self._rng.seed(seed)
        else:
            self._rng.seed(self.config.seed)
        self._step_index = 0
        self._sequence = 0
        self._frame_sequence = 0
        self._events = ["Episode reset in the mock world."]
        self.world = self._new_world()
        self.town = self._new_town()
        self._diary = []
        return await self.observe()

    async def observe(self) -> Observation:
        return await self._observe(capture=True)

    async def observe_without_capture(self) -> Observation:
        return await self._observe(capture=False)

    async def _observe(self, *, capture: bool) -> Observation:
        self._sequence += 1
        if self.town.current_order is not None and not self.world.paused:
            # The clock runs while somebody is carrying out an order, by the same
            # amount each time anybody looks, so a slow computer and a quick one
            # play the same day.
            self._advance_time(MINUTES_PER_LOOK)
        screenshot = None
        screenshot_hash = None
        if capture:
            self._frame_sequence += 1
            screenshot = self._render_screenshot()
            screenshot_hash = hashlib.sha256(screenshot.read_bytes()).hexdigest()
        nearby: list[NearbyEntity] = []
        if self.world.hostile_nearby:
            nearby.append(
                NearbyEntity(
                    id="mock:hungry-bandit",
                    name="Hungry Bandit",
                    kind="character",
                    faction="Hungry Bandits",
                    disposition=Disposition.HOSTILE,
                    distance=self.world.distance_to_hostile,
                    visible=True,
                    conscious=True,
                    law=NOTHING_ON_RECORD,
                    protected_by_law=False,
                )
            )
        nearby.extend(self.town.people())
        minute_of_day = self._minutes_into_the_day
        inventories = self.town.open_inventories()
        telemetry = TelemetrySnapshot(
            sequence=self._sequence,
            captured_at=datetime.now(UTC),
            source="mock",
            identity_session_id=self.run_id,
            capabilities=[
                "camera.position",
                "camera.recovery",
                "game.pause",
                "game.speed",
                "game.time",
                "game.money",
                "game.location",
                "roster.basic",
                "roster.current_goal",
                "roster.hunger",
                "roster.health",
                "nearby.visible_entities",
                "nearby.characters",
                "identity.stable_handles",
                "roster.indoors",
                "ui.inventory",
                "ui.visible_controls",
                "world.context_targets",
                "world.places",
                "world.resource_operators",
                *(
                    TOWN_CONTROL_CAPABILITIES
                    if self.control_mode is ControlMode.NATIVE_ASSISTED
                    else ()
                ),
            ],
            controller_commands=NativeControlState(
                available=True, commands=self.town.acknowledgements()
            )
            if self.control_mode is ControlMode.NATIVE_ASSISTED
            else NativeControlState(),
            game=GameState(
                loaded=True,
                paused=self.world.paused,
                speed_multiplier=float(self.world.speed),
                day=self._day,
                hour=minute_of_day // 60,
                minute=minute_of_day % 60,
                elapsed_minutes=self.world.elapsed_minutes,
                money=self.town.money,
                location_name=self.world.location,
            ),
            camera=CameraState(
                position=Vec3(x=0.0, y=22.0, z=0.0),
                center=self.town.position,
            ),
            ui=UIState(
                active_screen="inventory" if inventories else "world",
                open_inventory_windows=len(inventories),
                open_inventories=inventories,
                open_inventories_complete=True,
                modal_open=False,
                character_editor_open=False,
                dialogue_open=False,
                prospecting_window_open=False,
                client_width=1280,
                client_height=720,
                visible_controls=[
                    VisibleUIControl(
                        label="Wanderer",
                        role="text",
                        bounds=NormalizedPointerBounds(
                            min_x=0.30, min_y=0.84, max_x=0.38, max_y=0.95
                        ),
                    ),
                    VisibleUIControl(
                        label="[Wanderer]",
                        role="text",
                        bounds=NormalizedPointerBounds(
                            min_x=0.47, min_y=0.45, max_x=0.55, max_y=0.49
                        ),
                    ),
                    VisibleUIControl(
                        label="Floor 0",
                        role="text",
                        bounds=NormalizedPointerBounds(
                            min_x=0.70, min_y=0.69, max_x=0.74, max_y=0.72
                        ),
                    ),
                    VisibleUIControl(
                        label="mock_FloorArrowUp",
                        role="button",
                        bounds=NormalizedPointerBounds(
                            min_x=0.70, min_y=0.66, max_x=0.73, max_y=0.69
                        ),
                    ),
                    VisibleUIControl(
                        label="mock_FloorArrowDown",
                        role="button",
                        bounds=NormalizedPointerBounds(
                            min_x=0.70, min_y=0.72, max_x=0.73, max_y=0.75
                        ),
                    ),
                ],
            ),
            primary_character_id=WANDERER_ID,
            selected_character_ids=[WANDERER_ID],
            selected_character_ids_complete=True,
            roster_complete=True,
            roster=[
                CharacterState(
                    id=WANDERER_ID,
                    name="Wanderer",
                    alive=self.world.alive,
                    conscious=self.world.conscious,
                    down=not self.world.conscious,
                    in_combat=self.world.hostile_nearby,
                    position=self.town.position,
                    indoors=self.town.inside is not None,
                    movement_speed=18.0 if self.world.conscious else 0.0,
                    hunger=self.world.hunger,
                    bleeding_rate=self.world.bleeding_rate,
                    food_items=self.town.carrying[MEAL],
                    first_aid_kits=self.town.carrying[FIRST_AID_KIT],
                    current_goal="Survive one day",
                    inventory=[
                        InventoryItem(
                            name=name, quantity=count, stolen=False, illegal_here=False
                        )
                        for name, count in sorted(self.town.carrying.items())
                        if count > 0
                    ],
                    inventory_complete=True,
                    law=NOTHING_ON_RECORD,
                )
            ],
            nearby_entities=nearby,
            nearby_entities_complete=True,
            places=self.town.places(minute_of_day),
            places_complete=True,
            world_targets=self.town.world_targets(),
            world_targets_complete=True,
        )
        events = list(self._events)
        self._events.clear()
        observation = Observation(
            run_id=self.run_id,
            step_index=self._step_index,
            mode="mock",
            control_mode=self.control_mode,
            world_revision=WorldStateRevision(
                telemetry_sequence=self._sequence,
                frame_sequence=self._frame_sequence if capture else None,
                capability_epoch=1,
            ),
            telemetry=telemetry,
            telemetry_stale=False,
            telemetry_age_seconds=0.0,
            screenshot_path=screenshot,
            screenshot_sha256=screenshot_hash,
            events=events,
        )
        self._last_observation = observation
        return observation

    def _apply_semantic_action(
        self,
        action: ApproachDialogueTargetAction,
    ) -> tuple[str, SemanticActionReceipt | None]:
        """Bind a semantic action against mock state and record what it resolved to.

        The mock world has no dialogue partners of its own, so this exists to
        keep the contract path honest off-game: the same binding that gates live
        execution decides the outcome here, and an unbindable reference is a
        recorded no-op rather than a silent success.
        """

        observation = self._last_observation
        if observation is None:
            return (f"Mock {action.kind} had no current observation to bind against.", None)
        definition = definition_for(action)
        if definition is None:
            return (f"Unknown semantic action {action.kind}.", None)
        try:
            bound = OPERATION_BINDING_AUTHORITY.bind(
                action,
                observation,
                affordance=None,
            )
        except ValueError as exc:
            return (
                f"Mock {action.kind} bound to nothing and changed no state: {exc}",
                SemanticActionReceipt(
                    action_kind=action.kind,
                    contract_version=definition.version,
                    source_revision=observation.world_revision,
                    revalidation=str(exc),
                ),
            )
        binding = bound.binding
        assert not isinstance(binding, BindingFailure)
        target_id: str | None = None
        if isinstance(binding, BoundActor):
            target_id = binding.target_id
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=definition.version,
            target_id=target_id,
            source_revision=binding.source_revision,
            revalidation=binding.reason,
        )
        return (
            f"Mock {action.kind} resolved its reference: {binding.reason}",
            semantic,
        )

    @property
    def _day(self) -> int:
        started = self.config.start_minute_of_day + self.world.elapsed_minutes
        return int(started // 1440) + 1

    def _note(self, order: Order) -> None:
        happened = what_happened(order)
        if happened is not None:
            clock = self._minutes_into_the_day
            self._diary.append(f"{clock // 60:02d}:{clock % 60:02d}  {happened}")

    def _advance_time(self, minutes: float) -> None:
        if self.world.paused:
            self._events.append("Time did not advance because the mock game is paused.")
            return
        scaled = max(0.0, minutes * self.world.speed)
        self.world.elapsed_minutes += scaled
        order = self.town.current_order
        self.town.advance(
            scaled, minute_of_day=self._minutes_into_the_day, sequence=self._sequence
        )
        if order is not None and order.ended_at is not None:
            self._note(order)
        self.world.hunger = max(0.0, self.world.hunger - scaled * 0.00075)
        if self.world.bleeding_rate > 0:
            self.world.health -= self.world.bleeding_rate * scaled * 0.08
        if self.world.hunger <= 0:
            self.world.health -= scaled * 0.2
        if self.config.random_events and not self.world.hostile_nearby:
            event_probability = min(0.35, scaled / 600.0)
            if self._rng.random() < event_probability:
                self.world.hostile_nearby = True
                self.world.distance_to_hostile = self._rng.uniform(18.0, 45.0)
                self._events.append("A mock Hungry Bandit appeared nearby.")
        if self.world.hostile_nearby and scaled > 0:
            distance = self.world.distance_to_hostile or 30.0
            distance -= scaled * 0.08
            self.world.distance_to_hostile = distance
            if distance <= 0:
                damage = self._rng.uniform(8.0, 22.0)
                self.world.health -= damage
                self.world.bleeding_rate = max(self.world.bleeding_rate, 0.8)
                self.world.hostile_nearby = False
                self.world.distance_to_hostile = None
                self._events.append(f"The bandit struck for {damage:.1f} mock damage.")
        if self.world.health <= 0:
            self.world.alive = False
            self.world.conscious = False

    def _render_screenshot(self) -> Path:
        path = self.run_dir / f"mock_frame_{self._sequence:05d}.png"
        order = self.town.current_order
        draw_town(
            self.town,
            title=self.world.location,
            minute_of_day=self._minutes_into_the_day,
            day=self._day,
            health=self.world.health,
            doing=None if order is None else what_is_happening(order),
            hostile_distance=(
                self.world.distance_to_hostile if self.world.hostile_nearby else None
            ),
            diary=self._diary,
        ).save(path)
        return path

    async def close(self) -> None:
        return None
