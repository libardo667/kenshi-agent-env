from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..core.planning import PlannerDecision
from ..reporting import format_action, receipt_status

OverlayFeedOperation = Literal["append", "replace", "skip"]
OverlayLayout = Literal["companion", "overlay"]


def owner_process_is_alive(owner_pid: int) -> bool:
    """Return whether the exact process owning this companion still exists."""

    if owner_pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        synchronize = 0x00100000
        wait_timeout = 0x00000102
        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - Windows-only
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        wait_for_single_object = kernel32.WaitForSingleObject
        wait_for_single_object.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        wait_for_single_object.restype = wintypes.DWORD
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        handle = open_process(synchronize, False, owner_pid)
        if not handle:
            return False
        try:
            return wait_for_single_object(handle, 0) == wait_timeout
        finally:
            close_handle(handle)
    try:
        os.kill(owner_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass(slots=True)
class OverlayFeedState:
    """Track human-facing turns and coalesce high-frequency progress rows.

    ``Observation.step_index`` advances only when the environment publishes a
    transition.  The run ceiling counts committed action budgets instead, so a
    noop, advisor consultation, or fieldbook read is still one turn even when
    the environment step stays unchanged.  The overlay follows that budget
    lifecycle: reservations name the pending one-based turn, commits advance
    it, and released reservations reuse it.
    """

    progress_id: str | None = None
    rendered_progress: str | None = None
    max_turns: int | None = None
    turns_completed: int = 0
    current_turn: int | None = None

    def annotate_turn(self, record: dict[str, Any]) -> dict[str, Any]:
        """Attach the exact human turn without changing the durable event."""

        event_type = record.get("event_type")
        payload = record.get("payload") or {}
        if event_type == "run_started":
            maximum = payload.get("max_steps")
            self.max_turns = maximum if type(maximum) is int and maximum > 0 else None
            self.turns_completed = 0
            self.current_turn = 1 if self.max_turns is not None else None
        elif event_type in {"strategic_planner_call", "decision"}:
            if self.current_turn is None or self.current_turn <= self.turns_completed:
                self.current_turn = self.turns_completed + 1
        elif event_type == "plan_budget_reserved":
            self.current_turn = self.turns_completed + 1
        elif event_type == "plan_budget_committed":
            if self.current_turn is None or self.current_turn <= self.turns_completed:
                self.current_turn = self.turns_completed + 1
            self.turns_completed = self.current_turn
        elif event_type == "plan_budget_released":
            self.current_turn = self.turns_completed + 1
        elif event_type == "run_finished":
            completed = payload.get("steps_completed")
            if type(completed) is int and completed >= 0:
                self.turns_completed = completed
                self.current_turn = completed if completed > 0 else None

        if self.current_turn is None or self.max_turns is None:
            return record
        return {
            **record,
            "display_turn_index": self.current_turn,
            "display_turn_limit": self.max_turns,
        }

    def operation(
        self,
        record: dict[str, Any],
        rendered: str,
    ) -> OverlayFeedOperation:
        if record.get("event_type") != "option_progress":
            self.progress_id = None
            self.rendered_progress = None
            return "append"

        payload = record.get("payload") or {}
        evidence = payload.get("evidence") or {}
        progress_id = str(
            evidence.get("option_id")
            or (
                f"{payload.get('plan_id', '?')}:"
                f"{payload.get('plan_version', '?')}:"
                f"{payload.get('step_id', '?')}"
            )
        )
        if progress_id != self.progress_id:
            self.progress_id = progress_id
            self.rendered_progress = rendered
            return "append"
        if rendered == self.rendered_progress:
            return "skip"
        self.rendered_progress = rendered
        return "replace"


@dataclass(frozen=True, slots=True)
class WindowRect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def intersects(self, other: WindowRect) -> bool:
        return (
            self.left < other.right
            and self.right > other.left
            and self.top < other.bottom
            and self.bottom > other.top
        )


@dataclass(frozen=True, slots=True)
class CompanionLayout:
    viewer: WindowRect
    resized_anchor: WindowRect | None = None
    requires_overlay_fallback: bool = False


def companion_layout(
    anchor: WindowRect,
    work_area: WindowRect,
    *,
    game_window: WindowRect | None = None,
    preferred_width: int = 380,
    gap: int = 8,
) -> CompanionLayout:
    """Place the companion viewer without occluding Kenshi or the terminal."""

    if game_window is not None and game_window.intersects(work_area):
        return _single_display_companion_layout(
            anchor,
            work_area,
            game_window=game_window,
            preferred_width=preferred_width,
            gap=gap,
        )

    width = min(preferred_width, max(280, work_area.width // 3))
    if work_area.right - anchor.right >= width + gap:
        return CompanionLayout(
            viewer=WindowRect(
                anchor.right + gap,
                anchor.top,
                anchor.right + gap + width,
                anchor.bottom,
            )
        )
    if anchor.left - work_area.left >= width + gap:
        return CompanionLayout(
            viewer=WindowRect(
                anchor.left - gap - width,
                anchor.top,
                anchor.left - gap,
                anchor.bottom,
            )
        )

    anchor_width = max(640, anchor.width - width - gap)
    anchor_width = min(anchor_width, max(anchor.width - 280 - gap, 1))
    resized = WindowRect(
        anchor.left,
        anchor.top,
        anchor.left + anchor_width,
        anchor.bottom,
    )
    viewer_left = resized.right + gap
    return CompanionLayout(
        viewer=WindowRect(
            viewer_left,
            anchor.top,
            min(viewer_left + width, work_area.right),
            anchor.bottom,
        ),
        resized_anchor=resized,
    )


def _single_display_companion_layout(
    anchor: WindowRect,
    work_area: WindowRect,
    *,
    game_window: WindowRect,
    preferred_width: int,
    gap: int,
) -> CompanionLayout:
    """Tile viewer and terminal into unobstructed bands around Kenshi on one monitor."""

    game = WindowRect(
        max(work_area.left, game_window.left),
        max(work_area.top, game_window.top),
        min(work_area.right, game_window.right),
        min(work_area.bottom, game_window.bottom),
    )
    min_column_width = 280
    min_strip_height = 200
    min_terminal_width = 480
    right_free = work_area.right - game.right
    left_free = game.left - work_area.left
    bottom_free = work_area.bottom - game.bottom
    top_free = game.top - work_area.top

    if right_free >= min_column_width + gap:
        viewer_width = min(right_free - gap, max(preferred_width, 640))
        viewer = WindowRect(
            game.right + gap,
            work_area.top,
            game.right + gap + viewer_width,
            work_area.bottom,
        )
        resized_anchor: WindowRect | None = None
        if anchor.intersects(game) or anchor.intersects(viewer):
            if (
                bottom_free >= min_strip_height + gap
                and viewer.left - gap - work_area.left >= min_terminal_width
            ):
                resized_anchor = WindowRect(
                    work_area.left,
                    game.bottom + gap,
                    viewer.left - gap,
                    work_area.bottom,
                )
            elif work_area.right - viewer.right >= min_terminal_width + gap:
                resized_anchor = WindowRect(
                    viewer.right + gap,
                    work_area.top,
                    work_area.right,
                    work_area.bottom,
                )
            elif (
                top_free >= min_strip_height + gap
                and viewer.left - gap - work_area.left >= min_terminal_width
            ):
                resized_anchor = WindowRect(
                    work_area.left,
                    work_area.top,
                    viewer.left - gap,
                    game.top - gap,
                )
        return CompanionLayout(viewer=viewer, resized_anchor=resized_anchor)

    if left_free >= min_column_width + gap:
        viewer_width = min(left_free - gap, max(preferred_width, 640))
        viewer = WindowRect(
            game.left - gap - viewer_width,
            work_area.top,
            game.left - gap,
            work_area.bottom,
        )
        resized_anchor = None
        if anchor.intersects(game) or anchor.intersects(viewer):
            if (
                bottom_free >= min_strip_height + gap
                and work_area.right - (viewer.right + gap) >= min_terminal_width
            ):
                resized_anchor = WindowRect(
                    viewer.right + gap,
                    game.bottom + gap,
                    work_area.right,
                    work_area.bottom,
                )
            elif viewer.left - work_area.left >= min_terminal_width + gap:
                resized_anchor = WindowRect(
                    work_area.left,
                    work_area.top,
                    viewer.left - gap,
                    work_area.bottom,
                )
            elif (
                top_free >= min_strip_height + gap
                and work_area.right - (viewer.right + gap) >= min_terminal_width
            ):
                resized_anchor = WindowRect(
                    viewer.right + gap,
                    work_area.top,
                    work_area.right,
                    game.top - gap,
                )
        return CompanionLayout(viewer=viewer, resized_anchor=resized_anchor)

    if bottom_free >= min_strip_height + gap:
        strip_top = game.bottom + gap
        viewer_width = min(
            max(preferred_width, 480),
            max(min_column_width, work_area.width // 3),
        )
        viewer = WindowRect(
            work_area.right - viewer_width,
            strip_top,
            work_area.right,
            work_area.bottom,
        )
        resized_anchor = None
        if (
            anchor.intersects(game) or anchor.intersects(viewer)
        ) and viewer.left - gap - work_area.left >= 360:
            resized_anchor = WindowRect(
                work_area.left,
                strip_top,
                viewer.left - gap,
                work_area.bottom,
            )
        return CompanionLayout(viewer=viewer, resized_anchor=resized_anchor)

    if top_free >= min_strip_height + gap:
        strip_bottom = game.top - gap
        viewer_width = min(
            max(preferred_width, 480),
            max(min_column_width, work_area.width // 3),
        )
        viewer = WindowRect(
            work_area.right - viewer_width,
            work_area.top,
            work_area.right,
            strip_bottom,
        )
        resized_anchor = None
        if (
            anchor.intersects(game) or anchor.intersects(viewer)
        ) and viewer.left - gap - work_area.left >= 360:
            resized_anchor = WindowRect(
                work_area.left,
                work_area.top,
                viewer.left - gap,
                strip_bottom,
            )
        return CompanionLayout(viewer=viewer, resized_anchor=resized_anchor)

    fallback_w = min(620, max(min_column_width, work_area.width - 48))
    fallback_h = min(520, max(min_strip_height, work_area.height - 96))
    right = max(work_area.left + fallback_w, work_area.right - 24)
    left = max(work_area.left, right - fallback_w)
    top = min(
        max(work_area.top, work_area.top + 48),
        max(work_area.top, work_area.bottom - fallback_h),
    )
    bottom = min(work_area.bottom, top + fallback_h)
    return CompanionLayout(
        viewer=WindowRect(left, top, right, bottom),
        resized_anchor=None,
        requires_overlay_fallback=True,
    )


def ownership_banner(record: dict[str, Any]) -> tuple[str, str] | None:
    event_type = record.get("event_type")
    payload = record.get("payload") or {}
    if event_type == "agent_takeover_countdown":
        remaining = payload.get("seconds_remaining", "?")
        return (
            f"AGENT TAKEOVER IN {remaining}s  |  MOVE MOUSE TO CANCEL  |  F12 DISARMS",
            "#8a5b00",
        )
    if event_type not in {
        "control_ownership_changed",
        "agent_takeover_cancelled",
        "agent_takeover_ready",
    }:
        return None
    state = payload.get("state")
    if state == "human_control":
        return ("HUMAN CONTROL  |  AGENT YIELDED", "#164e63")
    if state == "takeover_pending":
        return ("AGENT TAKEOVER PENDING  |  MOVE MOUSE TO CANCEL", "#8a5b00")
    if state == "agent_active":
        return ("AGENT ACTIVE  |  AUTOMATION OWNS INPUT", "#14532d")
    if state == "disarmed":
        return ("AGENT DISARMED  |  HUMAN CONTROL", "#7f1d1d")
    return None


def _step_action_label(step_payload: dict[str, Any]) -> str:
    """A short, readable name for one plan step's action."""

    action = step_payload.get("action") or {}
    kind = action.get("kind", "?")
    for field in ("target_id", "exact_label", "cell_label", "item_name", "expected_screen"):
        value = action.get(field)
        if value:
            text = str(value)
            if len(text) > 24:
                text = text[:21] + "..."
            return f"{kind}({text})"
    return str(kind)


def _payload_status(payload: dict[str, Any]) -> str:
    return receipt_status(
        accepted=bool(payload.get("accepted")), error_type=payload.get("error_type")
    )


def format_event(record: dict[str, Any]) -> str | None:
    event_type = record.get("event_type")
    step_index = record.get("step_index")
    turn_index = record.get("display_turn_index")
    turn_limit = record.get("display_turn_limit")
    if (
        isinstance(turn_index, int)
        and turn_index > 0
        and isinstance(turn_limit, int)
        and turn_limit > 0
    ):
        width = len(str(turn_limit))
        step = f"turn {turn_index:0{width}d}/{turn_limit}"
    else:
        # Records without a turn annotation, including standalone formatter
        # calls, retain their original evidence label.  Live overlay playback
        # decorates current events from the action-budget lifecycle above.
        step = f"step {step_index:02d}" if isinstance(step_index, int) else "run"
    payload = record.get("payload") or {}

    if event_type == "run_started":
        return (
            f"RUN STARTED | {payload.get('max_steps', '?')} turns | "
            f"CONTROL {payload.get('control_mode', 'unknown')}\n"
        )
    if event_type == "decision":
        decision = PlannerDecision.model_validate(payload["decision"])
        latency = float(payload.get("planner_latency_seconds", 0.0))
        source = payload.get("source", "planner")
        return (
            f"{step} | DECIDE {latency:.2f}s | {source}\n"
            f"INTENT  {decision.intent}\n"
            f"WHY     {decision.rationale}\n"
            f"ACTION  {format_action(decision.action)}\n"
            f"CONF    {decision.confidence:.0%}\n"
        )
    if event_type == "action_receipt":
        status = _payload_status(payload)
        return f"{step} | {status} | {payload.get('message') or 'Action completed.'}\n"
    if event_type == "control_ownership_changed":
        return (
            f"CONTROL {str(payload.get('state', 'unknown')).upper()}\n"
            f"{payload.get('reason', 'Control ownership changed.')}\n"
        )
    if event_type == "agent_takeover_countdown":
        return (
            f"*** AGENT TAKEOVER IN {payload.get('seconds_remaining', '?')}s ***\n"
            "Move the mouse or press a key to keep human control. F12 disarms.\n"
        )
    if event_type == "agent_takeover_cancelled":
        return f"TAKEOVER CANCELLED | {payload.get('reason', 'Human control retained.')}\n"
    if event_type == "agent_takeover_ready":
        return (
            "TAKEOVER COUNTDOWN COMPLETE\n"
            f"{payload.get('reason', 'Current state is being revalidated.')}\n"
        )
    # Continuous mode narrates itself through plan lifecycle events. Without
    # these the overlay stayed blank through an entire run while the agent was
    # planning, being rejected, and replanning - the operator could see the game
    # moving but had no idea why.
    if event_type == "strategic_planner_call":
        latency = float(payload.get("planner_latency_seconds", 0.0))
        source = payload.get("source", "planner")
        if source == "planner_error":
            return f"{step} | THINKING {latency:.1f}s | response was unusable\n"
        return f"{step} | THINKING {latency:.1f}s | {payload.get('output_type', '')}\n"
    if event_type == "plan_proposed":
        evidence = payload.get("evidence") or {}
        plan = evidence.get("plan") or {}
        actions = [
            _step_action_label(item) for item in (plan.get("steps") or [])
        ]
        objective = plan.get("objective") or payload.get("reason", "")
        lines = [f"{step} | PLAN {payload.get('plan_id', '?')}"]
        if objective:
            lines.append(f"GOAL    {objective}")
        if actions:
            lines.append("STEPS   " + " -> ".join(actions))
        return "\n".join(lines) + "\n"
    if event_type == "plan_accepted":
        return f"{step} | PLAN ACCEPTED | {payload.get('plan_id', '?')}\n"
    if event_type == "plan_rejected":
        return (
            f"!!! PLAN REJECTED !!! | {payload.get('plan_id', '?')} "
            f"v{payload.get('plan_version', '?')}\n"
            f"{payload.get('reason', 'No reason given.')}\n"
        )
    if event_type == "plan_patch_rejected":
        return (
            f"!!! PLAN PATCH REJECTED !!! | {payload.get('plan_id', '?')} "
            f"v{payload.get('plan_version', '?')} | "
            f"{payload.get('step_id', '?')}\n"
            f"{payload.get('reason', 'No reason given.')}\n"
        )
    if event_type == "concurrent_planner_discarded":
        return (
            f"!!! PATCH ADVISORY DISCARDED !!! | "
            f"{payload.get('plan_id', '?')} v{payload.get('plan_version', '?')}\n"
            f"{payload.get('reason', 'No reason given.')}\n"
        )
    if event_type == "plan_step_started":
        return f"{step} | RUNNING {payload.get('step_id', '?')}\n"
    if event_type == "plan_step_succeeded":
        return f"{step} | STEP OK  {payload.get('step_id', '?')}\n"
    if event_type == "plan_interrupt_staged":
        return (
            f"{step} | COURSE CHANGE REQUESTED | "
            f"{payload.get('step_id', '?')}\n"
        )
    if event_type in {"plan_step_interrupted", "option_interrupted"}:
        return (
            f"{step} | MOVEMENT INTERRUPTED {payload.get('step_id', '?')}\n"
            f"{payload.get('reason', '')}\n"
        )
    if event_type == "plan_step_cancelled":
        return (
            f"{step} | STEP STOPPED {payload.get('step_id', '?')}\n"
            f"{payload.get('reason', '')}\n"
        )
    if event_type == "plan_aborted":
        return (
            f"{step} | PLAN STOPPED EARLY | {payload.get('plan_id', '?')} "
            f"v{payload.get('plan_version', '?')} | "
            f"{payload.get('step_id', '?')}\n"
            f"{payload.get('reason', 'No reason given.')}\n"
        )
    if event_type == "plan_completed":
        return f"{step} | PLAN COMPLETE | {payload.get('plan_id', '?')}\n"
    if event_type == "planner_error":
        return f"{step} | PLANNER ERROR | {payload.get('message', '')[:300]}\n"
    if event_type == "replan_stalled":
        return (
            f"{step} | REPLAN STALLED | "
            f"{payload.get('identical_failures', '?')} identical failures\n"
            f"{payload.get('reason', '')[:300]}\n"
        )
    if event_type == "safety_supervisor_preempted":
        if payload.get("cause") == "host_terminal":
            return (
                "!!! KENSHI CRASH DETECTED !!!\n"
                f"{payload.get('reason', '')}\n"
            )
        return (
            f"{step} | SAFETY STOP | {payload.get('cause', 'unknown')}\n"
            f"{payload.get('reason', '')}\n"
        )
    if event_type == "option_progress":
        return f"{step} | ... {payload.get('reason', '')}\n"
    if event_type in {"action_rejected", "environment_error"}:
        message = payload.get("message") or payload.get("error_type") or "Unknown error."
        return f"{step} | ERROR | {message}\n"
    if event_type == "run_finished":
        return (
            f"RUN FINISHED | {payload.get('steps_completed', '?')} turns | "
            f"CONTROL {payload.get('control_mode', 'unknown')}\n"
            f"{payload.get('stop_reason', 'Episode ended.')}\n"
        )
    if event_type == "run_finished_safety":
        confirmed = payload.get("status") == "pause_confirmed"
        state = "PAUSE CONFIRMED" if confirmed else "PAUSE UNVERIFIED"
        return (
            f"FINAL CONTROL | {state}\n"
            f"{payload.get('reason', 'No terminal safety result was recorded.')}\n"
        )
    return None


# Colour by what the operator needs to notice, not by event name: what the
# agent is trying to do, what worked, what refused it, and what stopped it.
EVENT_COLOURS: dict[str, str] = {
    "goal": "#7fd6ff",      # what it is trying to do
    "progress": "#9fe6a0",  # something worked
    "refused": "#ffcf6b",   # refused, but recoverable - it will try again
    "error": "#ff8f8f",     # failed
    "safety": "#ff6b6b",    # a brake fired
    "thinking": "#9aa4ad",  # waiting on the model
    "control": "#d5b3ff",   # ownership changed hands
    "plain": "#e8e8e8",
}

_EVENT_CATEGORIES: dict[str, str] = {
    "run_started": "goal",
    "plan_proposed": "goal",
    "plan_accepted": "goal",
    "decision": "goal",
    "plan_step_started": "thinking",
    "strategic_planner_call": "thinking",
    "option_progress": "thinking",
    "plan_step_succeeded": "progress",
    "plan_interrupt_staged": "control",
    "plan_step_interrupted": "control",
    "option_interrupted": "control",
    "plan_completed": "progress",
    "action_receipt": "progress",
    "plan_rejected": "refused",
    "plan_patch_rejected": "refused",
    "concurrent_planner_discarded": "refused",
    "plan_step_cancelled": "refused",
    "plan_aborted": "refused",
    "action_rejected": "refused",
    "planner_error": "error",
    "replan_stalled": "safety",
    "environment_error": "error",
    "safety_supervisor_preempted": "safety",
    "control_ownership_changed": "control",
    "agent_takeover_countdown": "control",
    "agent_takeover_cancelled": "control",
    "agent_takeover_ready": "control",
    "run_finished": "goal",
    "run_finished_safety": "control",
}


def event_category(record: dict[str, Any]) -> str:
    """Which colour band an event belongs to."""

    event_type = str(record.get("event_type", ""))
    category = _EVENT_CATEGORIES.get(event_type, "plain")
    # A failed action reads as an error even though receipts are usually progress.
    if event_type == "action_receipt":
        if _payload_status(record.get("payload") or {}) == "FAILED":
            return "error"
    if event_type == "run_finished_safety":
        payload = record.get("payload") or {}
        if payload.get("status") != "pause_confirmed":
            return "safety"
    return category


class LineTail:
    """Read whole new lines from a file another process is still writing."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._offset = 0

    def read(self) -> list[str]:
        if not self._path.exists():
            return []
        lines: list[str] = []
        with self._path.open("rb") as handle:
            handle.seek(self._offset)
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                self._offset += len(line)
                lines.append(line.decode("utf-8", errors="replace"))
        return lines


def format_launch_line(line: str) -> tuple[str, bool] | None:
    """Render one launch message, and whether the game's window now exists."""

    try:
        record = json.loads(line)
        text = f"STARTING | {float(record['elapsed_seconds']):.0f}s | {record['message']}"
        return text, record.get("game_window_ready") is True
    except (AttributeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def show_overlay(
    log_path: Path,
    *,
    launch_log_path: Path | None = None,
    title: str = "Kenshi Agent",
    opacity: float = 0.82,
    auto_close_seconds: float = 0.0,
    layout: OverlayLayout = "companion",
    owner_pid: int | None = None,
    window_title_contains: str = "Kenshi 1.0.",
) -> None:
    if not 0.25 <= opacity <= 1.0:
        raise ValueError("opacity must be between 0.25 and 1.0")
    if layout not in {"companion", "overlay"}:
        raise ValueError("layout must be 'companion' or 'overlay'")

    if sys.platform == "win32":
        import ctypes

        from ..control.win32 import enable_per_monitor_dpi_awareness

        enable_per_monitor_dpi_awareness(ctypes.WinDLL("user32", use_last_error=True))

    import tkinter as tk
    from tkinter import font as tkfont

    root = tk.Tk()
    if layout == "companion":
        root.withdraw()
    root.title(title)
    root.configure(bg="#101216")
    effective_overlay = layout == "overlay"
    root.attributes("-topmost", effective_overlay)
    root.attributes("-alpha", opacity if effective_overlay else 1.0)
    root.update_idletasks()
    if effective_overlay and not _exclude_from_capture(root.winfo_id()):
        root.destroy()
        raise RuntimeError(
            "Windows could not exclude the decision overlay from screenshots; "
            "the viewer was closed so it cannot contaminate model input."
        )
    def restore_anchor() -> None:
        return None

    if layout == "overlay":
        width = 620
        height = 520
        x = max(0, root.winfo_screenwidth() - width - 24)
        root.geometry(f"{width}x{height}+{x}+48")
    else:
        restore_anchor, used_overlay_fallback = _dock_beside_windows_terminal(
            root,
            window_title_contains=window_title_contains,
        )
        if used_overlay_fallback:
            effective_overlay = True
            root.attributes("-topmost", True)
            root.attributes("-alpha", opacity)
            root.deiconify()
            root.update_idletasks()
            if not _exclude_from_capture(root.winfo_id()):
                restore_anchor()
                root.destroy()
                raise RuntimeError(
                    "Windows could not exclude the decision overlay from screenshots; "
                    "the viewer was closed so it cannot contaminate model input."
                )
        else:
            # The companion is intentionally not topmost, but it must enter the
            # normal window stack above the terminal it just split. Without this
            # one-time lift Windows can resize Terminal while leaving the new Tk
            # window hidden behind it. Kenshi will still cover both when focused.
            root.deiconify()
            root.lift()

    def make_click_through() -> None:
        # Applied last, once the window is fully built, positioned and mapped.
        # Applying it before Tk finishes arranging the toplevel left the bit set on
        # a window Tk then re-framed, so the style read back correctly while the
        # overlay carried on swallowing clicks.
        root.update_idletasks()
        if not _make_click_through(root.winfo_id()):
            restore_anchor()
            root.destroy()
            raise RuntimeError(
                "Windows could not make the decision overlay click-through; the "
                "viewer was closed so it cannot swallow input meant for Kenshi."
            )

    def dock_beside_the_game() -> None:
        """Place the window again, now that Kenshi has one to sit beside.

        A launch opens this window before Kenshi exists, so its first position
        was chosen without knowing where the game would be.
        """

        nonlocal restore_anchor, effective_overlay
        if effective_overlay:
            return
        restore_anchor()
        restore_anchor, covers_game = _dock_beside_windows_terminal(
            root,
            window_title_contains=window_title_contains,
        )
        if not covers_game:
            root.lift()
            return
        effective_overlay = True
        root.attributes("-topmost", True)
        root.attributes("-alpha", opacity)
        root.update_idletasks()
        if not _exclude_from_capture(root.winfo_id()):
            restore_anchor()
            root.destroy()
            raise RuntimeError(
                "Windows could not exclude the decision overlay from screenshots; "
                "the viewer was closed so it cannot contaminate model input."
            )
        make_click_through()

    heading = tk.Label(
        root,
        text=(
            "KENSHI AGENT  |  LIVE DECISIONS"
            if effective_overlay
            else "KENSHI AGENT  |  COMPANION FEED"
        ),
        anchor="w",
        padx=14,
        pady=10,
        bg="#181c22",
        fg="#8bd5ca",
        font=tkfont.Font(family="Consolas", size=11, weight="bold"),
    )
    heading.pack(fill="x")

    text = tk.Text(
        root,
        wrap="word",
        padx=14,
        pady=12,
        borderwidth=0,
        highlightthickness=0,
        bg="#101216",
        fg="#e7e9ee",
        insertbackground="#e7e9ee",
        selectbackground="#334155",
        font=tkfont.Font(family="Consolas", size=10),
        state="disabled",
    )
    text.pack(fill="both", expand=True)

    log = LineTail(log_path)
    launch_log = LineTail(launch_log_path) if launch_log_path is not None else None
    close_scheduled = False
    feed_state = OverlayFeedState()
    progress_tag = "_coalesced_option_progress"

    for name, colour in EVENT_COLOURS.items():
        text.tag_configure(name, foreground=colour)

    def append(
        value: str,
        category: str = "plain",
        *,
        replaceable_progress: bool = False,
    ) -> None:
        text.configure(state="normal")
        text.tag_remove(progress_tag, "1.0", "end")
        tags = (category, progress_tag) if replaceable_progress else (category,)
        text.insert("end-1c", value + "\n", tags)
        line_count = int(text.index("end-1c").split(".")[0])
        if line_count > 240:
            text.delete("1.0", f"{line_count - 200}.0")
        text.see("end")
        text.configure(state="disabled")

    def replace_progress(value: str, category: str) -> None:
        text.configure(state="normal")
        ranges = text.tag_ranges(progress_tag)
        if len(ranges) == 2:
            start, end = str(ranges[0]), str(ranges[1])
            text.delete(start, end)
            text.insert(start, value + "\n", (category, progress_tag))
            text.see("end")
            text.configure(state="disabled")
            return
        text.configure(state="disabled")
        append(value, category, replaceable_progress=True)

    append(
        "Starting Kenshi for the agent..."
        if launch_log is not None
        else "Waiting for the agent run to begin...",
        "thinking",
    )

    def poll() -> None:
        nonlocal close_scheduled
        if owner_pid is not None and not owner_process_is_alive(owner_pid):
            root.destroy()
            return
        if launch_log is not None:
            for line in launch_log.read():
                stage = format_launch_line(line)
                if stage is None:
                    continue
                message, game_window_ready = stage
                append(message, "thinking")
                if game_window_ready:
                    dock_beside_the_game()
        for line in log.read():
            try:
                record = json.loads(line)
                record = feed_state.annotate_turn(record)
                rendered = format_event(record)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
            if rendered is not None:
                category = event_category(record)
                operation = feed_state.operation(record, rendered)
                if operation == "append":
                    append(
                        rendered,
                        category,
                        replaceable_progress=(
                            record.get("event_type") == "option_progress"
                        ),
                    )
                elif operation == "replace":
                    replace_progress(rendered, category)
            banner = ownership_banner(record)
            if banner is not None:
                banner_text, banner_colour = banner
                heading.configure(text=banner_text, bg=banner_colour)
            if (
                record.get("event_type") == "run_finished"
                and auto_close_seconds > 0
                and not close_scheduled
            ):
                close_scheduled = True
                root.after(int(auto_close_seconds * 1000), root.destroy)
        root.after(150, poll)

    if effective_overlay:
        make_click_through()

    root.after(50, poll)
    try:
        root.mainloop()
    finally:
        restore_anchor()



def _hwnd_int(handle: Any) -> int:
    """Normalize either a boxed ctypes HWND or an unboxed int/None return."""

    raw = handle.value if hasattr(handle, "value") else handle
    return int(raw or 0)


def _dock_beside_windows_terminal(
    root: Any,
    *,
    window_title_contains: str = "Kenshi 1.0.",
) -> tuple[Callable[[], None], bool]:
    """Dock beside Kenshi and Windows Terminal, restoring any split on exit."""

    fallback_width = 380
    fallback_height = max(520, root.winfo_screenheight() - 96)
    fallback_x = max(0, root.winfo_screenwidth() - fallback_width - 24)
    root.geometry(f"{fallback_width}x{fallback_height}+{fallback_x}+48")
    if sys.platform != "win32":
        return (lambda: None, False)

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class Rect(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class MonitorInfo(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("monitor", Rect),
            ("work", Rect),
            ("flags", wintypes.DWORD),
        ]

    terminal_windows: list[int] = []
    game_windows: list[int] = []
    enum_callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.EnumWindows.argtypes = [enum_callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(Rect)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [
        wintypes.HMONITOR,
        ctypes.POINTER(MonitorInfo),
    ]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    own_window: Any = wintypes.HWND(root.winfo_id())
    while parent := user32.GetParent(own_window):
        own_window = parent
    own_hwnd = _hwnd_int(own_window)
    title_needle = window_title_contains.strip()

    @enum_callback_type
    def collect_windows(window: Any, _: int) -> bool:
        win_hwnd = _hwnd_int(window)
        if not user32.IsWindowVisible(win_hwnd) or win_hwnd == own_hwnd:
            return True
        if user32.IsIconic(win_hwnd):
            return True
        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(win_hwnd, class_name, len(class_name))
        if class_name.value == "CASCADIA_HOSTING_WINDOW_CLASS":
            terminal_windows.append(win_hwnd)
            return True
        if title_needle:
            length = int(user32.GetWindowTextLengthW(win_hwnd))
            if length > 0:
                title_buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(win_hwnd, title_buf, length + 1)
                if title_needle in title_buf.value:
                    game_windows.append(win_hwnd)
        return True

    user32.EnumWindows(collect_windows, 0)
    if not terminal_windows and not game_windows:
        return (lambda: None, False)

    foreground = _hwnd_int(user32.GetForegroundWindow())
    terminal: int | None = None
    original: WindowRect | None = None
    monitor: Any = None
    if terminal_windows:
        terminal = foreground if foreground in terminal_windows else terminal_windows[0]
        rect = Rect()
        if not user32.GetWindowRect(terminal, ctypes.byref(rect)):
            return (lambda: None, False)
        original = WindowRect(rect.left, rect.top, rect.right, rect.bottom)
        monitor = user32.MonitorFromWindow(terminal, 2)
    else:
        monitor = user32.MonitorFromWindow(game_windows[0], 2)

    monitor_info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(monitor_info)):
        return (lambda: None, False)

    work = WindowRect(
        monitor_info.work.left,
        monitor_info.work.top,
        monitor_info.work.right,
        monitor_info.work.bottom,
    )
    game_rect: WindowRect | None = None
    for game_hwnd in game_windows:
        if user32.MonitorFromWindow(game_hwnd, 2) != monitor:
            continue
        g_rect = Rect()
        if user32.GetWindowRect(game_hwnd, ctypes.byref(g_rect)):
            candidate = WindowRect(g_rect.left, g_rect.top, g_rect.right, g_rect.bottom)
            if candidate.width > 0 and candidate.height > 0:
                game_rect = candidate
                break

    anchor = original if original is not None else work
    split = companion_layout(anchor, work, game_window=game_rect)
    was_maximized = bool(terminal is not None and user32.IsZoomed(terminal))
    swp_no_zorder = 0x0004
    swp_no_activate = 0x0010
    if terminal is not None and split.resized_anchor is not None:
        if was_maximized:
            user32.ShowWindow(terminal, 9)
        resized = split.resized_anchor
        user32.SetWindowPos(
            terminal,
            0,
            resized.left,
            resized.top,
            resized.width,
            resized.height,
            swp_no_zorder | swp_no_activate,
        )

    viewer = split.viewer
    # Tk interprets negative geometry coordinates as offsets from the right or
    # bottom edge, which places a left-monitor companion on the right monitor.
    # Size through Tk, then place the actual top-level HWND in absolute virtual-
    # desktop coordinates so negative X means the left display as intended.
    root.geometry(f"{viewer.width}x{viewer.height}+0+0")
    root.update_idletasks()
    root.deiconify()
    root.update_idletasks()
    companion_window: Any = wintypes.HWND(root.winfo_id())
    while parent := user32.GetParent(companion_window):
        companion_window = parent
    swp_show_window = 0x0040
    user32.SetWindowPos(
        _hwnd_int(companion_window),
        0,
        viewer.left,
        viewer.top,
        viewer.width,
        viewer.height,
        swp_no_zorder | swp_no_activate | swp_show_window,
    )

    restored = False

    def restore() -> None:
        nonlocal restored
        if (
            restored
            or terminal is None
            or original is None
            or split.resized_anchor is None
        ):
            return
        restored = True
        if was_maximized:
            user32.ShowWindow(terminal, 3)
            return
        user32.SetWindowPos(
            terminal,
            0,
            original.left,
            original.top,
            original.width,
            original.height,
            swp_no_zorder | swp_no_activate,
        )

    return (restore, split.requires_overlay_fallback)


def _make_click_through(window_id: int) -> bool:
    """Stop the overlay from ever receiving a mouse event.

    It is topmost and sits over the top-right of the screen, which on the trade
    screen is where Kenshi draws the shop's item grid. A layered window still
    swallows input in its own rectangle unless it is marked transparent, so
    every hover and click the agent aimed at a cell under the overlay went to
    the viewer instead. The pointer still renders over the item, which is what
    made it look like Kenshi was ignoring a perfectly good hover.
    """
    if sys.platform != "win32":
        return True

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND

    # GetWindowLongPtrW only exists on 64-bit; the 32-bit name is the fallback.
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t

    window = wintypes.HWND(window_id)
    while parent := user32.GetParent(window):
        window = parent

    gwl_exstyle = -20
    ws_ex_layered = 0x00080000
    ws_ex_transparent = 0x00000020
    ws_ex_noactivate = 0x08000000

    ctypes.set_last_error(0)
    style = get_long(window, gwl_exstyle)
    # 0 is a legitimate style, so it is only a failure if the call said so.
    if style == 0 and ctypes.get_last_error():
        return False
    wanted = style | ws_ex_layered | ws_ex_transparent | ws_ex_noactivate
    ctypes.set_last_error(0)
    if not set_long(window, gwl_exstyle, wanted) and ctypes.get_last_error():
        return False

    # Setting the bit is not enough: Windows caches the frame and keeps
    # hit-testing the window until it is told the frame changed. Without this
    # the style reads back correctly and the overlay still eats every click,
    # which is exactly how this looked the first time it was "fixed".
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    swp_nomove = 0x0002
    swp_nosize = 0x0001
    swp_nozorder = 0x0004
    swp_noactivate = 0x0010
    swp_framechanged = 0x0020
    user32.SetWindowPos(
        window,
        wintypes.HWND(0),
        0,
        0,
        0,
        0,
        swp_nomove | swp_nosize | swp_nozorder | swp_noactivate | swp_framechanged,
    )
    return bool(get_long(window, gwl_exstyle) & ws_ex_transparent)


def _exclude_from_capture(window_id: int) -> bool:
    if sys.platform != "win32":
        return True

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL

    window = wintypes.HWND(window_id)
    while parent := user32.GetParent(window):
        window = parent
    wda_exclude_from_capture = 0x00000011
    return bool(user32.SetWindowDisplayAffinity(window, wda_exclude_from_capture))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kenshi_agent.tooling.overlay")
    parser.add_argument("--log", required=True)
    parser.add_argument(
        "--launch-log",
        help="Progress of the launch this window was opened for.",
    )
    parser.add_argument("--title", default="Kenshi Agent")
    parser.add_argument("--opacity", type=float, default=0.82)
    parser.add_argument("--auto-close-seconds", type=float, default=0.0)
    parser.add_argument("--owner-pid", type=int)
    parser.add_argument("--layout", choices=["companion", "overlay"], default="companion")
    parser.add_argument(
        "--window-title-contains",
        default="Kenshi 1.0.",
        help="Substring matching the Kenshi game window on single-display setups.",
    )
    args = parser.parse_args(argv)
    show_overlay(
        Path(args.log).expanduser().resolve(),
        launch_log_path=(
            Path(args.launch_log).expanduser().resolve() if args.launch_log else None
        ),
        title=args.title,
        opacity=args.opacity,
        auto_close_seconds=args.auto_close_seconds,
        layout=args.layout,
        owner_pid=args.owner_pid,
        window_title_contains=args.window_title_contains,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
