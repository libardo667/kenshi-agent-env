import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from operation_test_support import execute_operation
from unreadable_snapshot_mod import UnreadableSnapshotMod

from kenshi_agent.affordances import OperationBindingError
from kenshi_agent.config import CaptureConfig, ControlsConfig, RuntimeConfig
from kenshi_agent.control.base import InputController, PrimitiveInputAction, WindowRect
from kenshi_agent.core.authority import AuthorizationCode
from kenshi_agent.core.operation import (
    AddSquadMemberToSelectionAction,
    ApproachDialogueTargetAction,
    AssignCharacterToPlatoonAction,
    ClickAction,
    ControlMode,
    ExitCurrentBuildingAction,
    HotkeyAction,
    KeyAction,
    MouseButton,
    MoveInDirectionAction,
    MoveToCharacterAction,
    OpenTradeWindowAction,
    PauseAction,
    PerformCharacterOrderAction,
    PerformContextAction,
    ProduceResourceOutputAction,
    RegroupWithSquadMemberAction,
    RemoveSquadMemberFromSelectionAction,
    RespondToImmediateThreatAction,
    SelectPlatoonAction,
    SelectSquadMemberExactAction,
    SetSpeedAction,
    SplitCharacterToNewPlatoonAction,
    SurveyLocalResourcesAction,
    ThreatResponseStrategy,
    TravelToMapDestinationAction,
)
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    AdvertisedTaskSource,
    CharacterState,
    ContextActionKind,
    Disposition,
    GameState,
    InventoryItem,
    KnownMapDestination,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
    NearbyEntity,
    NormalizedPointerBounds,
    Place,
    PlatoonState,
    TelemetrySnapshot,
    UIState,
    Vec2,
    Vec3,
    VisibleUIControl,
    WorldTarget,
)
from kenshi_agent.core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    NativeCommandRequest,
)
from kenshi_agent.env.live import LiveEnvironment
from kenshi_agent.execution.handlers import kenshi_surface
from kenshi_agent.telemetry import TelemetryRead, TelemetryReader, TelemetryReadError


class PulseTelemetry:
    def __init__(
        self,
        *,
        auto_pause_after_reads: int | None = None,
        stale: bool = False,
    ) -> None:
        self.paused = True
        self.speed_multiplier = 0.0
        self.sequence = 0
        self.auto_pause_after_reads = auto_pause_after_reads
        self.stale = stale
        self.capabilities: list[str] = []
        self.controller_commands = NativeControlState()
        self.path = Path("telemetry.json")
        self.max_age_seconds = 3.0
        self.elapsed_minutes = 0.0

    def read_clock(self) -> TelemetryRead:
        return self.read()

    def read(self) -> TelemetryRead:
        self.sequence += 1
        if (
            self.auto_pause_after_reads is not None
            and self.sequence >= self.auto_pause_after_reads
            and not self.paused
        ):
            self.paused = True
        return TelemetryRead(
            snapshot=TelemetrySnapshot(
                sequence=self.sequence,
                captured_at=datetime.now(UTC),
                capabilities=self.capabilities,
                game=GameState(
                    loaded=True,
                    paused=self.paused,
                    speed_multiplier=self.speed_multiplier,
                    elapsed_minutes=self.elapsed_minutes,
                ),
                controller_commands=self.controller_commands,
            ),
            age_seconds=0.0,
            stale=self.stale,
            path=Path("telemetry.json"),
        )


class PulseController(InputController):
    def __init__(
        self,
        telemetry: PulseTelemetry,
        *,
        emergency_after: int | None = None,
        user_input_after: int | None = None,
        continuous_user_input: bool = False,
        client_width: int = 1920,
        client_height: int = 1080,
        ignore_speed_key_once: str | None = None,
        visible_titles: list[str] | None = None,
    ) -> None:
        self.telemetry = telemetry
        self.actions: list[PrimitiveInputAction] = []
        self.emergency_after = emergency_after
        self.emergency_checks = 0
        self.user_input_after = user_input_after
        self.user_input_checks = 0
        self.continuous_user_input = continuous_user_input
        self.client_width = client_width
        self.client_height = client_height
        self.ignore_speed_key_once = ignore_speed_key_once
        self.ignored_speed_key = False
        self.visible_titles = visible_titles

    def focus_window(self) -> None:
        return None

    async def execute(self, action: PrimitiveInputAction) -> ActionReceipt:
        self.actions.append(action)
        ignore_speed_key = (
            isinstance(action, KeyAction)
            and action.key == self.ignore_speed_key_once
            and not self.ignored_speed_key
        )
        if ignore_speed_key:
            self.ignored_speed_key = True
        if not ignore_speed_key and isinstance(action, KeyAction) and action.key == "space":
            self.telemetry.paused = not self.telemetry.paused
        if not ignore_speed_key and isinstance(action, KeyAction) and action.key == "f2":
            self.telemetry.paused = False
            self.telemetry.speed_multiplier = 1.0
        if (
            not ignore_speed_key
            and isinstance(action, KeyAction)
            and action.key in {"f3", "f4"}
            and not self.telemetry.paused
        ):
            self.telemetry.speed_multiplier = 3.0 if action.key == "f3" else 5.0
        if (
            isinstance(action, ClickAction)
            and action.button == MouseButton.LEFT
            and action.x == 0.765
            and action.y == 0.723
        ):
            self.telemetry.paused = True
        if (
            isinstance(action, ClickAction)
            and action.button == MouseButton.LEFT
            and action.x == 0.792
            and action.y == 0.723
        ):
            self.telemetry.paused = False
        now = datetime.now(UTC)
        return ActionReceipt(
            action=action,
            accepted=True,
            executed=True,
            dry_run=False,
            started_at=now,
            finished_at=now,
            primitive_actions=3 if isinstance(action, ClickAction) else 1,
            message="test input",
        )

    def emergency_stop_pressed(self, key: str) -> bool:
        del key
        self.emergency_checks += 1
        return self.emergency_after is not None and self.emergency_checks >= self.emergency_after

    def user_input_detected(self) -> bool:
        self.user_input_checks += 1
        return self.user_input_after is not None and self.user_input_checks >= self.user_input_after

    def continuous_user_input_detected(self) -> bool:
        return self.continuous_user_input

    def visible_window_titles(self) -> list[str]:
        if self.visible_titles is not None:
            return self.visible_titles
        return super().visible_window_titles()

    def client_rect(self) -> WindowRect:
        return WindowRect(
            left=0,
            top=0,
            right=self.client_width,
            bottom=self.client_height,
        )


def _authorized_for(observation, action) -> dict[str, object]:
    """Recipient basis kwargs for one action against one observation.

    Native dispatch refuses a command that cannot say who it is for, so a test
    that exercises the wire has to authorize one - which is the point: an
    unauthorized command reaching delivery is the failure being prevented.

    The scope is read from the action's own definition rather than assumed;
    assuming `current_selection` here would authorize an explicit-recipient
    operation against the wrong basis and prove nothing.
    """

    from kenshi_agent.operation_definitions import capture_recipient_basis, definition_for

    definition = definition_for(action)
    assert definition is not None
    basis = capture_recipient_basis(definition, action, observation)
    assert basis is not None
    return {
        "authored_recipient_scope": basis.scope.value,
        "authored_primary": basis.primary,
        "authored_selection": list(basis.selection),
        "authored_explicit_recipients": list(basis.explicit_recipients),
    }


def live_environment(
    tmp_path: Path,
    telemetry: PulseTelemetry,
    controller: PulseController,
    *,
    control_mode: ControlMode = ControlMode.INTERFACE_ONLY,
) -> LiveEnvironment:
    return LiveEnvironment(
        run_id="pulse-test",
        run_dir=tmp_path,
        telemetry=telemetry,  # type: ignore[arg-type]
        controller=controller,
        runtime_config=RuntimeConfig(settle_seconds=0.0, objective="Explore nearby."),
        controls_config=ControlsConfig(
            post_input_delay_seconds=0.0,
            # A real live movement config declares its calibrated client size;
            # the default PulseController renders at this exact size.
            calibrated_client_width=1920,
            calibrated_client_height=1080,
        ),
        capture_config=CaptureConfig(enabled=False),
        execute_actions=True,
        emergency_stop_key="f12",
        control_mode=control_mode,
    )


def test_live_close_causally_pauses_once_and_is_idempotent(tmp_path: Path) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = False
        telemetry.capabilities = ["game.pause"]
        controller = PulseController(telemetry)
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )

        outcome = await environment.close()
        repeated = await environment.close()

        assert outcome.status == "pause_confirmed"
        assert outcome.initial_sequence is not None
        assert outcome.confirmed_sequence is not None
        assert outcome.confirmed_sequence > outcome.initial_sequence
        assert outcome.input_attempted is True
        assert outcome.input_executed is True
        assert repeated == outcome
        assert controller.actions == [KeyAction(key="space")]
        assert telemetry.paused is True

    asyncio.run(scenario())


def test_live_close_pauses_a_world_whose_snapshot_cannot_be_read(
    tmp_path: Path,
) -> None:
    """One unexpected row must not leave the squad in a running world."""

    async def scenario() -> None:
        mod = UnreadableSnapshotMod(tmp_path)
        reader = TelemetryReader(mod.telemetry_path, retries=1)
        with pytest.raises(TelemetryReadError):
            reader.read()
        environment = live_environment(
            tmp_path,
            reader,  # type: ignore[arg-type]
            PulseController(PulseTelemetry()),
        )

        answering = asyncio.create_task(mod.answer())
        outcome = await environment.close()
        answering.cancel()

        assert mod.paused is True
        assert outcome.status == "pause_confirmed"

    asyncio.run(scenario())


OLD_ANSWER = NativeCommandAcknowledgement(
    command_id="cmd-" + "a" * 32,
    command="pause",
    status=NativeCommandStatus.COMPLETED,
    reason="world_paused",
    selected_character_ids=[],
    based_on_telemetry_sequence=0,
    acknowledged_at_telemetry_sequence=1,
    accepted_at_telemetry_sequence=1,
    terminal_at_telemetry_sequence=1,
).model_dump(mode="json")


def old_answers(count: int = 1, **changes: object) -> Callable[[dict[str, Any]], None]:
    def add(control: dict[str, Any]) -> None:
        control["commands"] += [
            {**OLD_ANSWER, "command_id": f"cmd-{number:032x}", **changes}
            for number in range(count)
        ]

    return add


@pytest.mark.parametrize(
    "odd_answers",
    [
        pytest.param(old_answers(command="a_newer_command"), id="unknown command"),
        pytest.param(old_answers(newer_field=1), id="unknown field"),
        pytest.param(old_answers(count=30), id="too many"),
        pytest.param(lambda control: control.update(newer_field=1), id="unknown key"),
    ],
)
def test_live_close_pauses_whatever_else_the_mod_answered(
    tmp_path: Path, odd_answers: Callable[[dict[str, Any]], None]
) -> None:
    async def scenario() -> None:
        mod = UnreadableSnapshotMod(tmp_path, odd_answers=odd_answers)
        environment = live_environment(
            tmp_path,
            TelemetryReader(mod.telemetry_path, retries=1),  # type: ignore[arg-type]
            PulseController(PulseTelemetry()),
        )
        answering = asyncio.create_task(mod.answer())
        outcome = await environment.close()
        answering.cancel()

        assert mod.paused is True
        assert outcome.status == "pause_confirmed"

    asyncio.run(scenario())


def test_a_pause_during_a_run_needs_only_the_clock(tmp_path: Path) -> None:
    async def scenario() -> None:
        mod = UnreadableSnapshotMod(tmp_path)
        environment = live_environment(
            tmp_path,
            TelemetryReader(mod.telemetry_path, retries=1),  # type: ignore[arg-type]
            PulseController(PulseTelemetry()),
            control_mode=ControlMode.NATIVE_ASSISTED,
        )
        observation = await environment.reset()
        assert observation.telemetry is None
        command = CommandDispatchContext(
            command_id="cmd-" + "8" * 32,
            based_on_revision=observation.world_revision,
        )
        answering = asyncio.create_task(mod.answer())
        mechanics = environment.operation_mechanics
        transition = await mechanics.control_pause(PauseAction(paused=True), command=command)
        assert mod.paused is True
        assert transition.receipt.executed is True

        mod.paused = False
        mod.publish()
        ordinary = await mechanics.pause(
            PauseAction(paused=True), command=command, token=None
        )
        answering.cancel()
        assert mod.paused is True
        assert ordinary.receipt.executed is True

    asyncio.run(scenario())


def test_a_steam_error_during_play_is_not_a_crash(tmp_path: Path) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = True
        telemetry.capabilities = ["game.pause"]
        controller = PulseController(
            telemetry, visible_titles=["Kenshi 1.0.65", "Steam - Error"]
        )
        environment = live_environment(tmp_path, telemetry, controller)

        observation = await environment.observe_without_capture()
        outcome = await environment.close()

        assert not any("terminal_window" in event for event in observation.events)
        assert outcome.status == "pause_confirmed"

    asyncio.run(scenario())


def test_terminal_crash_invalidates_frozen_pause_and_emits_no_input(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = True
        telemetry.capabilities = ["game.pause"]
        controller = PulseController(
            telemetry,
            visible_titles=["Kenshi 1.0.65", "Kenshi has crashed"],
        )
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )

        observation = await environment.observe_without_capture()
        outcome = await environment.close()

        assert "terminal_window_detected: Kenshi has crashed" in observation.events
        assert outcome.status == "pause_unverified"
        assert "Kenshi has crashed" in outcome.reason
        assert outcome.input_attempted is False
        assert controller.actions == []

    asyncio.run(scenario())


def test_live_close_emits_no_input_without_fresh_pause_authority(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry(stale=True)
        telemetry.paused = False
        telemetry.capabilities = ["game.pause"]
        controller = PulseController(telemetry)
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )

        outcome = await environment.close()

        assert outcome.status == "pause_unverified"
        assert outcome.input_attempted is False
        assert outcome.input_executed is False
        assert controller.actions == []
        assert telemetry.paused is False

    asyncio.run(scenario())


def test_live_close_does_not_trust_paused_without_pause_capability(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = True
        telemetry.capabilities = []
        controller = PulseController(telemetry)
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )

        outcome = await environment.close()

        assert outcome.status == "pause_unverified"
        assert outcome.input_attempted is False
        assert controller.actions == []

    asyncio.run(scenario())


def test_live_close_reports_unverified_when_pause_has_no_causal_effect(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = False
        telemetry.capabilities = ["game.pause"]
        # The controller receives the safety key, but the authoritative
        # telemetry source never observes an effect from it.
        controller = PulseController(PulseTelemetry())
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )
        environment.final_pause_timeout_seconds = 0.01

        outcome = await environment.close()

        assert outcome.status == "pause_unverified"
        assert outcome.input_attempted is True
        assert outcome.input_executed is True
        assert outcome.confirmed_sequence is None
        assert controller.actions == [KeyAction(key="space")]
        assert telemetry.paused is False

    asyncio.run(scenario())


def test_control_pause_remains_available_after_human_input_without_a_plan_token(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        telemetry.paused = False
        telemetry.capabilities = ["game.pause"]
        controller = PulseController(telemetry, continuous_user_input=True)
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )
        observation = await environment.reset()

        transition = await environment.operation_mechanics.control_pause(
            PauseAction(paused=True),
            command=CommandDispatchContext(
                command_id="cmd-" + "0" * 32,
                based_on_revision=observation.world_revision,
            ),
        )

        assert telemetry.paused is True
        assert controller.actions == [KeyAction(key="space")]
        assert transition.receipt.executed
        assert transition.receipt.causal_revision_advanced is True
        assert "human_input_detected" in transition.observation.events

    asyncio.run(scenario())


def test_live_observation_reports_human_input_and_emergency_stop(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        telemetry = PulseTelemetry()
        controller = PulseController(
            telemetry,
            emergency_after=1,
            continuous_user_input=True,
        )
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
        )

        current = await environment.reset()

        assert "human_input_detected" in current.events
        assert "emergency_stop_detected" in current.events

    asyncio.run(scenario())


def test_set_speed_starts_a_paused_world_at_one_x_without_touching_the_keyboard(
    tmp_path: Path,
) -> None:
    """The direct live clock surface is now normal-speed-only and native.

    This replaces a test that asserted the keystroke composite -- f2 first to
    resume, then the gear key -- which existed because Kenshi's speed keys
    select a rate without resuming. `GameWorld::setGameSpeed` plus `userPause`
    does both. Faster native gears are exercised only inside the resource
    operation's exact stationary gate tests below.
    """

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = ["game.pause", "game.speed"]
        telemetry.paused = True

        await environment.reset()
        transition = await execute_operation(environment, SetSpeedAction(speed=1))

        assert [
            action.key for action in controller.actions if isinstance(action, KeyAction)
        ] == []
        assert transition.receipt.primitive_actions == 0
        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "set_speed"
        assert controller.time_control_request.speed_multiplier == 1.0
        assert telemetry.paused is False

    asyncio.run(scenario())


def test_set_speed_dispatches_faster_native_playback_gears_directly(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = ["game.pause", "game.speed"]
        telemetry.paused = False
        telemetry.speed_multiplier = 1.0

        await environment.reset()
        transition = await execute_operation(environment, SetSpeedAction(speed=3))

        assert transition.receipt.accepted is True
        assert transition.receipt.executed is True
        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "set_speed"
        assert controller.time_control_request.speed_multiplier == 5.0
        assert controller.actions == []

    asyncio.run(scenario())


def test_engage_threat_intent_owns_normal_speed_playback(tmp_path: Path) -> None:
    async def scenario() -> None:
        class ThreatTelemetry(PulseTelemetry):
            def read(self) -> TelemetryRead:
                result = super().read()
                return replace(
                    result,
                    snapshot=result.snapshot.model_copy(
                        update={
                            "capabilities": [
                                "game.pause",
                                "game.speed",
                                "nearby.visible_entities",
                                "roster.health",
                                "control.move_in_direction",
                            ],
                            "ui": UIState(),
                            "primary_character_id": "entity-bark",
                            "selected_character_ids": ["entity-bark"],
                            "roster": [
                                CharacterState(
                                    id="entity-bark",
                                    name="Bark",
                                    alive=True,
                                    conscious=True,
                                    down=False,
                                    getting_eaten=False,
                                    blood=100.0,
                                    position=Vec3(x=0.0, y=0.0, z=0.0),
                                )
                            ],
                            "nearby_entities": [
                                NearbyEntity(
                                    id="hostile-1",
                                    name="Bandit",
                                    disposition=Disposition.HOSTILE,
                                    visible=True,
                                    conscious=True,
                                    distance=10.0,
                                    position=Vec3(x=10.0, y=0.0, z=0.0),
                                )
                            ],
                        }
                    ),
                )

        telemetry = ThreatTelemetry()
        controller = PulseController(telemetry)
        environment = live_environment(
            tmp_path,
            telemetry,
            controller,
            control_mode=ControlMode.NATIVE_ASSISTED,
        )

        await environment.reset()
        action = RespondToImmediateThreatAction(
            actor_id="entity-bark",
            strategy=ThreatResponseStrategy.ENGAGE,
        )
        transition = await execute_operation(environment, action)

        assert [
            primitive.key for primitive in controller.actions if isinstance(primitive, KeyAction)
        ] == ["f2"]
        assert telemetry.paused is False
        assert telemetry.speed_multiplier == 1.0
        assert transition.receipt.action == action
        assert transition.receipt.semantic is not None
        assert transition.receipt.semantic.target_id == "entity-bark"

    asyncio.run(scenario())


class NativePulseTelemetry(PulseTelemetry):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.capabilities = [
            "game.pause",
            "game.speed",
            "control.approach_vendor",
            "identity.stable_handles",
            "nearby.characters",
            "nearby.roles",
            "ui.visible_controls",
            "world.context_targets",
            "world.resource_operators",
            "world.context_target_screen_positions",
            "control.perform_context_action",
            "control.produce_resource_output",
        ]
        self.target_distance: float | None = None
        self.target_screen_position: Vec2 | None = None
        self.squad_target_portrait_bounds: NormalizedPointerBounds | None = None
        self.world_target_screen_position: Vec2 | None = None
        self.target_visible: bool | None = None
        self.vendor_advertised_tasks: list[AdvertisedTask] = []
        self.dialogue_target_id: str | None = None
        self.indoors = False
        self.first_aid_target_enabled = False
        self.known_map_destinations: list[KnownMapDestination] = []
        self.places: list[Place] = []
        self.selected_character_id = "entity-selected"
        self.selected_character_ids = ["entity-selected"]
        self.platoons: list[PlatoonState] = []
        self.platoons_complete = False
        self.active_platoon_id: str | None = None
        self.selected_platoon_id: str | None = None
        self.ruka_platoon_id: str | None = None
        self.ruka_conscious = False
        self.ruka_down = True
        self.resource_operator_ids: list[str] = []
        # Called before each read, so a command delivered by the request file
        # alone is answered. The plug-in dispatches on the file changing as
        # well as on the file watcher, and time control uses only the file --
        # a double that answers exclusively on a keystroke cannot represent a
        # command that sends none.
        self.on_read: Callable[[], None] | None = None

    def read_clock(self) -> TelemetryRead:
        return self.read()

    def read(self) -> TelemetryRead:
        if self.on_read is not None:
            self.on_read()
        self.sequence += 1
        return TelemetryRead(
            snapshot=TelemetrySnapshot(
                protocol_version="2.0.0",
                sequence=self.sequence,
                captured_at=datetime.now(UTC),
                identity_session_id="session-native-test",
                capabilities=self.capabilities,
                game=GameState(
                    loaded=True,
                    paused=self.paused,
                    speed_multiplier=self.speed_multiplier,
                ),
                ui=UIState(
                    active_screen=("dialogue" if self.dialogue_target_id is not None else "world"),
                    modal_open=self.dialogue_target_id is not None,
                    dialogue_open=self.dialogue_target_id is not None,
                    dialogue_target_id=self.dialogue_target_id,
                    visible_controls=(
                        [
                            VisibleUIControl(
                                label="Ruka",
                                role="text",
                                bounds=self.squad_target_portrait_bounds,
                            )
                        ]
                        if self.squad_target_portrait_bounds is not None
                        else []
                    ),
                    visible_controls_complete=True,
                ),
                platoons=self.platoons,
                roster_complete=True,
                selected_character_ids_complete=True,
                platoons_complete=self.platoons_complete,
                active_platoon_id=self.active_platoon_id,
                primary_character_id=self.selected_character_id,
                selected_character_ids=self.selected_character_ids,
                controller_commands=self.controller_commands,
                roster=[
                    CharacterState(
                        id="entity-selected",
                        name="Wanderer",
                        platoon_id=self.selected_platoon_id,
                        indoors=self.indoors,
                        alive=True,
                        conscious=True,
                        down=False,
                        position=Vec3(x=0.0, y=0.0, z=0.0),
                    ),
                    CharacterState(
                        id="entity-ruka",
                        name="Ruka",
                        platoon_id=self.ruka_platoon_id,
                        alive=True,
                        conscious=self.ruka_conscious,
                        down=self.ruka_down,
                        position=Vec3(x=500.0, y=0.0, z=750.0),
                    ),
                ],
                nearby_entities=[
                    NearbyEntity(
                        id="entity-vendor",
                        name="Barman",
                        is_animal=False,
                        has_vendor_list=True,
                        is_squad_leader=True,
                        has_dialogue=True,
                        conscious=True,
                        disposition=Disposition.NEUTRAL,
                        distance=self.target_distance,
                        screen_position=self.target_screen_position,
                    visible=self.target_visible,
                    advertised_tasks=self.vendor_advertised_tasks,
                    advertised_tasks_probed=bool(self.vendor_advertised_tasks),
                )
                ],
                world_targets=[
                    WorldTarget(
                        id="entity-copper",
                        name="Copper Resource",
                        kind="natural_resource",
                        position=Vec3(x=10.0, y=0.0, z=20.0),
                        distance=30.0,
                        context_actions=[ContextActionKind.OPERATE],
                        default_task="operate_machinery",
                        mining_resource_level=0.8,
                        operator_capacity=1,
                        current_operator_ids=self.resource_operator_ids,
                        current_operators_complete=True,
                        output_inventory_complete=True,
                        screen_position=self.world_target_screen_position,
                    ),
                    *(
                        [
                            WorldTarget(
                                id="entity-ruka",
                                name="Ruka",
                                kind="squad_character",
                                position=Vec3(x=500.0, y=0.0, z=750.0),
                                distance=900.0,
                                context_actions=[ContextActionKind("first_aid")],
                                default_task="first_aid",
                            )
                        ]
                        if self.first_aid_target_enabled
                        else []
                    ),
                ],
                known_map_destinations=self.known_map_destinations,
                places=self.places,
            ),
            age_seconds=0.0,
            stale=False,
            path=self.path,
        )


class ResourceTransferPulseTelemetry(PulseTelemetry):
    def __init__(
        self,
        path: Path,
        *,
        player_inventory_open: bool = True,
        loaded_shop_trader_count: int = 0,
        selected_inventory_accepts_item: bool | None = True,
    ) -> None:
        super().__init__()
        self.path = path
        self.transferred = False
        self.player_inventory_open = player_inventory_open
        self.loaded_shop_trader_count = loaded_shop_trader_count
        self.selected_inventory_accepts_item = selected_inventory_accepts_item

    def read_clock(self) -> TelemetryRead:
        return self.read()

    def read(self) -> TelemetryRead:
        self.sequence += 1
        bounds = NormalizedPointerBounds(
            min_x=0.30,
            max_x=0.36,
            min_y=0.40,
            max_y=0.48,
        )
        return TelemetryRead(
            snapshot=TelemetrySnapshot(
                protocol_version="2.0.0",
                sequence=self.sequence,
                captured_at=datetime.now(UTC),
                identity_session_id="session-resource-transfer",
                capabilities=[
                    "identity.stable_handles",
                    "roster.inventory",
                    "ui.context_inventory_target",
                    "ui.inventory",
                    "ui.visible_controls",
                    "world.context_targets",
                ],
                game=GameState(loaded=True, paused=True),
                active_shop_trader_count=self.loaded_shop_trader_count,
                ui=UIState(
                    active_screen=("trade" if self.player_inventory_open else "inventory"),
                    modal_open=True,
                    dialogue_open=False,
                    open_inventory_windows=(2 if self.player_inventory_open else 1),
                    context_inventory_target_id="entity-copper",
                    visible_controls_complete=True,
                    visible_controls=[
                        *(
                            []
                            if self.transferred
                            else [
                                VisibleUIControl(
                                    label="Raw Iron 0",
                                    window="COPPER RESOURCE",
                                    role="item",
                                    item_name="Raw Iron",
                                    item_quantity=2,
                                    section="out",
                                    selected_inventory_accepts_item=(
                                        self.selected_inventory_accepts_item
                                    ),
                                    bounds=bounds,
                                )
                            ]
                        ),
                        *(
                            [
                                VisibleUIControl(
                                    label="close",
                                    window="WANDERER",
                                    role="button",
                                    bounds=NormalizedPointerBounds(
                                        min_x=0.70,
                                        max_x=0.72,
                                        min_y=0.20,
                                        max_y=0.24,
                                    ),
                                )
                            ]
                            if self.player_inventory_open
                            else []
                        ),
                        ],
                    ),
                primary_character_id="entity-selected",
                selected_character_ids=["entity-selected"],
                roster=[
                    CharacterState(
                        id="entity-selected",
                        name="Wanderer",
                        inventory_complete=True,
                        inventory=(
                            [
                                InventoryItem(
                                    name="Raw Iron",
                                    item_name="Raw Iron",
                                    item_quantity=2,
                                    section="main",
                                )
                            ]
                            if self.transferred
                            else []
                        ),
                    )
                ],
                world_targets=[
                    WorldTarget(
                        id="entity-copper",
                        name="Copper Resource",
                        kind="natural_resource",
                        position=Vec3(x=10.0, y=0.0, z=20.0),
                        distance=30.0,
                        context_actions=[ContextActionKind.OPERATE],
                        default_task="operate_machinery",
                    )
                ],
            ),
            age_seconds=0.0,
            stale=False,
            path=self.path,
        )


class ResourceTransferController(PulseController):
    def __init__(self, telemetry: ResourceTransferPulseTelemetry) -> None:
        super().__init__(telemetry)
        self.resource_telemetry = telemetry

    async def execute(self, action: PrimitiveInputAction) -> ActionReceipt:
        receipt = await super().execute(action)
        if isinstance(action, ClickAction) and action.button is MouseButton.RIGHT:
            self.resource_telemetry.transferred = True
        return receipt


class NativeAckController(PulseController):
    def __init__(
        self,
        telemetry: NativePulseTelemetry,
        request_path: Path,
        *,
        status: NativeCommandStatus = NativeCommandStatus.ACCEPTED,
        acknowledgement_command_id: str | None = None,
        open_dialogue_on_dispatch: bool = False,
        complete_map_travel_on_unpause: bool = False,
        complete_deferred_survey: bool = False,
        complete_deferred_character_order: bool = False,
        complete_deferred_trade_window: bool = False,
        resource_operator_on_dispatch: bool = False,
        complete_resource_after_stationary_speed: bool = False,
        reason: str | None = None,
    ) -> None:
        super().__init__(telemetry)
        self.request_path = request_path
        self.status = status
        self.acknowledgement_command_id = acknowledgement_command_id
        self.open_dialogue_on_dispatch = open_dialogue_on_dispatch
        self.complete_map_travel_on_unpause = complete_map_travel_on_unpause
        self.complete_deferred_survey = complete_deferred_survey
        self.complete_deferred_character_order = complete_deferred_character_order
        self.complete_deferred_trade_window = complete_deferred_trade_window
        self.resource_operator_on_dispatch = resource_operator_on_dispatch
        self.complete_resource_after_stationary_speed = (
            complete_resource_after_stationary_speed
        )
        self.reason = reason
        self.request_seen_by_watcher = False
        self.request: NativeCommandRequest | None = None
        self.time_control_request: NativeCommandRequest | None = None
        self.time_control_requests: list[NativeCommandRequest] = []
        self.acknowledged_command_ids: set[str] = set()

    def acknowledge_unsent_request(self) -> None:
        """Answer a request that arrived by file alone, as the plug-in does."""

        if not self.request_path.is_file():
            return
        pending = NativeCommandRequest.model_validate_json(
            self.request_path.read_bytes()
        )
        if pending.command_id in self.acknowledged_command_ids:
            current = self.telemetry.controller_commands.command_for(pending.command_id)
            if (
                self.complete_deferred_survey
                and pending.command == "survey_local_resources"
                and current is not None
                and current.status is NativeCommandStatus.ACCEPTED
            ):
                sequence = self.telemetry.sequence + 1
                self.telemetry.controller_commands = NativeControlState(
                    available=True,
                    commands=[
                        current.model_copy(
                            update={
                                "status": NativeCommandStatus.COMPLETED,
                                "reason": "resource_survey_published",
                                "terminal_at_telemetry_sequence": sequence,
                            }
                        )
                    ],
                )
            elif (
                self.complete_deferred_character_order
                and pending.command == "perform_character_order"
                and current is not None
                and current.status is NativeCommandStatus.ACCEPTED
            ):
                sequence = self.telemetry.sequence + 1
                self.telemetry.controller_commands = NativeControlState(
                    available=True,
                    commands=[
                        current.model_copy(
                            update={
                                "status": NativeCommandStatus.COMPLETED,
                                "reason": "context_task_started",
                                "terminal_at_telemetry_sequence": sequence,
                            }
                        )
                    ],
                )
            elif (
                self.complete_deferred_trade_window
                and pending.command == "open_trade_window"
                and current is not None
                and current.status is NativeCommandStatus.ACCEPTED
            ):
                sequence = self.telemetry.sequence + 1
                self.telemetry.controller_commands = NativeControlState(
                    available=True,
                    commands=[
                        current.model_copy(
                            update={
                                "status": NativeCommandStatus.COMPLETED,
                                "reason": "trade_window_open",
                                "terminal_at_telemetry_sequence": sequence,
                            }
                        )
                    ],
                )
            return
        self.acknowledged_command_ids.add(pending.command_id)
        basis = pending.based_on_revision.telemetry_sequence
        assert basis is not None
        sequence = max(self.telemetry.sequence + 1, basis + 1)
        if pending.command in {"pause", "set_speed"}:
            # Kept apart from `self.request`, which is the operation's own
            # request and what tests inspect.
            self.time_control_request = pending
            self.time_control_requests.append(pending)
            if pending.command == "pause":
                self.telemetry.paused = pending.paused
            else:
                self.telemetry.paused = False
                self.telemetry.speed_multiplier = pending.speed_multiplier
            status = NativeCommandStatus.COMPLETED
            reason = (
                ("world_paused" if pending.paused else "world_running")
                if pending.command == "pause"
                else "world_speed_set"
            )
        else:
            self.request_seen_by_watcher = True
            self.request = pending
            if (
                self.complete_deferred_character_order
                and pending.command == "perform_character_order"
            ):
                # Native character-order dispatch owns this resume before it
                # publishes accepted/issued.
                self.telemetry.paused = False
            if self.open_dialogue_on_dispatch:
                self.telemetry.dialogue_target_id = pending.target_id
            status = self.status
            reason = self.reason or (
                "issued"
                if status == NativeCommandStatus.ACCEPTED
                else status.value
            )
            if (
                self.resource_operator_on_dispatch
                and pending.command == "produce_resource_output"
                and status is NativeCommandStatus.ACCEPTED
            ):
                self.telemetry.resource_operator_ids = list(
                    pending.selected_character_ids
                )
        accepted_sequence = (
            None if status == NativeCommandStatus.REJECTED else sequence
        )
        terminal_sequence = (
            sequence
            if status
            in {
                NativeCommandStatus.REJECTED,
                NativeCommandStatus.CANCELLED,
                NativeCommandStatus.COMPLETED,
            }
            else None
        )
        existing_commands = (
            list(self.telemetry.controller_commands.commands)
            if pending.command in {"pause", "set_speed"}
            else []
        )
        if (
            self.complete_map_travel_on_unpause
            and pending.command == "set_speed"
            and self.request is not None
        ):
            updated_commands: list[NativeCommandAcknowledgement] = []
            for existing in existing_commands:
                if existing.command_id != self.request.command_id:
                    updated_commands.append(existing)
                    continue
                updated_commands.append(
                    existing.model_copy(
                        update={
                            "status": NativeCommandStatus.COMPLETED,
                            "reason": "map_destination_reached",
                            "terminal_at_telemetry_sequence": sequence,
                        }
                    )
                )
            existing_commands = updated_commands
            self.telemetry.paused = True
        if (
            self.complete_resource_after_stationary_speed
            and pending.command == "set_speed"
            and pending.speed_multiplier == 5.0
            and self.request is not None
            and self.request.command == "produce_resource_output"
        ):
            updated_commands = []
            for existing in existing_commands:
                if existing.command_id != self.request.command_id:
                    updated_commands.append(existing)
                    continue
                updated_commands.append(
                    existing.model_copy(
                        update={
                            "status": NativeCommandStatus.COMPLETED,
                            "reason": "resource_output_ready_task_released",
                            "terminal_at_telemetry_sequence": sequence,
                        }
                    )
                )
            existing_commands = updated_commands
        while len(existing_commands) >= 16:
            protected_id = self.request.command_id if self.request is not None else None
            remove_index = next(
                (
                    index
                    for index, existing in enumerate(existing_commands)
                    if existing.command_id != protected_id
                ),
                0,
            )
            existing_commands.pop(remove_index)
        self.telemetry.controller_commands = NativeControlState(
            available=True,
            commands=[
                *[
                    existing
                    for existing in existing_commands
                    if existing.command_id != pending.command_id
                ],
                NativeCommandAcknowledgement(
                    command_id=(
                        self.acknowledgement_command_id or pending.command_id
                    ),
                    command=pending.command,
                    status=status,
                    reason=reason,
                    target_id=pending.target_id,
                    context_action=pending.context_action,
                    bearing_degrees=pending.bearing_degrees,
                    distance_units=pending.distance_units,
                    minimum_output_quantity=pending.minimum_output_quantity,
                    destination_id=pending.destination_id,
                    section_name=pending.section_name,
                    save_name=pending.save_name,
                    game_start_id=pending.game_start_id,
                    selected_character_ids=pending.selected_character_ids,
                    based_on_telemetry_sequence=basis,
                    acknowledged_at_telemetry_sequence=sequence,
                    accepted_at_telemetry_sequence=accepted_sequence,
                    terminal_at_telemetry_sequence=terminal_sequence,
                )
            ],
        )

    async def execute(self, action: PrimitiveInputAction) -> ActionReceipt:
        receipt = await super().execute(action)
        if (
            self.complete_map_travel_on_unpause
            and isinstance(action, KeyAction)
            and action.key in {"space", "f2"}
            and self.request is not None
        ):
            request = self.request
            basis = request.based_on_revision.telemetry_sequence
            assert basis is not None
            acknowledgement_sequence = max(self.telemetry.sequence + 1, basis + 2)
            self.telemetry.paused = True
            self.telemetry.controller_commands = NativeControlState(
                available=True,
                commands=[
                    NativeCommandAcknowledgement(
                        command_id=request.command_id,
                        command=request.command,
                        status=NativeCommandStatus.COMPLETED,
                        reason="map_destination_reached",
                        target_id=request.target_id,
                        selected_character_ids=request.selected_character_ids,
                        based_on_telemetry_sequence=basis,
                        acknowledged_at_telemetry_sequence=acknowledgement_sequence,
                        accepted_at_telemetry_sequence=acknowledgement_sequence,
                        terminal_at_telemetry_sequence=acknowledgement_sequence,
                    )
                ],
            )
        return receipt


def native_vendor_environment(
    tmp_path: Path,
    *,
    status: NativeCommandStatus = NativeCommandStatus.ACCEPTED,
    acknowledgement_command_id: str | None = None,
    open_dialogue_on_dispatch: bool = False,
    complete_map_travel_on_unpause: bool = False,
    complete_deferred_survey: bool = False,
    complete_deferred_character_order: bool = False,
    complete_deferred_trade_window: bool = False,
    resource_operator_on_dispatch: bool = False,
    complete_resource_after_stationary_speed: bool = False,
    reason: str | None = None,
) -> tuple[LiveEnvironment, NativePulseTelemetry, NativeAckController]:
    telemetry_path = tmp_path / "telemetry.latest.json"
    request_path = tmp_path / "native_command.request.json"
    telemetry = NativePulseTelemetry(telemetry_path)
    controller = NativeAckController(
        telemetry,
        request_path,
        status=status,
        acknowledgement_command_id=acknowledgement_command_id,
        open_dialogue_on_dispatch=open_dialogue_on_dispatch,
        complete_map_travel_on_unpause=complete_map_travel_on_unpause,
        complete_deferred_survey=complete_deferred_survey,
        complete_deferred_character_order=complete_deferred_character_order,
        complete_deferred_trade_window=complete_deferred_trade_window,
        resource_operator_on_dispatch=resource_operator_on_dispatch,
        complete_resource_after_stationary_speed=(
            complete_resource_after_stationary_speed
        ),
        reason=reason,
    )
    telemetry.on_read = controller.acknowledge_unsent_request
    environment = LiveEnvironment(
        run_id="native-command-test",
        run_dir=tmp_path,
        telemetry=telemetry,  # type: ignore[arg-type]
        controller=controller,
        runtime_config=RuntimeConfig(settle_seconds=0.0),
        controls_config=ControlsConfig(
            post_input_delay_seconds=0.0,
            native_movement_pulse_seconds=0.01,
            # The continuation budget, not the pulse, is what a test with a
            # controller that never reaches a terminal actually spends: 30
            # seconds of it at a 0.01s pulse is 6000 sleeps and was a quarter of
            # the whole suite's runtime in one test.
            native_approach_max_seconds=0.2,
        ),
        capture_config=CaptureConfig(enabled=False),
        execute_actions=True,
        emergency_stop_key="f12",
        control_mode=ControlMode.NATIVE_ASSISTED,
    )
    return environment, telemetry, controller


def native_vendor_action(target_id: str = "entity-vendor") -> ApproachDialogueTargetAction:
    return ApproachDialogueTargetAction(target_id=target_id)


def test_resource_survey_waits_for_deferred_native_close_without_playback(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="resource_survey_captured",
            complete_deferred_survey=True,
        )
        telemetry.capabilities.append("control.survey_local_resources")
        initial = await environment.reset()
        action = SurveyLocalResourcesAction()

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "8" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        acknowledgement = transition.receipt.native_acknowledgement
        assert acknowledgement is not None
        assert acknowledgement.status is NativeCommandStatus.COMPLETED
        assert acknowledgement.reason == "resource_survey_published"
        assert telemetry.paused is True
        assert transition.receipt.primitive_actions == 0
        assert controller.time_control_request is None
        assert controller.actions == []

    asyncio.run(scenario())


def test_final_cleanup_uses_native_pause_without_keyboard_input(tmp_path: Path) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.paused = False

        outcome = await environment.close()

        assert outcome.status == "pause_confirmed"
        assert outcome.initial_sequence is not None
        assert outcome.confirmed_sequence is not None
        assert outcome.confirmed_sequence > outcome.initial_sequence
        assert outcome.input_attempted is False
        assert outcome.input_executed is False
        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "pause"
        assert controller.time_control_request.paused is True
        assert controller.actions == []

    asyncio.run(scenario())


def test_supervisor_pause_uses_native_command_after_human_input(tmp_path: Path) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.paused = False
        controller.continuous_user_input = True
        observation = await environment.reset()

        transition = await environment.operation_mechanics.control_pause(
            PauseAction(paused=True),
            command=CommandDispatchContext(
                command_id="cmd-" + "7" * 32,
                based_on_revision=observation.world_revision,
            ),
        )

        assert transition.receipt.executed is True
        assert transition.receipt.primitive_actions == 0
        assert transition.receipt.causal_revision_advanced is True
        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "pause"
        assert controller.time_control_request.paused is True
        assert controller.actions == []
        assert "native pause(paused=True) -> world_paused" in transition.receipt.message

    asyncio.run(scenario())


def test_squad_member_selection_uses_exact_native_identity_without_pointer_input(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="exact_squad_member_selected",
        )
        telemetry.capabilities.extend(
            [
                "control.select_squad_member",
                "control.add_squad_member_to_selection",
                "control.remove_squad_member_from_selection",
                "control.select_platoon",
                "control.assign_character_to_platoon",
                "control.split_character_to_new_platoon",
                "roster.basic",
            ]
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            SelectSquadMemberExactAction(target_id="entity-ruka"),
            command=CommandDispatchContext(
                command_id="cmd-" + "f" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, SelectSquadMemberExactAction(target_id="entity-ruka")),
            ),
        )

        assert controller.request is not None
        assert controller.request.command == "select_squad_member"
        assert controller.request.selected_character_ids == ["entity-selected"]
        assert controller.request.target_id == "entity-ruka"
        assert controller.actions == []
        assert transition.receipt.native_acknowledgement is not None
        assert transition.receipt.native_acknowledgement.status is NativeCommandStatus.COMPLETED
        assert transition.receipt.semantic is not None
        assert transition.receipt.semantic.target_id == "entity-ruka"
        assert transition.receipt.semantic.resolved_bounds is None

    asyncio.run(scenario())


def test_exact_native_selection_collapses_a_current_squad_group(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="exact_squad_member_selected",
        )
        telemetry.capabilities.extend(
            [
                "control.select_squad_member",
                "roster.basic",
            ]
        )
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            SelectSquadMemberExactAction(target_id="entity-ruka"),
            command=CommandDispatchContext(
                command_id="cmd-" + "a" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, SelectSquadMemberExactAction(target_id="entity-ruka")),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "select_squad_member"
        assert controller.request.selected_character_ids == [
            "entity-selected",
            "entity-ruka",
        ]
        assert controller.request.target_id == "entity-ruka"

    asyncio.run(scenario())


def test_native_character_movement_carries_the_complete_selected_group(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities.extend(["control.move_to_character"])
        telemetry.ruka_conscious = True
        telemetry.ruka_down = False
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            MoveToCharacterAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "b" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, MoveToCharacterAction(target_id="entity-vendor")),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "move_to_character"
        assert controller.request.selected_character_ids == [
            "entity-selected",
            "entity-ruka",
        ]
        assert controller.request.target_id == "entity-vendor"

    asyncio.run(scenario())


def test_native_vendor_request_is_seen_by_watcher_before_matching_later_ack(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            open_dialogue_on_dispatch=True,
        )
        initial = await environment.reset()
        command = CommandDispatchContext(
            command_id="cmd-0123456789abcdef0123456789abcdef",
            based_on_revision=initial.world_revision,
            **_authorized_for(initial, native_vendor_action()),
        )

        transition = await execute_operation(
            environment,
            native_vendor_action(),
            command=command,
        )

        assert controller.request_seen_by_watcher
        assert controller.request is not None
        assert controller.request.command_id == command.command_id
        assert controller.request.based_on_revision.telemetry_sequence is not None
        assert controller.request.based_on_revision.telemetry_sequence >= (
            initial.world_revision.telemetry_sequence or 0
        )
        assert controller.request.selected_character_ids == ["entity-selected"]
        assert controller.request.target_id == "entity-vendor"
        assert controller.actions == []
        assert telemetry.paused is True
        assert transition.receipt.accepted
        assert transition.receipt.executed
        assert transition.receipt.command_id == command.command_id
        assert transition.receipt.causal_revision_advanced is True
        assert transition.receipt.native_acknowledgement is not None
        assert transition.receipt.native_acknowledgement.command_id == command.command_id
        assert "The order was given: issued." in transition.receipt.message
        assert "opened dialogue with the exact native target" in transition.receipt.message

    asyncio.run(scenario())


def test_native_vendor_dispatch_accepts_same_telemetry_without_capture_basis(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, _, controller = native_vendor_environment(
            tmp_path,
            open_dialogue_on_dispatch=True,
        )
        initial = await environment.reset()
        command = CommandDispatchContext(
            command_id="cmd-0123456789abcdef0123456789abcdef",
            based_on_revision=initial.world_revision.model_copy(
                update={
                    "frame_sequence": 7,
                    "observed_at_monotonic": (initial.world_revision.observed_at_monotonic + 1.0),
                }
            ),
            **_authorized_for(initial, native_vendor_action()),
        )

        transition = await execute_operation(
            environment,
            native_vendor_action(),
            command=command,
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.based_on_revision.telemetry_sequence is not None
        assert controller.request.based_on_revision.telemetry_sequence >= (
            command.based_on_revision.telemetry_sequence or 0
        )

    asyncio.run(scenario())


def test_native_vendor_dispatch_rebases_an_older_authorized_revision(
    tmp_path: Path,
) -> None:
    """An order authorized a few telemetry ticks ago still issues on the newest.

    Re-basing forward after re-proving every fact preserves as much of the
    plug-in's bounded cross-process transit window as possible.
    """

    async def scenario() -> None:
        environment, _, controller = native_vendor_environment(
            tmp_path,
            open_dialogue_on_dispatch=True,
        )
        initial = await environment.reset()
        sequence = initial.world_revision.telemetry_sequence
        assert sequence is not None

        transition = await execute_operation(
            environment,
            native_vendor_action(),
            command=CommandDispatchContext(
                command_id="cmd-0123456789abcdef0123456789abcdef",
                based_on_revision=initial.world_revision.model_copy(
                    update={"telemetry_sequence": sequence - 1}
                ),
                **_authorized_for(initial, native_vendor_action()),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        # Issued on the snapshot read at dispatch, not the older authorization.
        assert controller.request.based_on_revision.telemetry_sequence is not None
        assert controller.request.based_on_revision.telemetry_sequence > sequence - 1

    asyncio.run(scenario())


def test_native_vendor_dispatch_rejects_a_basis_ahead_of_telemetry(
    tmp_path: Path,
) -> None:
    """Re-basing may only move forward, never onto evidence never observed."""

    async def scenario() -> None:
        environment, _, controller = native_vendor_environment(tmp_path)
        initial = await environment.reset()
        sequence = initial.world_revision.telemetry_sequence
        assert sequence is not None

        with pytest.raises(RuntimeError, match="regressed behind the authorized revision"):
            await execute_operation(
                environment,
                native_vendor_action(),
                command=CommandDispatchContext(
                    command_id="cmd-0123456789abcdef0123456789abcdef",
                    based_on_revision=initial.world_revision.model_copy(
                        update={"telemetry_sequence": sequence + 1000}
                    ),
                ),
            )

        assert controller.actions == []

    asyncio.run(scenario())


def test_old_native_ack_cannot_satisfy_new_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            acknowledgement_command_id=("cmd-ffffffffffffffffffffffffffffffff"),
        )
        monkeypatch.setattr(kenshi_surface, "NATIVE_COMMAND_ACK_TIMEOUT_SECONDS", 0.03)
        monkeypatch.setattr(kenshi_surface, "NATIVE_COMMAND_POLL_SECONDS", 0.005)
        initial = await environment.reset()

        with pytest.raises(RuntimeError, match="never confirmed"):
            await execute_operation(
                environment,
                native_vendor_action(),
                command=CommandDispatchContext(
                    command_id="cmd-0123456789abcdef0123456789abcdef",
                    based_on_revision=initial.world_revision,
                    **_authorized_for(initial, native_vendor_action()),
                ),
            )

        assert controller.actions == []
        assert telemetry.paused is True

    asyncio.run(scenario())


def test_definitive_native_rejection_does_not_start_movement(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.REJECTED,
        )
        initial = await environment.reset()
        command = CommandDispatchContext(
            command_id="cmd-0123456789abcdef0123456789abcdef",
            based_on_revision=initial.world_revision,
            **_authorized_for(initial, native_vendor_action("entity-replaced")),
        )

        transition = await execute_operation(
            environment,
            native_vendor_action(),
            command=command,
        )

        assert controller.actions == []
        assert telemetry.paused is True
        assert not transition.receipt.accepted
        assert not transition.receipt.executed
        assert transition.receipt.error_type == "NativeCommandRejected"
        assert transition.receipt.command_id == command.command_id
        assert (
            transition.receipt.native_acknowledgement is not None
            and transition.receipt.native_acknowledgement.status == NativeCommandStatus.REJECTED
        )

    asyncio.run(scenario())


def test_a_refused_transfer_tells_the_planner_what_no_room_means(
    tmp_path: Path,
) -> None:
    # Live run of 2026-12-29: "no_room" alone was retried twice into the same
    # full backpack.
    async def scenario() -> None:
        environment, _, _ = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.REJECTED,
            reason="no_room",
        )
        initial = await environment.reset()
        transition = await execute_operation(
            environment,
            native_vendor_action(),
            command=CommandDispatchContext(
                command_id="cmd-0123456789abcdef0123456789abcdef",
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, native_vendor_action()),
            ),
        )

        assert "no_room" in transition.receipt.message
        assert "has no space for this item" in transition.receipt.message

    asyncio.run(scenario())


def test_native_target_must_still_match_current_stable_observation(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        initial = await environment.reset()

        with pytest.raises(
            OperationBindingError,
            match="current valid dialogue target",
        ):
            await execute_operation(
                environment,
                native_vendor_action("entity-replaced"),
                command=CommandDispatchContext(
                    command_id="cmd-0123456789abcdef0123456789abcdef",
                    based_on_revision=initial.world_revision,
                    **_authorized_for(initial, native_vendor_action("entity-replaced")),
                ),
            )

        assert controller.actions == []
        assert telemetry.paused is True

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Generic visible-control activation
#
# Bounds come from telemetry and are re-resolved inside the acquired lease.
# These tests exercise the drift cases that must emit zero input.
# ---------------------------------------------------------------------------


class ControlTelemetry(PulseTelemetry):
    """Telemetry whose advertised controls can change between reads."""

    def __init__(self, controls: list[VisibleUIControl] | None) -> None:
        super().__init__()
        self.capabilities = ["game.pause", "ui.visible_controls"]
        self.controls = controls
        self.controls_after_first_read: list[VisibleUIControl] | None = None
        self._reads = 0

    def read_clock(self) -> TelemetryRead:
        return self.read()

    def read(self) -> TelemetryRead:
        self._reads += 1
        if self._reads > 1 and self.controls_after_first_read is not None:
            self.controls = self.controls_after_first_read
        self.sequence += 1
        return TelemetryRead(
            snapshot=TelemetrySnapshot(
                sequence=self.sequence,
                captured_at=datetime.now(UTC),
                capabilities=self.capabilities,
                game=GameState(loaded=True, paused=self.paused),
                ui=UIState(visible_controls=self.controls),
                controller_commands=self.controller_commands,
            ),
            age_seconds=0.0,
            stale=False,
            path=Path("telemetry.json"),
        )


def control(label: str, y: float, role: str = "button") -> VisibleUIControl:
    return VisibleUIControl(
        label=label,
        role=role,  # type: ignore[arg-type]
        bounds=NormalizedPointerBounds(min_x=0.2, max_x=0.6, min_y=y, max_y=y + 0.04),
    )


def control_environment(
    tmp_path: Path, telemetry: ControlTelemetry
) -> tuple[LiveEnvironment, PulseController]:
    controller = PulseController(telemetry)  # type: ignore[arg-type]
    environment = live_environment(
        tmp_path,
        telemetry,  # type: ignore[arg-type]
        controller,
    )
    return environment, controller


def test_semantic_approach_adopts_an_already_active_order_for_the_same_target(
    tmp_path: Path,
) -> None:
    """A pathing order outlives the run that issued it.

    Finding the character already walking toward the exact target must not
    produce a second at-most-once command; the action adopts the in-flight order
    and continues it with time instead.
    """

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        # Advance past the acknowledgement's own sequences so the snapshot
        # invariant (an ack cannot claim a future sequence) holds.
        telemetry.sequence = 10
        # An accepted order toward this exact target is already active.
        active_id = "cmd-" + "b" * 32
        telemetry.controller_commands = NativeControlState(
            available=True,
            commands=[
                NativeCommandAcknowledgement(
                    command_id=active_id,
                    command="approach_confirmed_vendor",
                    status=NativeCommandStatus.ACCEPTED,
                    reason="issued",
                    target_id="entity-vendor",
                    selected_character_ids=["entity-selected"],
                    based_on_telemetry_sequence=1,
                    acknowledged_at_telemetry_sequence=2,
                    accepted_at_telemetry_sequence=2,
                )
            ],
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ApproachDialogueTargetAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "c" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ApproachDialogueTargetAction(target_id="entity-vendor")),
            ),
        )

        # No second native order: the request was not rewritten and no request
        # file was written by this dispatch.
        assert not [a for a in controller.actions if isinstance(a, HotkeyAction)]
        assert controller.request is None
        # It adopted the in-flight order rather than inventing a new identity.
        ack = transition.receipt.native_acknowledgement
        assert ack is not None
        assert ack.command_id == active_id
        semantic = transition.receipt.semantic
        assert semantic is not None
        assert "Adopted" in semantic.revalidation
        assert telemetry.paused is True

    asyncio.run(scenario())


def test_semantic_approach_issues_one_order_when_none_is_active(tmp_path: Path) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ApproachDialogueTargetAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "d" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ApproachDialogueTargetAction(target_id="entity-vendor")),
            ),
        )

        hotkeys = [a for a in controller.actions if isinstance(a, HotkeyAction)]
        assert len(hotkeys) == 0, "file-watch dispatch must not synthesize a hotkey"
        assert controller.request is not None
        assert controller.request.target_id == "entity-vendor"
        assert controller.request.selected_character_ids == [
            "entity-selected",
            "entity-ruka",
        ]
        assert transition.receipt.executed
        assert telemetry.paused is True

    asyncio.run(scenario())


def test_context_action_issues_exact_native_resource_task_without_world_click(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, _telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            PerformContextAction(
                target_id="entity-copper",
                context_action=ContextActionKind.OPERATE,
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "2" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    PerformContextAction(
                        target_id="entity-copper",
                        context_action=ContextActionKind.OPERATE,
                    ),
                ),
            ),
        )

        assert not [action for action in controller.actions if isinstance(action, ClickAction)]
        assert (
            len([action for action in controller.actions if isinstance(action, HotkeyAction)]) == 0
        )
        assert controller.request is not None
        assert controller.request.command == "perform_context_action"
        assert controller.request.context_action == "operate"
        assert controller.request.target_id == "entity-copper"
        assert transition.receipt.executed
        assert transition.receipt.semantic is not None
        assert transition.receipt.semantic.resolved_label == "operate"

    asyncio.run(scenario())


def test_a_started_context_task_leaves_the_world_running(tmp_path: Path) -> None:
    """A context order Kenshi has only *started* still owes the caller a running world.

    Native code reports "completed"/context_task_started the moment the selected
    character adopts the exact AI goal. Treating that as a finished terminal
    leaves the character holding a job in a world that never advances, so it
    walks nowhere and mines nothing - which is exactly what a live run showed.
    """

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="context_task_started",
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={
                # The canonical live configuration; a run that plays continuously
                # is allowed to leave the world running.
                "require_paused_between_actions": False,
            }
        )
        telemetry.paused = True
        initial = await environment.reset()

        await execute_operation(
            environment,
            PerformContextAction(
                target_id="entity-copper",
                context_action=ContextActionKind.OPERATE,
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "3" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    PerformContextAction(
                        target_id="entity-copper",
                        context_action=ContextActionKind.OPERATE,
                    ),
                ),
            ),
        )

        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "set_speed"
        assert controller.time_control_request.speed_multiplier == 1.0
        assert telemetry.paused is False
        assert not [action for action in controller.actions if isinstance(action, KeyAction)]

    asyncio.run(scenario())


def test_first_aid_uses_the_same_exact_semantic_native_route(tmp_path: Path) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="context_task_started",
            complete_deferred_character_order=True,
        )
        telemetry.first_aid_target_enabled = True
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            PerformContextAction(
                target_id="entity-ruka",
                context_action=ContextActionKind("first_aid"),
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "a" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    PerformContextAction(
                        target_id="entity-ruka",
                        context_action=ContextActionKind("first_aid"),
                    ),
                ),
            ),
        )

        assert not [action for action in controller.actions if isinstance(action, ClickAction)]
        assert (
            len([action for action in controller.actions if isinstance(action, HotkeyAction)]) == 0
        )
        assert controller.request is not None
        assert controller.request.command == "perform_context_action"
        assert controller.request.context_action == "first_aid"
        assert controller.request.target_id == "entity-ruka"
        assert transition.receipt.executed
        assert transition.receipt.semantic is not None
        assert transition.receipt.semantic.resolved_label == "first_aid"

    asyncio.run(scenario())


def test_resource_production_issues_exact_monitored_native_command(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, _telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="resource_output_ready",
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ProduceResourceOutputAction(target_id="entity-copper"),
            command=CommandDispatchContext(
                command_id="cmd-" + "3" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ProduceResourceOutputAction(target_id="entity-copper")),
            ),
        )

        assert not [action for action in controller.actions if isinstance(action, ClickAction)]
        assert (
            len([action for action in controller.actions if isinstance(action, HotkeyAction)]) == 0
        )
        assert controller.request is not None
        assert controller.request.command == "produce_resource_output"
        assert controller.request.target_id == "entity-copper"
        assert transition.receipt.executed
        acknowledgement = transition.receipt.native_acknowledgement
        assert acknowledgement is not None
        assert acknowledgement.reason == "resource_output_ready"

    asyncio.run(scenario())


def test_resource_production_resumes_paused_world_at_one_x_without_forced_speed_bounce(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
            resource_operator_on_dispatch=True,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={"require_paused_between_actions": False}
        )
        initial = await environment.reset()
        action = ProduceResourceOutputAction(target_id="entity-copper")

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "4" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "produce_resource_output"
        assert controller.actions == []
        assert telemetry.paused is False
        assert telemetry.speed_multiplier == 1.0
        assert [
            request.speed_multiplier for request in controller.time_control_requests
        ] == [1.0]
        archived_requests = {
            request.command_id: request
            for path in (tmp_path / "native_requests").glob("*.json")
            for request in [
                NativeCommandRequest.model_validate_json(path.read_text(encoding="utf-8"))
            ]
        }
        assert controller.request.command_id in archived_requests
        assert archived_requests[controller.request.command_id] == controller.request
        acknowledgement = transition.receipt.native_acknowledgement
        assert acknowledgement is not None
        assert acknowledgement.status is NativeCommandStatus.ACCEPTED
        assert acknowledgement.reason == "issued"

    asyncio.run(scenario())


def test_resource_production_preserves_running_five_x_playback_speed(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={"require_paused_between_actions": False}
        )
        telemetry.paused = False
        telemetry.speed_multiplier = 5.0
        initial = await environment.reset()
        action = ProduceResourceOutputAction(target_id="entity-copper")

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "7" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "produce_resource_output"
        assert telemetry.paused is False
        assert telemetry.speed_multiplier == 5.0
        assert controller.actions == []
        assert controller.time_control_requests == []

    asyncio.run(scenario())


def test_trade_window_waits_through_accepted_to_exact_native_terminal(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="trade_window_requested",
            complete_deferred_trade_window=True,
        )
        telemetry.capabilities.append("control.open_trade_window")
        telemetry.target_distance = 10.0
        initial = await environment.reset()
        action = OpenTradeWindowAction(
            first_owner_id="entity-selected",
            second_owner_id="entity-vendor",
        )

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "5" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        acknowledgement = transition.receipt.native_acknowledgement
        assert transition.receipt.executed
        assert transition.receipt.error_type is None
        assert acknowledgement is not None
        assert acknowledgement.status is NativeCommandStatus.COMPLETED
        assert acknowledgement.reason == "trade_window_open"
        assert controller.request is not None
        assert controller.request.command == "open_trade_window"
        assert controller.actions == []
        assert controller.time_control_request is None

    asyncio.run(scenario())


def test_visible_nearby_dialogue_target_still_uses_native_talk_order(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        # These are the exact facts that used to trigger a projected world
        # click. They must now be irrelevant to dispatch.
        telemetry.target_distance = 11.5
        telemetry.target_screen_position = Vec2(x=0.51, y=0.54)
        telemetry.target_visible = True
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ApproachDialogueTargetAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "e" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ApproachDialogueTargetAction(target_id="entity-vendor")),
            ),
        )

        assert not [action for action in controller.actions if isinstance(action, ClickAction)]
        hotkeys = [action for action in controller.actions if isinstance(action, HotkeyAction)]
        assert len(hotkeys) == 0
        assert controller.request is not None
        assert controller.request.command == "approach_confirmed_vendor"
        assert controller.request.target_id == "entity-vendor"
        assert telemetry.paused is True
        assert transition.receipt.native_acknowledgement is not None
        assert transition.receipt.semantic is not None
        assert "PLAYER_TALK_TO" in transition.receipt.semantic.revalidation

    asyncio.run(scenario())


def test_paused_native_talk_stops_before_movement_pulse_when_dialogue_opens(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            open_dialogue_on_dispatch=True,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ApproachDialogueTargetAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "f" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ApproachDialogueTargetAction(target_id="entity-vendor")),
            ),
        )

        assert telemetry.paused is True
        assert telemetry.dialogue_target_id == "entity-vendor"
        assert not [action for action in controller.actions if isinstance(action, PauseAction)]
        assert "no movement pulse or pause toggle" in transition.receipt.message

    asyncio.run(scenario())


def test_started_character_talk_order_resumes_world_through_native_clock(
    tmp_path: Path,
) -> None:
    """Order acceptance is not dialogue-open evidence and must not freeze time."""

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="context_task_started",
            complete_deferred_character_order=True,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={"require_paused_between_actions": False}
        )
        telemetry.capabilities.extend(
            ["game.speed", "nearby.orderable_tasks", "control.perform_character_order"]
        )
        telemetry.vendor_advertised_tasks = [
            AdvertisedTask(
                value=12,
                name="PLAYER_TALK_TO",
                source=AdvertisedTaskSource.MENU,
            )
        ]
        initial = await environment.reset()
        action = PerformCharacterOrderAction(
            target_id="entity-vendor",
            order="player_talk_to",
        )

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "9" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        assert controller.request is not None
        assert controller.request.command == "perform_character_order"
        assert controller.time_control_request is None
        assert telemetry.paused is False
        assert transition.receipt.primitive_actions == 0
        assert not [action for action in controller.actions if isinstance(action, KeyAction)]

    asyncio.run(scenario())


def test_a_whole_squad_that_refuses_is_named_once_and_in_one_breath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kenshi carries an order out with whoever can, and the rest say why not."""

    line = "I don't have a splint kit."
    names = [f"Person {number:02d}" for number in range(63)]
    refusals = [
        {"character_id": f"entity-{name}", "character_name": name, "line": line}
        for name in names
    ] + [{"character_id": "entity-quiet", "character_name": "Quiet", "line": ""}]

    real = NativeCommandAcknowledgement

    def answer(**fields: Any) -> NativeCommandAcknowledgement:
        return real.model_validate(fields | {"refusals": refusals})

    async def scenario() -> str:
        environment, telemetry, _ = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
            complete_deferred_character_order=True,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={"require_paused_between_actions": False}
        )
        telemetry.capabilities.extend(
            ["game.speed", "nearby.orderable_tasks", "control.perform_character_order"]
        )
        telemetry.vendor_advertised_tasks = [
            AdvertisedTask(
                value=12, name="PLAYER_TALK_TO", source=AdvertisedTaskSource.MENU
            )
        ]
        initial = await environment.reset()
        action = PerformCharacterOrderAction(
            target_id="entity-vendor", order="player_talk_to"
        )
        authorized = _authorized_for(initial, action)
        monkeypatch.setitem(globals(), "NativeCommandAcknowledgement", answer)
        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "9" * 32,
                based_on_revision=initial.world_revision,
                **authorized,
            ),
        )
        assert transition.receipt.executed
        assert "The order went through: context_task_started." in transition.receipt.message
        return transition.receipt.message

    message = asyncio.run(scenario())

    assert message.count(line) == 1
    assert [message.count(name) for name in names] == [1] * 63
    assert f"{names[-2]} and {names[-1]} refused: " in message
    assert "Quiet refused, and Kenshi did not say why." in message
    assert len(message) < 2000


def test_accepted_character_order_waits_for_native_terminal_without_speed_key(
    tmp_path: Path,
) -> None:
    """An accepted-first live acknowledgement must not race desktop playback."""

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
            complete_deferred_character_order=True,
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={"require_paused_between_actions": False}
        )
        telemetry.capabilities.extend(
            ["game.speed", "nearby.orderable_tasks", "control.perform_character_order"]
        )
        telemetry.vendor_advertised_tasks = [
            AdvertisedTask(
                value=12,
                name="PLAYER_TALK_TO",
                source=AdvertisedTaskSource.MENU,
            )
        ]
        initial = await environment.reset()
        action = PerformCharacterOrderAction(
            target_id="entity-vendor",
            order="player_talk_to",
        )

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "7" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        acknowledgement = transition.receipt.native_acknowledgement
        assert acknowledgement is not None
        assert acknowledgement.status is NativeCommandStatus.COMPLETED
        assert acknowledgement.reason == "context_task_started"
        assert telemetry.paused is False
        assert transition.receipt.primitive_actions == 0
        assert controller.time_control_request is None
        assert controller.actions == []

    asyncio.run(scenario())


def test_direction_request_is_targetless_and_revalidates_its_own_capabilities(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "control.move_in_direction",
            "roster.health",
        ]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            MoveInDirectionAction(
                bearing_degrees=90.0,
                distance_units=250.0,
                expected_effect="leave the current building",
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "e" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    MoveInDirectionAction(
                        bearing_degrees=90.0,
                        distance_units=250.0,
                        expected_effect="leave the current building",
                    ),
                ),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "move_in_direction"
        assert controller.request.target_id == ""
        assert controller.request.bearing_degrees == 90.0
        assert controller.request.distance_units == 250.0
        acknowledgement = transition.receipt.native_acknowledgement
        assert acknowledgement is not None
        assert acknowledgement.target_id == ""
        assert acknowledgement.bearing_degrees == 90.0
        assert acknowledgement.distance_units == 250.0

    asyncio.run(scenario())


def test_map_travel_issues_one_exact_order_and_preserves_running_playback_speed(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "game.speed",
            "control.travel_to_map_destination",
            "world.known_map_destinations",
            "identity.stable_handles",
            "roster.health",
        ]
        telemetry.known_map_destinations = [
            KnownMapDestination(
                id="entity-known-town",
                name="The Hub",
                distance=1250.0,
            )
        ]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "require_paused_between_actions": False,
            }
        )
        telemetry.paused = False
        telemetry.speed_multiplier = 5.0
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            TravelToMapDestinationAction(
                destination_id="entity-known-town",
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "d" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    TravelToMapDestinationAction(
                        destination_id="entity-known-town",
                    ),
                ),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "travel_to_map_destination"
        assert controller.request.target_id == "entity-known-town"
        assert telemetry.paused is False
        assert telemetry.speed_multiplier == 5.0
        assert controller.actions == []
        assert controller.time_control_request is None

    asyncio.run(scenario())


def test_map_travel_carries_the_complete_selected_squad_basis(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "game.speed",
            "control.travel_to_map_destination",
            "world.known_map_destinations",
            "identity.stable_handles",
            "roster.health",
        ]
        telemetry.ruka_conscious = True
        telemetry.ruka_down = False
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        telemetry.known_map_destinations = [
            KnownMapDestination(
                id="entity-known-town",
                name="The Hub",
                distance=1250.0,
            )
        ]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "require_paused_between_actions": False,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            TravelToMapDestinationAction(destination_id="entity-known-town"),
            command=CommandDispatchContext(
                command_id="cmd-" + "c" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial, TravelToMapDestinationAction(destination_id="entity-known-town")
                ),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.selected_character_ids == [
            "entity-selected",
            "entity-ruka",
        ]

    asyncio.run(scenario())


def test_squad_regroup_issues_one_global_exact_order_and_enforces_one_x(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "game.speed",
            "control.regroup_with_squad_member",
            "identity.stable_handles",
            "roster.basic",
            "roster.health",
        ]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
                "require_paused_between_actions": False,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            RegroupWithSquadMemberAction(
                actor_id="entity-selected",
                target_id="entity-ruka",
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "b" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    RegroupWithSquadMemberAction(
                        actor_id="entity-selected",
                        target_id="entity-ruka",
                    ),
                ),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "regroup_with_squad_member"
        assert controller.request.selected_character_ids == ["entity-selected"]
        assert controller.request.target_id == "entity-ruka"
        assert telemetry.paused is False
        assert telemetry.speed_multiplier == 1.0
        assert controller.actions == []
        assert controller.time_control_request is not None
        assert controller.time_control_request.speed_multiplier == 1.0

    asyncio.run(scenario())


def test_map_arrival_terminal_wins_race_with_running_confirmation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arrival may re-pause the same tick that the controller starts time."""

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            complete_map_travel_on_unpause=True,
        )
        telemetry.capabilities = [
            "game.pause",
            "game.speed",
            "control.travel_to_map_destination",
            "world.known_map_destinations",
            "identity.stable_handles",
            "roster.health",
        ]
        telemetry.known_map_destinations = [
            KnownMapDestination(
                id="entity-known-town",
                name="The Hub",
                distance=75.0,
            )
        ]
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "require_paused_between_actions": False,
            }
        )

        async def immediate_pause_check(
            expected: bool,
            *,
            timeout_seconds: float = 3.0,
        ) -> bool:
            del timeout_seconds
            return telemetry.paused is expected

        monkeypatch.setattr(
            environment.control_surface,
            "wait_for_pause_state",
            immediate_pause_check,
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            TravelToMapDestinationAction(destination_id="entity-known-town"),
            command=CommandDispatchContext(
                command_id="cmd-" + "a" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial, TravelToMapDestinationAction(destination_id="entity-known-town")
                ),
            ),
        )

        acknowledgement = transition.receipt.native_acknowledgement
        assert transition.receipt.accepted
        assert transition.receipt.executed
        assert acknowledgement is not None
        assert acknowledgement.status is NativeCommandStatus.COMPLETED
        assert acknowledgement.reason == "map_destination_reached"
        assert telemetry.paused is True
        assert controller.actions == []

    asyncio.run(scenario())


def test_building_exit_request_is_parameterless_and_requires_current_indoor_state(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "control.exit_current_building",
            "identity.stable_handles",
            "roster.indoors",
        ]
        telemetry.indoors = True
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ExitCurrentBuildingAction(),
            command=CommandDispatchContext(
                command_id="cmd-" + "d" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ExitCurrentBuildingAction()),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "exit_current_building"
        assert controller.request.target_id == ""
        assert controller.request.bearing_degrees == 0.0
        assert controller.request.distance_units == 0.0

        telemetry.indoors = False
        later = await environment.observe_without_capture()
        with pytest.raises(OperationBindingError, match="not confirmed inside") as rejected:
            await execute_operation(
                environment,
                ExitCurrentBuildingAction(),
                command=CommandDispatchContext(
                    command_id="cmd-" + "c" * 32,
                    based_on_revision=later.world_revision,
                    **_authorized_for(later, ExitCurrentBuildingAction()),
                ),
            )
        assert rejected.value.code is AuthorizationCode.BINDING_ABSENT

    asyncio.run(scenario())


def test_continuous_native_movement_starts_a_paused_world_without_repausing(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "control.exit_current_building",
            "identity.stable_handles",
            "roster.indoors",
        ]
        telemetry.indoors = True
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "require_paused_between_actions": False,
            }
        )
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ExitCurrentBuildingAction(),
            command=CommandDispatchContext(
                command_id="cmd-" + "b" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ExitCurrentBuildingAction()),
            ),
        )

        assert telemetry.paused is False
        assert controller.actions == []
        assert controller.time_control_request is not None
        assert controller.time_control_request.speed_multiplier == 1.0
        assert "Started the paused world" in transition.receipt.message

    asyncio.run(scenario())


def test_continuous_native_handoff_uses_game_clock_without_desktop_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "require_paused_between_actions": False,
            }
        )
        monkeypatch.setattr(kenshi_surface, "NATIVE_DIALOGUE_SETTLE_SECONDS", 0.0)
        initial = await environment.reset()

        transition = await execute_operation(
            environment,
            ApproachDialogueTargetAction(target_id="entity-vendor"),
            command=CommandDispatchContext(
                command_id="cmd-" + "9" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, ApproachDialogueTargetAction(target_id="entity-vendor")),
            ),
        )

        assert telemetry.paused is False
        assert controller.actions == []
        assert controller.time_control_request is not None
        assert controller.time_control_request.command == "set_speed"
        assert controller.time_control_request.speed_multiplier == 1.0
        assert "speed gear 1" in transition.receipt.message

    asyncio.run(scenario())


def test_direction_does_not_adopt_an_active_order_for_another_vector(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = [
            "game.pause",
            "control.move_in_direction",
            "roster.health",
        ]
        telemetry.sequence = 10
        active_id = "cmd-" + "a" * 32
        telemetry.controller_commands = NativeControlState(
            available=True,
            commands=[
                NativeCommandAcknowledgement(
                    command_id=active_id,
                    command="move_in_direction",
                    status=NativeCommandStatus.ACCEPTED,
                    reason="issued",
                    target_id="",
                    bearing_degrees=0.0,
                    distance_units=100.0,
                    selected_character_ids=["entity-selected"],
                    based_on_telemetry_sequence=1,
                    acknowledged_at_telemetry_sequence=2,
                    accepted_at_telemetry_sequence=2,
                )
            ],
        )
        environment.controls_config = environment.controls_config.model_copy(
            update={
                "native_approach_max_seconds": 0.02,
            }
        )
        initial = await environment.reset()

        await execute_operation(
            environment,
            MoveInDirectionAction(
                bearing_degrees=90.0,
                distance_units=250.0,
                expected_effect="walk east",
            ),
            command=CommandDispatchContext(
                command_id="cmd-" + "f" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(
                    initial,
                    MoveInDirectionAction(
                        bearing_degrees=90.0,
                        distance_units=250.0,
                        expected_effect="walk east",
                    ),
                ),
            ),
        )

        assert controller.request is not None
        assert controller.request.command_id == "cmd-" + "f" * 32
        assert (
            len([action for action in controller.actions if isinstance(action, HotkeyAction)]) == 0
        )

    asyncio.run(scenario())


def test_two_selected_characters_can_be_ordered_to_mine(tmp_path: Path) -> None:
    """A broke-pair start could not mine, and the fix was in two places.

    Option preparation carried a private singleton rule, and so did the request
    builder - keyed there on a hardcoded wire command name set that treated
    `perform_context_action` as singleton-only while its contract declares
    CURRENT_SELECTION. Fixing only the first moved the refusal one layer down
    and reworded it. This proves the order reaches the wire carrying both
    characters, which is what Kenshi's selection-based ordering API expects.
    """

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
        )
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        initial = await environment.reset()
        action = PerformContextAction(
            target_id="entity-copper",
            context_action=ContextActionKind.OPERATE,
        )

        await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "7" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        assert controller.request is not None
        assert controller.request.command == "perform_context_action"
        assert sorted(controller.request.selected_character_ids) == [
            "entity-ruka",
            "entity-selected",
        ]

    asyncio.run(scenario())


def test_a_recipient_change_during_the_lease_writes_no_request(tmp_path: Path) -> None:
    """The seam, at the layer that forms the bytes.

    The command is authorized for one pair and dispatched after selection has
    become somebody else. Nothing may reach the game: not the request file, not
    the atomic file replacement observed by the plug-in.
    """

    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
        )
        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        initial = await environment.reset()
        action = PerformContextAction(
            target_id="entity-copper",
            context_action=ContextActionKind.OPERATE,
        )
        authorized = _authorized_for(initial, action)

        # The lease wait happens here. One of the two authorized recipients is
        # deselected, so the order would now command one character instead of
        # the pair it was authored for.
        telemetry.selected_character_ids = ["entity-selected"]

        with pytest.raises(RuntimeError, match="different recipients"):
            await execute_operation(
                environment,
                action,
                command=CommandDispatchContext(
                    command_id="cmd-" + "8" * 32,
                    based_on_revision=initial.world_revision,
                    **authorized,
                ),
            )

        assert controller.request is None
        assert controller.actions == []

    asyncio.run(scenario())



def test_native_squad_multiselection_and_platoon_commands_round_trip_exact_wire_identities(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(
            tmp_path,
            status=NativeCommandStatus.COMPLETED,
            reason="squad_member_added_to_selection",
        )
        telemetry.capabilities.extend(
            [
                "control.select_squad_member",
                "roster.basic",
                "selection.complete",
                "platoons.membership",
                "platoons.active",
            ]
        )
        telemetry.ruka_conscious = True
        telemetry.ruka_down = False
        telemetry.selected_platoon_id = "platoon-0"
        telemetry.ruka_platoon_id = "platoon-1"
        telemetry.platoons = [
            PlatoonState(id="platoon-0", name="Nameless_0", member_ids=["entity-selected"]),
            PlatoonState(id="platoon-1", name="Nameless_1", member_ids=["entity-ruka"]),
        ]
        telemetry.platoons_complete = True
        telemetry.active_platoon_id = "platoon-0"

        obs = await environment.reset()
        add_action = AddSquadMemberToSelectionAction(target_id="entity-ruka")
        add_tx = await execute_operation(
            environment,
            add_action,
            command=CommandDispatchContext(
                command_id="cmd-" + "1" * 32,
                based_on_revision=obs.world_revision,
                **_authorized_for(obs, add_action),
            ),
        )
        assert add_tx.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "add_squad_member_to_selection"
        assert controller.request.target_id == "entity-ruka"

        controller.reason = "character_assigned_to_platoon"
        obs = await environment.observe_without_capture()
        assign_action = AssignCharacterToPlatoonAction(
            target_id="entity-ruka",
            destination_platoon_id="platoon-0",
        )
        assign_tx = await execute_operation(
            environment,
            assign_action,
            command=CommandDispatchContext(
                command_id="cmd-" + "2" * 32,
                based_on_revision=obs.world_revision,
                **_authorized_for(obs, assign_action),
            ),
        )
        assert assign_tx.receipt.executed
        assert controller.request.command == "assign_character_to_platoon"
        assert controller.request.target_id == "entity-ruka"
        assert controller.request.destination_id == "platoon-0"

        # Once Ruka is already in platoon-0, reassigning to platoon-0 fails closed before dispatch.
        telemetry.ruka_platoon_id = "platoon-0"
        telemetry.platoons = [
            PlatoonState(
                id="platoon-0",
                name="Nameless_0",
                member_ids=["entity-selected", "entity-ruka"],
            )
        ]
        obs = await environment.observe_without_capture()
        with pytest.raises(OperationBindingError):
            await execute_operation(
                environment,
                assign_action,
                command=CommandDispatchContext(
                    command_id="cmd-" + "3" * 32,
                    based_on_revision=obs.world_revision,
                    **_authorized_for(obs, assign_action),
                ),
            )

        # Select platoon-0 while only entity-selected is selected, then remove & split.
        controller.reason = "platoon_selected"
        select_platoon_action = SelectPlatoonAction(target_id="platoon-0")
        platoon_tx = await execute_operation(
            environment,
            select_platoon_action,
            command=CommandDispatchContext(
                command_id="cmd-" + "4" * 32,
                based_on_revision=obs.world_revision,
                **_authorized_for(obs, select_platoon_action),
            ),
        )
        assert platoon_tx.receipt.executed
        assert controller.request.command == "select_platoon"
        assert controller.request.target_id == "platoon-0"

        telemetry.selected_character_ids = ["entity-selected", "entity-ruka"]
        obs = await environment.observe_without_capture()
        controller.reason = "squad_member_removed_from_selection"
        remove_action = RemoveSquadMemberFromSelectionAction(target_id="entity-ruka")
        remove_tx = await execute_operation(
            environment,
            remove_action,
            command=CommandDispatchContext(
                command_id="cmd-" + "5" * 32,
                based_on_revision=obs.world_revision,
                **_authorized_for(obs, remove_action),
            ),
        )
        assert remove_tx.receipt.executed
        assert controller.request.command == "remove_squad_member_from_selection"
        assert controller.request.target_id == "entity-ruka"

        controller.reason = "character_split_to_new_platoon"
        obs = await environment.observe_without_capture()
        split_action = SplitCharacterToNewPlatoonAction(target_id="entity-ruka")
        split_tx = await execute_operation(
            environment,
            split_action,
            command=CommandDispatchContext(
                command_id="cmd-" + "6" * 32,
                based_on_revision=obs.world_revision,
                **_authorized_for(obs, split_action),
            ),
        )
        assert split_tx.receipt.executed
        assert controller.request.command == "split_character_to_new_platoon"
        assert controller.request.target_id == "entity-ruka"

    asyncio.run(scenario())
