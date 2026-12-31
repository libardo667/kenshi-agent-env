from __future__ import annotations

import argparse
import asyncio
import csv
import ctypes
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import (
    AbstractContextManager,
    contextmanager,
    nullcontext,
    suppress,
)
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ..application import main as application_main
from ..config import AppConfig, ControlsConfig, load_config
from ..control.base import InputController, WindowRect
from ..control.calibration import validate_expected_client_size
from ..control.capture import WindowCapture
from ..control.win32 import Win32InputController
from ..core.observation import Observation
from ..core.operation import (
    ControlMode,
    KeyAction,
)
from ..core.scenario import MANAGED_SAVE_NAME, ScenarioFixtureManifest
from ..core.telemetry import (
    TITLE_SCREEN_NATIVE_COMMANDS,
    ClockSnapshot,
    NativeCommandStatus,
    NativeWireCommand,
    ScenarioIdentity,
    TelemetrySnapshot,
)
from ..core.transport import NativeCommandRequest, new_command_id
from ..core.world import WorldStateRevision
from ..display_lease import (
    DisplayLeaseError,
    DisplayTopologyController,
    external_display_lease,
)
from ..native_commands import write_native_command_request_atomic
from ..scenario_validation import (
    ScenarioFixtureError,
    attest_loaded_scenario,
    validate_current_scenario,
)
from ..telemetry import ClockRead, TelemetryRead, TelemetryReader, TelemetryReadError
from ..terminal_state import crash_window_title, startup_failure_title
from .affordance_watch import (
    AffordanceMenu,
    current_menu,
    menu_payload,
    observation_from_snapshot,
    render_discovery,
    render_menu,
)
from .authored_starts import (
    AuthoredGameStart,
    install_authored_starts,
    load_authored_starts_bundle,
    resolve_authored_game_start,
    verify_authored_game_start_snapshot,
    verify_installed_authored_starts,
)
from .dev_cli import LIVE_CONFIG
from .dev_cli import build_parser as build_dev_parser
from .dev_tui import run_from_dev_args
from .gpu_events import (
    GpuTdrDetected,
    GpuTdrEvent,
    GpuTdrMonitor,
    query_windows_gpu_tdr_events,
)
from .graphics_profile import (
    GraphicsMismatch,
    GraphicsProfile,
    apply_graphics_profile,
    load_graphics_profile,
    verify_graphics_profile,
)
from .scenario_fixtures import (
    capture_scenario_fixture,
    current_attestation_path,
    load_scenario_attestation,
    load_scenario_fixture,
    load_verified_scenario_attestation,
    restore_scenario_fixture,
    verify_staged_scenario,
    write_scenario_attestation,
)


def agent_main(argv: list[str]) -> int:
    """Enter the same application root as the public console adapter."""

    return application_main(
        argv,
        scenario_proof_loader=load_verified_scenario_attestation,
    )


class LaunchFailed(RuntimeError):
    pass


class LowPhysicalMemory(LaunchFailed):
    def __init__(self, available_mib: int, threshold_mib: int) -> None:
        self.available_mib = available_mib
        self.threshold_mib = threshold_mib
        super().__init__(
            f"Only {available_mib} MiB physical memory is available; this configuration "
            f"requires at least {threshold_mib} MiB before launch."
        )


def _config_path(args: argparse.Namespace) -> str | Path:
    if getattr(args, "config", None) is not None:
        return str(args.config)
    return Path(__file__).resolve().parents[3] / LIVE_CONFIG


def _windows_runtime() -> bool:
    return os.name == "nt"


def _validate_safe_close_snapshot(
    payload: object,
    *,
    max_age_seconds: float,
    now: datetime | None = None,
) -> Literal["loaded_paused", "title"]:
    """Require current controller-idle evidence before closing the game window."""

    if not isinstance(payload, dict):
        raise LaunchFailed("Safe close requires a telemetry JSON object.")
    captured_raw = payload.get("captured_at")
    if not isinstance(captured_raw, str):
        raise LaunchFailed("Safe close requires a telemetry captured_at timestamp.")
    try:
        captured_at = datetime.fromisoformat(
            captured_raw.replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise LaunchFailed(
            "Safe close requires a valid telemetry captured_at timestamp."
        ) from exc
    if captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=UTC)
    observed_at = now or datetime.now(UTC)
    age_seconds = (observed_at - captured_at).total_seconds()
    if age_seconds < -1.0 or age_seconds > max_age_seconds:
        raise LaunchFailed(
            f"Safe close requires telemetry no older than {max_age_seconds:g}s; "
            f"the snapshot age is {age_seconds:.3f}s."
        )

    game = payload.get("game")
    ui = payload.get("ui")
    controller_commands = payload.get("controller_commands")
    if not isinstance(game, dict) or not isinstance(ui, dict):
        raise LaunchFailed("Safe close requires game and UI telemetry.")
    if not isinstance(controller_commands, dict):
        raise LaunchFailed("Safe close requires native-control telemetry.")
    commands = controller_commands.get("commands")
    if not isinstance(commands, list):
        raise LaunchFailed("Safe close requires plural controller-command telemetry.")
    if any(
        isinstance(command, dict) and command.get("status") == "accepted"
        for command in commands
    ):
        raise LaunchFailed("Safe close refuses while a native command is active.")
    if game.get("loaded") is True and game.get("paused") is True:
        if ui.get("modal_open") is not False or ui.get("dialogue_open") is not False:
            raise LaunchFailed(
                "Safe close refuses a loaded world while a modal or dialogue is open."
            )
        return "loaded_paused"
    if (
        game.get("loaded") is False
        and ui.get("active_screen") == "title"
        and ui.get("modal_open") in (None, True, False)
        and ui.get("dialogue_open") in (None, False)
    ):
        return "title"
    raise LaunchFailed(
        "Safe close requires a fresh loaded paused world or the title screen."
    )


def _controller(
    config: AppConfig,
    *,
    window_title: str | None = None,
) -> Win32InputController:
    return Win32InputController(
        window_title or config.capture.window_title_contains,
        whole_title=window_title is not None,
        focus_before_input=config.controls.focus_before_input,
        post_input_delay_seconds=config.controls.post_input_delay_seconds,
        polite_input_enabled=True,
        idle_seconds_before_input=0.0,
        max_wait_for_input_turn_seconds=1.0,
        restore_foreground_after_input=True,
        restore_cursor_after_input=True,
        alt_tab_after_input=False,
        pointer_mode=config.controls.pointer_mode,
        relative_pointer_max_step_pixels=config.controls.relative_pointer_max_step_pixels,
        relative_pointer_tolerance_pixels=config.controls.relative_pointer_tolerance_pixels,
        relative_pointer_settle_seconds=config.controls.relative_pointer_settle_seconds,
        relative_pointer_max_attempts=config.controls.relative_pointer_max_attempts,
        relative_pointer_warp_enabled=config.controls.relative_pointer_warp_enabled,
        relative_pointer_warp_threshold_pixels=(
            config.controls.relative_pointer_warp_threshold_pixels
        ),
        relative_pointer_warp_offset_pixels=(
            config.controls.relative_pointer_warp_offset_pixels
        ),
    )


async def _wait_until(
    predicate: Callable[[], bool],
    timeout: float,
    description: str,
    *,
    controller: InputController,
    health_check: Callable[[], None] | None = None,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health_check is not None:
            health_check()
        try:
            title = startup_failure_title(controller)
        except (OSError, RuntimeError, ValueError):
            title = None
        if title is not None:
            raise LaunchFailed(
                f"Kenshi startup stopped because the terminal window {title!r} appeared."
            )
        try:
            if predicate():
                return
        except LaunchFailed:
            raise
        except (OSError, RuntimeError, ValueError):
            pass
        await asyncio.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {description}.")


def _plugin_ready(status_path: Path, launched_at: datetime) -> bool:
    payload = json.loads(status_path.read_text(encoding="utf-8"))
    captured = datetime.fromisoformat(payload["captured_at"].replace("Z", "+00:00"))
    if captured < launched_at:
        return False
    state = payload.get("state")
    if state == "error":
        message = payload.get("message", "unknown native plug-in error")
        raise LaunchFailed(f"Telemetry plug-in startup failed: {message}")
    return bool(state == "ready")


def _game_executable() -> Path:
    """The installed game executable, never a shortcut or UI wrapper."""

    override = os.environ.get("KENSHI_AGENT_EXECUTABLE")
    if override:
        candidate = Path(override)
    else:
        program_files_x86 = os.environ.get("ProgramFiles(x86)")
        if not program_files_x86:
            raise FileNotFoundError(
                "Windows ProgramFiles(x86) is unavailable; set "
                "KENSHI_AGENT_EXECUTABLE to the exact Kenshi_x64.exe path."
            )
        candidate = (
            Path(program_files_x86)
            / "Steam"
            / "steamapps"
            / "common"
            / "Kenshi"
            / "kenshi_x64.exe"
        )
    if candidate.suffix.casefold() != ".exe" or not candidate.is_file():
        raise FileNotFoundError(
            "The native Kenshi executable was not found at "
            f"{candidate}. Set KENSHI_AGENT_EXECUTABLE to the exact .exe path."
        )
    return candidate


def _re_kenshi_settings_path() -> Path:
    override = os.environ.get("KENSHI_AGENT_RE_KENSHI_SETTINGS")
    candidates = [Path(override)] if override else []
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    if program_files_x86:
        candidates.append(
            Path(program_files_x86)
            / "Steam"
            / "steamapps"
            / "common"
            / "Kenshi"
            / "RE_Kenshi.ini"
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "RE_Kenshi.ini was not found. Set KENSHI_AGENT_RE_KENSHI_SETTINGS "
        "to its full path."
    )


def _kenshi_settings_path() -> Path:
    override = os.environ.get("KENSHI_AGENT_SETTINGS")
    candidates = [Path(override)] if override else []
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    if program_files_x86:
        candidates.append(
            Path(program_files_x86)
            / "Steam"
            / "steamapps"
            / "common"
            / "Kenshi"
            / "settings.cfg"
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Kenshi settings.cfg was not found. Set KENSHI_AGENT_SETTINGS "
        "to its full path."
    )


def _kenshi_renderer_path() -> Path:
    override = os.environ.get("KENSHI_AGENT_RENDERER_SETTINGS")
    candidates = [Path(override)] if override else []
    try:
        candidates.append(_kenshi_settings_path().with_name("kenshi.cfg"))
    except FileNotFoundError:
        pass
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Kenshi kenshi.cfg was not found. Set KENSHI_AGENT_RENDERER_SETTINGS "
        "to its full path."
    )


def _local_app_data() -> Path:
    value = os.environ.get("LOCALAPPDATA")
    if not value:
        raise FileNotFoundError("Windows LOCALAPPDATA is unavailable.")
    return Path(value)


def _kenshi_save_root() -> Path:
    override = os.environ.get("KENSHI_AGENT_SAVE_ROOT")
    return Path(override) if override else _local_app_data() / "kenshi" / "save"


def _kenshi_root() -> Path:
    override = os.environ.get("KENSHI_AGENT_KENSHI_ROOT")
    return Path(override) if override else _kenshi_settings_path().parent


def _scenario_store() -> Path:
    override = os.environ.get("KENSHI_AGENT_SCENARIO_STORE")
    return (
        Path(override)
        if override
        else _local_app_data() / "KenshiAgent" / "scenarios"
    )


def _named_save(root: Path, name: str) -> Path:
    if (
        not name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}", name)
    ):
        raise ScenarioFixtureError(
            "Save names must be one plain Windows directory name."
        )
    return root / name


def _steam_connection_log_path() -> Path:
    override = os.environ.get("KENSHI_AGENT_STEAM_CONNECTION_LOG")
    candidates = [Path(override)] if override else []
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    if program_files_x86:
        candidates.append(
            Path(program_files_x86) / "Steam" / "logs" / "connection_log.txt"
        )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Steam connection_log.txt was not found. Set "
        "KENSHI_AGENT_STEAM_CONNECTION_LOG to its full path."
    )


def _steam_connection_state(path: Path) -> str | None:
    state: str | None = None
    state_pattern = re.compile(r"^\[[^\]]+\] \[([^,\]]+)")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = state_pattern.match(line)
        if match is not None:
            state = match.group(1).strip()
    return state


def _running_process_names() -> set[str]:
    result = subprocess.run(
        ["tasklist.exe", "/FO", "CSV", "/NH"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10.0,
    )
    names: set[str] = set()
    for row in csv.reader(result.stdout.splitlines()):
        if row and row[0].casefold().endswith(".exe"):
            names.add(row[0].casefold())
    return names


def _available_physical_memory_mib() -> int:
    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_physical", ctypes.c_ulonglong),
            ("available_physical", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("available_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("available_virtual", ctypes.c_ulonglong),
            ("available_extended_virtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.length = ctypes.sizeof(status)
    kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - Windows-only
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise getattr(ctypes, "WinError")()  # noqa: B009 - Windows-only
    return int(status.available_physical // (1024 * 1024))


def _recover_low_launch_memory(
    *,
    threshold_mib: int,
    distribution: str,
    available_memory_mib: Callable[[], int] = _available_physical_memory_mib,
    run_command: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    settle_timeout_seconds: float = 45.0,
    poll_seconds: float = 1.0,
) -> tuple[int, int]:
    """Drop this WSL VM's file cache once, then verify Windows page reporting."""

    before = available_memory_mib()
    if before >= threshold_mib:
        return before, before
    if not re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", distribution):
        raise LaunchFailed(
            "Low-memory recovery received an invalid WSL distribution name; "
            "no root command was attempted."
        )
    command = [
        "wsl.exe",
        "--distribution",
        distribution,
        "--user",
        "root",
        "--exec",
        "sh",
        "-c",
        "sync; echo 3 > /proc/sys/vm/drop_caches",
    ]
    try:
        result = run_command(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchFailed(
            "WSL cache reclaim could not run; no launch input was sent: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.strip()
        if len(detail) > 500:
            detail = detail[:497] + "..."
        raise LaunchFailed(
            "WSL cache reclaim failed"
            + (f": {detail}" if detail else ".")
            + " No launch input was sent."
        )

    deadline = monotonic() + settle_timeout_seconds
    after = available_memory_mib()
    while after < threshold_mib:
        remaining = deadline - monotonic()
        if remaining <= 0.0:
            break
        sleep(min(poll_seconds, remaining))
        after = available_memory_mib()
    if after < threshold_mib:
        raise LaunchFailed(
            "WSL cache reclaim completed, but Windows available physical memory "
            f"only changed from {before} MiB to {after} MiB; the live configuration still "
            f"requires {threshold_mib} MiB before launch. No launch input was sent."
        )
    return before, after


def _configured_graphics_profile(config: AppConfig) -> GraphicsProfile:
    path = config.launch.graphics_profile_file
    if path is None:
        raise LaunchFailed("No launch.graphics_profile_file is configured.")
    return load_graphics_profile(path)


def _format_graphics_mismatches(
    mismatches: tuple[GraphicsMismatch, ...],
) -> str:
    details: list[str] = []
    for mismatch in mismatches:
        actual_text = "<missing>" if mismatch.actual is None else repr(mismatch.actual)
        details.append(
            f"{mismatch.document}:{mismatch.key} expected "
            f"{mismatch.expected!r}, found {actual_text}"
        )
    return "; ".join(details)


def _validate_launch_preconditions(
    config: AppConfig,
    *,
    process_names: set[str] | None = None,
    terminal_window_title: str | None = None,
    available_physical_memory_mib: int | None = None,
    settings_path: Path | None = None,
    renderer_path: Path | None = None,
    steam_connection_log_path: Path | None = None,
    resume_launcher: bool = False,
    allow_existing_client: bool = False,
) -> None:
    if terminal_window_title is not None:
        raise LaunchFailed(
            f"Kenshi is in terminal state {terminal_window_title!r}. Run './dev recover' "
            "to archive evidence, or './dev recover --dismiss-crash' to archive it "
            "before closing the unsent report."
        )
    names = process_names if process_names is not None else _running_process_names()
    if (
        "kenshi_x64.exe" in names
        and not resume_launcher
        and not allow_existing_client
    ):
        raise LaunchFailed("Kenshi is already running; refusing to start a second client.")
    if "kenshi_x64.exe" not in names and resume_launcher:
        raise LaunchFailed(
            "No existing Kenshi launcher process is available to resume."
        )

    if config.launch.require_steam_logged_on:
        if "steam.exe" not in names:
            raise LaunchFailed("Steam is not running; no launch input was sent.")
        connection_log = steam_connection_log_path or _steam_connection_log_path()
        state = _steam_connection_state(connection_log)
        if state != "Logged On":
            raise LaunchFailed(
                "Steam is running but its latest connection state is "
                f"{state!r}, not 'Logged On'; no launch input was sent."
            )

    threshold = config.launch.min_free_physical_memory_mib
    if threshold:
        available = (
            available_physical_memory_mib
            if available_physical_memory_mib is not None
            else _available_physical_memory_mib()
        )
        if available < threshold:
            raise LowPhysicalMemory(available, threshold)

    if config.launch.require_graphics_profile:
        profile = _configured_graphics_profile(config)
        installed = settings_path or _kenshi_settings_path()
        installed_renderer = renderer_path or _kenshi_renderer_path()
        verification = verify_graphics_profile(
            installed,
            profile,
            renderer_path=installed_renderer,
        )
        if not verification.matches:
            details = _format_graphics_mismatches(verification.mismatches)
            raise LaunchFailed(
                f"Graphics profile {profile.profile_id!r} is not installed exactly: "
                f"{details}. Run './dev setup graphics' while Kenshi is stopped."
            )


def _validate_resumable_launcher_rect(rect: WindowRect) -> None:
    if rect.width <= 0 or rect.height <= 0:
        raise LaunchFailed(
            "--resume-launcher requires one measurable native Kenshi window."
        )


def _disable_re_kenshi_startup_panel(path: Path) -> bool:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("RE_Kenshi.ini must contain a JSON object.")
    if payload.get("OpenSettingOnStart") is False:
        return False
    if "OpenSettingOnStart" not in payload:
        raise ValueError("RE_Kenshi.ini has no OpenSettingOnStart setting.")

    backup = path.with_name(path.name + ".kenshi-agent.bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    temporary = path.with_name(path.name + ".kenshi-agent.tmp")
    temporary.write_text(
        json.dumps(payload | {"OpenSettingOnStart": False}, indent=4) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    return True


def _telemetry_read(config: AppConfig) -> TelemetryReader:
    return TelemetryReader(
        config.telemetry.file,
        max_age_seconds=config.telemetry.max_age_seconds,
        retries=config.telemetry.read_retries,
        retry_delay_seconds=config.telemetry.retry_delay_seconds,
        require_protocol_major=config.telemetry.require_protocol_major,
    )


def _native_request_path(config: AppConfig) -> Path:
    return config.telemetry.file.parent / "native_command.request.json"


def _native_startup_evidence_path(config: AppConfig) -> Path:
    return config.telemetry.file.parent / "native_startup_transition.latest.json"


def _native_request_for_snapshot(
    snapshot: TelemetrySnapshot | ClockSnapshot,
    *,
    command: NativeWireCommand,
    save_name: str = "",
    game_start_id: str = "",
    paused: bool = False,
) -> NativeCommandRequest:
    if snapshot.identity_session_id is None:
        raise LaunchFailed(
            f"Native {command} requires an authoritative session identity."
        )
    return NativeCommandRequest(
        schema_version="1.6",
        command_id=new_command_id(),
        command=command,
        control_mode=ControlMode.NATIVE_ASSISTED,
        identity_session_id=snapshot.identity_session_id,
        based_on_revision=WorldStateRevision(
            telemetry_sequence=snapshot.sequence,
            capability_epoch=0,
        ),
        selected_character_ids=list(snapshot.selected_character_ids),
        save_name=save_name,
        game_start_id=game_start_id,
        paused=paused,
    )


# The mod looks for a request every frame and publishes telemetry twice a second,
# so by the next few title readings an answer is there or is not coming.
_UNANSWERED_TITLE_READINGS = 20


# Long enough for a world still being filled in to settle, short enough that
# nobody is hurt in one the launcher cannot read.
_UNREADABLE_WORLD_SECONDS = 3.0
_ABANDONED_WORLD_SECONDS = 10.0
# A world that was asked for took about 35 seconds to load on the laptop. This is
# not the launch's own timeout: giving up early is what brought the launch here.
_ABANDONED_LOAD_SECONDS = 120.0
# Kenshi cannot be loading a world before it has shown its title screen, so this
# only has to outlast a report caught half-written.
_UNSTARTED_GAME_SECONDS = 2.0
_PROCESS_CHECK_SECONDS = 2.0


@dataclass(slots=True)
class _WorldLoad:
    """How far a launch got in asking the title screen for a world."""

    # Whoever sits at the game can load a world from here too, asked or not.
    title_seen: bool = False
    request: NativeCommandRequest | None = None
    title_identity: str | None = None
    title_sequence: int = 0

    def is_unanswered(self, snapshot: TelemetrySnapshot | ClockSnapshot) -> bool:
        """Whether Kenshi has sat at its title screen too long to have heard."""

        return (
            self.request is not None
            and snapshot.controller_commands.command_for(self.request.command_id) is None
            and snapshot.identity_session_id == self.title_identity
            and snapshot.sequence - self.title_sequence >= _UNANSWERED_TITLE_READINGS
        )

    def is_not_coming(self, snapshot: TelemetrySnapshot | ClockSnapshot) -> bool:
        if self.request is None:
            return True
        answer = snapshot.controller_commands.command_for(self.request.command_id)
        return self.is_unanswered(snapshot) or (
            answer is not None and answer.status is NativeCommandStatus.REJECTED
        )


def _another_world_is_loaded(
    reader: TelemetryReader,
    previous_identity: str | None,
) -> bool:
    try:
        clock = reader.read_clock()
    except TelemetryReadError:
        return False
    return (
        not clock.stale
        and clock.snapshot.game.loaded
        and clock.snapshot.identity_session_id != previous_identity
    )


def _raise_if_native_rejected(
    snapshot: TelemetrySnapshot,
    request: NativeCommandRequest,
) -> bool:
    acknowledgement = snapshot.controller_commands.command_for(request.command_id)
    if acknowledgement is None:
        return False
    if acknowledgement.status is NativeCommandStatus.REJECTED:
        raise LaunchFailed(
            f"Native {request.command} was rejected: {acknowledgement.reason}."
        )
    return True


async def _dispatch_native_startup_command(
    config: AppConfig,
    reader: TelemetryReader,
    controller: InputController,
    *,
    command: NativeWireCommand,
    timeout: float,
    save_name: str = "",
    game_start_id: str = "",
    health_check: Callable[[], None] | None = None,
    load: _WorldLoad | None = None,
) -> TelemetrySnapshot:
    """Issue one exact title transition without acquiring desktop input.

    `load` is filled in just before the request is written, so that a caller
    knows a world may be on its way however this ends.
    """

    if command not in TITLE_SCREEN_NATIVE_COMMANDS:
        raise ValueError(f"{command!r} is not a native title-screen command.")
    capability = f"control.{command}"
    load = load if load is not None else _WorldLoad()
    readiness_deadline = time.monotonic() + timeout
    while True:
        if health_check is not None:
            health_check()
        terminal_title = crash_window_title(controller)
        if terminal_title is not None:
            raise LaunchFailed(
                f"Native {command} failed because {terminal_title!r} appeared."
            )
        try:
            initial = reader.read()
        except TelemetryReadError:
            initial = None
        if initial is not None and not initial.stale:
            candidate = initial.snapshot
            load.title_seen = load.title_seen or not candidate.game.loaded
            if (
                not candidate.game.loaded
                and candidate.ui.active_screen == "title"
                and capability in candidate.capabilities
                and candidate.controller_commands.available
            ):
                snapshot = candidate
                break
        if time.monotonic() >= readiness_deadline:
            raise TimeoutError(
                f"Timed out waiting for fresh native {command} title authority; "
                "no startup request was written."
            )
        await asyncio.sleep(0.1)
    request = _native_request_for_snapshot(
        snapshot,
        command=command,
        save_name=save_name,
        game_start_id=game_start_id,
    )
    # A title screen has no recipient selection. Enforce that truth at the
    # launcher boundary even if a malformed producer ever publishes one.
    if request.selected_character_ids:
        raise LaunchFailed(
            "Title telemetry unexpectedly named selected characters; no startup "
            "request was written."
        )
    title_identity = snapshot.identity_session_id
    load.request = request
    load.title_identity = title_identity
    load.title_sequence = snapshot.sequence
    write_native_command_request_atomic(_native_request_path(config), request)

    unreadable_since: float | None = None
    unreadable: TelemetryReadError | None = None
    saw_acceptance = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health_check is not None:
            health_check()
        terminal_title = crash_window_title(controller)
        if terminal_title is not None:
            raise LaunchFailed(
                f"Native {command} failed because {terminal_title!r} appeared."
            )
        try:
            current = reader.read()
        except TelemetryReadError as exc:
            if unreadable_since is None:
                if _another_world_is_loaded(reader, title_identity):
                    unreadable_since = time.monotonic()
                    unreadable = exc
            elif time.monotonic() - unreadable_since >= _UNREADABLE_WORLD_SECONDS:
                break
            await asyncio.sleep(0.1)
            continue
        unreadable_since = None
        unreadable = None
        if current.stale:
            await asyncio.sleep(0.1)
            continue
        current_snapshot = current.snapshot
        saw_acceptance = (
            _raise_if_native_rejected(current_snapshot, request) or saw_acceptance
        )
        if not saw_acceptance and load.is_unanswered(current_snapshot):
            raise LaunchFailed(
                f"Kenshi is still at its title screen and the mod never answered "
                f"{command}, so the world was not loaded."
            )
        if (
            current_snapshot.game.loaded
            and bool(current_snapshot.roster)
            and current_snapshot.identity_session_id != title_identity
        ):
            acknowledgement = current_snapshot.controller_commands.command_for(
                request.command_id
            )
            if acknowledgement is None:
                raise LaunchFailed(
                    f"Native {command} loaded a new world session without "
                    "publishing its cross-session acknowledgement."
                )
            _write_json_atomic(
                _native_startup_evidence_path(config),
                {
                    "schema_version": 1,
                    "captured_at": datetime.now(UTC).isoformat(),
                    "request": request.model_dump(mode="json"),
                    "acknowledgement": acknowledgement.model_dump(mode="json"),
                    "title_snapshot": snapshot.model_dump(mode="json"),
                    "loaded_snapshot": current_snapshot.model_dump(mode="json"),
                },
            )
            return current_snapshot
        await asyncio.sleep(0.1)
    if unreadable is not None:
        raise LaunchFailed(f"The world loaded, but its state is unreadable: {unreadable}")
    acceptance = " after native acceptance" if saw_acceptance else ""
    raise TimeoutError(
        f"Timed out waiting for {command} to produce a loaded player squad"
        f"{acceptance}."
    )


async def _load_world_paused(
    config: AppConfig,
    reader: TelemetryReader,
    controller: InputController,
    *,
    command: NativeWireCommand,
    timeout: float,
    save_name: str = "",
    game_start_id: str = "",
    health_check: Callable[[], None] | None = None,
    process_names: Callable[[], set[str]] | None = None,
) -> None:
    """Load a world from the title screen and hand it over paused.

    However this ends early, Ctrl+C included, nobody will be watching the world
    it may have loaded, so that world must not be left running.
    """

    load = _WorldLoad()
    try:
        await _dispatch_native_startup_command(
            config,
            reader,
            controller,
            command=command,
            save_name=save_name,
            game_start_id=game_start_id,
            timeout=timeout,
            health_check=health_check,
            load=load,
        )
        await _ensure_native_launch_pause(
            config, reader, controller, timeout=timeout, health_check=health_check
        )
        await _confirm_ready_to_play(
            reader, controller, timeout=timeout, health_check=health_check
        )
    except (Exception, asyncio.CancelledError):
        # Said here, because not every caller that ends this way prints an error.
        print(
            "The launch is ending early. Making sure it leaves no world running, "
            "which can take until Kenshi has finished loading.",
            file=sys.stderr,
            flush=True,
        )
        outcome = await _pause_abandoned_world(
            config,
            reader,
            controller,
            load=load,
            process_names=process_names or _running_process_names,
        )
        print(outcome, file=sys.stderr, flush=True)
        raise


async def _pause_abandoned_world(
    config: AppConfig,
    reader: TelemetryReader,
    controller: InputController,
    *,
    load: _WorldLoad,
    process_names: Callable[[], set[str]],
) -> str:
    """Pause any world there is or may soon be, and say what became of it.

    Kenshi stops reporting while it loads, and its last report still says that it
    is at the title screen. So once a world has been asked for, only an answer
    that it is not coming means there is none. Without a request there can still
    be one, because somebody at the game may have clicked Continue.
    """

    deadline = time.monotonic() + (
        _ABANDONED_LOAD_SECONDS if load.title_seen else _UNSTARTED_GAME_SECONDS
    )
    appeared = False
    at_title = False
    problem = "the mod reported nothing fresh"
    next_process_check = 0.0
    while time.monotonic() < deadline:
        try:
            clock = reader.read_clock()
            at_title = not clock.stale and not clock.snapshot.game.loaded
            if clock.stale:
                if time.monotonic() >= next_process_check:
                    next_process_check = time.monotonic() + _PROCESS_CHECK_SECONDS
                    if "kenshi_x64.exe" not in process_names():
                        return "Kenshi has closed, so no world is running."
            elif clock.snapshot.game.loaded:
                if not appeared:
                    appeared = True
                    deadline = time.monotonic() + _ABANDONED_WORLD_SECONDS
                await _ensure_native_launch_pause(
                    config, reader, controller, timeout=_ABANDONED_WORLD_SECONDS
                )
                return "The loaded world is paused."
            elif load.is_not_coming(clock.snapshot):
                return "This launch loaded no world."
        except Exception as exc:
            # Whatever went wrong, the world is still to be paused.
            problem = str(exc) or type(exc).__name__
        await asyncio.sleep(0.1)
    if not appeared and not load.title_seen:
        return "This launch loaded no world: it never saw Kenshi's title screen."
    if not appeared and at_title:
        return (
            f"Kenshi was still at its title screen {_ABANDONED_LOAD_SECONDS:g} seconds "
            "later. Should a world appear after all, it will be running, so pause it "
            "there."
        )
    if not appeared:
        return (
            f"Kenshi was still loading after {_ABANDONED_LOAD_SECONDS:g} more seconds. "
            "Its world will be running when it appears, so pause it there."
        )
    return f"Kenshi could not be paused, so its world may be running: {problem}"


async def _ensure_native_launch_pause(
    config: AppConfig,
    reader: TelemetryReader,
    controller: InputController,
    *,
    timeout: float,
    health_check: Callable[[], None] | None = None,
) -> None:
    """Pause a freshly loaded world through the native request watcher."""

    await _dispatch_native_loaded_cleanup(
        config,
        reader,
        controller,
        command="pause",
        timeout=timeout,
        health_check=health_check,
    )


def _blocking_interface_open(snapshot: TelemetrySnapshot) -> bool:
    ui = snapshot.ui
    return bool(
        ui.modal_open is True
        or ui.character_editor_open is True
        or ui.dialogue_open is True
        or (ui.open_inventory_windows or 0) > 0
        or ui.stats_window_open is True
        or ui.prospecting_window_open is True
        or ui.management_screen_open is True
        or (ui.active_screen is not None and ui.active_screen != "world")
    )


async def _dispatch_native_loaded_cleanup(
    config: AppConfig,
    reader: TelemetryReader,
    controller: InputController,
    *,
    command: Literal["pause", "close_active_interface"],
    timeout: float,
    health_check: Callable[[], None] | None = None,
) -> int:
    """Run one loaded-world cleanup command with exact terminal evidence.

    Returns the telemetry sequence that proved it. Pausing reads only the clock,
    so it still works when something else in the snapshot cannot be read.
    """

    def read() -> TelemetryRead | ClockRead:
        return reader.read_clock() if command == "pause" else reader.read()

    def settled(snapshot: TelemetrySnapshot | ClockSnapshot) -> bool:
        if isinstance(snapshot, ClockSnapshot) or command == "pause":
            return snapshot.game.paused is True
        return not _blocking_interface_open(snapshot)

    initial = read()
    if initial.stale:
        raise LaunchFailed(f"Native {command} cleanup requires fresh telemetry.")
    snapshot = initial.snapshot
    if settled(snapshot):
        return snapshot.sequence
    capability = "game.pause" if command == "pause" else "control.close_active_interface"
    if (
        not snapshot.game.loaded
        or (command == "pause" and snapshot.game.paused is not False)
        or (command == "close_active_interface" and snapshot.game.paused is not True)
        or capability not in snapshot.capabilities
        or not snapshot.controller_commands.available
    ):
        raise LaunchFailed(
            f"Freshly loaded world does not expose the native {command} cleanup contract."
        )
    request = _native_request_for_snapshot(
        snapshot,
        command=command,
        paused=command == "pause",
    )
    write_native_command_request_atomic(_native_request_path(config), request)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health_check is not None:
            health_check()
        terminal_title = crash_window_title(controller)
        if terminal_title is not None:
            raise LaunchFailed(
                f"Native {command} cleanup failed because {terminal_title!r} appeared."
            )
        try:
            current = read()
        except TelemetryReadError:
            await asyncio.sleep(0.1)
            continue
        if current.stale:
            await asyncio.sleep(0.1)
            continue
        current_snapshot = current.snapshot
        if current_snapshot.identity_session_id != request.identity_session_id:
            raise LaunchFailed(f"Loaded-world identity changed during native {command}.")
        acknowledgement = current_snapshot.controller_commands.command_for(
            request.command_id
        )
        if acknowledgement is not None:
            if acknowledgement.status in {
                NativeCommandStatus.REJECTED,
                NativeCommandStatus.CANCELLED,
            }:
                raise LaunchFailed(
                    f"Native {command} cleanup was {acknowledgement.status.value}: "
                    f"{acknowledgement.reason}."
                )
            if (
                acknowledgement.based_on_telemetry_sequence
                != request.based_on_revision.telemetry_sequence
                or acknowledgement.selected_character_ids
                != request.selected_character_ids
            ):
                raise LaunchFailed(
                    f"Native {command} cleanup acknowledgement violated request fences."
                )
            expected_reason = (
                "world_paused" if command == "pause" else "active_interface_closed"
            )
            if (
                current_snapshot.sequence > snapshot.sequence
                and acknowledgement.status is NativeCommandStatus.COMPLETED
                and acknowledgement.reason == expected_reason
                and settled(current_snapshot)
            ):
                return current_snapshot.sequence
        await asyncio.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for native {command} cleanup.")


def _validate_calibrated_client_rect(
    rect: WindowRect,
    controls: ControlsConfig,
) -> None:
    expected_width = getattr(controls, "calibrated_client_width", None)
    expected_height = getattr(controls, "calibrated_client_height", None)
    validate_expected_client_size(
        rect.width,
        rect.height,
        expected_width=expected_width,
        expected_height=expected_height,
    )


async def _confirm_ready_to_play(
    reader: TelemetryReader,
    controller: InputController,
    *,
    timeout: float,
    health_check: Callable[[], None] | None = None,
) -> None:
    """Return as soon as the mod reports a world the agent can act in.

    The mod publishes from Kenshi's own game loop, so two new publications of a
    loaded, paused squad mean the game is up and reading the mod's requests.
    Waiting any longer proves nothing about later. During play, the run stops if
    a crash window appears, and a graphics reset is reported when it ends.
    """

    first_sequence: int | None = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health_check is not None:
            health_check()
        try:
            title = crash_window_title(controller)
        except (OSError, RuntimeError, ValueError):
            title = None
        if title is not None:
            raise LaunchFailed(f"Kenshi stopped after loading: {title!r} appeared.")
        try:
            result = reader.read()
        except TelemetryReadError:
            await asyncio.sleep(0.1)
            continue
        snapshot = result.snapshot
        if not result.stale:
            if not snapshot.game.loaded or snapshot.game.paused is not True:
                raise LaunchFailed(
                    "The loaded world stopped being loaded and paused before the "
                    "agent could take over."
                )
            if snapshot.roster and snapshot.controller_commands.available:
                if first_sequence is None:
                    first_sequence = snapshot.sequence
                elif snapshot.sequence >= first_sequence + 2:
                    return
        await asyncio.sleep(0.1)
    raise TimeoutError(
        "Timed out waiting for the mod to keep reporting a loaded, paused squad."
    )


class _LaunchProgress:
    """Say what a launch is doing, on the console and in the agent window."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._started = time.monotonic()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")

    def say(self, message: str, *, game_window_ready: bool = False) -> None:
        elapsed = time.monotonic() - self._started
        print(f"[{elapsed:5.1f}s] {message}")
        if self._path is None:
            return
        line = json.dumps(
            {
                "elapsed_seconds": round(elapsed, 1),
                "message": message,
                "game_window_ready": game_window_ready,
            }
        )
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


@dataclass(slots=True)
class _LaunchSession:
    """What a launch hands to the run that follows it."""

    status: _LaunchProgress
    # Started before Kenshi is, and read again when the run ends, so a graphics
    # reset anywhere in between is reported.
    monitor: GpuTdrMonitor | None = None
    # Work that can happen while Kenshi loads instead of after it.
    while_loading: Callable[[], None] | None = None


async def _perform_launch(
    args: argparse.Namespace,
    config: AppConfig,
    controller: InputController,
    monitor: GpuTdrMonitor | None,
    scenario_manifest: ScenarioFixtureManifest | None = None,
    game_start: AuthoredGameStart | None = None,
    *,
    session: _LaunchSession,
) -> None:
    status = session.status
    health_check = monitor.raise_if_new if monitor is not None else None
    _disable_re_kenshi_startup_panel(_re_kenshi_settings_path())
    launched_at = datetime.now(UTC)
    if not args.resume_launcher:
        target = _game_executable()
        # Start Kenshi's installed bootstrap. It resolves the settings and mod
        # order, then RE_Kenshi replaces it with the patched child executable.
        # A shortcut or direct archived-child launch is not an authority.
        status.say("Starting Kenshi.")
        os.startfile(target, cwd=str(target.parent))  # type: ignore[attr-defined]
    else:
        status.say("Resuming the existing full-size native Kenshi window.")
    if session.while_loading is not None:
        session.while_loading()
    await _wait_until(
        lambda: controller.client_rect().width > 0,
        args.timeout,
        "Kenshi process window",
        controller=controller,
        health_check=health_check,
    )
    if controller.client_rect().width < 1200:
        controller.request_dialog_command(button_text="OK", control_id=1003)
        await _wait_until(
            lambda: controller.client_rect().width >= 1200,
            args.timeout,
            "native Kenshi settings-dialog handoff",
            controller=controller,
            health_check=health_check,
        )
    status.say("Kenshi's window is open. Waiting for the mod.", game_window_ready=True)
    status_path = config.telemetry.file.parent / "plugin_status.json"
    await _wait_until(
        lambda: _plugin_ready(status_path, launched_at),
        args.timeout,
        "fresh telemetry plugin startup",
        controller=controller,
        health_check=health_check,
    )
    if monitor is not None:
        monitor.raise_if_new(force=True)

    if args.continue_game:
        status.say("The mod is running. Loading the world from the title screen.")
        reader = _telemetry_read(config)
        command: NativeWireCommand = "continue_game"
        save_name = game_start_id = ""
        if scenario_manifest is not None:
            command, save_name = "load_game", scenario_manifest.managed_save_name
        elif game_start is not None:
            command, game_start_id = "new_game", game_start.start_id
        await _load_world_paused(
            config,
            reader,
            controller,
            command=command,
            save_name=save_name,
            game_start_id=game_start_id,
            timeout=args.timeout,
            health_check=health_check,
        )
        status.say("The world is loaded and paused. Handing over to the agent.")
        if game_start is not None:
            result = reader.read()
            if result.stale:
                raise LaunchFailed(
                    "Authored Game Start proof requires fresh post-load telemetry."
                )
            verify_authored_game_start_snapshot(result.snapshot, game_start)
        if scenario_manifest is not None:
            result = reader.read()
            if result.stale:
                raise LaunchFailed(
                    "Scenario attestation requires fresh post-load telemetry."
                )
            attestation = attest_loaded_scenario(
                scenario_manifest,
                result.snapshot,
            )
            write_scenario_attestation(
                current_attestation_path(_scenario_store()),
                attestation,
            )
    if monitor is not None:
        monitor.raise_if_new(force=True)


@contextmanager
def _retained_display_context() -> Iterator[None]:
    print(
        "Display mode active: internal panel and external 1920x1080 display "
        "left on in the current topology."
    )
    try:
        yield
    finally:
        print("Display mode released: display topology was not changed.")


def _prepared_display_context(
    config: AppConfig,
    args: argparse.Namespace,
    *,
    enabled: bool = True,
) -> AbstractContextManager[None]:
    """Validate one display authority and return its bounded context."""

    if not enabled or not config.launch.require_dual_display_topology:
        return nullcontext()
    controller = DisplayTopologyController()
    controller.validate_ready()
    if getattr(args, "focus_display", False):
        return external_display_lease(controller)
    return _retained_display_context()


async def _launch(
    args: argparse.Namespace,
    *,
    manage_display_lease: bool = True,
    session: _LaunchSession | None = None,
) -> int:
    if os.name != "nt":
        raise SystemExit("The live developer launcher must run with Windows Python.")
    config = load_config(_config_path(args))
    if session is None:
        session = _LaunchSession(_LaunchProgress())
    monitor = GpuTdrMonitor() if config.launch.monitor_gpu_tdr else None
    session.monitor = monitor
    if not args.preflight_only:
        session.status.say("Checking Steam, memory and graphics.")
    scenario_manifest: ScenarioFixtureManifest | None = None
    game_start: AuthoredGameStart | None = None
    display_context: AbstractContextManager[None] = nullcontext()
    try:
        if args.scenario is not None:
            if not args.continue_game:
                raise LaunchFailed("--scenario cannot be combined with --no-continue.")
            scenario_manifest = verify_staged_scenario(
                _scenario_store(),
                args.scenario,
                _kenshi_save_root(),
            )
        if args.game_start is not None:
            if not args.continue_game:
                raise LaunchFailed(
                    "--game-start cannot be combined with --no-continue."
                )
            authored_bundle = load_authored_starts_bundle()
            game_start = resolve_authored_game_start(
                authored_bundle,
                args.game_start,
            )
            verify_installed_authored_starts(authored_bundle, _kenshi_root())
        controller = _controller(config)
        try:
            terminal_window_title = startup_failure_title(controller)
        except (OSError, RuntimeError, ValueError):
            terminal_window_title = None
        try:
            _validate_launch_preconditions(
                config,
                terminal_window_title=terminal_window_title,
                resume_launcher=args.resume_launcher,
                allow_existing_client=args.preflight_only,
            )
        except LowPhysicalMemory as low_memory:
            if (
                args.preflight_only
                or not config.launch.reclaim_wsl_cache_on_low_memory
            ):
                raise
            distribution = os.environ.get("WSL_DISTRO_NAME", "").strip()
            if not distribution:
                raise LaunchFailed(
                    "Low-memory recovery is enabled, but ./dev did not forward "
                    "WSL_DISTRO_NAME; no root command or launch input was sent."
                ) from low_memory
            before, after = _recover_low_launch_memory(
                threshold_mib=config.launch.min_free_physical_memory_mib,
                distribution=distribution,
                settle_timeout_seconds=(
                    config.launch.wsl_cache_reclaim_settle_timeout_seconds
                ),
                poll_seconds=config.launch.wsl_cache_reclaim_poll_seconds,
            )
            print(
                "WSL cache reclaim restored Windows launch headroom: "
                f"{before} MiB -> {after} MiB available."
            )
            # Re-run the complete authority check. Recovery does not waive
            # Steam, process, graphics, display, or memory requirements, and a
            # concurrent drop below the threshold still fails closed.
            _validate_launch_preconditions(
                config,
                terminal_window_title=terminal_window_title,
                resume_launcher=args.resume_launcher,
                allow_existing_client=False,
            )
        if args.resume_launcher:
            _validate_resumable_launcher_rect(controller.client_rect())
        display_context = _prepared_display_context(
            config,
            args,
            enabled=manage_display_lease,
        )
        if monitor is not None:
            monitor.start()
    except (FileNotFoundError, LaunchFailed, OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 4
    if args.preflight_only:
        scenario_suffix = (
            f" Scenario {scenario_manifest.scenario.scenario_id!r} is staged exactly."
            if scenario_manifest is not None
            else ""
        )
        start_suffix = (
            f" Authored Game Start {game_start.start_id!r} is installed exactly."
            if game_start is not None
            else ""
        )
        print(
            "Doctor passed: Steam, memory, graphics, display, and Windows "
            "GPU-event checks are ready."
            + scenario_suffix
            + start_suffix
        )
        return 0

    current_attestation_path(_scenario_store()).unlink(missing_ok=True)

    try:
        with display_context:
            await _perform_launch(
                args,
                config,
                controller,
                monitor,
                scenario_manifest,
                game_start,
                session=session,
            )
    except (
        DisplayLeaseError,
        FileNotFoundError,
        GpuTdrDetected,
        LaunchFailed,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4

    scenario_suffix = (
        f" Scenario {scenario_manifest.scenario.scenario_id!r} was fixture-attested."
        if scenario_manifest is not None
        else ""
    )
    start_suffix = (
        f" Authored Game Start {game_start.start_id!r} was telemetry-proven."
        if game_start is not None
        else ""
    )
    print(
        "Kenshi launched"
        + (", loaded, and paused." if args.continue_game else ".")
        + scenario_suffix
        + start_suffix
    )
    return 0


async def _close_kenshi_safely(
    config: AppConfig,
    controller: Win32InputController,
    telemetry: TelemetryReader,
    *,
    timeout_seconds: float,
    process_names: Callable[[], set[str]],
) -> Literal["loaded_paused", "title"]:
    """Own pause-before-close and refuse to close through unresolved UI state."""

    if "kenshi_x64.exe" not in process_names():
        raise LaunchFailed("Kenshi is not running.")

    initial = telemetry.read_clock()
    if initial.stale:
        raise LaunchFailed("Safe close requires fresh telemetry.")
    if initial.snapshot.game.loaded and initial.snapshot.game.paused is not True:
        await _dispatch_native_loaded_cleanup(
            config,
            telemetry,
            controller,
            command="pause",
            timeout=timeout_seconds,
        )

    current = telemetry.read()
    if current.stale:
        raise LaunchFailed("Safe close requires fresh telemetry.")
    if current.snapshot.game.loaded is True and _blocking_interface_open(
        current.snapshot
    ):
        closed = await _dispatch_native_loaded_cleanup(
            config,
            telemetry,
            controller,
            command="close_active_interface",
            timeout=timeout_seconds,
        )
        current = telemetry.read()
        if current.stale or current.snapshot.sequence < closed:
            raise LaunchFailed("Safe close lost fresh native interface-close evidence.")
    safe_state = _validate_safe_close_snapshot(
        current.snapshot.model_dump(mode="json"),
        max_age_seconds=config.telemetry.max_age_seconds,
    )
    controller.request_close()
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if "kenshi_x64.exe" not in process_names():
            return safe_state
        await asyncio.sleep(0.25)
    raise LaunchFailed(
        "Kenshi did not close before timeout; no force-termination was attempted."
    )


async def _recover_kenshi_safe_state(
    config: AppConfig,
    controller: Win32InputController,
    telemetry: TelemetryReader,
    *,
    timeout_seconds: float,
    process_names: Callable[[], set[str]],
) -> Literal["loaded_paused", "title", "not_running"]:
    """Recover a running journey to an idle state without closing Kenshi."""

    if "kenshi_x64.exe" not in process_names():
        return "not_running"

    initial = telemetry.read_clock()
    if initial.stale:
        raise LaunchFailed("Interrupted recovery requires fresh telemetry.")
    if initial.snapshot.game.loaded and initial.snapshot.game.paused is not True:
        await _dispatch_native_loaded_cleanup(
            config,
            telemetry,
            controller,
            command="pause",
            timeout=timeout_seconds,
        )

    try:
        current = telemetry.read()
    except TelemetryReadError as exc:
        if initial.snapshot.game.loaded:
            raise LaunchFailed(
                f"Kenshi is paused, but the rest of its state is unreadable: {exc}"
            ) from exc
        raise
    if current.stale:
        raise LaunchFailed("Interrupted recovery requires fresh telemetry.")
    active_command_ids = {
        command.command_id
        for command in current.snapshot.controller_commands.active_commands()
    }
    if (
        current.snapshot.game.loaded is True
        and current.snapshot.game.paused is True
        and active_command_ids
    ):
        current = await _wait_for_paused_native_commands_terminal(
            telemetry,
            current,
            command_ids=active_command_ids,
            timeout_seconds=timeout_seconds,
        )
    if current.snapshot.game.loaded is True and _blocking_interface_open(
        current.snapshot
    ):
        closed = await _dispatch_native_loaded_cleanup(
            config,
            telemetry,
            controller,
            command="close_active_interface",
            timeout=timeout_seconds,
        )
        current = telemetry.read()
        if current.stale or current.snapshot.sequence < closed:
            raise LaunchFailed("Recovery lost fresh native interface-close evidence.")
    return _validate_safe_close_snapshot(
        current.snapshot.model_dump(mode="json"),
        max_age_seconds=config.telemetry.max_age_seconds,
    )


async def _wait_for_paused_native_commands_terminal(
    telemetry: TelemetryReader,
    current: TelemetryRead,
    *,
    command_ids: set[str],
    timeout_seconds: float,
) -> TelemetryRead:
    """Wait for the plug-in to causally cancel known commands after a safety pause."""

    initial_sequence = current.snapshot.sequence
    deadline = time.monotonic() + timeout_seconds
    while True:
        if (
            not current.stale
            and current.snapshot.sequence > initial_sequence
            and current.snapshot.game.loaded is True
            and current.snapshot.game.paused is True
            and not current.snapshot.controller_commands.active_commands()
        ):
            return current
        active_command_ids = {
            command.command_id
            for command in current.snapshot.controller_commands.active_commands()
        }
        if not active_command_ids <= command_ids:
            raise LaunchFailed(
                "Interrupted recovery observed different native commands after "
                "the safety pause."
            )
        if (
            current.snapshot.game.loaded is not True
            or current.snapshot.game.paused is not True
        ):
            raise LaunchFailed(
                "Interrupted recovery lost the confirmed paused loaded world "
                "while waiting for native command cancellation."
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LaunchFailed(
                "Interrupted recovery timed out waiting for the paused native "
                "commands to reach terminal acknowledgements."
            )
        await asyncio.sleep(min(0.05, remaining))
        try:
            current = telemetry.read()
        except TelemetryReadError:
            continue


def _quicksave_finished(log: bytes) -> bool:
    """Whether Kenshi's own log shows a quicksave started and then completed."""

    started = False
    for line in log.decode("utf-8", "replace").splitlines():
        if "[SaveFileSystem] Saving " in line:
            started = line.rstrip().lower().endswith("\\quicksave")
        elif started and "[SaveFileSystem] Done." in line:
            return True
    return False


async def _quicksave(
    controller: InputController,
    info_log: Path,
    *,
    timeout_seconds: float,
) -> None:
    """Press Kenshi's quicksave key and wait for Kenshi to log it as done.

    Kenshi writes a save as many files from its own thread, so quiet files are
    not evidence that it has finished. It logs that itself.
    """

    before = info_log.stat().st_size
    await controller.execute_safety(KeyAction(key="f5", hold_seconds=0.15))
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        await asyncio.sleep(0.1)
        with info_log.open("rb") as handle:
            handle.seek(before)
            if _quicksave_finished(handle.read()):
                return
    raise LaunchFailed(
        "Kenshi did not log a finished quicksave, so it was left open and paused."
    )


async def _close(args: argparse.Namespace) -> int:
    if not _windows_runtime():
        raise SystemExit("The live developer stop command must run with Windows Python.")
    config = load_config(_config_path(args))
    if crash_window_title(_controller(config)) is not None:
        print("Kenshi has crashed, so there is nothing left to pause or save.")
        return await _crash(
            argparse.Namespace(config=_config_path(args), dismiss=True, timeout=args.timeout),
            crash_window_title,
        )
    try:
        if args.save:
            state = await _recover_kenshi_safe_state(
                config,
                _controller(config),
                _telemetry_read(config),
                timeout_seconds=args.timeout,
                process_names=_running_process_names,
            )
            if state == "loaded_paused":
                await _quicksave(
                    _controller(config),
                    _kenshi_root() / "kenshi_info.log",
                    timeout_seconds=args.timeout,
                )
                print("Quicksaved.")
        safe_state = await _close_kenshi_safely(
            config,
            _controller(config),
            _telemetry_read(config),
            timeout_seconds=args.timeout,
            process_names=_running_process_names,
        )
        if safe_state == "title":
            print("Kenshi closed from a fresh idle title screen.")
        else:
            print("Kenshi closed from a fresh paused idle state.")
        return 0
    except (
        FileNotFoundError,
        json.JSONDecodeError,
        LaunchFailed,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4


def _session_failure(
    config: AppConfig, controller: InputController
) -> Callable[[InputController], str | None] | None:
    """How to find the windows that ended this session, or None if none did.

    A Steam error counts only while the mod is silent. Once it reports, Kenshi is
    up, and Steam is complaining about something else.
    """

    if crash_window_title(controller) is not None:
        return crash_window_title
    if startup_failure_title(controller) is None:
        return None
    try:
        # The clock alone, since a row that cannot be read is not silence.
        kenshi_is_up = not _telemetry_read(config).read_clock().stale
    except TelemetryReadError:
        kenshi_is_up = False
    return None if kenshi_is_up else startup_failure_title


async def _recover(args: argparse.Namespace) -> int:
    if not _windows_runtime():
        raise SystemExit("The live developer recovery command must run with Windows Python.")
    config = load_config(_config_path(args))
    find_title = _session_failure(config, _controller(config))
    if find_title is not None:
        crash_args = argparse.Namespace(
            config=_config_path(args),
            dismiss=args.dismiss_crash,
            timeout=args.timeout,
        )
        crash_result = await _crash(crash_args, find_title)
        if crash_result != 0:
            return crash_result
        if not args.dismiss_crash:
            print(
                "Terminal crash evidence was archived. Re-run './dev recover "
                "--dismiss-crash' to explicitly close the unsent reporter.",
                file=sys.stderr,
            )
            return 3
    failures: list[str] = []
    game_state: Literal["loaded_paused", "title", "not_running"] | None = None
    display_changed: bool | None = None

    try:
        game_state = await _recover_kenshi_safe_state(
            config,
            _controller(config),
            _telemetry_read(config),
            timeout_seconds=args.timeout,
            process_names=_running_process_names,
        )
    except (
        FileNotFoundError,
        json.JSONDecodeError,
        LaunchFailed,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        failures.append(f"game recovery failed: {exc}")

    try:
        _, display_changed = DisplayTopologyController().restore_if_stranded()
    except (DisplayLeaseError, OSError, RuntimeError, ValueError) as exc:
        failures.append(f"display recovery failed: {exc}")

    if failures:
        print("; ".join(failures), file=sys.stderr)
        return 4

    assert game_state is not None and display_changed is not None
    game_message = {
        "loaded_paused": "Kenshi is paused with no unresolved modal.",
        "title": "Kenshi is idle at the title screen.",
        "not_running": "Kenshi is not running.",
    }[game_state]
    display_message = (
        "The stranded display lease was restored."
        if display_changed
        else "The display lease was already released."
    )
    print(f"Recovery complete: {game_message} {display_message}")
    return 0


async def _doctor(args: argparse.Namespace) -> int:
    """Run read-only launch checks, archiving terminal crash evidence on sight."""

    if not _windows_runtime():
        raise SystemExit("The live developer doctor must run with Windows Python.")
    config = load_config(_config_path(args))
    if startup_failure_title(_controller(config)) is None:
        return await _launch(args)

    crash_result = await _crash(
        argparse.Namespace(
            config=_config_path(args),
            dismiss=False,
            timeout=args.timeout,
        ),
        startup_failure_title,
    )
    if crash_result == 0:
        print(
            "Doctor found a terminal crash. Evidence was archived; the unsent "
            "reporter was not dismissed.",
            file=sys.stderr,
        )
        return 4
    return crash_result


_CRASH_LOG_NAMES = (
    "RE_Kenshi_log.txt",
    "kenshi.log",
    "kenshi_info.log",
    "save.log",
    "MyGUI.log",
    "Havok.log",
    "FileIOLog.txt",
    "settings.cfg",
    "kenshi.cfg",
    "RE_Kenshi.ini",
)


def _crash_artifact_record(path: Path, *, source: Path) -> dict[str, object]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = path.stat()
    return {
        "name": path.name,
        "source": str(source),
        "size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        "sha256": digest.hexdigest(),
    }


def _collect_crash_evidence(
    config: AppConfig,
    controller: InputController,
    *,
    terminal_window_title: str,
    captured_at: datetime | None = None,
    gpu_tdr_events: tuple[GpuTdrEvent, ...] | None = None,
    gpu_event_error: str | None = None,
) -> Path:
    observed_at = captured_at or datetime.now(UTC)
    stamp = observed_at.strftime("%Y%m%dT%H%M%S.%fZ")
    evidence_dir = config.paths.runs_dir / "crashes" / stamp
    evidence_dir.mkdir(parents=True, exist_ok=False)
    game_dir = _kenshi_settings_path().parent
    sources = [
        path
        for name in _CRASH_LOG_NAMES
        if (path := game_dir / name).is_file()
    ]
    crash_dumps = [path for path in game_dir.glob("crashDump*.zip") if path.is_file()]
    if crash_dumps:
        sources.append(max(crash_dumps, key=lambda path: path.stat().st_mtime_ns))
    telemetry_sources = [
        config.telemetry.file,
        config.telemetry.file.parent / "plugin_status.json",
    ]
    sources.extend(path for path in telemetry_sources if path.is_file())

    artifacts: list[dict[str, object]] = []
    copied_names: set[str] = set()
    for source in sources:
        if source.name in copied_names:
            continue
        destination = evidence_dir / source.name
        shutil.copy2(source, destination)
        artifacts.append(_crash_artifact_record(destination, source=source))
        copied_names.add(source.name)

    warnings: list[str] = []
    if gpu_tdr_events is not None:
        gpu_events_path = evidence_dir / "windows_gpu_events.json"
        gpu_events_path.write_text(
            json.dumps(
                [event.as_json() for event in gpu_tdr_events],
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        artifacts.append(
            _crash_artifact_record(gpu_events_path, source=gpu_events_path)
        )
    if gpu_event_error is not None:
        warnings.append(f"Windows GPU-event query failed ({gpu_event_error}).")
    try:
        frame = WindowCapture(
            controller,
            evidence_dir,
            image_format=config.capture.image_format,
            jpeg_quality=config.capture.jpeg_quality,
        ).capture(0)
        artifacts.append(_crash_artifact_record(frame.path, source=frame.path))
    except (OSError, RuntimeError, ValueError) as exc:
        warnings.append(f"Crash frame capture failed ({type(exc).__name__}: {exc}).")

    manifest = {
        "captured_at": observed_at.isoformat(),
        "terminal_window_title": terminal_window_title,
        "artifacts": artifacts,
        "warnings": warnings,
    }
    temporary = evidence_dir / "manifest.json.tmp"
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary.replace(evidence_dir / "manifest.json")
    return evidence_dir


async def _dismiss_crash_reporter(
    controller: InputController,
    title: str,
    *,
    timeout_seconds: float,
) -> None:
    controller.request_close()
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            visible_titles = controller.visible_window_titles()
        except (OSError, RuntimeError, ValueError):
            visible_titles = []
        if title not in visible_titles:
            return
        await asyncio.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
    raise LaunchFailed(
        f"The terminal window {title!r} did not close before timeout."
    )


async def _dismiss_crash_session(
    probe: InputController,
    find_title: Callable[[InputController], str | None],
    *,
    timeout_seconds: float,
    controller_for_title: Callable[[str], InputController],
    process_names: Callable[[], set[str]] = _running_process_names,
) -> tuple[str, ...]:
    deadline = time.monotonic() + timeout_seconds
    dismissed: list[str] = []
    while time.monotonic() < deadline:
        try:
            title = find_title(probe)
        except (OSError, RuntimeError, ValueError):
            title = None
        if title is None:
            if "kenshi_x64.exe" not in process_names():
                return tuple(dismissed)
            await asyncio.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
            continue
        if title in dismissed:
            raise LaunchFailed(
                f"Terminal window {title!r} reappeared during bounded crash recovery."
            )
        if len(dismissed) >= 4:
            raise LaunchFailed(
                "Crash recovery exceeded four distinct terminal windows."
            )
        remaining = deadline - time.monotonic()
        await _dismiss_crash_reporter(
            controller_for_title(title),
            title,
            timeout_seconds=remaining,
        )
        dismissed.append(title)
    raise LaunchFailed(
        "The archived crash session did not exit cleanly before timeout; no "
        "force-termination was attempted."
    )


async def _crash(
    args: argparse.Namespace, find_title: Callable[[InputController], str | None]
) -> int:
    if os.name != "nt":
        raise SystemExit("The crash recovery command must run with Windows Python.")
    config = load_config(_config_path(args))
    probe = _controller(config)
    try:
        title = find_title(probe)
        if title is None:
            raise LaunchFailed(
                "No terminal Kenshi crash window is visible; no evidence or input "
                "was produced."
            )
        try:
            gpu_tdr_events = query_windows_gpu_tdr_events()
            gpu_event_error = None
        except (OSError, RuntimeError, ValueError) as exc:
            gpu_tdr_events = None
            gpu_event_error = f"{type(exc).__name__}: {exc}"
        evidence_dir = _collect_crash_evidence(
            config,
            probe,
            terminal_window_title=title,
            gpu_tdr_events=gpu_tdr_events,
            gpu_event_error=gpu_event_error,
        )
        print(f"Crash evidence archived at {evidence_dir}", flush=True)
        if not args.dismiss:
            return 0
        dismissed = await _dismiss_crash_session(
            probe,
            find_title,
            timeout_seconds=args.timeout,
            controller_for_title=lambda current_title: _controller(
                config,
                window_title=current_title,
            ),
        )
        print(
            "Crash session dismissed after evidence archival: "
            + ", ".join(repr(current_title) for current_title in dismissed)
        )
        return 0
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 4


def _graphics(args: argparse.Namespace) -> int:
    if os.name != "nt":
        raise SystemExit("The live graphics command must run with Windows Python.")
    config = load_config(_config_path(args))
    try:
        names = _running_process_names()
        if "kenshi_x64.exe" in names:
            raise LaunchFailed(
                "Kenshi is running; graphics settings were not read or changed."
            )
        profile = _configured_graphics_profile(config)
        settings_path = _kenshi_settings_path()
        renderer_path = _kenshi_renderer_path()
        if args.graphics_action == "apply":
            result = apply_graphics_profile(
                settings_path,
                profile,
                renderer_path=renderer_path,
            )
            if result.changed:
                assert result.backup_paths
                print(
                    f"Installed graphics profile {profile.profile_id!r}; "
                    "backups: "
                    + ", ".join(str(path) for path in result.backup_paths)
                )
            else:
                print(f"Graphics profile {profile.profile_id!r} already matches exactly.")
            return 0

        verification = verify_graphics_profile(
            settings_path,
            profile,
            renderer_path=renderer_path,
        )
        if verification.matches:
            print(f"Graphics profile {profile.profile_id!r} matches exactly.")
            return 0
        print(
            f"Graphics profile {profile.profile_id!r} does not match: "
            f"{_format_graphics_mismatches(verification.mismatches)}",
            file=sys.stderr,
        )
        return 5
    except (FileNotFoundError, LaunchFailed, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 5


def _write_json_atomic(path: Path, payload: object) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _snapshot(args: argparse.Namespace) -> int:
    config = load_config(_config_path(args))
    controller = _controller(config)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    label = "".join(
        character for character in args.label if character.isalnum() or character in "-_"
    )
    evidence_dir = (
        config.paths.runs_dir
        / "dev-snapshots"
        / f"{stamp}-{label or 'snapshot'}"
    )
    frame = WindowCapture(
        controller,
        evidence_dir,
        image_format=config.capture.image_format,
        jpeg_quality=config.capture.jpeg_quality,
    ).capture(1)
    telemetry = _telemetry_read(config).read()
    _write_json_atomic(
        evidence_dir / "telemetry.json",
        {
            "source": str(telemetry.path),
            "age_seconds": telemetry.age_seconds,
            "stale": telemetry.stale,
            "snapshot": telemetry.snapshot.model_dump(mode="json"),
        },
    )
    _write_json_atomic(
        evidence_dir / "manifest.json",
        {
            "captured_at": datetime.now(UTC).isoformat(),
            "label": label or "snapshot",
            "frame": str(frame.path),
            "telemetry": "telemetry.json",
            "telemetry_sequence": telemetry.snapshot.sequence,
        },
    )
    print(evidence_dir)
    return 0


def _telemetry_payload(result: TelemetryRead) -> dict[str, object]:
    snapshot = result.snapshot
    selected = snapshot.primary_character()
    nearest_entities = sorted(
        snapshot.nearby_entities,
        key=lambda entity: (
            entity.distance is None,
            entity.distance if entity.distance is not None else 0.0,
        ),
    )[:12]
    context_targets = [
        target
        for target in snapshot.world_targets
        if target.context_actions
    ]
    nearest_targets = sorted(
        snapshot.world_targets,
        key=lambda target: target.distance,
    )[:12]
    return {
        "sequence": snapshot.sequence,
        "age_seconds": round(result.age_seconds, 3),
        "stale": result.stale,
        "loaded": snapshot.game.loaded,
        "paused": snapshot.game.paused,
        "screen": snapshot.ui.active_screen,
        "money": snapshot.game.money,
        "active_shop_trader_count": snapshot.active_shop_trader_count,
        # The trade state, because every question asked of this digest during
        # the transfer work had to be answered by opening the raw telemetry file
        # instead: is a shop trade open, whose windows are up, and can they
        # reach each other. A digest that omits the subject of the current work
        # is a digest you read once and then stop trusting.
        "open_inventories": [
            {
                "owner_name": inventory.owner_name,
                "owner_id": inventory.owner_id,
                "owner_kind": inventory.owner_kind,
                "player_owned": inventory.player_owned,
                "within_trade_range": inventory.within_trade_range,
                "asks_payment": inventory.asks_payment,
                "taken_into": [
                    taken.model_dump(mode="json") for taken in inventory.taken_into
                ],
                "money": inventory.money,
                "sections": [
                    {
                        "name": section.name,
                        "equipped": section.equipped,
                        "items": len(section.items),
                    }
                    for section in inventory.sections
                ],
            }
            for inventory in snapshot.ui.open_inventories
        ],
        "controller_commands": snapshot.controller_commands.model_dump(mode="json"),
        "selected": selected.model_dump(mode="json") if selected else None,
        "nearby_entity_count": len(snapshot.nearby_entities),
        "nearest_nearby_entities": [
            entity.model_dump(mode="json", exclude_none=True)
            for entity in nearest_entities
        ],
        "known_map_destinations": [
            destination.model_dump(mode="json", exclude_none=True)
            for destination in snapshot.known_map_destinations
        ],
        "places": [place.model_dump(mode="json") for place in snapshot.places],
        "world_target_count": len(snapshot.world_targets),
        "context_targets": [
            target.model_dump(mode="json")
            for target in context_targets
        ],
        "nearest_world_targets": [
            target.model_dump(mode="json")
            for target in nearest_targets
        ],
        "warnings": list(snapshot.warnings),
    }


def _telemetry(args: argparse.Namespace) -> int:
    config = load_config(_config_path(args))
    reader = _telemetry_read(config)
    if not args.watch:
        result = reader.read()
        print(json.dumps(_telemetry_payload(result), indent=2))
        return 1 if result.stale else 0
    if args.interval <= 0:
        raise SystemExit("--interval must be greater than zero.")

    status = 0
    try:
        while True:
            result = reader.read()
            status = 1 if result.stale else 0
            print(
                json.dumps(_telemetry_payload(result), separators=(",", ":")),
                flush=True,
            )
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return status


def _affordance_observation(result: TelemetryRead) -> Observation:
    return observation_from_snapshot(result.snapshot, stale=result.stale)


def _emit_affordance_menu(
    menu: AffordanceMenu,
    args: argparse.Namespace,
    *,
    capture: Path | None,
    observation: Observation | None = None,
) -> None:
    payload = menu_payload(menu)
    if args.json:
        print(json.dumps(payload, separators=(",", ":")), flush=True)
    else:
        lines = render_menu(menu)
        if observation is not None:
            lines.extend(render_discovery(observation))
        print("\n".join(lines), flush=True)
    if capture is not None:
        capture.parent.mkdir(parents=True, exist_ok=True)
        with capture.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, separators=(",", ":")) + "\n")


def _affordances(args: argparse.Namespace) -> int:
    """Show what the planner would currently be offered, without touching Kenshi.

    Enumeration is pure over one observation, so this acquires no input lease
    and emits nothing to the game. It is safe to run beside a live session that
    a person is driving by hand.
    """

    config = load_config(_config_path(args))
    reader = _telemetry_read(config)
    capture: Path | None = args.capture
    if not args.watch:
        result = reader.read()
        observation = _affordance_observation(result)
        _emit_affordance_menu(
            current_menu(observation),
            args,
            capture=capture,
            observation=observation,
        )
        return 1 if result.stale else 0
    if args.interval <= 0:
        raise SystemExit("--interval must be greater than zero.")

    status = 0
    previous: str | None = None
    try:
        while True:
            result = reader.read()
            status = 1 if result.stale else 0
            observation = _affordance_observation(result)
            menu = current_menu(observation)
            fingerprint = menu.fingerprint()
            if fingerprint != previous:
                previous = fingerprint
                _emit_affordance_menu(
                    menu,
                    args,
                    capture=capture,
                    observation=observation,
                )
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return status


def _scenario_identity_from_args(args: argparse.Namespace) -> ScenarioIdentity:
    return ScenarioIdentity(
        scenario_id=args.scenario_id,
        save_id=args.save_id,
        environment=args.environment,
        danger=args.danger,
        economy=args.economy,
        party=args.party,
        time_of_day=args.time_of_day,
    )


def _scenario_command(args: argparse.Namespace) -> int:
    try:
        if args.scenario_action == "list":
            store = _scenario_store()
            fixtures_root = store / "fixtures"
            manifests = (
                [
                    load_scenario_fixture(store, path.name)
                    for path in sorted(fixtures_root.iterdir())
                    if path.is_dir() and not path.name.startswith(".")
                ]
                if fixtures_root.is_dir()
                else []
            )
            print(
                json.dumps(
                    [
                        {
                            "scenario": manifest.scenario.model_dump(mode="json"),
                            "fixture_digest": manifest.fixture_digest,
                            "captured_at": manifest.captured_at.isoformat(),
                            "managed_save_name": manifest.managed_save_name,
                        }
                        for manifest in manifests
                    ],
                    indent=2,
                )
            )
            return 0
        running = _running_process_names()
        if {
            "kenshi_x64.exe",
            "forgotten construction set.exe",
        } & running:
            raise ScenarioFixtureError(
                "Kenshi and FCS must be closed before changing scenario artifacts "
                "or saves."
            )
        if args.scenario_action == "install-starts":
            bundle = load_authored_starts_bundle()
            install_result = install_authored_starts(
                bundle,
                _kenshi_root(),
            )
            verified_path = verify_installed_authored_starts(bundle, _kenshi_root())
            changes: list[str] = []
            if install_result.mod_changed:
                changes.append("installed exact mod bytes")
            if install_result.enabled_changed:
                changes.append("enabled the mod")
            summary = ", ".join(changes) if changes else "already exact"
            recovery = (
                f" Enabled-mod backup: {install_result.backup_path}."
                if install_result.backup_path is not None
                else ""
            )
            print(
                f"Authored Game Starts: {summary}; verified exact at "
                f"{verified_path}.{recovery}"
            )
            return 0
        if args.scenario_action == "capture":
            store = _scenario_store()
            scenario = _scenario_identity_from_args(args)
            source = _named_save(_kenshi_save_root(), args.source_save)
            manifest = capture_scenario_fixture(source, store, scenario)
            print(
                f"Captured {scenario.scenario_id!r} from {args.source_save!r} "
                f"as fixture {manifest.fixture_digest}."
            )
            return 0
        if args.scenario_action == "restore":
            store = _scenario_store()
            restore_result = restore_scenario_fixture(
                store,
                args.scenario_id,
                _kenshi_save_root(),
            )
            if restore_result.changed:
                recovery = (
                    " Prior managed state is recoverable at "
                    f"{restore_result.recovery_path}."
                    if restore_result.recovery_path is not None
                    else ""
                )
                print(
                    f"Restored {restore_result.scenario.scenario_id!r} into "
                    f"{MANAGED_SAVE_NAME!r}.{recovery}"
                )
            else:
                print(
                    f"Scenario {restore_result.scenario.scenario_id!r} is already restored "
                    f"exactly in {MANAGED_SAVE_NAME!r}."
                )
            return 0
        raise AssertionError(args.scenario_action)
    except (
        FileNotFoundError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4


def _agent_argv(
    args: argparse.Namespace,
    run_id: str,
    *,
    scenario_attestation: Path | None = None,
) -> list[str]:
    """Translate one explicit dev control mode into the core run contract.

    The lower-level runner retains separate authority gates.  The dev surface
    makes them one comprehensible choice and expands that choice exactly here.
    """

    argv = [
        "run",
        "--config",
        str(_config_path(args)),
        "--mode",
        "live",
        "--run-id",
        run_id,
    ]
    if args.steps is not None:
        argv.extend(["--steps", str(args.steps)])
    if args.objective:
        argv.extend(["--objective", args.objective])
    if args.campaign:
        argv.extend(["--campaign", args.campaign])
    if args.prompt_file:
        argv.extend(["--prompt-file", str(args.prompt_file)])
    if args.advisor_corpus_file:
        argv.extend(["--advisor-corpus-file", str(args.advisor_corpus_file)])
    if scenario_attestation is not None:
        argv.extend(["--scenario-attestation", str(scenario_attestation)])
    argv.append("--tts")
    if args.control != "plan-only":
        argv.extend(
            [
                "--execute-live-actions",
                "--acknowledge-native-assisted-control",
                "--acknowledge-continuous-live",
            ]
        )
    if args.control == "live":
        argv.append("--exclusive-input-session")
    return argv


def _new_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")


@contextmanager
def _agent_window(
    args: argparse.Namespace,
    config: AppConfig,
    run_id: str,
    *,
    launch_log: Path | None = None,
) -> Iterator[None]:
    """Show what the agent is doing beside the game, for a run that plays it."""

    if args.control != "live" or not config.safety.automatic_takeover_enabled:
        yield
        return
    command = [
        sys.executable,
        "-m",
        "kenshi_agent.tooling.overlay",
        "--log",
        str(config.paths.runs_dir / run_id / "events.jsonl"),
        "--title",
        "Kenshi Control Ownership",
        "--layout",
        "companion",
        "--owner-pid",
        str(os.getpid()),
        "--window-title-contains",
        config.capture.window_title_contains,
    ]
    if launch_log is not None:
        command += ["--launch-log", str(launch_log)]
    window = subprocess.Popen(command, cwd=Path.cwd())
    try:
        yield
    finally:
        _terminate_owned_process(window)


def _preload_model_client(config: AppConfig) -> None:
    """Import the model library in the background while Kenshi loads.

    It takes several seconds on Windows and nothing else is using them. A
    failure is left alone: the run imports it again and reports it properly.
    """

    if config.planner.kind not in {"openai", "openrouter"} and not config.advisor.enabled:
        return

    def load() -> None:
        with suppress(Exception):
            importlib.import_module("openai")
            importlib.import_module("openai.lib._pydantic")

    threading.Thread(target=load, name="model-client-preload", daemon=True).start()


def _run_agent(
    args: argparse.Namespace,
    *,
    manage_display_lease: bool = True,
    session: _LaunchSession | None = None,
) -> int:
    config = load_config(_config_path(args))
    run_id = args.run_id or _new_run_id()
    scenario_attestation_path: Path | None = None
    try:
        if args.scenario is not None:
            store = _scenario_store()
            manifest = load_scenario_fixture(store, args.scenario)
            scenario_attestation_path = current_attestation_path(store)
            attestation = load_scenario_attestation(scenario_attestation_path)
            telemetry_result = _telemetry_read(config).read()
            if telemetry_result.stale:
                raise ScenarioFixtureError(
                    "The loaded scenario cannot be verified from stale telemetry."
                )
            validate_current_scenario(
                attestation,
                manifest,
                telemetry_result.snapshot,
            )
        argv = _agent_argv(
            args,
            run_id,
            scenario_attestation=scenario_attestation_path,
        )
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 4
    display_context: AbstractContextManager[None] = nullcontext()
    monitor = session.monitor if session is not None else None
    # A launch opened the window already, to show its own progress in it.
    agent_window: AbstractContextManager[None] = (
        nullcontext() if session is not None else _agent_window(args, config, run_id)
    )
    try:
        if manage_display_lease and args.control != "plan-only" and os.name == "nt":
            display_context = _prepared_display_context(config, args)
            if config.launch.monitor_gpu_tdr:
                monitor = GpuTdrMonitor()
                monitor.start()
    except (DisplayLeaseError, OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 4

    result: int | None = None
    try:
        with display_context, agent_window:
            result = agent_main(argv)
            if monitor is not None:
                monitor.raise_if_new(force=True)
    except (
        DisplayLeaseError,
        GpuTdrDetected,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4
    assert result is not None
    return result


def _terminate_owned_process(
    process: subprocess.Popen[bytes],
    *,
    timeout_seconds: float = 1.0,
) -> None:
    """End one child process with a bounded terminate-to-kill fallback."""

    if process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=timeout_seconds)
    except OSError as exc:
        if process.poll() is None:
            print(
                f"Could not close the run-owned companion process: {exc}",
                file=sys.stderr,
            )


def _launch_and_run(args: argparse.Namespace) -> int:
    """Launch and run under one display lease."""

    try:
        config = load_config(_config_path(args))
        if args.run_id is None:
            args.run_id = _new_run_id()
        launch_log = config.paths.runs_dir / ".launch" / f"{args.run_id}.jsonl"
        session = _LaunchSession(
            _LaunchProgress(launch_log),
            while_loading=lambda: _preload_model_client(config),
        )
        display_context = _prepared_display_context(config, args)
        with (
            display_context,
            _agent_window(args, config, args.run_id, launch_log=launch_log),
        ):
            launch_result = asyncio.run(
                _launch(args, manage_display_lease=False, session=session)
            )
            if launch_result != 0:
                return launch_result
            return _run_agent(args, manage_display_lease=False, session=session)
    except (
        DisplayLeaseError,
        FileNotFoundError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4


def _choose_run_path(
    *,
    process_names: set[str],
    telemetry: TelemetryRead | None,
    terminal_window_title: str | None,
) -> Literal["launch", "loaded"]:
    """Choose only between two proven run starts; ambiguity always fails closed."""

    if terminal_window_title is not None:
        raise LaunchFailed(
            f"Kenshi is in terminal state {terminal_window_title!r}; run "
            "'./dev recover' before starting an agent."
        )
    if "kenshi_x64.exe" not in process_names:
        return "launch"
    if telemetry is None:
        raise LaunchFailed(
            "Kenshi is running but no telemetry state was read; run './dev recover'."
        )
    if telemetry.stale:
        raise LaunchFailed(
            "Kenshi is running but telemetry is stale; run './dev recover'."
        )
    snapshot = telemetry.snapshot
    if not snapshot.game.loaded:
        raise LaunchFailed(
            "Kenshi is running without a loaded world; run './dev recover'."
        )
    if snapshot.controller_commands.active_commands():
        raise LaunchFailed(
            "Kenshi has an unresolved native command; run './dev recover'."
        )
    return "loaded"


def _run(args: argparse.Namespace) -> int:
    """Use one safe loaded world or perform a fresh launch before agent play."""

    try:
        config = load_config(_config_path(args))
        process_names = _running_process_names()
        controller = _controller(config)
        # A launch looks out for Steam's errors itself.
        terminal_window_title = crash_window_title(controller)
        telemetry = (
            _telemetry_read(config).read()
            if "kenshi_x64.exe" in process_names
            else None
        )
        path = _choose_run_path(
            process_names=process_names,
            telemetry=telemetry,
            terminal_window_title=terminal_window_title,
        )
        if path == "loaded":
            if args.game_start is not None:
                raise LaunchFailed(
                    "--game-start requires a fresh client, but a world is already loaded; "
                    "run './dev stop' first."
                )
            return _run_agent(args)
        return _launch_and_run(args)
    except (
        FileNotFoundError,
        LaunchFailed,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 4


def build_parser() -> argparse.ArgumentParser:
    return build_dev_parser(include_transport=True)


def _setup(args: argparse.Namespace) -> int:
    if args.setup_action != "graphics":
        raise AssertionError(args.setup_action)
    args.graphics_action = "apply"
    return _graphics(args)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        return asyncio.run(_doctor(args))
    if args.command == "launch":
        return asyncio.run(_launch(args))
    if args.command == "run":
        return _run(args)
    if args.command == "tui":
        return run_from_dev_args(
            args,
            config_loader=load_config,
            run_command=_run,
        )
    if args.command == "telemetry":
        return _telemetry(args)
    if args.command == "affordances":
        return _affordances(args)
    if args.command == "snapshot":
        return _snapshot(args)
    if args.command == "recover":
        return asyncio.run(_recover(args))
    if args.command == "stop":
        return asyncio.run(_close(args))
    if args.command == "scenario":
        return _scenario_command(args)
    if args.command == "setup":
        return _setup(args)
    raise AssertionError(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
