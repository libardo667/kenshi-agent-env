"""Read-only, guide-grounded strategic advice for the playing planner.

The advisor is deliberately outside the environment boundary. It can interpret
the current observation and an attributed guide corpus, but it cannot author a
plan, dispatch an action, or emit a controller primitive.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import os
from collections import Counter
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

import yaml
from pydantic import Field, ValidationError, model_validator

from .affordances import partly_known_sources
from .config import AdvisorConfig
from .core.advisor import (
    AdvisorAttribution,
    AdvisorAvailability,
    AdvisorBrief,
    AdvisorConsultEvidence,
    AdvisorConsultStatus,
    AdvisorRecommendation,
)
from .core.base import StrictModel
from .core.evidence import ActionOutcome
from .core.observation import Observation
from .core.operation import (
    AdvisorFocus,
    ConsultAdvisorAction,
)
from .hosted_continuation import (
    CONTINUE_STRUCTURED_JSON_SUFFIX,
    TRUNCATED_FINISH_REASONS,
    assistant_continuation,
    message_field,
    structured_json_was_truncated,
)
from .law import law_state
from .nutrition import model_facing_telemetry_payload
from .planner_context import (
    planner_law_digest,
    planner_nutrition_digest,
    planner_wound_digest,
)
from .planners.schema_dialect import portable_response_format


class GuideSource(StrictModel):
    source_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    title: str = Field(min_length=1, max_length=300)
    creator: str | None = Field(default=None, max_length=200)
    url: str = Field(min_length=1, max_length=1000)
    source_type: str = Field(min_length=1, max_length=80)
    accessed_on: date

    def attribution(self) -> AdvisorAttribution:
        return AdvisorAttribution(
            source_id=self.source_id,
            title=self.title,
            creator=self.creator,
            url=self.url,
        )


class GuideFact(StrictModel):
    fact_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    claim: str = Field(min_length=1, max_length=1000)
    source_ids: list[str] = Field(min_length=1, max_length=8)
    tags: list[str] = Field(min_length=1, max_length=12)
    confidence: str = Field(pattern=r"^(high|medium|contested)$")
    note: str | None = Field(default=None, max_length=800)


class GuideCorpus(StrictModel):
    corpus_version: str = Field(min_length=1, max_length=80)
    updated_on: date
    sources: list[GuideSource] = Field(min_length=1, max_length=100)
    facts: list[GuideFact] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def references_are_unique_and_resolved(self) -> GuideCorpus:
        source_ids = [source.source_id for source in self.sources]
        fact_ids = [fact.fact_id for fact in self.facts]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("guide source IDs must be unique")
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("guide fact IDs must be unique")
        known = set(source_ids)
        for fact in self.facts:
            unknown = set(fact.source_ids) - known
            if unknown:
                raise ValueError(
                    f"guide fact {fact.fact_id!r} cites unknown sources: {sorted(unknown)}"
                )
        return self

    @classmethod
    def load(cls, path: Path) -> GuideCorpus:
        with path.open("r", encoding="utf-8") as handle:
            return cls.model_validate(yaml.safe_load(handle) or {})

    def source_map(self) -> dict[str, GuideSource]:
        return {source.source_id: source for source in self.sources}

    def prompt_payload(self, focus: AdvisorFocus) -> dict[str, Any]:
        focused = [
            fact for fact in self.facts if focus.value in fact.tags or "general" in fact.tags
        ]
        facts = focused or self.facts
        cited = {source_id for fact in facts for source_id in fact.source_ids}
        return {
            "corpus_version": self.corpus_version,
            "sources": [
                source.model_dump(mode="json")
                for source in self.sources
                if source.source_id in cited
            ],
            "facts": [fact.model_dump(mode="json") for fact in facts],
        }


class AdvisorDraft(StrictModel):
    summary: str = Field(min_length=1, max_length=1200)
    recommendations: list[AdvisorRecommendation] = Field(min_length=1, max_length=4)
    uncertainties: list[str] = Field(default_factory=list, max_length=8)


class StrategyAdvisor(Protocol):
    provider: str
    model: str

    async def advise(
        self,
        *,
        action: ConsultAdvisorAction,
        observation: Observation,
        corpus: GuideCorpus,
    ) -> AdvisorDraft: ...


class OpenRouterStrategyAdvisor:
    """Small structured-output client for one read-only advisory call."""

    provider = "openrouter"

    def __init__(self, config: AdvisorConfig) -> None:
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:
            raise RuntimeError(
                "The OpenRouter advisor requires the optional dependency: "
                "pip install -e '.[openai]'"
            ) from exc
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise RuntimeError("OPENROUTER_API_KEY is required when advisor.enabled=true.")
        self.config = config
        self.model = config.model
        self.client: Any = AsyncOpenAI(api_key=api_key, base_url=config.base_url)

    async def advise(
        self,
        *,
        action: ConsultAdvisorAction,
        observation: Observation,
        corpus: GuideCorpus,
    ) -> AdvisorDraft:
        extra: dict[str, Any] = {}
        if self.config.reasoning_effort != "none":
            extra["reasoning_effort"] = self.config.reasoning_effort
        response_format = _advisor_response_format(corpus)
        prompt_corpus = corpus.prompt_payload(action.focus)
        fallback_source_ids = [
            source["source_id"]
            for source in prompt_corpus.get("sources", [])
            if isinstance(source, dict) and isinstance(source.get("source_id"), str)
        ][:2]
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a read-only creative strategic collaborator to another "
                    "model playing Kenshi. Offer materially different possibilities, "
                    "not a progression script or a conventional beginner playbook. "
                    "The observation shows what is currently happening and what is "
                    "currently possible; help the playing model imagine freely within "
                    "that evidence. Deliberate recoverable risk, experimentation, and "
                    "unusual goals are valid. `current_world.objective` is what "
                    "this run was asked to do. Where it names things to do, offer "
                    "different ways to get them done, not other goals in their "
                    "place; where it leaves the goal open, propose goals freely. "
                    "The rank field orders this answer by fit "
                    "to the question, not by a universal idea of correct play. Do not "
                    "author controller actions, plans, keys, clicks, coordinates, or "
                    "native commands. Treat the observation as current world evidence "
                    "and the attributed corpus as fallible sourced possibilities. The "
                    "current world's `telemetry_semantics` are authoritative "
                    "definitions of exported fields. Never invent a mechanic or source "
                    "ID; cite only exact `source_id` values from `guide_corpus.sources`. "
                    "Make uncertainty explicit, especially where community advice "
                    "is contested."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "question": action.question,
                        "focus": action.focus.value,
                        "current_world": advisor_world_payload(observation),
                        "guide_corpus": prompt_corpus,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        request_base = {
            "model": self.model,
            "max_completion_tokens": self.config.max_output_tokens,
            "extra_body": {
                "provider": {
                    "sort": self.config.provider_sort,
                    "require_parameters": self.config.require_parameters,
                }
            },
            **extra,
        }
        sent_messages = messages
        async with asyncio.timeout(self.config.timeout_seconds):
            response = await self.client.chat.completions.create(
                messages=sent_messages,
                response_format=response_format,
                **request_base,
            )

        response_parts: list[str] = []
        continuations = 0
        empty_retries = 0
        while True:
            choice = response.choices[0]
            message = choice.message
            content = message_field(message, "content")
            if not isinstance(content, str) or not content:
                if continuations == 0 and not response_parts and empty_retries < 1:
                    empty_retries += 1
                    async with asyncio.timeout(self.config.timeout_seconds):
                        response = await self.client.chat.completions.create(
                            messages=sent_messages,
                            response_format=response_format,
                            **request_base,
                        )
                    continue
                raise RuntimeError("OpenRouter advisor response contained no text.")
            response_parts.append(content)
            combined = "".join(response_parts)
            finish_reason = message_field(choice, "finish_reason")
            try:
                draft = AdvisorDraft.model_validate_json(
                    _clamp_advisor_draft_bounds(
                        _json_body(combined),
                        fallback_source_ids=fallback_source_ids,
                    )
                )
            except ValidationError as exc:
                truncated = (
                    isinstance(finish_reason, str)
                    and finish_reason in TRUNCATED_FINISH_REASONS
                    or structured_json_was_truncated(exc)
                )
                if not truncated:
                    raise
                validation_error = exc
            else:
                # A valid complete object is authoritative even if a provider
                # mislabeled its terminal reason as length.
                return draft

            if continuations >= self.config.max_output_continuations:
                raise RuntimeError(
                    "Advisor structured response remained truncated after "
                    f"{continuations} continuation(s): {validation_error}"
                ) from validation_error
            continuations += 1
            sent_messages = [
                *sent_messages,
                assistant_continuation(message),
                {
                    "role": "user",
                    "content": CONTINUE_STRUCTURED_JSON_SUFFIX,
                },
            ]
            async with asyncio.timeout(self.config.timeout_seconds):
                response = await self.client.chat.completions.create(
                    messages=sent_messages,
                    **request_base,
                )


class AdvisorSession:
    """Per-run policy, budget, suppression, and latest-brief state."""

    def __init__(
        self,
        config: AdvisorConfig,
        corpus: GuideCorpus,
        client: StrategyAdvisor,
    ) -> None:
        self.config = config
        self.corpus = corpus
        self.client = client
        self.calls_used = 0
        self.last_call_step: int | None = None
        self.last_state_fingerprint: str | None = None
        self.last_objective: str | None = None
        self.latest_brief: AdvisorBrief | None = None
        self._brief_objective: str | None = None
        self.request_pending = False

    def brief_for(self, objective: str | None) -> AdvisorBrief | None:
        """The latest advice, unless it was about an objective since replaced."""

        return self.latest_brief if self._brief_objective == objective else None

    def availability(self, observation: Observation) -> AdvisorAvailability:
        fingerprint = advisor_state_fingerprint(observation)
        remaining = max(self.config.max_calls_per_run - self.calls_used, 0)
        cooldown = self._cooldown_remaining(observation.step_index)
        if self.request_pending:
            return self._availability(
                observation,
                may_request=False,
                suggested=False,
                reason=(
                    "An advisor request is already pending; keep playing and "
                    "use the brief after it arrives."
                ),
                cooldown=cooldown,
            )
        if remaining == 0:
            return self._availability(
                observation,
                may_request=False,
                suggested=False,
                reason="The per-run advisor call budget is exhausted.",
                cooldown=cooldown,
            )
        if cooldown > 0:
            return self._availability(
                observation,
                may_request=False,
                suggested=False,
                reason=f"Advisor cooldown has {cooldown} strategic turn(s) remaining.",
                cooldown=cooldown,
            )
        if fingerprint == self.last_state_fingerprint:
            return self._availability(
                observation,
                may_request=False,
                suggested=False,
                reason="Meaningful state has not changed since the last advisor call.",
                cooldown=0,
            )

        repeated = repeated_action_signal(
            observation.recent_action_outcomes[-self.config.stall_window_actions :],
            threshold=self.config.stall_repeat_threshold,
        )
        cadence_due = (
            observation.step_index >= self.config.cadence_steps
            if self.last_call_step is None
            else observation.step_index - self.last_call_step >= self.config.cadence_steps
        )
        if repeated is not None:
            reason = f"Suggested: recent actions repeat the same strategy ({repeated})."
            suggested = True
        elif self.last_call_step is not None and observation.objective != self.last_objective:
            reason = "Suggested: the objective is new since the last advisor call."
            suggested = True
        elif cadence_due:
            reason = "Suggested: the periodic strategic review interval is due."
            suggested = True
        else:
            reason = "Available on request; no periodic or repetition signal is due."
            suggested = False
        return self._availability(
            observation,
            may_request=True,
            suggested=suggested,
            reason=reason,
            cooldown=0,
        )

    async def consult(
        self,
        action: ConsultAdvisorAction,
        observation: Observation,
    ) -> AdvisorConsultEvidence:
        fingerprint = advisor_state_fingerprint(observation)
        availability = self.availability(observation)
        if not availability.may_request:
            if availability.request_pending:
                status = AdvisorConsultStatus.PENDING
            elif self.calls_used >= self.config.max_calls_per_run:
                status = AdvisorConsultStatus.BUDGET_EXHAUSTED
            elif availability.cooldown_steps_remaining > 0:
                status = AdvisorConsultStatus.COOLDOWN
            else:
                status = AdvisorConsultStatus.UNCHANGED_STATE
            return AdvisorConsultEvidence(
                status=status,
                reason=availability.reason,
                calls_used=self.calls_used,
                max_calls=self.config.max_calls_per_run,
                state_fingerprint=fingerprint,
            )

        self.calls_used += 1
        self.last_call_step = observation.step_index
        self.last_state_fingerprint = fingerprint
        self.last_objective = observation.objective
        self.request_pending = True
        try:
            try:
                draft = await self.client.advise(
                    action=action,
                    observation=observation,
                    corpus=self.corpus,
                )
                normalized_draft, source_ids = _normalize_and_validate_source_ids(
                    draft,
                    self.corpus,
                )
                sources = self.corpus.source_map()
                brief = AdvisorBrief(
                    brief_id=f"advisor-{uuid4().hex}",
                    question=action.question,
                    focus=action.focus,
                    based_on_revision=observation.world_revision,
                    summary=normalized_draft.summary,
                    recommendations=normalized_draft.recommendations,
                    uncertainties=normalized_draft.uncertainties,
                    sources=[sources[source_id].attribution() for source_id in source_ids],
                    corpus_version=self.corpus.corpus_version,
                    provider=self.client.provider,
                    model=self.client.model,
                )
            except Exception as exc:
                return AdvisorConsultEvidence(
                    status=AdvisorConsultStatus.FAILED,
                    reason=_bounded_advisor_reason(
                        f"Advisor call failed: {type(exc).__name__}: {exc}"
                    ),
                    calls_used=self.calls_used,
                    max_calls=self.config.max_calls_per_run,
                    state_fingerprint=fingerprint,
                )

            self.latest_brief = brief
            self._brief_objective = observation.objective
            return AdvisorConsultEvidence(
                status=AdvisorConsultStatus.ANSWERED,
                reason="The read-only advisor returned a source-attributed strategic brief.",
                calls_used=self.calls_used,
                max_calls=self.config.max_calls_per_run,
                state_fingerprint=fingerprint,
                brief=brief,
            )
        finally:
            self.request_pending = False

    def _cooldown_remaining(self, step_index: int) -> int:
        if self.last_call_step is None:
            return 0
        elapsed = max(step_index - self.last_call_step, 0)
        return max(self.config.cooldown_steps - elapsed, 0)

    def _availability(
        self,
        observation: Observation,
        *,
        may_request: bool,
        suggested: bool,
        reason: str,
        cooldown: int,
    ) -> AdvisorAvailability:
        return AdvisorAvailability(
            enabled=True,
            may_request=may_request,
            suggested=suggested,
            request_pending=self.request_pending,
            reason=reason,
            calls_used=self.calls_used,
            max_calls=self.config.max_calls_per_run,
            cooldown_steps_remaining=cooldown,
            corpus_version=self.corpus.corpus_version,
            latest_brief=self.brief_for(observation.objective),
        )


def disabled_advisor_availability() -> AdvisorAvailability:
    return AdvisorAvailability()


def _bounded_advisor_reason(text: str, *, limit: int = 1000) -> str:
    cleaned = text.strip() or "Advisor call failed."
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def _inject_source_id_enum(node: Any, valid_source_ids: list[str]) -> None:
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            source_ids_prop = properties.get("source_ids")
            if isinstance(source_ids_prop, dict):
                items = source_ids_prop.get("items")
                if isinstance(items, dict):
                    items["enum"] = valid_source_ids
        for value in node.values():
            _inject_source_id_enum(value, valid_source_ids)
    elif isinstance(node, list):
        for item in node:
            _inject_source_id_enum(item, valid_source_ids)


def _advisor_response_format(corpus: GuideCorpus) -> dict[str, Any]:
    response_format = copy.deepcopy(portable_response_format(AdvisorDraft))
    valid_source_ids = sorted(corpus.source_map())
    if valid_source_ids:
        _inject_source_id_enum(response_format, valid_source_ids)
    return response_format


def _clamp_str(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 3] + "..."
    return value


def _first_nonempty_str(*candidates: Any) -> str | None:
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _extract_source_id_list(*candidates: Any) -> list[str]:
    extracted: list[str] = []
    for candidate in candidates:
        if isinstance(candidate, list):
            for entry in candidate:
                if isinstance(entry, str) and entry.strip():
                    sid = entry.strip()
                    if sid not in extracted:
                        extracted.append(sid)
                elif isinstance(entry, dict):
                    raw_sid = entry.get("source_id") or entry.get("fact_id") or entry.get("id")
                    if isinstance(raw_sid, str) and raw_sid.strip():
                        sid = raw_sid.strip()
                        if sid not in extracted:
                            extracted.append(sid)
    return extracted


def _clamp_advisor_draft_bounds(
    raw_json: str,
    *,
    fallback_source_ids: Sequence[str] = (),
) -> str:
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return raw_json
    if not isinstance(parsed, dict):
        return raw_json
    fallback_summary = _first_nonempty_str(
        parsed.get("summary"),
        parsed.get("decision"),
        parsed.get("best_next_goal"),
        parsed.get("rationale"),
    )
    if (not isinstance(parsed.get("summary"), str) or not parsed["summary"].strip()) and (
        fallback_summary is not None
    ):
        parsed["summary"] = fallback_summary
    if not isinstance(parsed.get("recommendations"), list) or not parsed["recommendations"]:
        for rec_alias in (
            "recommended_actions",
            "options",
            "possibilities",
            "strategies",
            "next_steps",
            "actions",
        ):
            alias_val = parsed.get(rec_alias)
            if isinstance(alias_val, list) and alias_val:
                parsed["recommendations"] = alias_val
                break
    top_level_sources = _extract_source_id_list(
        parsed.get("source_ids"),
        parsed.get("sources"),
        parsed.get("citations"),
        parsed.get("fact_ids"),
    )
    allowed_top_keys = set(AdvisorDraft.model_fields)
    allowed_rec_keys = set(AdvisorRecommendation.model_fields)
    sanitized: dict[str, Any] = {
        key: value for key, value in parsed.items() if key in allowed_top_keys
    }
    if "summary" in sanitized:
        sanitized["summary"] = _clamp_str(sanitized["summary"], 1200)
    if isinstance(sanitized.get("uncertainties"), list):
        sanitized["uncertainties"] = sanitized["uncertainties"][:8]
    recs = sanitized.get("recommendations")
    if isinstance(recs, list):
        clamped_recs: list[Any] = []
        for idx, rec in enumerate(recs[:4], start=1):
            if isinstance(rec, dict):
                rec_raw = dict(rec)
                if rec_raw.get("rank") is None:
                    rec_raw["rank"] = idx
                if not isinstance(rec_raw.get("goal"), str) or not rec_raw["goal"].strip():
                    backfilled_goal = _first_nonempty_str(
                        rec_raw.get("title"),
                        rec_raw.get("objective"),
                        rec_raw.get("action"),
                        rec_raw.get("strategy"),
                    )
                    if backfilled_goal is not None:
                        rec_raw["goal"] = backfilled_goal
                if not isinstance(rec_raw.get("why_now"), str) or not rec_raw["why_now"].strip():
                    backfilled_why = _first_nonempty_str(
                        rec_raw.get("why_this_is_higher_leverage"),
                        rec_raw.get("rationale"),
                        rec_raw.get("timing"),
                        rec_raw.get("reason"),
                        rec_raw.get("why"),
                        rec_raw.get("goal"),
                        fallback_summary,
                    )
                    if backfilled_why is not None:
                        rec_raw["why_now"] = backfilled_why
                rec_sources = _extract_source_id_list(
                    rec_raw.get("source_ids"),
                    rec_raw.get("sources"),
                    rec_raw.get("citations"),
                    rec_raw.get("fact_ids"),
                )
                if not rec_sources:
                    rec_sources = list(top_level_sources) or [
                        sid for sid in fallback_source_ids if isinstance(sid, str) and sid.strip()
                    ]
                if rec_sources and isinstance(rec_raw.get("goal"), str) and rec_raw["goal"].strip():
                    rec_raw["source_ids"] = rec_sources[:8]
                rec_copy = {
                    key: value for key, value in rec_raw.items() if key in allowed_rec_keys
                }
                if "goal" in rec_copy:
                    rec_copy["goal"] = _clamp_str(rec_copy["goal"], 500)
                if "why_now" in rec_copy:
                    rec_copy["why_now"] = _clamp_str(rec_copy["why_now"], 800)
                if isinstance(rec_copy.get("prerequisites"), list):
                    rec_copy["prerequisites"] = rec_copy["prerequisites"][:6]
                if isinstance(rec_copy.get("cautions"), list):
                    rec_copy["cautions"] = rec_copy["cautions"][:6]
                if isinstance(rec_copy.get("source_ids"), list):
                    rec_copy["source_ids"] = rec_copy["source_ids"][:8]
                clamped_recs.append(rec_copy)
            else:
                clamped_recs.append(rec)
        sanitized["recommendations"] = clamped_recs
    return json.dumps(sanitized, ensure_ascii=False)


def advisor_state_fingerprint(observation: Observation) -> str:
    """Hash meaningful strategy state, excluding frame/telemetry tick churn."""

    telemetry = observation.telemetry
    selected = None
    if telemetry is not None:
        selected = telemetry.primary_character()
    payload: dict[str, Any] = {
        "objective": observation.objective,
        "money": telemetry.game.money if telemetry is not None else None,
        "location": telemetry.game.location_name if telemetry is not None else None,
        "selected": (
            {
                "id": selected.id,
                "alive": selected.alive,
                "conscious": selected.conscious,
                "can_act": selected.can_act,
                "carried": selected.carried,
                "in_combat": selected.in_combat,
                "hunger": selected.hunger,
                "indoors": selected.indoors,
                "food_items": selected.food_items,
                "position": (
                    {
                        "x": round(selected.position.x, 1),
                        "y": round(selected.position.y, 1),
                        "z": round(selected.position.z, 1),
                    }
                    if selected.position is not None
                    else None
                ),
                "inventory": [
                    {
                        "name": item.name,
                        "quantity": item.quantity,
                    }
                    for item in selected.inventory
                ],
            }
            if selected is not None
            else None
        ),
        "roster": (
            [
                {
                    "id": member.id,
                    "platoon_id": member.platoon_id,
                    "alive": member.alive,
                    "conscious": member.conscious,
                    "can_act": member.can_act,
                    "carried": member.carried,
                    "carrying_id": member.carrying_id,
                    "down": member.down,
                    "imprisoned": member.imprisoned,
                    "enslaved": member.enslaved,
                    "law": law_state(member),
                }
                for member in telemetry.roster
            ]
            if telemetry is not None
            else None
        ),
        "ui": (
            {
                "active_screen": telemetry.ui.active_screen,
                "character_editor_open": telemetry.ui.character_editor_open,
                "dialogue_open": telemetry.ui.dialogue_open,
                "dialogue_target_id": telemetry.ui.dialogue_target_id,
                "dialogue_options": telemetry.ui.dialogue_options,
                "open_inventory_windows": telemetry.ui.open_inventory_windows,
                "prospecting_window_open": telemetry.ui.prospecting_window_open,
                "management_screen_open": telemetry.ui.management_screen_open,
            }
            if telemetry is not None
            else None
        ),
        "recent_actions": [
            _action_signal(outcome) for outcome in observation.recent_action_outcomes[-12:]
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def repeated_action_signal(
    outcomes: Sequence[ActionOutcome],
    *,
    threshold: int,
) -> str | None:
    signals = [_action_signal(outcome) for outcome in outcomes]
    if not signals:
        return None
    signal, count = Counter(signals).most_common(1)[0]
    return signal if count >= threshold else None


def _advisor_squad_digest(observation: Observation) -> dict[str, Any] | None:
    telemetry = observation.telemetry
    if telemetry is None:
        return None
    primary = telemetry.primary_character()
    primary_pos = primary.position if primary is not None else None
    selected_ids = set(telemetry.selected_character_ids)
    selected_positions: list[tuple[float, float]] = []
    members: list[dict[str, Any]] = []
    for member in telemetry.roster:
        dist: float | None = None
        if primary_pos is not None and member.position is not None:
            dist = (
                0.0
                if primary is not None and member.id == primary.id
                else round(
                    math.hypot(
                        member.position.x - primary_pos.x,
                        member.position.z - primary_pos.z,
                    ),
                    1,
                )
            )
        if member.id in selected_ids and member.position is not None:
            selected_positions.append((member.position.x, member.position.z))
        work_summary: dict[str, Any] | None = None
        if member.work is not None:
            work_summary = {
                "has_player_orders": member.work.has_player_orders,
                "jobs_enabled": member.work.jobs_enabled,
                "ordinary_orders": [
                    entry.task_name
                    for entry in member.work.ordinary_orders.items
                    if entry.task_name is not None
                ],
                "jobs": [
                    entry.task_name
                    for entry in member.work.jobs.items
                    if entry.task_name is not None
                ],
                "jobs_total": member.work.jobs.known_total,
                "permanent_jobs": [
                    entry.task_name
                    for entry in member.work.permanent_jobs.items
                    if entry.task_name is not None
                ],
                "permanent_jobs_total": member.work.permanent_jobs.known_total,
                "current_activity": (
                    member.work.current_activity.task_name
                    if member.work.current_activity is not None
                    else None
                ),
            }
        members.append(
            {
                "id": member.id,
                "name": member.name,
                "platoon_id": member.platoon_id,
                "selected": member.id in selected_ids,
                "is_primary": (
                    primary is not None and member.id == primary.id
                ),
                "alive": member.alive,
                "conscious": member.conscious,
                "can_act": member.can_act,
                "carried": member.carried,
                "carrying_id": member.carrying_id,
                "down": member.down,
                "crippled": member.crippled,
                "imprisoned": member.imprisoned,
                "enslaved": member.enslaved,
                "in_combat": member.in_combat,
                "indoors": member.indoors,
                "blood": member.blood,
                "bleeding_rate": member.bleeding_rate,
                "nutrition_reserve": member.hunger,
                "distance_from_primary": dist,
                "inventory": [
                    {
                        "name": item.name,
                        "quantity": item.quantity,
                        "section": item.section,
                        "equipped": item.equipped,
                    }
                    for item in member.inventory
                ],
                "inventory_complete": member.inventory_complete,
                "work": work_summary,
            }
        )
    max_spread: float | None = None
    if len(selected_positions) >= 2:
        spread = 0.0
        for idx, (x1, z1) in enumerate(selected_positions):
            for x2, z2 in selected_positions[idx + 1 :]:
                spread = max(spread, math.hypot(x1 - x2, z1 - z2))
        max_spread = round(spread, 1)
    elif len(selected_positions) == 1:
        max_spread = 0.0
    return {
        "active_platoon_id": telemetry.active_platoon_id,
        "primary_character_id": telemetry.primary_character_id,
        "selected_character_ids": list(telemetry.selected_character_ids),
        "selection_max_spread_units": max_spread,
        "platoons": [
            platoon.model_dump(mode="json") for platoon in telemetry.platoons
        ],
        "members": members,
    }


def advisor_world_payload(observation: Observation) -> dict[str, Any]:
    digest = observation.log_digest()
    if digest["telemetry"] is not None:
        # For the run record. The adviser gets squad_roster, roster_wounds
        # and roster_law.
        del digest["telemetry"]["squad"]
    return {
        "objective": observation.objective,
        "step_index": observation.step_index,
        "world_revision": observation.world_revision.model_dump(mode="json"),
        "telemetry": model_facing_telemetry_payload(digest.get("telemetry")),
        "squad_roster": _advisor_squad_digest(observation),
        "roster_nutrition": planner_nutrition_digest(observation),
        "roster_wounds": planner_wound_digest(observation),
        "roster_law": planner_law_digest(observation),
        "topics": observation.topics.model_dump(mode="json"),
        "telemetry_semantics": {
            "partly_known": (
                "The kinds of choice that are not listed in full. `truncated` means "
                "there may be more of them than are shown, and `unknown` that nobody "
                "could tell, so an empty list there is not an empty world."
            ),
            "selected.nutrition_reserve": (
                "The current reserve on the roster_nutrition scale. Use that "
                "digest's status and thresholds to decide urgency."
            ),
            "selected.food_items": (
                "A fallible native scalar that has disagreed with carried item "
                "telemetry. Use named inventory plus guide facts to decide whether "
                "a carried item is edible."
            ),
            "selected.indoors": (
                "Current building-handle membership. It can remain true just "
                "outside a doorway and is not authoritative visual containment."
            ),
            "squad_roster.selection_max_spread_units": (
                "Maximum XZ distance in world units between currently selected "
                "squadmates. `game.location_name` reflects only the primary "
                "character's town, so check `distance_from_primary` and "
                "`selection_max_spread_units` before assuming squadmates are colocated."
            ),
        },
        "dialogue_targets": observation.dialogue_target_digest(),
        "travel_destinations": observation.travel_destination_digest(),
        "known_map_destinations": observation.known_map_destination_digest(),
        "places": (
            []
            if observation.telemetry is None
            else [
                place.model_dump(mode="json") for place in observation.telemetry.places
            ]
        ),
        "partly_known": partly_known_sources(observation),
        "recent_action_outcomes": [
            outcome.model_dump(mode="json") for outcome in observation.recent_action_outcomes[-12:]
        ],
        "memories": [
            {
                "kind": memory.kind.value,
                "content": memory.content,
                "grounding": memory.grounding,
                "target_id": memory.target_id,
            }
            # Runtime orders exact current-target matches before the general
            # salience list. Keep that ordering when this smaller advisor view
            # needs to truncate.
            for memory in observation.memories[:16]
        ],
    }


# Parts of an action that can change while the strategy stays the same: its
# wording, exact amounts, and which of several like slots goods came from.
_INCIDENTAL_ACTION_FIELDS = {
    "clicks",
    "distance_units",
    "expected_effect",
    "hold_seconds",
    "interval_seconds",
    "max_entries",
    "max_records",
    "minimum_output_quantity",
    "question",
    "reason",
    "seconds",
    "section_name",
    "slot_x",
    "slot_y",
    "steps",
    "unit_price",
}


def _action_signal(outcome: ActionOutcome) -> str:
    stable = outcome.action.model_dump(mode="json", exclude=_INCIDENTAL_ACTION_FIELDS)
    return json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize_and_validate_source_ids(
    draft: AdvisorDraft,
    corpus: GuideCorpus,
) -> tuple[AdvisorDraft, list[str]]:
    known = corpus.source_map()
    fact_sources = {fact.fact_id: list(fact.source_ids) for fact in corpus.facts}
    ordered: list[str] = []
    updated_recommendations: list[AdvisorRecommendation] = []
    for recommendation in draft.recommendations:
        resolved_for_rec: list[str] = []
        unknown_for_rec: list[str] = []
        for cited_id in recommendation.source_ids:
            if cited_id in known:
                if cited_id not in resolved_for_rec:
                    resolved_for_rec.append(cited_id)
            elif cited_id in fact_sources:
                for mapped_source_id in fact_sources[cited_id]:
                    if mapped_source_id in known and mapped_source_id not in resolved_for_rec:
                        resolved_for_rec.append(mapped_source_id)
            else:
                unknown_for_rec.append(cited_id)
        if not resolved_for_rec:
            if unknown_for_rec:
                raise ValueError(f"advisor cited unknown source ID {unknown_for_rec[0]!r}")
            raise ValueError("advisor returned no guide attribution")
        for valid_id in resolved_for_rec[:8]:
            if valid_id not in ordered:
                ordered.append(valid_id)
        updated_recommendations.append(
            recommendation.model_copy(update={"source_ids": resolved_for_rec[:8]})
        )
    if not ordered:
        raise ValueError("advisor returned no guide attribution")
    return draft.model_copy(update={"recommendations": updated_recommendations}), ordered


def _validate_source_ids(draft: AdvisorDraft, corpus: GuideCorpus) -> list[str]:
    _, ordered = _normalize_and_validate_source_ids(draft, corpus)
    return ordered


def _json_body(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        _, _, remainder = text.partition("\n")
        text = remainder.rpartition("```")[0].strip() or remainder.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start > 0 and end > start:
        text = text[start : end + 1]
    return text
