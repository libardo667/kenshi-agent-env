"""Transport domain types."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import uuid4

from pydantic import (
    Field,
    JsonValue,
    model_validator,
)

from .advisor import AdvisorConsultEvidence
from .authority import AuthorizationCode, InputBoundaryDecision
from .base import StrictModel
from .evidence import SemanticActionReceipt
from .interaction import AuthoredRecipientBasis, RecipientScope
from .observation import Observation
from .operation import (
    Action,
    ControlMode,
    PointerActionClass,
)
from .planning import ConditionEvaluation
from .telemetry import (
    ContextActionKind,
    NativeCommandAcknowledgement,
    NativeWireCommand,
    require_consistent_wire_shape,
)
from .world import WorldStateRevision


class CalibrationStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    MATCHED = "matched"
    MISMATCHED = "mismatched"
    UNKNOWN = "unknown"


class CalibrationIdentity(StrictModel):
    """Every fact a profile-calibrated pointer action depends on.

    Each field is nullable and a missing value stays missing. A null is never
    treated as a match, because an unobserved window mode or UI scale is not
    evidence that it is the expected one.
    """

    client_width: int | None = Field(default=None, gt=0)
    client_height: int | None = Field(default=None, gt=0)
    window_mode: str | None = Field(default=None, min_length=1, max_length=32)
    ui_scale: float | None = Field(default=None, gt=0.0, le=8.0)
    dpi_scale: float | None = Field(default=None, gt=0.0, le=8.0)
    keymap_id: str | None = Field(default=None, min_length=1, max_length=64)
    profile_id: str | None = Field(default=None, min_length=1, max_length=80)
    profile_version: int | None = Field(default=None, ge=1)
    macro_set_hash: str | None = Field(default=None, min_length=1, max_length=64)

    def declared_fields(self) -> tuple[str, ...]:
        """Names this identity actually asserts, in stable order."""

        return tuple(
            name for name in self.__class__.model_fields if getattr(self, name) is not None
        )


class CalibrationReport(StrictModel):
    status: CalibrationStatus
    action_class: PointerActionClass
    reason: str = Field(min_length=1, max_length=1000)
    expected: CalibrationIdentity | None = None
    observed: CalibrationIdentity | None = None
    mismatched_fields: list[str] = Field(default_factory=list, max_length=16)
    unobserved_fields: list[str] = Field(default_factory=list, max_length=16)


def new_command_id() -> str:
    return f"cmd-{uuid4().hex}"


class CommandDispatchContext(StrictModel):
    command_id: str = Field(pattern=r"^cmd-[0-9a-f]{32}$")
    based_on_revision: WorldStateRevision
    primitive_action_bound: int = Field(default=0, ge=0, le=100)
    # Who this command was authored to address, carried from authorization to
    # the wire. The authority refuses a changed basis before the input lease
    # releases; this lets the dispatch that actually writes the request prove
    # the same thing at the point the bytes are formed, so a path that reaches
    # dispatch around the authority stops rather than being trusted.
    #
    # Internal only - `NativeCommandRequest` is the shared wire schema and is
    # deliberately not changed here.
    authored_recipient_scope: str | None = None
    authored_primary: str | None = None
    authored_selection: list[str] = Field(default_factory=list, max_length=64)
    authored_explicit_recipients: list[str] = Field(default_factory=list, max_length=64)

    def authored_basis(self) -> AuthoredRecipientBasis | None:
        """The recipient basis this command was authorized for, if recorded."""

        if self.authored_recipient_scope is None:
            return None
        return AuthoredRecipientBasis(
            scope=RecipientScope(self.authored_recipient_scope),
            primary=self.authored_primary,
            selection=tuple(self.authored_selection),
            explicit_recipients=tuple(self.authored_explicit_recipients),
        )


class NativeCommandRequest(StrictModel):
    schema_version: Literal["1.6"]
    command_id: str = Field(pattern=r"^cmd-[0-9a-f]{32}$")
    command: NativeWireCommand
    control_mode: Literal[ControlMode.NATIVE_ASSISTED]
    identity_session_id: str = Field(min_length=1, max_length=200)
    based_on_revision: WorldStateRevision
    # No non-empty floor here: whether an empty selection is legal depends on
    # the command, and `require_consistent_wire_shape` is where that is decided.
    # A body shift names its own recipient and exists for the case where nothing
    # is selected because every character is dead.
    selected_character_ids: list[str] = Field(max_length=64)
    # Empty for a directional walk, which references nobody.
    target_id: str = Field(default="", max_length=200)
    # Empty for every command except the generic context-action route.
    context_action: ContextActionKind | Literal[""] = ""
    bearing_degrees: float = Field(default=0.0, ge=0.0, lt=360.0)
    distance_units: float = Field(default=0.0, ge=0.0, le=2000.0)
    minimum_output_quantity: int = Field(default=1, ge=1, le=10_000)
    # A transfer names two inventories and one slot. `target_id` is the source
    # owner; these are the rest of the address. Native code resolves the item
    # through `InventorySection::getItemAt(x, y)`, so the model slot names the
    # item rather than a cell label scraped from a widget.
    destination_id: str = Field(default="", max_length=200)
    section_name: str = Field(default="", max_length=80)
    # Startup commands use Kenshi's exact save and Game Start identities. They
    # are separate from gameplay target_id so no consumer can mistake a menu
    # label for an entity handle or overload one address space with another.
    save_name: str = Field(
        default="",
        max_length=80,
        pattern=r"^(?:|[A-Za-z0-9][A-Za-z0-9 ._-]{0,79})$",
    )
    game_start_id: str = Field(
        default="",
        max_length=80,
        pattern=r"^(?:|[a-z0-9][a-z0-9-]{0,79})$",
    )
    slot_x: int = Field(default=0, ge=0)
    slot_y: int = Field(default=0, ge=0)
    # Dialogue is a changing ordered list. The index is useful only when the
    # exact caption and exact conversation target still match at dispatch.
    dialogue_option_index: int = Field(default=-1, ge=-1, le=63)
    dialogue_option_text: str = Field(default="", max_length=500)
    # Time control, which Kenshi owns through `GameWorld::userPause` and
    # `GameWorld::setGameSpeed`. `speed_multiplier` is Kenshi's own unit; the
    # ordinal gears above it are ours, and stay ours.
    paused: bool = False
    speed_multiplier: float = Field(default=0.0, ge=0.0, le=1000.0)
    # How many of the same goods to move. A transfer always names it, because a
    # buy is priced by it and an implicit count is one the agent never chose. No
    # other command has one. The limit is what the mod's own integer can hold.
    quantity: int = Field(default=0, ge=0, le=2_147_483_647)
    # What the agent was shown for the goods in that slot: their name and the
    # price of one, 0 when nobody pays. The mod refuses if either has changed.
    item_name: str = Field(default="", max_length=200)
    unit_price: int = Field(default=0, ge=-2_147_483_648, le=2_147_483_647)

    @model_validator(mode="after")
    def validate_native_fences(self) -> NativeCommandRequest:
        if self.based_on_revision.telemetry_sequence is None:
            raise ValueError("native command basis requires a telemetry sequence")
        if len(set(self.selected_character_ids)) != len(self.selected_character_ids):
            raise ValueError("native command selection basis contains duplicates")
        # Wire shape is classified once, in telemetry, for both directions of
        # the protocol. Recipient cardinality is not decided at either edge:
        # the operation registry owns recipient scope.
        require_consistent_wire_shape(
            command=self.command,
            subject="command",
            selected_character_ids=self.selected_character_ids,
            target_id=self.target_id,
            bearing_degrees=self.bearing_degrees,
            distance_units=self.distance_units,
            context_action=str(self.context_action),
            minimum_output_quantity=self.minimum_output_quantity,
            destination_id=self.destination_id,
            section_name=self.section_name,
            save_name=self.save_name,
            game_start_id=self.game_start_id,
            dialogue_option_index=self.dialogue_option_index,
            dialogue_option_text=self.dialogue_option_text,
        )
        names_goods = self.command == "transfer_item"
        if (self.quantity > 0) != names_goods or bool(self.item_name) != names_goods:
            raise ValueError("a transfer, and only a transfer, says how many of what")
        if self.unit_price != 0 and not names_goods:
            raise ValueError("only a transfer has a price")
        return self


class InputBoundaryReport(StrictModel):
    """Evidence from the final fence that runs after the input lease is acquired.

    Validation performed before a polite input lease can become obsolete while
    the lease is pending, so a sensitive action revalidates its typed plan
    conditions against the latest canonical revision immediately before the
    first primitive is emitted.
    """

    decision: InputBoundaryDecision
    # The typed verdict behind `reason`. Records written before authorization
    # codes existed carry none, so this stays optional rather than defaulting to
    # a value that would reinterpret an older refusal as something it never said.
    code: AuthorizationCode | None = None
    reason: str = Field(min_length=1, max_length=1000)
    lease_wait_seconds: float = Field(default=0.0, ge=0.0)
    plan_id: str | None = Field(default=None, max_length=96)
    plan_version: int | None = Field(default=None, ge=1)
    step_id: str | None = Field(default=None, max_length=64)
    validated_revision: WorldStateRevision | None = None
    boundary_revision: WorldStateRevision | None = None
    evaluations: list[ConditionEvaluation] = Field(default_factory=list, max_length=24)


class ActionReceipt(StrictModel):
    action: Action
    control_mode: ControlMode = ControlMode.INTERFACE_ONLY
    command_id: str | None = Field(
        default=None,
        pattern=r"^cmd-[0-9a-f]{32}$",
    )
    started_after_revision: WorldStateRevision | None = None
    completed_at_revision: WorldStateRevision | None = None
    causal_revision_advanced: bool | None = None
    native_acknowledgement: NativeCommandAcknowledgement | None = None
    input_boundary: InputBoundaryReport | None = None
    calibration: CalibrationReport | None = None
    semantic: SemanticActionReceipt | None = None
    advisor: AdvisorConsultEvidence | None = None
    accepted: bool
    executed: bool
    dry_run: bool
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    primitive_actions: int = Field(default=0, ge=0)
    message: str = ""
    error_type: str | None = None


class Transition(StrictModel):
    receipt: ActionReceipt
    observation: Observation
    terminated: bool = False
    success: bool | None = None
    events: list[str] = Field(default_factory=list)


class SessionEvent(StrictModel):
    event_type: str
    event_sequence: int | None = Field(default=None, ge=1)
    run_id: str
    step_index: int | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, JsonValue] = Field(default_factory=dict)
