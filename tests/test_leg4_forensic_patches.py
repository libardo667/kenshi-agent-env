"""Regression tests for the Leg #4 marathon forensic patches."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from kenshi_agent.advisor import (
    AdvisorDraft,
    GuideCorpus,
    GuideFact,
    GuideSource,
    OpenRouterStrategyAdvisor,
    _clamp_advisor_draft_bounds,
)
from kenshi_agent.affordances import offered_affordances
from kenshi_agent.config import AdvisorConfig, PlannerOutputPolicy
from kenshi_agent.core.observation import NOOP_STRIKE_FEEDBACK_PREFIX, Observation
from kenshi_agent.core.operation import (
    Action,
    AdvisorFocus,
    ConsultAdvisorAction,
    ControlMode,
    IdempotencyPolicy,
    PerformCharacterOrderAction,
)
from kenshi_agent.core.planning import (
    Condition,
    ConditionKind,
    PlanEnvelope,
    PlanStep,
    RiskBudget,
)
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    AdvertisedTaskSource,
    CharacterState,
    ContextActionKind,
    Disposition,
    GameState,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
    NearbyEntity,
    PlatoonState,
    TelemetrySnapshot,
    UIState,
    Vec3,
    WorldTarget,
)
from kenshi_agent.core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    Transition,
)
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.env.base import AgentEnvironment
from kenshi_agent.execution.monitor_types import MonitorScope
from kenshi_agent.execution.monitoring import OperationMonitor
from kenshi_agent.operation_binders import (
    BindingFailure,
    BoundNamedTarget,
    bind_perform_character_order,
    perform_character_order_is_currently_authorable,
)
from kenshi_agent.options import OptionStatus, StatefulNativeMovementOption
from kenshi_agent.planners.base import (
    _payload_target_ids,
    planner_output_policy_language,
)
from kenshi_agent.planning import PlanBudgetLedger, PlanningClock
from kenshi_agent.world_state import WorldStateStore

COMMAND_ID = "cmd-0123456789abcdef0123456789abcdef"
MENU = AdvertisedTaskSource.MENU
SHACKLES_TASK = AdvertisedTask(
    value=108,
    name="PICK_LOCK_ON_SHACKLES",
    source=MENU,
)
ATTACK_TASK = AdvertisedTask(
    value=9,
    name="CHOOSE_ENEMY_AND_ATTACK",
    source=MENU,
)


class _FakeClock(PlanningClock):
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _character_order_observation(
    sequence: int,
    *,
    ack: NativeCommandAcknowledgement | None = None,
    selected_ids: list[str] | None = None,
    ruka_conscious: bool = False,
    planner_feedback: str | None = None,
    loaded: bool = True,
) -> Observation:
    chosen = selected_ids or ["char-zill", "char-slowline"]
    return Observation(
        run_id="leg4-regression",
        step_index=sequence,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(
            telemetry_sequence=sequence,
            capability_epoch=1,
            observed_at_monotonic=float(sequence),
        ),
        planner_feedback=planner_feedback,
        telemetry=TelemetrySnapshot(
            sequence=sequence,
            captured_at=datetime.now(UTC),
            identity_session_id="leg4-session",
            capabilities=[
                "control.perform_character_order",
                "game.pause",
                "game.speed",
                "identity.stable_handles",
                "nearby.characters",
                "nearby.orderable_tasks",
                "roster.basic",
            ],
            game=GameState(loaded=loaded, paused=True, elapsed_minutes=12.0),
            ui=UIState(active_screen="world", modal_open=False, dialogue_open=False),
            primary_character_id=chosen[0],
            selected_character_ids=list(chosen),
            active_platoon_id="platoon-04c83c58",
            platoons=[
                PlatoonState(
                    id="platoon-04c83c58",
                    name="Nameless_0",
                    member_ids=["char-zill", "char-slowline", "char-ruka"],
                )
            ],
            roster=[
                CharacterState(
                    id="char-zill",
                    name="Zill",
                    platoon_id="platoon-04c83c58",
                    alive=True,
                    conscious=True,
                    getting_eaten=False,
                    imprisoned=False,
                    enslaved=False,
                    stealth=True,
                ),
                CharacterState(
                    id="char-slowline",
                    name="Slowline",
                    platoon_id="platoon-04c83c58",
                    alive=True,
                    conscious=True,
                ),
                CharacterState(
                    id="char-ruka",
                    name="Ruka",
                    platoon_id="platoon-04c83c58",
                    alive=True,
                    conscious=ruka_conscious,
                    enslaved=True,
                ),
            ],
            nearby_entities=[
                NearbyEntity(
                    id="npc-bandit",
                    name="Dust Bandit",
                    kind="character",
                    disposition=Disposition.HOSTILE,
                    conscious=True,
                    distance=12.0,
                    advertised_tasks=[ATTACK_TASK],
                    advertised_tasks_probed=True,
                )
            ],
            world_targets=[
                WorldTarget(
                    id="char-slowline",
                    name="Slowline",
                    kind="squad_character",
                    position=Vec3(x=1.0, y=0.0, z=2.0),
                    distance=4.0,
                    default_task="none",
                    advertised_tasks=[SHACKLES_TASK],
                    advertised_tasks_probed=True,
                ),
                WorldTarget(
                    id="char-ruka",
                    name="Ruka",
                    kind="squad_character",
                    position=Vec3(x=2.0, y=0.0, z=3.0),
                    distance=3.5,
                    default_task="none",
                    advertised_tasks=[SHACKLES_TASK],
                    advertised_tasks_probed=True,
                ),
            ],
            controller_commands=NativeControlState(
                commands=[ack] if ack is not None else [],
            ),
        ),
        telemetry_stale=False,
        telemetry_age_seconds=0.05,
    )


def _plan_and_scope(
    start: Observation,
    action: Action,
    *,
    deadline: float = 30.0,
) -> tuple[PlanEnvelope, PlanStep, MonitorScope]:
    fresh = Condition(kind=ConditionKind.TELEMETRY_FRESH, max_age_seconds=5.0)
    step = PlanStep(
        step_id="step-1",
        action=action,
        preconditions=[fresh],
        success_conditions=[],
        failure_conditions=[],
        timeout_seconds=deadline,
        retry_budget=0,
        idempotency=IdempotencyPolicy.SAFE_TO_RETRY,
    )
    plan = PlanEnvelope(
        schema_version="1.0",
        plan_id="plan-leg4",
        plan_version=1,
        objective="Unshackle Ruka cleanly.",
        control_mode=start.control_mode,
        based_on_revision=start.world_revision,
        assumptions=[fresh],
        steps=[step],
        entry_step_id="step-1",
        max_actions=2,
        max_wall_seconds=60.0,
        max_game_seconds=300.0,
        risk_budget=RiskBudget(
            max_pointer_actions=0,
            max_purchase_actions=0,
            max_native_assisted_actions=2,
        ),
    )
    scope = MonitorScope(
        plan=plan,
        step=step,
        observation=start,
        budget=PlanBudgetLedger.from_plan(plan),
        remaining_run_actions=10,
        protected_step_ids=frozenset(),
        deadline=deadline,
    )
    return plan, step, scope


def test_fast_cancellation_before_dispatch_transition_never_raises_option_lifecycle_error() -> None:
    """Reproduces Leg #4 step 68: store update arrives before environment.step returns."""

    async def scenario() -> None:
        store = WorldStateStore()
        start = _character_order_observation(1)
        store.publish(start)
        action = PerformCharacterOrderAction(
            target_id="char-ruka",
            order="pick_lock_on_shackles",
        )
        cancelled_ack = NativeCommandAcknowledgement(
            command_id=COMMAND_ID,
            command="perform_character_order",
            context_action=ContextActionKind("pick_lock_on_shackles"),
            target_id="char-ruka",
            status=NativeCommandStatus.CANCELLED,
            reason="order_not_retained",
            selected_character_ids=["char-zill", "char-slowline"],
            based_on_telemetry_sequence=1,
            acknowledged_at_telemetry_sequence=2,
            accepted_at_telemetry_sequence=2,
            terminal_at_telemetry_sequence=2,
        )
        cancelled_obs = _character_order_observation(2, ack=cancelled_ack)
        allow_step_return = asyncio.Event()

        class FastCancellingEnvironment(AgentEnvironment):
            async def reset(self, *, seed: int | None = None) -> Observation:
                del seed
                return start

            async def observe(self) -> Observation:
                return cancelled_obs

            async def step(self, dispatched: Action) -> Transition:
                # Publish the terminal CANCELLED telemetry update BEFORE returning
                # the Transition to StatefulNativeMovementOption._run().
                store.publish(cancelled_obs)
                await allow_step_return.wait()
                return Transition(
                    receipt=ActionReceipt(
                        action=dispatched,
                        control_mode=ControlMode.NATIVE_ASSISTED,
                        command_id=COMMAND_ID,
                        started_after_revision=start.world_revision,
                        completed_at_revision=cancelled_obs.world_revision,
                        accepted=False,
                        executed=False,
                        dry_run=False,
                        message="cancelled: order_not_retained",
                        native_acknowledgement=cancelled_ack,
                    ),
                    observation=cancelled_obs,
                )

            async def close(self) -> None:
                return None

        env = FastCancellingEnvironment()
        option = StatefulNativeMovementOption(
            option_id="opt-leg4-race",
            action=action,
            operation=lambda *, command=None, token=None: env.step(action),
        )
        assert option.prepare(start).status is OptionStatus.PREPARED
        _, _, scope = _plan_and_scope(start, action)
        events: list[tuple[str, str]] = []
        monitor = OperationMonitor(
            scope=scope,
            future_planning=None,
            clock=_FakeClock(0.0),
            state_store=store,
            event=lambda event_type, _plan, _obs, *, step=None, reason="", evidence=None: (
                events.append((event_type, reason))
            ),
        )

        async def release_dispatch_soon() -> None:
            await asyncio.sleep(0.01)
            # While dispatch is still in flight, option.transition is None and status
            # must remain RUNNING rather than flipping prematurely to FAILED.
            assert option.transition is None
            assert option.status is OptionStatus.RUNNING
            allow_step_return.set()

        releaser = asyncio.create_task(release_dispatch_soon())
        result = await monitor.run(
            option,
            command=CommandDispatchContext(
                command_id=COMMAND_ID,
                based_on_revision=start.world_revision,
            ),
            token=None,
            allow_concurrent_planning=False,
        )
        await releaser

        assert result.terminal.status is OptionStatus.FAILED
        assert "order_not_retained" in result.terminal.reason
        assert result.transition.receipt.accepted is False
        assert any(evt == "option_failed" for evt, _ in events)

    asyncio.run(scenario())


def test_operation_monitor_synthesizes_fail_closed_transition_on_pre_dispatch_timeout() -> None:
    """Belt-and-suspenders: timeout before dispatch returns never raises OptionLifecycleError."""

    async def scenario() -> None:
        store = WorldStateStore()
        start = _character_order_observation(1)
        store.publish(start)
        action = PerformCharacterOrderAction(
            target_id="char-ruka",
            order="pick_lock_on_shackles",
        )
        never = asyncio.Event()

        async def blocked_operation(
            *,
            command: CommandDispatchContext | None = None,
            token: Any = None,
        ) -> Transition:
            del command, token
            await never.wait()
            raise AssertionError("unreachable")

        option = StatefulNativeMovementOption(
            option_id="opt-timeout-before-transition",
            action=action,
            operation=blocked_operation,
        )
        assert option.prepare(start).status is OptionStatus.PREPARED
        clock = _FakeClock(5.0)
        _, _, scope = _plan_and_scope(start, action, deadline=1.0)
        monitor = OperationMonitor(
            scope=scope,
            future_planning=None,
            clock=clock,
            state_store=store,
            event=lambda *args, **kwargs: None,
        )
        result = await monitor.run(
            option,
            command=CommandDispatchContext(
                command_id=COMMAND_ID,
                based_on_revision=start.world_revision,
            ),
            token=None,
            allow_concurrent_planning=False,
        )
        assert result.terminal.status is OptionStatus.CANCELLED
        assert result.transition.receipt.accepted is False
        assert result.transition.receipt.executed is False
        assert "timed out" in result.transition.receipt.message.lower()

    asyncio.run(scenario())


def test_observe_strike_feedback_suppresses_observe_in_loaded_game_only() -> None:
    normal = _character_order_observation(1, planner_feedback=None, loaded=True)
    assert "observe" in {offer.semantic for offer in offered_affordances(normal)}

    struck = _character_order_observation(
        2,
        planner_feedback=f"{NOOP_STRIKE_FEEDBACK_PREFIX}1/3: choose a concrete affordance.",
        loaded=True,
    )
    struck_semantics = {offer.semantic for offer in offered_affordances(struck)}
    assert "observe" not in struck_semantics
    assert "resume_game" in struck_semantics
    assert "stop_run" in struck_semantics

    unloaded_struck = _character_order_observation(
        3,
        planner_feedback=f"{NOOP_STRIKE_FEEDBACK_PREFIX}1/3: unloaded.",
        loaded=False,
    )
    assert "observe" in {offer.semantic for offer in offered_affordances(unloaded_struck)}

    policy_text = planner_output_policy_language(PlannerOutputPolicy())
    assert "current selection is `observe`" not in policy_text


def test_advisor_sanitizer_strips_extra_keys_and_backfills_why_now() -> None:
    malformed_gpt54 = json.dumps(
        {
            "decision": "Keep Ruka resting in The Hub while Zill sells loot.",
            "best_next_goal": "Stabilize food and bandages in The Hub",
            "extra_commentary": "should be stripped",
            "recommendations": [
                {
                    "goal": "Buy dried meat at The Hub bar",
                    "why_this_is_higher_leverage": (
                        "Food reserves are down to 9 items while Ruka recovers from coma."
                    ),
                    "extra_nested_key": "strip me too",
                    "prerequisites": ["Stay out of combat"],
                    "cautions": ["Watch Dust Bandit patrols"],
                    "source_ids": ["guide_survival"],
                }
            ],
            "uncertainties": ["Exact bar restock timer is unobserved."],
        }
    )
    sanitized = _clamp_advisor_draft_bounds(malformed_gpt54)
    draft = AdvisorDraft.model_validate_json(sanitized)
    assert "Keep Ruka resting" in draft.summary
    assert draft.recommendations[0].rank == 1
    assert "Food reserves are down to 9" in draft.recommendations[0].why_now

    # Also verify OpenRouterStrategyAdvisor.advise accepts a gpt-5.4 response with extra keys
    # and `why_this_is_higher_leverage` in a single hosted call.
    async def scenario() -> None:
        advisor = object.__new__(OpenRouterStrategyAdvisor)
        advisor.config = AdvisorConfig(enabled=True, timeout_seconds=5.0)
        advisor.model = "openai/gpt-5.4"
        calls: list[list[dict[str, Any]]] = []

        async def fake_create(*, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
            del kwargs
            calls.append(messages)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=malformed_gpt54, finish_reason="stop"),
                    )
                ]
            )

        advisor.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
        )
        corpus = GuideCorpus(
            corpus_version="test-v1",
            updated_on=datetime.now(UTC).date(),
            sources=[
                GuideSource(
                    source_id="guide_survival",
                    title="Survival Guide",
                    url="https://example.com/survival",
                    source_type="guide",
                    accessed_on=datetime.now(UTC).date(),
                )
            ],
            facts=[
                GuideFact(
                    fact_id="fact_coma",
                    claim="Characters recover from recovery coma over time.",
                    source_ids=["guide_survival"],
                    tags=["survival", "general"],
                    confidence="high",
                )
            ],
        )
        repaired = await advisor.advise(
            action=ConsultAdvisorAction(
                question="What should we do while Ruka is in a coma?",
                focus=AdvisorFocus.SURVIVAL,
            ),
            observation=_character_order_observation(1),
            corpus=corpus,
        )
        assert len(calls) == 1
        assert "Keep Ruka resting" in repaired.summary

    asyncio.run(scenario())


def test_continuity_target_ids_include_platoon_ids() -> None:
    obs = _character_order_observation(1)
    assert "platoon-04c83c58" in obs.current_memory_target_ids()
    payload = {
        "telemetry": {
            "active_platoon_id": "platoon-04c83c58",
            "platoons": [{"id": "platoon-04c83c58", "name": "Nameless_0"}],
            "roster": [{"id": "char-zill"}],
        },
        "affordances": [],
    }
    extracted = _payload_target_ids(payload, obs)
    assert "platoon-04c83c58" in extracted
    assert "char-zill" in extracted


def test_perform_character_order_withheld_and_refused_for_unconscious_or_selected_target() -> None:
    # 1. Unconscious Ruka is in selected_character_ids -> ALL character orders withheld & refused.
    bad_selection = _character_order_observation(
        1,
        selected_ids=["char-zill", "char-slowline", "char-ruka"],
        ruka_conscious=False,
    )
    assert perform_character_order_is_currently_authorable(bad_selection) is False
    assert not [
        offer
        for offer in offered_affordances(bad_selection)
        if offer.operation_kind == "perform_character_order"
    ]
    refused_unconscious = bind_perform_character_order(
        PerformCharacterOrderAction(target_id="char-ruka", order="pick_lock_on_shackles"),
        bad_selection,
    )
    assert isinstance(refused_unconscious, BindingFailure)
    assert "Ruka" in refused_unconscious.reason
    assert "deselect" in refused_unconscious.reason.lower()

    # 2. Conscious [Zill, Slowline] selected -> Ruka is offered & binds, but secondary
    #    selected Slowline is NOT offered as a squad_character order target and fails closed!
    clean_selection = _character_order_observation(
        2,
        selected_ids=["char-zill", "char-slowline"],
        ruka_conscious=False,
    )
    assert perform_character_order_is_currently_authorable(clean_selection) is True
    order_targets = {
        (offer.semantic, offer.target.target_id if offer.target else None)
        for offer in offered_affordances(clean_selection)
        if offer.operation_kind == "perform_character_order"
    }
    assert ("pick_lock_on_shackles", "char-ruka") in order_targets
    assert ("pick_lock_on_shackles", "char-slowline") not in order_targets

    refused_selected_target = bind_perform_character_order(
        PerformCharacterOrderAction(target_id="char-slowline", order="pick_lock_on_shackles"),
        clean_selection,
    )
    assert isinstance(refused_selected_target, BindingFailure)
    assert "Slowline" in refused_selected_target.reason

    bound_ruka = bind_perform_character_order(
        PerformCharacterOrderAction(target_id="char-ruka", order="pick_lock_on_shackles"),
        clean_selection,
    )
    assert isinstance(bound_ruka, BoundNamedTarget)
    assert bound_ruka.target_id == "char-ruka"


def test_roster_character_state_accepts_native_status_flags() -> None:
    obs = _character_order_observation(1)
    assert obs.telemetry is not None
    zill = obs.telemetry.roster[0]
    ruka = obs.telemetry.roster[2]
    assert zill.getting_eaten is False
    assert zill.imprisoned is False
    assert zill.enslaved is False
    assert zill.stealth is True
    assert ruka.enslaved is True


def test_advisor_draft_sanitizer_maps_recommendation_aliases_and_backfills_source_ids() -> None:
    raw = json.dumps(
        {
            "summary": "Pivot from passive waiting into active scavenging.",
            "recommended_actions": [
                {
                    "goal": "Loot downed bandits near The Hub gates.",
                    "why_now": "Squad is stable and guards are engaging bandits outside.",
                }
            ],
        }
    )
    sanitized = _clamp_advisor_draft_bounds(
        raw,
        fallback_source_ids=["reddit_greenfruit_not_food"],
    )
    draft = AdvisorDraft.model_validate_json(sanitized)
    assert len(draft.recommendations) == 1
    assert draft.recommendations[0].rank == 1
    assert draft.recommendations[0].source_ids == ["reddit_greenfruit_not_food"]


def test_stateful_approach_option_fast_fails_on_native_cancelled_acknowledgement() -> None:
    from kenshi_agent.core.operation import ApproachDialogueTargetAction
    from kenshi_agent.core.transport import CommandDispatchContext
    from kenshi_agent.options import StatefulApproachOption

    async def scenario() -> None:
        store = WorldStateStore()
        base = _character_order_observation(1)
        assert base.telemetry is not None
        npc = NearbyEntity(
            id="npc-heft",
            name="Heft",
            position=Vec3(x=60.0, y=0.0, z=0.0),
            distance=60.0,
            disposition=Disposition.NEUTRAL,
            conscious=True,
        )
        start = base.model_copy(
            update={
                "telemetry": base.telemetry.model_copy(
                    update={"nearby_entities": [npc]}
                )
            }
        )
        store.publish(start)
        action = ApproachDialogueTargetAction(target_id="npc-heft")
        accepted_ack = NativeCommandAcknowledgement(
            command_id=COMMAND_ID,
            command="approach_confirmed_vendor",
            target_id="npc-heft",
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
            selected_character_ids=["char-zill"],
            based_on_telemetry_sequence=1,
            acknowledged_at_telemetry_sequence=2,
            accepted_at_telemetry_sequence=2,
        )
        cancelled_ack = NativeCommandAcknowledgement(
            command_id=COMMAND_ID,
            command="approach_confirmed_vendor",
            target_id="npc-heft",
            status=NativeCommandStatus.CANCELLED,
            reason="target_role_invalid",
            selected_character_ids=["char-zill"],
            based_on_telemetry_sequence=1,
            acknowledged_at_telemetry_sequence=2,
            accepted_at_telemetry_sequence=2,
            terminal_at_telemetry_sequence=3,
        )
        cancelled_obs = start.model_copy(
            update={
                "world_revision": start.world_revision.model_copy(
                    update={"telemetry_sequence": 3, "observed_at_monotonic": 3.0}
                ),
                "telemetry": start.telemetry.model_copy(
                    update={
                        "sequence": 3,
                        "controller_commands": NativeControlState(
                            commands=[cancelled_ack]
                        ),
                    }
                )
                if start.telemetry is not None
                else None,
            }
        )

        async def dispatch_op(
            *, command: CommandDispatchContext | None = None, token: Any = None
        ) -> Transition:
            del command, token
            return Transition(
                receipt=ActionReceipt(
                    action=action,
                    control_mode=ControlMode.NATIVE_ASSISTED,
                    command_id=COMMAND_ID,
                    started_after_revision=start.world_revision,
                    completed_at_revision=start.world_revision,
                    accepted=True,
                    executed=True,
                    dry_run=False,
                    message="accepted: issued",
                    native_acknowledgement=accepted_ack,
                ),
                observation=start,
            )

        option = StatefulApproachOption(
            option_id="opt-approach-cancel",
            action=action,
            operation=dispatch_op,
            target_id="npc-heft",
        )
        assert option.prepare(start).status is OptionStatus.PREPARED
        cmd = CommandDispatchContext(
            command_id=COMMAND_ID,
            based_on_revision=start.world_revision,
        )
        task = option.start(cmd)
        await task
        update = store.publish(cancelled_obs)
        poll = option.poll(update)
        assert poll.status is OptionStatus.FAILED
        assert "target_role_invalid" in (poll.reason or "")

    asyncio.run(scenario())


def test_stale_choice_error_includes_exact_rejection_detail_in_retry_feedback() -> None:
    from kenshi_agent.planners.base import (
        HostedPlannerCallDiagnostics,
        HostedPlannerStaleChoiceError,
    )

    diagnostics = HostedPlannerCallDiagnostics(
        provider_kind="openrouter",
        output_model="PlanProposal",
        requested_model="google/gemini-3-flash-preview",
        response_model="google/gemini-3-flash-preview",
        provider_name="Google",
        response_id="resp-1",
        finish_reason="stop",
        max_output_tokens=2048,
        prompt_tokens=100,
        completion_tokens=50,
        reasoning_tokens=10,
        total_tokens=160,
        response_characters=120,
        system_characters=500,
        observation_characters=800,
        schema_characters=400,
        request_text_characters=1700,
        schema_in_prompt=False,
        screenshot_included=False,
    )
    detail = (
        "steps[0]: 'approach_for_dialogue' is offered, but not on "
        "'1025563-__world.save-2c22ce40'; current targets: "
        "1025680-__world.save-c0534d00 (Barman)"
    )
    err = HostedPlannerStaleChoiceError(diagnostics, detail=detail)
    assert err.failure_signature == "stale_affordance_choice"
    assert "no longer offered" in err.retry_feedback
    assert detail in err.retry_feedback

