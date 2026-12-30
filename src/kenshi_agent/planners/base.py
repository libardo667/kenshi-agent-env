from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from ..affordances import AffordanceEnumeration, enumerate_affordance_set
from ..config import PlannerConfig, PlannerOutputPolicy
from ..core.affordance import AffordanceSetEvent
from ..core.observation import Observation
from ..core.planner_context import (
    AuthoredPlannerContext,
    PlannerContextManifest,
)
from ..core.planning import PlannerOutput
from .context_capacity import conservative_text_token_estimate
from .plan_proposal import PlanProposal

_LOG = logging.getLogger(__name__)

HostedProposalModel = type[PlanProposal]
HostedPlannerFailureCategory = Literal[
    "output_truncated",
    "empty_response",
    "malformed_structured_output",
]
CROWDED_SHARE = 0.25
PLANNER_OUTPUT_POLICY_MARKER = "{{PLANNER_OUTPUT_POLICY}}"


def planner_output_policy_language(policy: PlannerOutputPolicy) -> str:
    """Render every model-facing cardinality statement from the typed owner."""

    return "\n".join(
        (
            f"- State a broader gameplay objective, then choose {policy.cardinality_phrase}.",
            "- Put that choice in `steps`. Copy its `semantic` and only parameters "
            "declared by the same current offer. When `target_id_required` is false, "
            "emit `target_id: null`; when true, copy the exact `target_id`. Never "
            "emit the runtime-only `affordance_id`.",
            "- Do not queue later selections or reserve an affordance for a later "
            "step. The runtime observes again before the next deliberation.",
            "- Example: an objective may be `Establish a reliable food supply` while "
            "the current selection is one concrete offered affordance toward it; "
            "later selections wait for later observations.",
        )
    )


def render_planner_instructions(template: str, policy: PlannerOutputPolicy) -> str:
    """Inject the output policy once; a prompt cannot carry a hand-written copy."""

    occurrences = template.count(PLANNER_OUTPUT_POLICY_MARKER)
    if occurrences != 1:
        raise ValueError(
            "planner prompt must contain exactly one output-policy marker; "
            f"found {occurrences}"
        )
    return template.replace(
        PLANNER_OUTPUT_POLICY_MARKER,
        planner_output_policy_language(policy),
    )


def planner_request_text(output_model: type[PlanProposal], policy: PlannerOutputPolicy) -> str:
    """Build the per-call request from the same policy as prompt and schema."""

    return f"{policy.request_text} Return the {output_model.__name__} schema only.\n\n"


def hosted_proposal_model(observation: Observation) -> HostedProposalModel:
    """The only schema a hosted playing model can return."""

    del observation
    return PlanProposal


def crowding_warning(
    *,
    instruction_tokens: int,
    context_window_tokens: int | None,
) -> str | None:
    """Say when the fixed instructions leave a model little room for the game.

    Never a reason to stop: only what a model can physically read is a limit, and
    `hosted_context_envelope` keeps that one.
    """

    if context_window_tokens is None:
        return None
    share = instruction_tokens / context_window_tokens
    if share <= CROWDED_SHARE:
        return None
    return (
        f"The instructions may take up to {share:.0%} of what this model can read "
        f"({context_window_tokens} tokens). Less of the game will fit beside them."
    )


def output_token_budget(
    config: PlannerConfig,
    *,
    output_policy: PlannerOutputPolicy,
) -> int:
    # Runtime-owned options may run for minutes, but their duration does not
    # enlarge the hosted model's response contract.
    expected_steps = output_policy.current_affordances_per_deliberation
    return min(
        config.max_output_tokens_ceiling,
        config.max_output_tokens_base
        + config.max_output_tokens_per_plan_step * expected_steps,
    )


def _string_ids(items: Any, key: str) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {
        value
        for item in items
        if isinstance(item, dict)
        for value in [item.get(key)]
        if isinstance(value, str)
    }


def _payload_target_ids(payload: dict[str, Any], observation: Observation) -> set[str]:
    """Current entity IDs actually present in world-facing payload fields."""

    candidates: set[str] = set()
    telemetry = payload.get("telemetry")
    if isinstance(telemetry, dict):
        for field in (
            "roster",
            "platoons",
            "nearby_entities",
            "world_targets",
            "known_map_destinations",
            "places",
        ):
            candidates.update(_string_ids(telemetry.get(field), "id"))
        active_platoon = telemetry.get("active_platoon_id")
        if isinstance(active_platoon, str):
            candidates.add(active_platoon)
        ui = telemetry.get("ui")
        if isinstance(ui, dict):
            for field in (
                "dialogue_target_id",
                "context_inventory_target_id",
            ):
                value = ui.get(field)
                if isinstance(value, str):
                    candidates.add(value)
        primary = telemetry.get("primary_character_id")
        if isinstance(primary, str):
            candidates.add(primary)
        selected = telemetry.get("selected_character_ids")
        if isinstance(selected, list):
            candidates.update(value for value in selected if isinstance(value, str))
    affordances = payload.get("affordances")
    if isinstance(affordances, list):
        for affordance in affordances:
            if not isinstance(affordance, dict):
                continue
            target = affordance.get("target")
            if isinstance(target, dict):
                target_id = target.get("target_id")
                if isinstance(target_id, str):
                    candidates.add(target_id)
    return candidates & observation.current_memory_target_ids()


def planner_context_manifest(
    observation: Observation,
    *,
    context_id: str,
    input_kind: Literal["full_observation", "budgeted_json", "scripted"],
    payload: dict[str, Any] | None = None,
    payload_characters: int | None = None,
    context_capacity_source: str | None = None,
    context_window_tokens: int | None = None,
    compaction_target_tokens: int | None = None,
    hard_observation_tokens: int | None = None,
    context_token_estimator: str | None = None,
    reserved_output_tokens: int | None = None,
    reserved_static_tokens: int | None = None,
    reserved_image_tokens: int | None = None,
    proactive_headroom_tokens: int | None = None,
) -> PlannerContextManifest:
    """Describe only identities the final planner representation contains."""

    candidate_memory_ids = {
        record.memory_id for record in observation.memories
    }
    if observation.memory_search is not None:
        candidate_memory_ids.update(
            record.memory_id for record in observation.memory_search.records
        )
    candidate_memory_ids.update(
        receipt.memory_id
        for receipt in observation.recent_continuity_receipts
        if receipt.memory_id is not None
    )

    if input_kind == "scripted":
        action_outcome_ids: set[str] = set()
        plan_outcome_ids: set[str] = set()
        memory_ids: set[str] = set()
        continuity_receipt_ids: set[str] = set()
        memory_read_receipt_ids: set[str] = set()
        fieldbook_project_ids: set[str] = set()
        fieldbook_entry_ids: set[str] = set()
        fieldbook_receipt_ids: set[str] = set()
        fieldbook_read_receipt_ids: set[str] = set()
        advisor_brief_ids: set[str] = set()
        current_target_ids: set[str] = set()
        current_observation_delivered = False
    elif payload is None:
        action_outcome_ids = {
            outcome.outcome_id for outcome in observation.recent_action_outcomes
        }
        if observation.memory_search is not None:
            action_outcome_ids.update(
                outcome.outcome_id
                for outcome in observation.memory_search.action_outcomes
            )
        plan_outcome_ids = {
            outcome.plan_outcome_id for outcome in observation.recent_plan_outcomes
        }
        if observation.memory_search is not None:
            plan_outcome_ids.update(
                outcome.plan_outcome_id
                for outcome in observation.memory_search.plan_outcomes
            )
        memory_ids = {record.memory_id for record in observation.memories}
        if observation.memory_search is not None:
            memory_ids.update(
                record.memory_id for record in observation.memory_search.records
            )
        memory_ids.update(
            receipt.memory_id
            for receipt in observation.recent_continuity_receipts
            if receipt.memory_id is not None
        )
        continuity_receipt_ids = {
            receipt.receipt_id
            for receipt in observation.recent_continuity_receipts
        }
        memory_read_receipt_ids = (
            {observation.memory_search.receipt_id}
            if observation.memory_search is not None
            else set()
        )
        fieldbook_project_ids = {
            project.project_id for project in observation.fieldbook_projects
        }
        if observation.active_fieldbook_project is not None:
            fieldbook_project_ids.add(
                observation.active_fieldbook_project.project_id
            )
        fieldbook_entry_ids = set()
        if observation.fieldbook_read is not None:
            fieldbook_project_ids.update(
                observation.fieldbook_read.project_ids
            )
            fieldbook_entry_ids.update(observation.fieldbook_read.entry_ids)
        for receipt in observation.recent_fieldbook_receipts:
            if receipt.project_id is not None:
                fieldbook_project_ids.add(receipt.project_id)
            if receipt.entry_id is not None:
                fieldbook_entry_ids.add(receipt.entry_id)
        fieldbook_receipt_ids = {
            receipt.receipt_id
            for receipt in observation.recent_fieldbook_receipts
        }
        fieldbook_read_receipt_ids = (
            {observation.fieldbook_read.receipt_id}
            if observation.fieldbook_read is not None
            else set()
        )
        latest_brief = observation.advisor.latest_brief
        advisor_brief_ids = (
            {latest_brief.brief_id} if latest_brief is not None else set()
        )
        current_target_ids = observation.current_memory_target_ids()
        current_observation_delivered = True
    else:
        action_outcome_ids = _string_ids(
            payload.get("recent_action_outcomes"), "outcome_id"
        )
        plan_outcome_ids = _string_ids(
            payload.get("recent_plan_outcomes"), "plan_outcome_id"
        )
        memory_ids = _string_ids(payload.get("memories"), "memory_id")
        search = payload.get("memory_search")
        if isinstance(search, dict):
            memory_ids.update(_string_ids(search.get("records"), "memory_id"))
            action_outcome_ids.update(
                _string_ids(search.get("action_outcomes"), "outcome_id")
            )
            plan_outcome_ids.update(
                _string_ids(search.get("plan_outcomes"), "plan_outcome_id")
            )
        memory_read_receipt_ids = (
            {search["receipt_id"]}
            if isinstance(search, dict)
            and isinstance(search.get("receipt_id"), str)
            else set()
        )
        fieldbook_project_ids = _string_ids(
            payload.get("fieldbook_projects"),
            "project_id",
        )
        active_fieldbook = payload.get("active_fieldbook_project")
        if isinstance(active_fieldbook, dict):
            active_project_id = active_fieldbook.get("project_id")
            if isinstance(active_project_id, str):
                fieldbook_project_ids.add(active_project_id)
        fieldbook_entry_ids = set()
        fieldbook_read = payload.get("fieldbook_read")
        if isinstance(fieldbook_read, dict):
            fieldbook_project_ids.update(
                _string_ids(fieldbook_read.get("entries"), "project_id")
            )
            fieldbook_entry_ids.update(
                _string_ids(fieldbook_read.get("entries"), "entry_id")
            )
            read_project = fieldbook_read.get("project")
            if isinstance(read_project, dict):
                read_project_id = read_project.get("project_id")
                if isinstance(read_project_id, str):
                    fieldbook_project_ids.add(read_project_id)
        for receipt in payload.get("recent_fieldbook_receipts", []):
            if not isinstance(receipt, dict):
                continue
            receipt_project_id = receipt.get("project_id")
            receipt_entry_id = receipt.get("entry_id")
            if isinstance(receipt_project_id, str):
                fieldbook_project_ids.add(receipt_project_id)
            if isinstance(receipt_entry_id, str):
                fieldbook_entry_ids.add(receipt_entry_id)
        fieldbook_receipt_ids = _string_ids(
            payload.get("recent_fieldbook_receipts"),
            "receipt_id",
        )
        fieldbook_read_receipt_ids = (
            {fieldbook_read["receipt_id"]}
            if isinstance(fieldbook_read, dict)
            and isinstance(fieldbook_read.get("receipt_id"), str)
            else set()
        )
        for receipt in payload.get("recent_continuity_receipts", []):
            if isinstance(receipt, dict) and isinstance(receipt.get("memory_id"), str):
                memory_ids.add(receipt["memory_id"])
        continuity_receipt_ids = _string_ids(
            payload.get("recent_continuity_receipts"),
            "receipt_id",
        )
        advisor = payload.get("advisor")
        latest_brief = advisor.get("latest_brief") if isinstance(advisor, dict) else None
        advisor_brief_ids = (
            {latest_brief["brief_id"]}
            if isinstance(latest_brief, dict)
            and isinstance(latest_brief.get("brief_id"), str)
            else set()
        )
        current_target_ids = _payload_target_ids(payload, observation)
        current_observation_delivered = "world_revision" in payload

    return PlannerContextManifest(
        context_id=context_id,
        run_id=observation.run_id,
        authored_revision=observation.world_revision,
        current_observation_delivered=current_observation_delivered,
        telemetry_was_fresh=(
            observation.telemetry is not None and not observation.telemetry_stale
        ),
        input_kind=input_kind,
        current_target_ids=sorted(current_target_ids),
        action_outcome_ids=sorted(action_outcome_ids),
        plan_outcome_ids=sorted(plan_outcome_ids),
        memory_ids=sorted(memory_ids),
        continuity_receipt_ids=sorted(continuity_receipt_ids),
        memory_read_receipt_ids=sorted(memory_read_receipt_ids),
        fieldbook_project_ids=sorted(fieldbook_project_ids),
        fieldbook_entry_ids=sorted(fieldbook_entry_ids),
        fieldbook_receipt_ids=sorted(fieldbook_receipt_ids),
        fieldbook_read_receipt_ids=sorted(fieldbook_read_receipt_ids),
        advisor_brief_ids=sorted(advisor_brief_ids),
        candidate_memory_count=len(candidate_memory_ids),
        payload_characters=payload_characters,
        context_capacity_source=context_capacity_source,
        context_window_tokens=context_window_tokens,
        compaction_target_tokens=compaction_target_tokens,
        hard_observation_tokens=hard_observation_tokens,
        context_token_estimator=context_token_estimator,
        reserved_output_tokens=reserved_output_tokens,
        reserved_static_tokens=reserved_static_tokens,
        reserved_image_tokens=reserved_image_tokens,
        proactive_headroom_tokens=proactive_headroom_tokens,
        created_at=datetime.now(UTC),
    )


@dataclass(frozen=True, slots=True)
class PreparedPlannerInput:
    """Final planner representation paired with its immutable authored basis."""

    context: AuthoredPlannerContext
    affordance_set: AffordanceSetEvent
    payload: str | None = None


@dataclass(frozen=True, slots=True)
class HostedPlannerCallDiagnostics:
    """Non-secret request and provider-terminal facts for one hosted call."""

    provider_kind: Literal["openrouter", "openai"]
    output_model: str
    requested_model: str
    response_model: str | None
    provider_name: str | None
    response_id: str | None
    finish_reason: str | None
    max_output_tokens: int
    prompt_tokens: int | None
    completion_tokens: int | None
    reasoning_tokens: int | None
    total_tokens: int | None
    response_characters: int
    system_characters: int
    observation_characters: int
    schema_characters: int
    request_text_characters: int
    schema_in_prompt: bool
    screenshot_included: bool
    continuation_count: int = 0
    segment_finish_reasons: tuple[str | None, ...] = ()
    response_ids: tuple[str, ...] = ()
    schema_refusal_count: int = 0
    native_finish_reason: str | None = None
    segment_native_finish_reasons: tuple[str | None, ...] = ()
    provider_error_type: str | None = None
    cached_tokens: int | None = None
    cache_write_tokens: int | None = None
    proposal_sidecar_rejections: tuple[str, ...] = ()
    proposal_fallback_reason: str | None = None

    def event_payload(self) -> dict[str, Any]:
        return {
            field: (
                list(value)
                if isinstance(value := getattr(self, field), tuple)
                else value
            )
            for field in self.__dataclass_fields__
        }


class HostedPlannerStaleChoiceError(RuntimeError):
    """The planner chose an affordance the current observation no longer offers.

    Not a malformed response: the model answered in schema, against a menu that
    has since changed. Common wherever the interface repaints - a trade window's
    cells carry prices and quantities in their labels, so the same control is a
    different choice a moment later.

    Retryable by construction, because the next attempt is authored against a
    fresh observation with the current menu in it. The coordinator's bounded
    replan machinery owns how many times that is worth trying.
    """

    def __init__(
        self,
        diagnostics: HostedPlannerCallDiagnostics,
        *,
        detail: str = "",
    ) -> None:
        self.diagnostics = diagnostics
        self.detail = detail[:1000]
        rejection = (
            f" The exact rejection was: {self.detail}" if self.detail else ""
        )
        self.retry_feedback = (
            "The affordance you selected is no longer offered - the interface "
            "changed between the observation you planned against and this one. "
            "Choose again from the affordances in the current observation, and "
            "prefer a choice that does not depend on a control whose label "
            f"carries a changing price or quantity.{rejection}"
        )
        self.failure_signature = "stale_affordance_choice"
        super().__init__(
            "Planner selected an affordance absent from the current observation: "
            + self.detail
        )


class HostedPlannerResponseError(RuntimeError):
    """A provider returned a terminal response that cannot authorize a plan."""

    def __init__(
        self,
        category: HostedPlannerFailureCategory,
        diagnostics: HostedPlannerCallDiagnostics,
        *,
        detail: str = "",
        response_excerpt: str = "",
    ) -> None:
        self.category = category
        self.diagnostics = diagnostics
        # Why it failed, and enough of what arrived to see it. Without these a
        # malformed response is unattributable from the bundle: the runtime
        # discarded the body and logged only that something was wrong.
        self.detail = detail[:1000]
        self.response_excerpt = response_excerpt[:1200]
        finish_reason = diagnostics.finish_reason or "unknown"
        self.failure_signature = (
            f"{diagnostics.provider_kind}:{category}:"
            f"{diagnostics.output_model}:{finish_reason}"
        )
        if category == "output_truncated":
            self.retry_feedback = (
                "The provider hit its output limit before the JSON completed. "
                f"Return one compact {diagnostics.output_model} that preserves your "
                "strategic intent: use concise strings, include only steps needed for "
                "the next coherent milestone, omit optional sidecars unless essential, "
                "and close every JSON value."
            )
            message = (
                f"{diagnostics.provider_kind} ended {diagnostics.output_model} at "
                f"the output limit (finish_reason={finish_reason!r})."
            )
        elif category == "empty_response":
            self.retry_feedback = (
                "The provider returned no usable text. Return one compact "
                f"{diagnostics.output_model} as complete JSON while preserving "
                "the intended strategy."
            )
            message = (
                f"{diagnostics.provider_kind} returned no text for "
                f"{diagnostics.output_model} (finish_reason={finish_reason!r})."
            )
        else:
            # Saying "malformed JSON" when the JSON was well-formed and a field
            # constraint failed leaves the model nothing to correct, so it
            # returns the same plan. live-hub-survival-pair-20260729-r2 died
            # that way: a sound plan to close the leftover screens and go mine
            # iron, rejected three times for setting `retry_budget` on steps
            # that are not `safe_to_retry`, and told only that its JSON was bad.
            correction = (
                f" The exact validation errors were: {self.detail}"
                if self.detail
                else ""
            )
            self.retry_feedback = (
                f"Your {diagnostics.output_model} did not satisfy the schema. "
                "Keep your strategic intent and return one compact "
                f"{diagnostics.output_model} as complete JSON with no prose and "
                f"no code fence.{correction}"
            )
            message = (
                f"{diagnostics.provider_kind} returned malformed "
                f"{diagnostics.output_model} JSON "
                f"(finish_reason={finish_reason!r})."
            )
        super().__init__(message)


def prepared_budgeted_input(
    observation: Observation,
    *,
    context_id: str,
    payload: str,
    affordance_enumeration: AffordanceEnumeration,
    context_capacity_source: str | None = None,
    context_window_tokens: int | None = None,
    compaction_target_tokens: int | None = None,
    hard_observation_tokens: int | None = None,
    context_token_estimator: str | None = None,
    reserved_output_tokens: int | None = None,
    reserved_static_tokens: int | None = None,
    reserved_image_tokens: int | None = None,
    proactive_headroom_tokens: int | None = None,
) -> PreparedPlannerInput:
    document = json.loads(payload)
    if not isinstance(document, dict):
        raise ValueError("Planner observation payload must be one JSON object.")
    delivered = document.get("affordances")
    if not isinstance(delivered, list):
        raise ValueError("Planner observation payload must carry an affordance list.")
    from ..planner_context import planner_affordance_digest

    expected = planner_affordance_digest(
        observation,
        affordance_set=affordance_enumeration,
    )
    if delivered != expected:
        raise ValueError("Planner payload and affordance-set evidence disagree.")
    return PreparedPlannerInput(
        context=AuthoredPlannerContext(
            manifest=planner_context_manifest(
                observation,
                context_id=context_id,
                input_kind="budgeted_json",
                payload=document,
                payload_characters=len(payload),
                context_capacity_source=context_capacity_source,
                context_window_tokens=context_window_tokens,
                compaction_target_tokens=compaction_target_tokens,
                hard_observation_tokens=hard_observation_tokens,
                context_token_estimator=context_token_estimator,
                reserved_output_tokens=reserved_output_tokens,
                reserved_static_tokens=reserved_static_tokens,
                reserved_image_tokens=reserved_image_tokens,
                proactive_headroom_tokens=proactive_headroom_tokens,
            ),
            observation=observation,
        ),
        affordance_set=affordance_enumeration.as_evidence(context_id=context_id),
        payload=payload,
    )


class Planner(ABC):
    _told_it_is_crowded = False
    _told_left_out: frozenset[str] = frozenset()

    def warn_if_crowded(
        self,
        observation: Observation,
        *,
        static_text: str,
        context_window_tokens: int | None,
    ) -> None:
        """Warn once in a run that the instructions leave little room, and go on."""

        if self._told_it_is_crowded:
            return
        warning = crowding_warning(
            # Counted as the envelope counts, so that this comes before it leaves
            # anything out.
            instruction_tokens=conservative_text_token_estimate(
                static_text + "".join(topic.text for topic in observation.topics.open)
            ),
            context_window_tokens=context_window_tokens,
        )
        if warning is not None:
            self._told_it_is_crowded = True
            _LOG.warning(warning)

    def warn_if_shortened(self, payload: str) -> None:
        """Say when a kind of thing is first left out for this model, and go on."""

        budget = json.loads(payload).get("observation_budget")
        if budget is None:
            return
        collections, fields = budget["omitted"]["collections"], budget["omitted"]["fields"]
        kinds = self._told_left_out.union(collections, fields)
        if kinds == self._told_left_out:
            return
        self._told_left_out = kinds
        missing = [
            f"{count['original'] - count['retained']} of {count['original']} {name}"
            for name, count in collections.items()
        ]
        _LOG.warning(
            "To be sure that a request fits this model, it is shown less than there is "
            "to know now. Left out: " + ", ".join(missing + fields) + "."
        )

    def prepare_input(
        self,
        observation: Observation,
        *,
        context_id: str,
    ) -> PreparedPlannerInput:
        """Prepare the representation this planner implementation consumes.

        In-process planners receive the full typed observation by default.
        Hosted planners override this with their final budgeted JSON.
        """

        # The base in-process interface receives only the typed Observation and
        # returns direct runtime actions.  It is not handed the semantic menu,
        # so recording current offers here would turn availability into false
        # delivery evidence. Hosted planners override this method and record
        # the enumeration actually serialized into their payload.
        affordance_enumeration = enumerate_affordance_set(
            observation,
            delivered=False,
        )
        return PreparedPlannerInput(
            context=AuthoredPlannerContext(
                manifest=planner_context_manifest(
                    observation,
                    context_id=context_id,
                    input_kind="full_observation",
                ),
                observation=observation,
            ),
            affordance_set=affordance_enumeration.as_evidence(context_id=context_id),
        )

    async def decide_prepared(self, prepared: PreparedPlannerInput) -> PlannerOutput:
        return await self.decide(prepared.context.observation)

    def take_call_diagnostics(self) -> HostedPlannerCallDiagnostics | None:
        """Return and clear optional hosted-call evidence."""

        return None

    @abstractmethod
    async def decide(self, observation: Observation) -> PlannerOutput:
        raise NotImplementedError
