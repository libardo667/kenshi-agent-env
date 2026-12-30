from __future__ import annotations

import os
from pathlib import Path

from kenshi_agent.tooling.overlay import (
    LineTail,
    OverlayFeedState,
    WindowRect,
    _hwnd_int,
    companion_layout,
    format_event,
    format_launch_line,
    owner_process_is_alive,
    ownership_banner,
)


def test_overlay_owner_liveness_tracks_exact_process_exit() -> None:
    assert owner_process_is_alive(os.getpid())
    assert not owner_process_is_alive(2**31 - 1)


def test_format_event_renders_decision_for_overlay() -> None:
    rendered = format_event(
        {
            "event_type": "decision",
            "step_index": 4,
            "payload": {
                "source": "planner",
                "planner_latency_seconds": 1.234,
                "decision": {
                    "intent": "Scout the nearby road.",
                    "rationale": "It is visible and close to The Hub.",
                    "action": {
                        "kind": "wait",
                        "seconds": 2.0,
                    },
                    "confidence": 0.75,
                    "continuity_operations": [],
                },
            },
        }
    )

    assert rendered is not None
    assert "step 04 | DECIDE 1.23s | planner" in rendered
    assert "WHY     It is visible and close to The Hub." in rendered
    assert "ACTION  wait(seconds=2.0)" in rendered


def test_format_event_ignores_observations() -> None:
    assert format_event({"event_type": "observation", "payload": {}}) is None


def test_format_event_labels_control_mode_in_run_lifecycle() -> None:
    started = format_event(
        {
            "event_type": "run_started",
            "payload": {"max_steps": 4, "control_mode": "native_assisted"},
        }
    )
    finished = format_event(
        {
            "event_type": "run_finished",
            "payload": {
                "steps_completed": 2,
                "control_mode": "native_assisted",
                "stop_reason": "done",
            },
        }
    )

    assert started is not None and "CONTROL native_assisted" in started
    assert finished is not None and "CONTROL native_assisted" in finished


def test_run_finished_safety_is_prominent_and_failure_is_a_safety_event() -> None:
    from kenshi_agent.tooling.overlay import event_category

    confirmed = {
        "event_type": "run_finished_safety",
        "payload": {
            "status": "pause_confirmed",
            "reason": "confirmed paused at telemetry sequence 44",
        },
    }
    unverified = {
        "event_type": "run_finished_safety",
        "payload": {
            "status": "pause_unverified",
            "reason": "pause state unavailable",
        },
    }

    rendered = format_event(confirmed)
    assert rendered is not None and "FINAL CONTROL | PAUSE CONFIRMED" in rendered
    assert event_category(confirmed) == "control"
    assert event_category(unverified) == "safety"


def test_host_terminal_is_rendered_as_a_crash_not_a_generic_safety_stop() -> None:
    rendered = format_event(
        {
            "event_type": "safety_supervisor_preempted",
            "step_index": 6,
            "payload": {
                "cause": "host_terminal",
                "reason": "Kenshi entered terminal window 'Kenshi has crashed'.",
            },
        }
    )

    assert rendered is not None
    assert "!!! KENSHI CRASH DETECTED !!!" in rendered
    assert "Kenshi has crashed" in rendered
    assert "SAFETY STOP" not in rendered


def test_takeover_countdown_is_prominent_in_feed_and_banner() -> None:
    record = {
        "event_type": "agent_takeover_countdown",
        "payload": {
            "state": "takeover_pending",
            "seconds_remaining": 4,
            "reason": "Do not touch input.",
        },
    }

    rendered = format_event(record)
    banner = ownership_banner(record)

    assert rendered is not None and "AGENT TAKEOVER IN 4s" in rendered
    assert banner is not None and "MOVE MOUSE TO CANCEL" in banner[0]


def test_human_and_disarmed_states_have_distinct_banners() -> None:
    human = ownership_banner(
        {
            "event_type": "control_ownership_changed",
            "payload": {"state": "human_control"},
        }
    )
    disarmed = ownership_banner(
        {
            "event_type": "control_ownership_changed",
            "payload": {"state": "disarmed"},
        }
    )

    assert human is not None and "HUMAN CONTROL" in human[0]
    assert disarmed is not None and "DISARMED" in disarmed[0]
    assert human[1] != disarmed[1]


def test_events_are_colour_coded_by_what_the_operator_must_notice() -> None:
    from kenshi_agent.tooling.overlay import EVENT_COLOURS, event_category

    assert event_category({"event_type": "plan_proposed"}) == "goal"
    assert event_category({"event_type": "plan_completed"}) == "progress"
    assert event_category({"event_type": "plan_rejected"}) == "refused"
    assert event_category({"event_type": "plan_patch_rejected"}) == "refused"
    assert event_category({"event_type": "planner_error"}) == "error"
    assert event_category({"event_type": "safety_supervisor_preempted"}) == "safety"
    assert event_category({"event_type": "control_ownership_changed"}) == "control"
    assert event_category({"event_type": "strategic_planner_call"}) == "thinking"
    assert event_category({"event_type": "replan_stalled"}) == "safety"

    # A refusal is distinct from a failure: the agent will simply try again.
    assert EVENT_COLOURS["refused"] != EVENT_COLOURS["error"]

    # A receipt is progress unless the action actually failed.
    assert (
        event_category({"event_type": "action_receipt", "payload": {"accepted": True}})
        == "progress"
    )
    assert (
        event_category(
            {"event_type": "action_receipt", "payload": {"accepted": False, "error_type": "X"}}
        )
        == "error"
    )

    # Every category names a real colour.
    for record in ({"event_type": "plan_proposed"}, {"event_type": "unknown_event"}):
        assert event_category(record) in EVENT_COLOURS


def test_overlay_coalesces_progress_for_one_option_without_hiding_decisions() -> None:
    feed = OverlayFeedState()

    progress = {
        "event_type": "option_progress",
        "payload": {
            "reason": "Approaching: 0.0 units closer so far.",
            "evidence": {"option_id": "approach-metaru"},
        },
    }
    assert feed.operation(progress, "step 12 | ... 0.0 closer") == "append"
    assert feed.operation(progress, "step 12 | ... 0.0 closer") == "skip"

    changed = {
        "event_type": "option_progress",
        "payload": {
            "reason": "Approaching: 8.0 units closer so far.",
            "evidence": {"option_id": "approach-metaru"},
        },
    }
    assert feed.operation(changed, "step 12 | ... 8.0 closer") == "replace"

    decision = {"event_type": "plan_proposed", "payload": {}}
    assert feed.operation(decision, "step 13 | PLAN choose-food") == "append"
    # Progress after a real feed event gets a new row rather than overwriting it.
    assert feed.operation(changed, "step 13 | ... 8.0 closer") == "append"


def test_overlay_numbers_every_committed_turn_not_environment_steps() -> None:
    feed = OverlayFeedState()

    feed.annotate_turn(
        {
            "event_type": "run_started",
            "payload": {"max_steps": 120},
        }
    )
    first = feed.annotate_turn(
        {
            "event_type": "strategic_planner_call",
            "step_index": 7,
            "payload": {"planner_latency_seconds": 1.0, "output_type": "PlanEnvelope"},
        }
    )
    assert "turn 001/120 | THINKING" in (format_event(first) or "")

    # A zero-input noop still spends the first turn even though the durable
    # environment step remains seven.
    feed.annotate_turn(
        {
            "event_type": "plan_budget_reserved",
            "step_index": 7,
            "payload": {},
        }
    )
    receipt = feed.annotate_turn(
        {
            "event_type": "action_receipt",
            "step_index": 7,
            "payload": {"accepted": True, "message": "Re-evaluate current evidence."},
        }
    )
    assert "turn 001/120 | DONE" in (format_event(receipt) or "")
    feed.annotate_turn(
        {
            "event_type": "plan_budget_committed",
            "step_index": 7,
            "payload": {},
        }
    )

    second = feed.annotate_turn(
        {
            "event_type": "strategic_planner_call",
            "step_index": 7,
            "payload": {"planner_latency_seconds": 1.0, "output_type": "PlanEnvelope"},
        }
    )
    assert "turn 002/120 | THINKING" in (format_event(second) or "")


def test_overlay_reuses_turn_number_when_action_budget_is_released() -> None:
    feed = OverlayFeedState()
    feed.annotate_turn(
        {
            "event_type": "run_started",
            "payload": {"max_steps": 3},
        }
    )
    feed.annotate_turn({"event_type": "plan_budget_reserved", "payload": {}})
    feed.annotate_turn({"event_type": "plan_budget_released", "payload": {}})

    retried = feed.annotate_turn(
        {
            "event_type": "strategic_planner_call",
            "step_index": 0,
            "payload": {"planner_latency_seconds": 0.1, "output_type": "PlanEnvelope"},
        }
    )
    assert "turn 1/3 | THINKING" in (format_event(retried) or "")


def test_overlay_zero_action_finish_does_not_claim_a_completed_turn() -> None:
    feed = OverlayFeedState()
    feed.annotate_turn(
        {
            "event_type": "run_started",
            "payload": {"max_steps": 120},
        }
    )

    finished = feed.annotate_turn(
        {
            "event_type": "run_finished",
            "payload": {"steps_completed": 0},
        }
    )

    assert feed.turns_completed == 0
    assert feed.current_turn is None
    assert "display_turn_index" not in finished


def test_overlay_rejects_boolean_turn_counts() -> None:
    feed = OverlayFeedState()

    started = feed.annotate_turn(
        {
            "event_type": "run_started",
            "payload": {"max_steps": True},
        }
    )

    assert feed.max_turns is None
    assert "display_turn_index" not in started


def test_companion_uses_free_space_beside_terminal_without_resizing_it() -> None:
    layout = companion_layout(
        WindowRect(0, 0, 1200, 900),
        WindowRect(0, 0, 1920, 1040),
    )
    assert layout.resized_anchor is None
    assert layout.viewer.left > 1200
    assert layout.viewer.right <= 1920


def test_companion_splits_maximized_terminal_into_a_narrow_side_column() -> None:
    layout = companion_layout(
        WindowRect(0, 0, 1920, 1040),
        WindowRect(0, 0, 1920, 1040),
    )
    assert layout.resized_anchor is not None
    assert layout.resized_anchor.right < layout.viewer.left
    assert layout.viewer.right == 1920
    assert layout.viewer.width == 380


def test_companion_preserves_absolute_coordinates_on_left_monitor() -> None:
    layout = companion_layout(
        WindowRect(-2496, 0, -832, 1061),
        WindowRect(-2496, 0, -832, 1061),
    )
    assert layout.resized_anchor is not None
    assert layout.viewer.left < 0
    assert layout.viewer.right == -832
    assert not layout.requires_overlay_fallback


def test_single_display_companion_tiles_viewer_and_terminal_outside_kenshi() -> None:
    work = WindowRect(0, 0, 2496, 1592)
    game = WindowRect(0, 0, 1920, 1080)
    maximized_terminal = WindowRect(0, 0, 2496, 1592)

    layout = companion_layout(maximized_terminal, work, game_window=game)

    assert not layout.requires_overlay_fallback
    assert layout.viewer == WindowRect(1928, 0, 2496, 1592)
    assert not layout.viewer.intersects(game)
    assert layout.resized_anchor == WindowRect(0, 1088, 1920, 1592)
    assert not layout.resized_anchor.intersects(game)
    assert not layout.resized_anchor.intersects(layout.viewer)


def test_single_display_companion_leaves_already_tiled_terminal_untouched() -> None:
    work = WindowRect(0, 0, 2496, 1592)
    game = WindowRect(0, 0, 1920, 1080)
    bottom_terminal = WindowRect(0, 1088, 1920, 1592)

    layout = companion_layout(bottom_terminal, work, game_window=game)

    assert not layout.requires_overlay_fallback
    assert layout.viewer == WindowRect(1928, 0, 2496, 1592)
    assert layout.resized_anchor is None


def test_single_display_companion_uses_left_column_when_game_is_right_aligned() -> None:
    work = WindowRect(0, 0, 2496, 1592)
    game = WindowRect(576, 0, 2496, 1080)
    maximized_terminal = WindowRect(0, 0, 2496, 1592)

    layout = companion_layout(maximized_terminal, work, game_window=game)

    assert not layout.requires_overlay_fallback
    assert layout.viewer == WindowRect(0, 0, 568, 1592)
    assert not layout.viewer.intersects(game)
    assert layout.resized_anchor == WindowRect(576, 1088, 2496, 1592)
    assert not layout.resized_anchor.intersects(game)


def test_single_display_companion_uses_bottom_strip_when_no_side_column_fits() -> None:
    work = WindowRect(0, 0, 1920, 1400)
    game = WindowRect(0, 0, 1920, 1080)
    maximized_terminal = WindowRect(0, 0, 1920, 1400)

    layout = companion_layout(maximized_terminal, work, game_window=game)

    assert not layout.requires_overlay_fallback
    assert not layout.viewer.intersects(game)
    assert layout.viewer.top == 1088
    assert layout.resized_anchor is not None
    assert not layout.resized_anchor.intersects(game)
    assert not layout.resized_anchor.intersects(layout.viewer)


def test_single_display_companion_requests_overlay_fallback_on_full_cover_monitor() -> None:
    work = WindowRect(0, 0, 1920, 1040)
    game = WindowRect(0, 0, 1920, 1080)
    maximized_terminal = WindowRect(0, 0, 1920, 1040)

    layout = companion_layout(maximized_terminal, work, game_window=game)

    assert layout.requires_overlay_fallback
    assert layout.resized_anchor is None
    assert layout.viewer.width == 620
    assert layout.viewer.height == 520


def test_disjoint_game_window_on_other_monitor_preserves_dual_display_split() -> None:
    work = WindowRect(-1920, 0, 0, 1040)
    game_on_primary = WindowRect(0, 0, 1920, 1080)
    terminal_on_left = WindowRect(-1920, 0, 0, 1040)

    layout = companion_layout(terminal_on_left, work, game_window=game_on_primary)

    assert not layout.requires_overlay_fallback
    assert layout.resized_anchor is not None
    assert layout.viewer.right == 0
    assert layout.viewer.width == 380


def test_hwnd_int_normalizes_boxed_and_unboxed_win32_handles() -> None:
    import ctypes

    assert _hwnd_int(ctypes.c_void_p(0x1234)) == 0x1234
    assert _hwnd_int(ctypes.c_void_p(None)) == 0
    assert _hwnd_int(0x5678) == 0x5678
    assert _hwnd_int(None) == 0


def test_the_window_never_loses_a_line_that_was_half_written(tmp_path: Path) -> None:
    path = tmp_path / "launch.jsonl"
    tail = LineTail(path)
    assert tail.read() == []

    path.write_bytes(b'{"a": 1}\n{"b"')
    assert tail.read() == ['{"a": 1}\n']
    assert tail.read() == []
    with path.open("ab") as handle:
        handle.write(b": 2}\n")
    assert tail.read() == ['{"b": 2}\n']


def test_launch_lines_render_and_damaged_ones_are_skipped() -> None:
    assert format_launch_line(
        '{"elapsed_seconds": 12.4, "message": "Starting Kenshi."}'
    ) == ("STARTING | 12s | Starting Kenshi.", False)
    assert format_launch_line(
        '{"elapsed_seconds": 1, "message": "Open.", "game_window_ready": true}'
    ) == ("STARTING | 1s | Open.", True)
    for damaged in ("", "[]", "null", '{"message": "no time"}'):
        assert format_launch_line(damaged) is None
