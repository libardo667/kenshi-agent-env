"""The one producer of typed outcome records for everything the run does.

An outcome is not what a receipt said; it is what the world showed afterward.
This compares the state an operation started from with causally later evidence,
classifies the difference into decision-relevant change and mechanical noise,
and files one typed record per action and per plan.

Handlers hand up typed terminal evidence. Nothing here reverse-engineers what
happened from prose, and nothing else in the system writes an outcome.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from math import dist

from PIL import Image, ImageChops

from .continuity import ContinuityLedger
from .core.capability import CapabilityDescriptor
from .core.evidence import (
    ActionOutcome,
    ActionOutcomeAssessment,
    PlanDisposition,
)
from .core.observation import Observation
from .core.planning import (
    PlanEnvelope,
    PlannerDecision,
    PlanStep,
)
from .core.telemetry import (
    CharacterState,
    NearbyEntity,
    Place,
    TelemetrySnapshot,
)
from .core.transport import (
    ActionReceipt,
    Transition,
)
from .core.world import WorldStateRevision
from .law import law_changes
from .nutrition import nutrition_reserve_change
from .operation_definitions import definition_for
from .planner_service import bounded_text
from .reporting import ConsoleDecisionReporter
from .session_log import SessionLogger
from .world_state import StoreUpdate, WorldStateError, WorldStateStore

CAPABILITY_DESCRIPTOR = CapabilityDescriptor(
    name="verification.outcome_evidence",
    purpose=(
        "Assess later independent world evidence rather than treating dispatch "
        "or acknowledgement as proof."
    ),
    kind="verification",
    owner_component="kenshi_agent.outcome_recorder",
    implementation_ref="kenshi_agent.outcome_recorder.OutcomeRecorder",
    semantic_effects=("verify.world_outcome",),
)


@dataclass(frozen=True, slots=True)
class TelemetryChange:
    """One observed telemetry delta and whether it can count as progress.

    Actor displacement and the pause/speed transitions a monitored option
    performs to do its own work are *mechanical*: every movement produces them
    whether or not the world became any different to decide in. Treating them
    as change is what let live run `live-trade-surface-20260729-r1` report five
    blind directional hops as five successful world changes while the choice
    set never moved.

    The producer declares this, rather than a consumer re-deriving it by
    parsing the rendered label, so the two cannot drift apart.
    """

    label: str
    decision_relevant: bool = True


@dataclass(frozen=True, slots=True)
class _OutcomeIntent:
    """A plan step's intent, standing in for a planner decision's."""

    intent: str
    rationale: str = ""


class OutcomeRecorder:
    """Compare before and after, and file what actually changed."""

    # Below this fraction of changed pixels, a frame difference is noise rather
    # than evidence that the world became different to decide in.
    _MATERIAL_VISUAL_CHANGE_FRACTION = 0.01

    def __init__(
        self,
        *,
        ledger: ContinuityLedger,
        logger: SessionLogger,
        reporter: ConsoleDecisionReporter | None,
        run_id: str,
        decorate: Callable[[Observation], Observation],
        log_observation: Callable[[Observation], None],
        log_world_state_update: Callable[[StoreUpdate], None],
        state_store: Callable[[], WorldStateStore | None],
    ) -> None:
        self._ledger = ledger
        self._logger = logger
        self._reporter = reporter
        self._run_id = run_id
        self._decorate = decorate
        self._log_observation = log_observation
        self._log_world_state_update = log_world_state_update
        # Read through a provider rather than held: a run swaps its store, and
        # a recorder holding a stale one silently stops publishing.
        self._store = state_store

    @staticmethod
    def _vendor_candidates(
        snapshot: TelemetrySnapshot,
    ) -> dict[tuple[str, str | None], NearbyEntity]:
        return {
            (entity.name, entity.faction): entity
            for entity in snapshot.nearby_entities
            if entity.is_confirmed_vendor()
        }

    @staticmethod
    def _open_inventories_digest(
        snapshot: TelemetrySnapshot,
    ) -> list[tuple[object, ...]]:
        return [
            (
                inventory.owner_id,
                inventory.money,
                tuple(
                    (
                        section.name,
                        tuple(
                            (item.item_name, item.item_quantity, item.x, item.y)
                            for item in section.items
                        ),
                    )
                    for section in inventory.sections
                ),
            )
            for inventory in snapshot.ui.open_inventories
        ]

    @staticmethod
    def _open_window_controls_digest(
        snapshot: TelemetrySnapshot,
    ) -> list[tuple[object, ...]]:
        if snapshot.ui.visible_controls is None:
            return []
        return [
            (
                control.window,
                control.section,
                control.role,
                control.label,
                control.enabled,
                control.selected,
            )
            for control in snapshot.ui.visible_controls
            if control.window and control.role in {"button", "text"}
        ]

    @staticmethod
    def _character_inventory_digest(
        character: CharacterState,
    ) -> list[tuple[str, int, str | None, bool | None, bool | None]]:
        return [
            (item.name, item.quantity, item.section, item.equipped, item.stolen)
            for item in character.inventory
        ]

    @staticmethod
    def _character_work_digest(
        character: CharacterState,
    ) -> object:
        return character.work

    @classmethod
    def _target_distance(
        cls,
        snapshot: TelemetrySnapshot,
        target_id: str,
    ) -> tuple[str, float] | None:
        selected = cls._selected_character(snapshot)
        selected_pos = selected.position if selected is not None else None
        for entity in snapshot.nearby_entities:
            if entity.id != target_id:
                continue
            if entity.distance is not None:
                return (entity.name, entity.distance)
            if entity.position is not None and selected_pos is not None:
                return (
                    entity.name,
                    dist(
                        (selected_pos.x, selected_pos.y, selected_pos.z),
                        (entity.position.x, entity.position.y, entity.position.z),
                    ),
                )
        for target in snapshot.world_targets:
            if target.id != target_id:
                continue
            if target.distance is not None:
                return (target.name, target.distance)
            if target.position is not None and selected_pos is not None:
                return (
                    target.name,
                    dist(
                        (selected_pos.x, selected_pos.y, selected_pos.z),
                        (target.position.x, target.position.y, target.position.z),
                    ),
                )
        for member in snapshot.roster:
            if member.id != target_id:
                continue
            if selected is not None and member.id == selected.id:
                return None
            if member.position is not None and selected_pos is not None:
                return (
                    member.name,
                    dist(
                        (selected_pos.x, selected_pos.y, selected_pos.z),
                        (member.position.x, member.position.y, member.position.z),
                    ),
                )
        return None

    @staticmethod
    def _resource_targets_digest(
        snapshot: TelemetrySnapshot,
    ) -> dict[str, tuple[tuple[str, ...], tuple[tuple[str, int], ...]]]:
        return {
            target.id: (
                tuple(target.current_operator_ids),
                tuple(
                    (item.name, item.quantity)
                    for item in target.output_inventory
                ),
            )
            for target in snapshot.world_targets
            if target.kind == "natural_resource"
        }

    @classmethod
    def _assess_outcome(
        cls,
        receipt: ActionReceipt,
        after: TelemetrySnapshot | None,
        *,
        visual_change: float | None,
        telemetry_changes: Sequence[TelemetryChange],
        movement_distance: float | None,
    ) -> tuple[ActionOutcomeAssessment, str]:
        labels = [change.label for change in telemetry_changes]
        # Displacement and world-time transitions are what an option does to
        # itself, not what it did to the world. An action that produced only
        # those left every choice exactly where it found it.
        decision_relevant = [
            change.label for change in telemetry_changes if change.decision_relevant
        ]
        mechanical_only = bool(labels) and not decision_relevant
        if not receipt.executed:
            return (
                ActionOutcomeAssessment.NOT_EXECUTED,
                "The executor did not perform this action. Do not treat it as progress.",
            )
        if receipt.causal_revision_advanced is False:
            return (
                ActionOutcomeAssessment.UNKNOWN,
                "The action has no causally later validated world revision. "
                "Do not treat raw or pre-command state as progress.",
            )

        if mechanical_only:
            # The screenshot cannot outvote this: walking repaints the frame
            # whether or not the walk was worth anything.
            if movement_distance is not None and movement_distance >= 0.5:
                return (
                    ActionOutcomeAssessment.NO_OP,
                    cls._blind_movement_feedback(movement_distance),
                )
            return (
                ActionOutcomeAssessment.NO_OP,
                "This action only moved world time; nothing else the runtime "
                "tracks changed. Pausing or resuming is not progress on its own, "
                "so do not repeat it without new evidence.",
            )
        if decision_relevant or (
            visual_change is not None and visual_change >= cls._MATERIAL_VISUAL_CHANGE_FRACTION
        ):
            return (
                ActionOutcomeAssessment.CHANGED,
                "The action produced an observed change. Use the listed telemetry deltas and "
                "current screenshot to judge whether it advanced the objective.",
            )
        if visual_change is not None:
            return (
                ActionOutcomeAssessment.NO_OP,
                "No material visual or tracked telemetry change followed this action. Treat it "
                "as a no-op in the observed state and do not repeat it without new evidence.",
            )
        return (
            ActionOutcomeAssessment.UNKNOWN,
            "The runtime could not verify a visual or telemetry outcome. Do not assume the "
            "action succeeded.",
        )

    def record_action_outcome(
        self,
        decision: PlannerDecision | _OutcomeIntent,
        receipt: ActionReceipt,
        before: Observation,
        after: Observation,
        *,
        plan_id: str,
        plan_version: int,
        step_id: str,
        command_id: str | None = None,
    ) -> None:
        semantic_status: str | None = None
        target_id: str | None = None
        if receipt.semantic is not None:
            target_id = receipt.semantic.target_id
        if receipt.native_acknowledgement is not None:
            target_id = receipt.native_acknowledgement.target_id or target_id
            semantic_status = receipt.native_acknowledgement.status.value
        if target_id is None:
            candidate_target = getattr(receipt.action, "target_id", None)
            target_id = candidate_target if isinstance(candidate_target, str) else None
        visual_change = self._visual_change_fraction(before, after)
        telemetry_changes = self._telemetry_changes_detailed(
            before.telemetry,
            after.telemetry,
            target_id=target_id,
        )
        selected_before = self._selected_character(before.telemetry)
        selected_after = self._selected_character(after.telemetry)
        movement_distance = self._movement_distance(selected_before, selected_after)
        assessment, feedback = self._assess_outcome(
            receipt,
            after.telemetry,
            visual_change=visual_change,
            telemetry_changes=telemetry_changes,
            movement_distance=movement_distance,
        )
        ack_status = (
            receipt.native_acknowledgement.status.value
            if receipt.native_acknowledgement is not None
            else None
        )
        operation_failed = bool(
            receipt.error_type is not None
            or not receipt.accepted
            or ack_status in {"rejected", "cancelled"}
        )
        contract = definition_for(receipt.action)
        controller_verified = bool(
            not operation_failed
            and contract is not None
            and contract.controller_verified
            and assessment is ActionOutcomeAssessment.CHANGED
        )
        if operation_failed:
            # "completed" is only the mod's word for its own part. A retreat can
            # walk its whole distance with the attacker still there.
            if semantic_status in {None, "accepted", "completed"}:
                lower_msg = (receipt.message or "").lower()
                if (
                    receipt.error_type == "OptionTimeout"
                    or "timed out" in lower_msg
                    or "timeout" in lower_msg
                ):
                    semantic_status = "timed_out"
                elif receipt.error_type in {
                    "OptionInterrupted",
                    "OperationInterrupted",
                }:
                    semantic_status = "interrupted"
                elif ack_status in {"rejected", "cancelled"}:
                    semantic_status = ack_status
                else:
                    semantic_status = "failed"
            if assessment is not ActionOutcomeAssessment.NOT_EXECUTED:
                failure_detail = (
                    receipt.message.strip()
                    or (
                        receipt.native_acknowledgement.reason
                        if receipt.native_acknowledgement is not None
                        else ""
                    )
                    or (receipt.error_type or "operation_failed")
                )
                prefix = (
                    f"The operation did not reach terminal success ({failure_detail}). "
                )
                if not feedback.startswith(
                    "The operation did not reach terminal success"
                ):
                    feedback = prefix + feedback
        if len(feedback) > 1000:
            feedback = feedback[:997] + "..."
        outcome = ActionOutcome(
            outcome_id=self._ledger.next_action_outcome_id(),
            run_id=self._run_id,
            plan_id=plan_id,
            plan_version=plan_version,
            step_id=step_id,
            command_id=command_id or receipt.command_id,
            step_index=before.step_index,
            intent=decision.intent,
            action=receipt.action,
            executed=receipt.executed,
            receipt_message=receipt.message,
            assessment=assessment,
            causal_revision_advanced=receipt.causal_revision_advanced,
            controller_verified=controller_verified,
            semantic_status=semantic_status,
            target_id=target_id,
            feedback=feedback,
            started_after_revision=receipt.started_after_revision,
            completed_at_revision=receipt.completed_at_revision,
            visual_change_fraction=visual_change,
            telemetry_changes=[change.label for change in telemetry_changes][:30],
            selected_character_name=(
                selected_after.name
                if selected_after is not None
                else selected_before.name
                if selected_before is not None
                else None
            ),
            position_before=(selected_before.position if selected_before is not None else None),
            position_after=(selected_after.position if selected_after is not None else None),
            identity_session_id=(
                after.telemetry.identity_session_id if after.telemetry is not None else None
            ),
            retry_state_fingerprint=None,
        )
        self._ledger.record_action_outcome(outcome)
        self._logger.write("action_outcome", step_index=before.step_index, payload=outcome)

    def record_transition(
        self,
        decision: PlannerDecision | _OutcomeIntent,
        before: Observation,
        transition: Transition,
        *,
        command_id: str | None = None,
        action_start_revision: WorldStateRevision | None = None,
        plan_id: str = "single-step",
        plan_version: int = 1,
        step_id: str | None = None,
    ) -> Observation:
        store = self._store()
        candidate = self._decorate(transition.observation)
        update: StoreUpdate | None = None
        if store is None:
            latest = candidate
        elif (
            store.latest is not None
            and candidate.world_revision == store.latest.world_revision
        ):
            latest = store.latest
        else:
            try:
                update = store.publish(candidate)
            except WorldStateError as exc:
                self._logger.write(
                    "observation_rejected",
                    step_index=candidate.step_index,
                    payload={
                        "type": type(exc).__name__,
                        "message": str(exc),
                        "world_revision": candidate.world_revision.model_dump(mode="json"),
                    },
                )
                latest = store.latest or before
            else:
                latest = update.observation

        receipt = transition.receipt
        if command_id is not None and action_start_revision is not None:
            receipt = receipt.model_copy(
                update={
                    "command_id": command_id,
                    "started_after_revision": action_start_revision,
                    "completed_at_revision": latest.world_revision,
                    "causal_revision_advanced": (
                        latest.world_revision.is_later_than(action_start_revision)
                    ),
                }
            )
        self._logger.write(
            "action_receipt",
            step_index=before.step_index,
            payload=receipt,
        )
        if self._reporter is not None:
            self._reporter.action_receipt(
                step_index=before.step_index,
                receipt=receipt,
            )
        self.record_action_outcome(
            decision,
            receipt,
            before,
            latest,
            plan_id=plan_id,
            plan_version=plan_version,
            step_id=step_id or f"step-{before.step_index}",
            command_id=command_id,
        )
        latest = self._decorate(latest)
        if store is None:
            self._log_observation(latest)
        else:
            latest = store.decorate_latest(latest)
            if update is not None:
                self._log_world_state_update(
                    StoreUpdate(
                        observation=latest,
                        sequence_status=update.sequence_status,
                        delta=update.delta,
                        events=update.events,
                        active_plan=update.active_plan,
                        active_command=update.active_command,
                    )
                )
        return latest

    def observe_passing(self, observation: Observation) -> None:
        """Take in something seen on the way, with nobody's order to account for."""

        store = self._store()
        if store is None:
            raise RuntimeError("There is no world state to take this observation into.")
        self._log_world_state_update(store.publish(self._decorate(observation)))

    def record_plan_outcome(
        self,
        plan: PlanEnvelope,
        *,
        disposition: PlanDisposition,
        reason: str,
        completed_step_ids: Sequence[str],
        actions_completed: int,
        observation: Observation,
        started_at: datetime,
    ) -> None:
        outcome = self._ledger.record_plan_outcome(
            plan_id=plan.plan_id,
            plan_version=plan.plan_version,
            objective=plan.objective,
            disposition=disposition,
            reason=bounded_text(reason, 1000),
            completed_step_ids=completed_step_ids,
            actions_completed=actions_completed,
            terminal_revision=observation.world_revision,
            started_at=started_at,
            finished_at=datetime.now(UTC),
        )
        self._logger.write(
            "plan_outcome",
            step_index=observation.step_index,
            payload=outcome,
        )

    @classmethod
    def _telemetry_changes_detailed(
        cls,
        before: TelemetrySnapshot | None,
        after: TelemetrySnapshot | None,
        *,
        target_id: str | None = None,
    ) -> list[TelemetryChange]:
        if before is None or after is None:
            return []

        changes: list[TelemetryChange] = []

        def changed(
            label: str,
            old: object,
            new: object,
            *,
            decision_relevant: bool = True,
        ) -> None:
            if old != new:
                changes.append(
                    TelemetryChange(
                        f"{label}: {old!r} -> {new!r}",
                        decision_relevant=decision_relevant,
                    )
                )

        # World time is the controller's to move: options unpause to walk and
        # repause to finish. A pause transition on its own leaves every choice
        # exactly where it was.
        changed("paused", before.game.paused, after.game.paused, decision_relevant=False)
        changed(
            "speed",
            before.game.speed_multiplier,
            after.game.speed_multiplier,
            decision_relevant=False,
        )
        changed("money", before.game.money, after.game.money)
        changed("location", before.game.location_name, after.game.location_name)
        changed("active screen", before.ui.active_screen, after.ui.active_screen)
        changed("modal open", before.ui.modal_open, after.ui.modal_open)
        changed(
            "character editor open",
            before.ui.character_editor_open,
            after.ui.character_editor_open,
        )
        changed("dialogue open", before.ui.dialogue_open, after.ui.dialogue_open)
        changed("dialogue options", before.ui.dialogue_options, after.ui.dialogue_options)
        changed("context menu open", before.ui.context_menu_open, after.ui.context_menu_open)
        changed(
            "open inventory windows",
            before.ui.open_inventory_windows,
            after.ui.open_inventory_windows,
        )
        if cls._open_inventories_digest(before) != cls._open_inventories_digest(after):
            changes.append(
                TelemetryChange(
                    "open inventories: "
                    f"{len(before.ui.open_inventories)} -> {len(after.ui.open_inventories)}"
                )
            )
        # A window that closes takes its contents with it. Without this an agent
        # opened the same empty barrel five times in a row.
        already_open = {inventory.owner_id for inventory in before.ui.open_inventories}
        changes.extend(
            TelemetryChange(f"looked into {inventory.contents_told()}")
            for inventory in after.ui.open_inventories
            if inventory.owner_id not in already_open and not inventory.player_owned
        )
        if cls._open_window_controls_digest(before) != cls._open_window_controls_digest(
            after
        ):
            changes.append(TelemetryChange("open window controls changed"))
        if before.prospect_survey != after.prospect_survey and after.prospect_survey is not None:
            changes.append(
                TelemetryChange(
                    f"prospect survey: {len(after.prospect_survey.readings)} reading(s)"
                )
            )
        changed(
            "selected character",
            before.primary_character_id,
            after.primary_character_id,
        )
        changed(
            "selected characters",
            sorted(before.selected_character_ids),
            sorted(after.selected_character_ids),
        )
        changed(
            "active platoon",
            before.active_platoon_id,
            after.active_platoon_id,
        )
        if [(p.id, tuple(p.member_ids)) for p in before.platoons] != [
            (p.id, tuple(p.member_ids)) for p in after.platoons
        ]:
            changes.append(
                TelemetryChange(
                    f"platoon count: {len(before.platoons)} -> {len(after.platoons)}"
                    if len(before.platoons) != len(after.platoons)
                    else "platoon membership changed"
                )
            )
        if [c.id for c in before.roster] != [c.id for c in after.roster]:
            changes.append(
                TelemetryChange(f"roster size: {len(before.roster)} -> {len(after.roster)}")
            )

        selected_before = cls._selected_character(before)
        selected_after = cls._selected_character(after)
        if selected_before is not None and selected_after is not None:
            changed("food items", selected_before.food_items, selected_after.food_items)
            changed("current goal", selected_before.current_goal, selected_after.current_goal)
            changed("alive", selected_before.alive, selected_after.alive)
            changed("conscious", selected_before.conscious, selected_after.conscious)
            changed("in combat", selected_before.in_combat, selected_after.in_combat)
            changed("indoors", selected_before.indoors, selected_after.indoors)
            if cls._character_inventory_digest(selected_before) != cls._character_inventory_digest(
                selected_after
            ):
                changes.append(
                    TelemetryChange(
                        f"inventory items: {len(selected_before.inventory)} -> "
                        f"{len(selected_after.inventory)}"
                    )
                )
            if cls._character_work_digest(selected_before) != cls._character_work_digest(
                selected_after
            ):
                changes.append(TelemetryChange("selected work state changed"))
            reserve_change = nutrition_reserve_change(
                selected_before.hunger,
                selected_after.hunger,
            )
            if reserve_change is not None:
                changes.append(TelemetryChange(reserve_change))
            if selected_before.position is not None and selected_after.position is not None:
                distance = dist(
                    (
                        selected_before.position.x,
                        selected_before.position.y,
                        selected_before.position.z,
                    ),
                    (
                        selected_after.position.x,
                        selected_after.position.y,
                        selected_after.position.z,
                    ),
                )
                if distance >= 0.5:
                    changes.append(
                        TelemetryChange(
                            f"{selected_after.name} moved {distance:.2f} world units",
                            decision_relevant=False,
                        )
                    )

        roster_before = {c.id: c for c in before.roster}
        roster_after = {c.id: c for c in after.roster}
        selected_id = selected_after.id if selected_after is not None else None
        for member_id in sorted(roster_before.keys() & roster_after.keys()):
            member_before = roster_before[member_id]
            member_after = roster_after[member_id]
            if member_before.platoon_id != member_after.platoon_id:
                changes.append(
                    TelemetryChange(
                        f"{member_after.name} platoon: "
                        f"{member_before.platoon_id!r} -> {member_after.platoon_id!r}"
                    )
                )
            changes.extend(
                TelemetryChange(label)
                for label in cls._building_changes(
                    before, after, member_after, was_indoors=member_before.indoors
                )
            )
            changes.extend(
                TelemetryChange(label)
                for label in law_changes(member_before, member_after)
            )
            if member_id == selected_id:
                continue
            if member_before.indoors != member_after.indoors:
                changes.append(
                    TelemetryChange(
                        f"{member_after.name} indoors: "
                        f"{member_before.indoors!r} -> {member_after.indoors!r}"
                    )
                )
            if cls._character_inventory_digest(
                member_before
            ) != cls._character_inventory_digest(member_after):
                changes.append(
                    TelemetryChange(
                        f"{member_after.name} inventory items: "
                        f"{len(member_before.inventory)} -> {len(member_after.inventory)}"
                    )
                )
            if cls._character_work_digest(member_before) != cls._character_work_digest(
                member_after
            ):
                changes.append(TelemetryChange(f"{member_after.name} work state changed"))

        if cls._resource_targets_digest(before) != cls._resource_targets_digest(after):
            changes.append(TelemetryChange("natural resource state changed"))

        visible_before = {
            entity.name for entity in before.nearby_entities if entity.visible is True
        }
        visible_after = {entity.name for entity in after.nearby_entities if entity.visible is True}
        appeared = sorted(visible_after - visible_before)
        disappeared = sorted(visible_before - visible_after)
        if appeared:
            changes.append(TelemetryChange(f"visible entities appeared: {', '.join(appeared)}"))
        if disappeared:
            changes.append(
                TelemetryChange(f"visible entities disappeared: {', '.join(disappeared)}")
            )

        candidate_before = cls._vendor_candidates(before)
        candidate_after = cls._vendor_candidates(after)
        for key in sorted(candidate_before.keys() & candidate_after.keys()):
            old = candidate_before[key]
            new = candidate_after[key]
            if old.distance is not None and new.distance is not None:
                delta = new.distance - old.distance
                if abs(delta) >= 0.5:
                    direction = "farther" if delta > 0 else "closer"
                    # Closing on a named vendor is route progress the planner
                    # chose, not incidental drift.
                    changes.append(
                        TelemetryChange(
                            f"distance to {new.name}: {old.distance:.2f} -> "
                            f"{new.distance:.2f} ({abs(delta):.2f} {direction})"
                        )
                    )
            if old.camera_bearing_degrees is not None and new.camera_bearing_degrees is not None:
                bearing_delta = (
                    new.camera_bearing_degrees - old.camera_bearing_degrees + 180.0
                ) % 360.0 - 180.0
                if abs(bearing_delta) >= 3.0:
                    # Where the camera points is a view detail, not a change in
                    # what the agent can choose to do next.
                    changes.append(
                        TelemetryChange(
                            f"camera bearing to {new.name}: "
                            f"{old.camera_bearing_degrees:.1f} -> "
                            f"{new.camera_bearing_degrees:.1f} degrees",
                            decision_relevant=False,
                        )
                    )
        if target_id is not None:
            target_before = cls._target_distance(before, target_id)
            target_after = cls._target_distance(after, target_id)
            if target_before is not None and target_after is not None:
                _, old_distance = target_before
                target_name, new_distance = target_after
                delta = new_distance - old_distance
                if abs(delta) >= 0.5:
                    direction = "farther" if delta > 0 else "closer"
                    label = (
                        f"distance to {target_name}: {old_distance:.2f} -> "
                        f"{new_distance:.2f} ({abs(delta):.2f} {direction})"
                    )
                    if not any(change.label == label for change in changes):
                        changes.append(TelemetryChange(label))
        return changes

    @staticmethod
    def _building_changes(
        before: TelemetrySnapshot,
        after: TelemetrySnapshot,
        member: CharacterState,
        *,
        was_indoors: bool | None,
    ) -> list[str]:
        """Which building somebody went into or came out of, by name.

        Going from one shop straight into the next leaves `indoors` as it was, so
        without this the agent is told nothing of where it now stands.
        """

        if not {"world.places"} <= set(before.capabilities) & set(after.capabilities):
            return []

        def inside(snapshot: TelemetrySnapshot) -> Place | None:
            return next(
                (place for place in snapshot.places if member.id in place.squad_inside_ids),
                None,
            )

        old, new = inside(before), inside(after)
        if new is not None and (old is None or old.id != new.id):
            # The list covers what is around whoever is selected, so a building
            # can come into it with somebody who was in there all along.
            was_elsewhere = (
                old is not None
                or was_indoors is False
                or any(place.id == new.id for place in before.places)
            )
            return [f"{member.name} is now inside {new.label()}"] if was_elsewhere else []
        # A building missing from the list is no proof that anybody left it.
        if old is not None and new is None and member.indoors is False:
            return [f"{member.name} came out of {old.label()}"]
        return []

    @classmethod
    def _telemetry_changes(
        cls,
        before: TelemetrySnapshot | None,
        after: TelemetrySnapshot | None,
        *,
        target_id: str | None = None,
    ) -> list[str]:
        return [
            change.label
            for change in cls._telemetry_changes_detailed(
                before,
                after,
                target_id=target_id,
            )
        ]

    @staticmethod
    def _visual_change_fraction(before: Observation, after: Observation) -> float | None:
        if before.screenshot_path is None or after.screenshot_path is None:
            return None
        try:
            with Image.open(before.screenshot_path) as before_image:
                before_gray = before_image.convert("L").resize((96, 54), Image.Resampling.BILINEAR)
            with Image.open(after.screenshot_path) as after_image:
                after_gray = after_image.convert("L").resize((96, 54), Image.Resampling.BILINEAR)
        except (OSError, ValueError):
            return None
        histogram = ImageChops.difference(before_gray, after_gray).histogram()
        changed_pixels = sum(histogram[8:])
        return changed_pixels / (96 * 54)

    @staticmethod
    def _movement_distance(
        before: CharacterState | None,
        after: CharacterState | None,
    ) -> float | None:
        if before is None or after is None or before.position is None or after.position is None:
            return None
        return dist(
            (before.position.x, before.position.y, before.position.z),
            (after.position.x, after.position.y, after.position.z),
        )

    def observe_plan_transition(
        self,
        plan: PlanEnvelope,
        step: PlanStep,
        before: Observation,
        transition: Transition,
        command_id: str | None,
        action_start_revision: WorldStateRevision | None,
    ) -> Observation:
        decision = _OutcomeIntent(
            intent=f"Execute plan {plan.plan_id} step {step.step_id}.",
        )
        return self.record_transition(
            decision,
            before,
            transition,
            command_id=command_id,
            action_start_revision=action_start_revision,
            plan_id=plan.plan_id,
            plan_version=plan.plan_version,
            step_id=step.step_id,
        )

    @staticmethod
    def _blind_movement_feedback(movement_distance: float) -> str:
        return (
            f"The selected character moved {movement_distance:.2f} world units "
            "and nothing else changed: no character, target, interface, or "
            "resource became available or unavailable. Distance is not progress. "
            "Do not repeat a bearing on the same evidence; either name an "
            "observed destination or change approach."
        )

    @staticmethod
    def _selected_character(snapshot: TelemetrySnapshot | None) -> CharacterState | None:
        if snapshot is None:
            return None
        selected_id = snapshot.primary_character_id
        if selected_id is not None:
            selected = next(
                (character for character in snapshot.roster if character.id == selected_id),
                None,
            )
            if selected is not None:
                return selected
        selected_members = snapshot.selected_characters()
        if len(selected_members) == 1:
            return selected_members[0]
        return None
