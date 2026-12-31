from __future__ import annotations

from io import StringIO

from kenshi_agent.core.operation import (
    ControlMode,
    MoveInDirectionAction,
    PauseAction,
)
from kenshi_agent.core.planning import PlannerDecision
from kenshi_agent.reporting import (
    MAX_SPOKEN_REASONING_CHARS,
    ConsoleDecisionReporter,
    format_action,
)


class RecordingNarrator:
    def __init__(self) -> None:
        self.utterances: list[tuple[str, str | None]] = []
        self.closed = False

    def say(self, text: str, *, key: str | None = None) -> None:
        self.utterances.append((text, key))

    def close(self) -> None:
        self.closed = True


def test_format_action_renders_operation_arguments_compactly() -> None:
    action = MoveInDirectionAction(
        bearing_degrees=90,
        distance_units=25,
        expected_effect="Reach the road.",
    )

    assert format_action(action) == (
        "move_in_direction(bearing_degrees=90.0, distance_units=25.0, "
        "expected_effect='Reach the road.')"
    )


def test_console_reporter_narrates_continuous_plan_and_each_action() -> None:
    narrator = RecordingNarrator()
    reporter = ConsoleDecisionReporter(
        run_id="continuous-run",
        planner_name="openrouter",
        model_name="reasoning-model",
        narrator=narrator,
        stream=StringIO(),
    )
    action = MoveInDirectionAction(
        bearing_degrees=90,
        distance_units=25,
        expected_effect="Reach the road",
    )

    reporter.plan_accepted(
        step_index=4,
        objective="Reach Squin and look for supplies.",
        latency_seconds=3.5,
    )
    reporter.action_started(step_index=4, action=action)

    spoken = [text for text, _ in narrator.utterances]
    assert spoken == [
        "Reach Squin and look for supplies.",
        "Moving with this goal: Reach the road.",
    ]


def test_continuous_plan_narration_keeps_a_complete_model_authored_thought() -> None:
    objective = (
        "Keep Flashbox and Swiff together while they finish the current task, "
        "then return to The Hub through the observed route and look for a food "
        "vendor without repeating the stalled destination order"
    )
    assert 150 < len(objective) < MAX_SPOKEN_REASONING_CHARS
    narrator = RecordingNarrator()
    reporter = ConsoleDecisionReporter(
        run_id="complete-plan-speech",
        planner_name="openrouter",
        model_name="playing-model",
        narrator=narrator,
        stream=StringIO(),
    )

    reporter.plan_accepted(
        step_index=4,
        objective=objective,
        latency_seconds=3.5,
    )

    assert narrator.utterances == [(objective + ".", "decision")]


def test_a_plan_told_in_whole_sentences_is_read_out_as_it_was_written() -> None:
    objective = "The squad is serving its sentence. I will let time pass until it is free."
    narrator = RecordingNarrator()
    ConsoleDecisionReporter(
        run_id="sentences",
        planner_name="openrouter",
        model_name="playing-model",
        narrator=narrator,
        stream=StringIO(),
    ).plan_accepted(step_index=0, objective=objective, latency_seconds=1.0)

    assert narrator.utterances == [(objective, "decision")]


def test_console_reporter_makes_plan_failures_immediate_and_summarizes_them() -> None:
    stream = StringIO()
    narrator = RecordingNarrator()
    reporter = ConsoleDecisionReporter(
        run_id="failure-run",
        planner_name="openrouter",
        model_name="reasoning-model",
        narrator=narrator,
        stream=stream,
    )

    reporter.plan_failure(
        event_type="plan_rejected",
        step_index=7,
        plan_id="plan-pc-8",
        plan_version=1,
        step_id=None,
        reason="The plan requested direct live unpause.",
    )
    reporter.plan_failure(
        event_type="plan_patch_rejected",
        step_index=8,
        plan_id="plan-pc-9",
        plan_version=2,
        step_id="find-shop",
        reason="The patch pointed at a stale character.",
    )
    reporter.plan_failure(
        event_type="concurrent_planner_discarded",
        step_index=8,
        plan_id="plan-pc-9",
        plan_version=2,
        step_id="find-shop",
        reason="Concurrent option planning returned a fresh plan instead of a patch.",
    )
    reporter.plan_failure(
        event_type="plan_aborted",
        step_index=9,
        plan_id="plan-pc-9",
        plan_version=2,
        step_id="find-shop",
        reason="Kenshi cancelled the movement as movement_stalled.",
    )
    reporter.run_finished(steps_completed=9, stop_reason="Stopped for review.")

    output = stream.getvalue()
    assert "!!! PLAN REJECTED !!!" in output
    assert "step 07 | plan-pc-8 v1" in output
    assert "The plan requested direct live unpause." in output
    assert "!!! PLAN PATCH REJECTED !!!" in output
    assert "step find-shop" in output
    assert "!!! PATCH ADVISORY DISCARDED !!!" in output
    assert "PLAN STOPPED EARLY | step 09 | plan-pc-9 v2 | step find-shop\n" in output
    assert "movement_stalled" in output
    assert (
        "PLAN FAILURE SUMMARY | 1 rejected | 1 stopped early | "
        "1 patch rejected | 1 advisory discarded"
    ) in output
    assert "Last plan rejection | plan-pc-8 v1" in output
    assert "Last plan stopped early | plan-pc-9 v2 | step find-shop" in output

    spoken = [text for text, _ in narrator.utterances]
    assert "The plan was rejected. I'm replanning." in spoken
    assert "The plan patch was rejected. I'm keeping the current plan." in spoken
    assert "The plan stopped early. I'm replanning." in spoken
    assert all("movement_stalled" not in text for text in spoken)


def test_console_reporter_makes_host_terminal_failure_impossible_to_miss() -> None:
    stream = StringIO()
    reporter = ConsoleDecisionReporter(
        run_id="crashed-run",
        planner_name="openrouter",
        model_name="playing-model",
        stream=stream,
    )

    reporter.safety_failure(
        step_index=6,
        cause="host_terminal",
        reason="Kenshi entered terminal window 'Kenshi has crashed'.",
    )

    output = stream.getvalue()
    assert "!!! KENSHI CRASH DETECTED !!!" in output
    assert "step 06 | host_terminal" in output
    assert "Kenshi has crashed" in output


def test_console_reporter_summarizes_failures_when_run_does_not_finish() -> None:
    stream = StringIO()
    reporter = ConsoleDecisionReporter(
        run_id="interrupted-run",
        planner_name="openrouter",
        model_name="reasoning-model",
        stream=stream,
    )
    reporter.plan_failure(
        event_type="plan_rejected",
        step_index=2,
        plan_id="plan-pc-2",
        plan_version=1,
        step_id=None,
        reason="The plan had no causal success condition.",
    )

    reporter.close()

    output = stream.getvalue()
    assert "RUN ENDED WITHOUT NORMAL FINISH" in output
    assert "PLAN FAILURE SUMMARY | 1 rejected" in output
    assert "no causal success condition" in output


def test_runtime_authored_reasoning_is_never_read_aloud() -> None:
    """Reflex and supervisor rationales are diagnostics, not the agent's thoughts.

    This exact string was narrated during live run
    live-trade-surface-20260729-r1, read out to the operator word for word.
    """

    leaked = (
        "The active option ended without a terminal handoff while the world "
        "was still running: The monitored native option did not reach its "
        "terminal success, so the step cannot succeed: Kenshi ended the "
        "native movement as 'cancelled': movement_stalled."
    )
    narrator = RecordingNarrator()
    reporter = ConsoleDecisionReporter(
        stream=StringIO(),
        run_id="leak",
        control_mode=ControlMode.NATIVE_ASSISTED,
        planner_name="test",
        model_name="test",
        narrator=narrator,
    )

    reporter.decision(
        step_index=7,
        source="reflex",
        decision=PlannerDecision(
            intent="Recover option ownership before replanning.",
            rationale=leaked,
            action=PauseAction(paused=True),
            confidence=1.0,
        ),
        latency_seconds=0.0,
    )

    spoken = " ".join(text for text, _ in narrator.utterances)
    assert "movement_stalled" not in spoken
    assert "terminal success" not in spoken
    assert "Pausing the game." in spoken


def test_model_authored_reasoning_survives_past_a_status_line_clip() -> None:
    """A thought clipped at 150 characters is a fragment, not reasoning."""

    rationale = (
        "The Barman turned out to sell no goods, so the recruitment dialogue "
        "was a dead end, and the bar itself is still unlocated after several "
        "directional probes that revealed no new characters or shops nearby."
    )
    assert len(rationale) > 150
    narrator = RecordingNarrator()
    reporter = ConsoleDecisionReporter(
        stream=StringIO(),
        run_id="reasoning",
        control_mode=ControlMode.NATIVE_ASSISTED,
        planner_name="test",
        model_name="test",
        narrator=narrator,
    )

    reporter.decision(
        step_index=3,
        source="planner",
        decision=PlannerDecision(
            intent="Find an actual vendor.",
            rationale=rationale,
            action=PauseAction(paused=True),
            confidence=0.6,
        ),
        latency_seconds=1.0,
    )

    spoken = " ".join(text for text, _ in narrator.utterances)
    assert rationale in spoken
    assert "…" not in spoken
