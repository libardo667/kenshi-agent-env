"""Audit the correspondence of logged action attempts and observed outcomes.

This works on partial and historical logs. It measures the consistency of the
recorded evidence; it does not independently verify effects in the game.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from ..core.evidence import ActionOutcomeAssessment
from ..core.world import WorldStateRevision


@dataclass(frozen=True, slots=True)
class ActionEvidenceSummary:
    command_receipts: int = 0
    command_outcomes: int = 0
    uncorrelated_receipts: int = 0
    uncorrelated_outcomes: int = 0
    missing_outcomes: int = 0
    commands_without_pairs: int = 0
    orphan_outcomes: int = 0
    ambiguous_commands: int = 0
    inconsistent_pairs: int = 0
    incomplete_pairs: int = 0
    consistent_pairs: int = 0
    assessments: dict[str, int] = field(default_factory=dict)
    recorded_controller_verified_outcomes: int = 0

    @property
    def command_coverage_complete(self) -> bool:
        return (
            self.consistent_pairs > 0
            and self.commands_without_pairs == 0
            and self.consistent_pairs == self.command_receipts == self.command_outcomes
        )


# Older logs sometimes omitted fields of the revision. Pydantic's defaults
# cannot fill historical evidence: in particular they supply a current clock.
_REVISION_FIELDS = frozenset(WorldStateRevision.model_fields)


def _revision(value: Any) -> WorldStateRevision | None:
    if not isinstance(value, dict) or not _REVISION_FIELDS.issubset(value):
        return None
    try:
        return WorldStateRevision.model_validate(value, strict=True)
    except ValidationError:
        return None


def _pair_status(
    receipt_record: tuple[int, dict[str, Any]], outcome_record: tuple[int, dict[str, Any]]
) -> str:
    receipt_index, receipt = receipt_record
    outcome_index, outcome = outcome_record
    if receipt_index >= outcome_index:
        return "inconsistent"
    # The outcome recorder copies these values from the logged receipt.
    fields = (
        "action",
        "executed",
        "started_after_revision",
        "completed_at_revision",
        "causal_revision_advanced",
    )
    if any(
        field in receipt and field in outcome and receipt[field] != outcome[field]
        for field in fields
    ):
        return "inconsistent"
    if any(field not in receipt or field not in outcome for field in fields):
        return "incomplete"
    before = _revision(receipt["started_after_revision"])
    after = _revision(receipt["completed_at_revision"])
    if before is None or after is None:
        return "incomplete"
    advanced = receipt["causal_revision_advanced"]
    executed = receipt["executed"]
    assessment = outcome.get("assessment")
    controller_verified = outcome.get("controller_verified")
    if not isinstance(advanced, bool) or not isinstance(executed, bool):
        return "incomplete"
    if not isinstance(receipt["action"], dict) or not isinstance(
        receipt["action"].get("kind"), str
    ):
        return "incomplete"
    if advanced != after.is_later_than(before):
        return "inconsistent"
    if not isinstance(assessment, str) or assessment not in {
        item.value for item in ActionOutcomeAssessment
    }:
        return "incomplete"
    if not isinstance(controller_verified, bool):
        return "incomplete"
    if executed == (assessment == ActionOutcomeAssessment.NOT_EXECUTED):
        return "inconsistent"
    if (
        assessment in {ActionOutcomeAssessment.CHANGED, ActionOutcomeAssessment.NO_OP}
        and not advanced
    ):
        return "inconsistent"
    if controller_verified:
        ack = receipt.get("native_acknowledgement")
        if isinstance(ack, dict) and ack.get("status") in ("rejected", "cancelled"):
            return "inconsistent"
        if outcome.get("semantic_status") in ("rejected", "cancelled"):
            return "inconsistent"
        if receipt.get("accepted") is None:
            return "incomplete"
        if (
            assessment != ActionOutcomeAssessment.CHANGED
            or receipt["accepted"] is not True
            or receipt.get("error_type") is not None
        ):
            return "inconsistent"
    return "consistent"


def summarize_action_evidence(records: Iterable[dict[str, Any]]) -> ActionEvidenceSummary:
    receipts: dict[tuple[str | None, str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    outcomes: dict[tuple[str | None, str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    uncorrelated_receipts = uncorrelated_outcomes = 0
    world_commands: set[tuple[str | None, str]] = set()
    contradictions: set[tuple[str | None, str]] = set()
    sequences: dict[tuple[str | None, str], int] = {}
    for ordinal, record in enumerate(records):
        event_type = record.get("event_type")
        payload = record.get("payload")
        owner = record.get("run_id")
        run_id = owner if isinstance(owner, str) else None
        if event_type == "world_state_event" and isinstance(payload, dict):
            if payload.get("event_type") in ("command_started", "command_completed"):
                evidence = payload.get("evidence")
                command = evidence.get("command_id") if isinstance(evidence, dict) else None
                if isinstance(command, str) and command.strip():
                    world_commands.add((run_id, command))
            continue
        if event_type not in ("action_receipt", "action_outcome"):
            continue
        command_id = payload.get("command_id") if isinstance(payload, dict) else None
        if (
            not isinstance(payload, dict)
            or not isinstance(command_id, str)
            or not command_id.strip()
        ):
            if event_type == "action_receipt":
                uncorrelated_receipts += 1
            else:
                uncorrelated_outcomes += 1
            continue
        key = (run_id, command_id)
        if payload.get("run_id", run_id) != run_id:
            contradictions.add(key)
        sequence = record.get("event_sequence")
        if sequence is not None:
            if type(sequence) is not int or (key in sequences and sequence <= sequences[key]):
                contradictions.add(key)
            else:
                sequences[key] = sequence
        grouped = receipts if event_type == "action_receipt" else outcomes
        grouped[key].append((ordinal, payload))

    missing = orphaned = ambiguous = inconsistent = incomplete = consistent = 0
    verified = 0
    assessments: dict[str, int] = {}
    for key in receipts.keys() | outcomes.keys():
        attempted = receipts.get(key, [])
        observed = outcomes.get(key, [])
        if len(attempted) > 1 or len(observed) > 1:
            ambiguous += 1
        elif not attempted:
            orphaned += 1
        elif not observed:
            missing += 1
        else:
            status = _pair_status(attempted[0], observed[0])
            if status == "inconsistent" or key in contradictions:
                inconsistent += 1
            elif status == "incomplete":
                incomplete += 1
            else:
                consistent += 1
                outcome = observed[0][1]
                assessment = outcome["assessment"]
                assessments[assessment] = assessments.get(assessment, 0) + 1
                verified += int(outcome["controller_verified"] is True)
    return ActionEvidenceSummary(
        command_receipts=sum(map(len, receipts.values())),
        command_outcomes=sum(map(len, outcomes.values())),
        uncorrelated_receipts=uncorrelated_receipts,
        uncorrelated_outcomes=uncorrelated_outcomes,
        missing_outcomes=missing,
        commands_without_pairs=len(world_commands - receipts.keys() - outcomes.keys()),
        orphan_outcomes=orphaned,
        ambiguous_commands=ambiguous,
        inconsistent_pairs=inconsistent,
        incomplete_pairs=incomplete,
        consistent_pairs=consistent,
        assessments=dict(sorted(assessments.items())),
        recorded_controller_verified_outcomes=verified,
    )

def is_command_evidence(record: dict[str, Any]) -> bool:
    """Avoid retaining the high-volume unrelated world events."""
    kind = record.get("event_type")
    if kind in ("action_receipt", "action_outcome"):
        return True
    payload = record.get("payload")
    return (
        kind == "world_state_event"
        and isinstance(payload, dict)
        and payload.get("event_type") in ("command_started", "command_completed")
    )
