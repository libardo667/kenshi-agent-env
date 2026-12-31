import asyncio
import ctypes
import time

import pytest

from kenshi_agent.control.base import WindowRect
from kenshi_agent.control.win32 import (
    AmbiguousWindowError,
    Win32InputController,
    WindowNotFoundError,
    enable_per_monitor_dpi_awareness,
    normalize_virtual_desktop_point,
    relative_drag_steps,
    relative_pointer_delta,
    resolve_screen_point,
    select_unique_dialog_control,
    select_unique_window,
    wheel_delta_data,
)
from kenshi_agent.core.operation import CoordinateSpace, KeyAction


class FakeModernUser32:
    def __init__(self) -> None:
        self.contexts: list[int | None] = []

    def SetProcessDpiAwarenessContext(self, context: ctypes.c_void_p) -> int:
        self.contexts.append(context.value)
        return 1


class FakeLegacyUser32:
    def __init__(self) -> None:
        self.calls = 0

    def SetProcessDPIAware(self) -> int:
        self.calls += 1
        return 1


class LeaseProbeUser32:
    @staticmethod
    def GetForegroundWindow() -> int:
        return 0


class LeaseProbeController(Win32InputController):
    def __init__(self) -> None:
        self.polite_input_enabled = True
        self._lease_active = False
        self.pointer_mode = "absolute"
        self._last_lease_wait_seconds = -1.0
        self._lease_alt_tab_on_restore = False
        self._lease_kenshi_foreground = None
        self.wait_calls = 0
        self.user32 = LeaseProbeUser32()

    async def _wait_for_input_turn(self) -> None:
        self.wait_calls += 1
        raise RuntimeError("polite wait invoked")

    def _cursor_position(self) -> tuple[int, int]:
        return (0, 0)

    def _last_input_tick(self) -> int:
        return 1

    def user_input_detected(self) -> bool:
        return False

    def _restore_desktop_state(self) -> None:
        return None


def test_safety_input_lease_bypasses_only_the_polite_wait() -> None:
    async def scenario() -> None:
        controller = LeaseProbeController()

        with pytest.raises(RuntimeError, match="polite wait invoked"):
            async with controller.input_lease():
                pass
        assert controller.wait_calls == 1

        async with controller.safety_input_lease():
            assert controller._lease_active is True

        assert controller.wait_calls == 1
        assert controller._lease_active is False

    asyncio.run(scenario())


def test_polite_wait_names_a_stuck_alt_without_sending_input() -> None:
    class HeldAltController(Win32InputController):
        def __init__(self) -> None:
            self.idle_seconds_before_input = 0.0
            self.max_wait_for_input_turn_seconds = 0.0

        def _idle_seconds(self) -> float:
            return 10.0

        def _pressed_input_vks(self) -> tuple[int, ...]:
            return (0x12, 0xA4)

    async def scenario() -> None:
        with pytest.raises(
            RuntimeError,
            match=r"0x12 \(alt\).*0xA4 \(left alt\)",
        ):
            await HeldAltController()._wait_for_input_turn()

    asyncio.run(scenario())


def test_normalized_client_point_resolves_to_window_bounds() -> None:
    rect = WindowRect(left=100, top=200, right=1100, bottom=700)
    assert resolve_screen_point(0.0, 0.0, CoordinateSpace.NORMALIZED, rect) == (100, 200)
    assert resolve_screen_point(1.0, 1.0, CoordinateSpace.NORMALIZED, rect) == (1099, 699)
    assert resolve_screen_point(10, 20, CoordinateSpace.CLIENT, rect) == (110, 220)


def test_per_monitor_dpi_awareness_uses_modern_context() -> None:
    user32 = FakeModernUser32()

    assert enable_per_monitor_dpi_awareness(user32)
    assert user32.contexts == [ctypes.c_void_p(-4).value]


def test_per_monitor_dpi_awareness_falls_back_for_older_windows() -> None:
    user32 = FakeLegacyUser32()

    assert enable_per_monitor_dpi_awareness(user32)
    assert user32.calls == 1


def test_native_dialog_control_requires_exact_visible_button_and_id() -> None:
    controls = [
        (10, "Button", "OK", 1003, True),
        (11, "Button", "OK", 1, True),
        (12, "Static", "OK", 1003, True),
        (13, "Button", "OK", 1003, False),
    ]

    assert select_unique_dialog_control(
        controls,
        button_text="OK",
        control_id=1003,
    ) == 10


def test_native_dialog_control_rejects_absent_or_ambiguous_match() -> None:
    with pytest.raises(RuntimeError, match="No visible native Button"):
        select_unique_dialog_control([], button_text="OK", control_id=1003)

    duplicate = [
        (10, "Button", "OK", 1003, True),
        (11, "Button", "OK", 1003, True),
    ]
    with pytest.raises(RuntimeError, match="Multiple visible native Buttons"):
        select_unique_dialog_control(
            duplicate,
            button_text="OK",
            control_id=1003,
        )


def test_virtual_desktop_normalization_supports_negative_origin() -> None:
    assert normalize_virtual_desktop_point(
        -1920, 0, left=-1920, top=0, width=3840, height=1080
    ) == (0, 0)
    x, y = normalize_virtual_desktop_point(1919, 1079, left=-1920, top=0, width=3840, height=1080)
    assert x == 65535
    assert y == 65535


def test_invalid_virtual_desktop_is_rejected() -> None:
    with pytest.raises(ValueError):
        normalize_virtual_desktop_point(0, 0, left=0, top=0, width=1, height=1080)


def test_wheel_delta_data_encodes_both_directions() -> None:
    assert wheel_delta_data(1) == 120
    assert wheel_delta_data(-1) == 0xFFFFFF88


def test_camera_tilt_key_names_resolve_to_windows_oem_keys() -> None:
    assert Win32InputController._vk("comma") == 0xBC
    assert Win32InputController._vk("period") == 0xBE


def test_relative_drag_steps_preserve_exact_bounded_motion() -> None:
    moves = relative_drag_steps(96, -32, 8)

    assert moves == ((12, -4),) * 8
    assert sum(delta_x for delta_x, _ in moves) == 96
    assert sum(delta_y for _, delta_y in moves) == -32


def test_relative_pointer_delta_is_bounded_and_converges() -> None:
    assert relative_pointer_delta((0, 0), (100, -50), max_step_pixels=12, tolerance_pixels=1) == (
        12,
        -12,
    )
    assert relative_pointer_delta(
        (99, -49), (100, -50), max_step_pixels=12, tolerance_pixels=1
    ) == (0, 0)
    assert relative_pointer_delta(
        (102, -48), (100, -50), max_step_pixels=12, tolerance_pixels=1
    ) == (-1, -1)
    assert relative_pointer_delta(
        (100, 10), (100, 0), max_step_pixels=12, tolerance_pixels=1
    ) == (0, -5)


def test_window_target_must_be_unique() -> None:
    assert select_unique_window([(42, "Kenshi 1.0.68")], "kenshi") == 42
    with pytest.raises(AmbiguousWindowError, match="narrower window title"):
        select_unique_window([(42, "Kenshi 1.0.68"), (84, "Kenshi crash reporter")], "kenshi")
    # A folder of the same name must not be taken for the game.
    with pytest.raises(AmbiguousWindowError):
        select_unique_window([(7, "Kenshi"), (8, "Kenshi 1.0.68")], "kenshi")

    page = (7, "Kenshi has crashed - Lo-Fi Games forum - Browser")
    crash = (8, "Kenshi has crashed")
    assert select_unique_window([page, crash], "kenshi has crashed", whole_title=True) == 8
    with pytest.raises(WindowNotFoundError):
        select_unique_window([page], "kenshi has crashed", whole_title=True)


def test_relative_correction_needs_a_synchronised_starting_point() -> None:
    """Kenshi's drawn cursor is only knowable while it moves with the OS cursor.

    An absolute warp is invisible to Kenshi, so the two desynchronise and the
    correction loop reads "already at target" while Kenshi's cursor sits
    elsewhere entirely — the launcher clicked CONTINUE with the OS cursor
    exactly on it, and Kenshi never saw the click.
    """

    from kenshi_agent.config import ControlsConfig

    # The warp must not be on by default in relative mode.
    assert ControlsConfig().relative_pointer_warp_enabled is False

    # A zero delta is what the loop sends once it believes it has arrived, which
    # is precisely why a desynchronised start is unrecoverable without a resync.
    assert relative_pointer_delta((651, 185), (651, 185), max_step_pixels=12,
                                  tolerance_pixels=1) == (0, 0)


class DeafKenshi(Win32InputController):
    """Kenshi's window as it was found: in front, and deaf until refocused.

    Even then it hears nothing for its first few frames, for which a tenth of a
    second was enough on the laptop.
    """

    KENSHI, TASKBAR = 10, 20
    FIRST_FRAMES = 0.1

    def __init__(self, *, deaf: bool, taskbar: bool = True) -> None:
        self.user32 = self
        self.focus_before_input = True
        self.post_input_delay_seconds = 0.0
        self._lease_active = False
        self._safety_override_active = False
        self.front = self.KENSHI
        self.deaf = deaf
        self.came_to_front = -1.0
        self.taskbar = taskbar
        self.heard: list[bool] = []

    def _find_window(self) -> int:
        return self.KENSHI

    def FindWindowW(self, name: str, _title: None) -> int | None:
        assert name == "Shell_TrayWnd"
        return self.TASKBAR if self.taskbar else None

    def GetForegroundWindow(self) -> int:
        return self.front

    def ShowWindow(self, _hwnd: int, _how: int) -> bool:
        return True

    def SetForegroundWindow(self, hwnd: int) -> bool:
        if self.front != self.KENSHI and hwnd == self.KENSHI:
            self.deaf = False
            self.came_to_front = time.monotonic()
        self.front = hwnd
        return True

    def _keyboard_input(self, _vk: int, *, key_up: bool) -> object:
        return key_up

    def _send(self, inputs: list[object]) -> None:
        listening = time.monotonic() - self.came_to_front >= self.FIRST_FRAMES
        if self.front == self.KENSHI and not self.deaf and listening:
            self.heard.extend(bool(key_up) for key_up in inputs)


@pytest.mark.parametrize("deaf", [True, False])
def test_kenshi_hears_a_safety_key_even_when_it_had_stopped_listening(deaf: bool) -> None:
    kenshi = DeafKenshi(deaf=deaf)

    receipt = asyncio.run(kenshi.execute_safety(KeyAction(key="f5")))

    assert receipt.executed
    assert kenshi.heard == [False, True]
    assert kenshi.front == kenshi.KENSHI


def test_kenshi_hears_a_key_after_somebody_went_elsewhere_and_back() -> None:
    kenshi = DeafKenshi(deaf=True)

    async def press() -> None:
        asyncio.get_running_loop().call_later(0.15, setattr, kenshi, "front", 99)
        await kenshi.execute_safety(KeyAction(key="f5"))

    asyncio.run(press())

    assert kenshi.heard == [False, True]


def test_kenshi_hears_a_key_right_after_a_picture_was_taken_of_it() -> None:
    kenshi = DeafKenshi(deaf=False)
    kenshi.front = 99
    kenshi.focus_window()

    asyncio.run(kenshi.execute(KeyAction(key="f5")))

    assert kenshi.heard == [False, True]


def test_a_key_is_not_sent_to_a_kenshi_that_never_stays_in_front() -> None:
    class Restless(DeafKenshi):
        def SetForegroundWindow(self, hwnd: int) -> bool:
            asyncio.get_running_loop().call_soon(setattr, self, "front", 99)
            return super().SetForegroundWindow(hwnd)

    kenshi = Restless(deaf=False)
    kenshi.front = 99

    with pytest.raises(RuntimeError, match="did not stay in front"):
        asyncio.run(kenshi.execute(KeyAction(key="f5")))

    assert kenshi.heard == []


def test_a_safety_key_is_still_sent_where_there_is_no_taskbar() -> None:
    kenshi = DeafKenshi(deaf=False, taskbar=False)

    asyncio.run(kenshi.execute_safety(KeyAction(key="f5")))

    assert kenshi.heard == [False, True]


class BorrowedDesktop(DeafKenshi):
    """Somebody works in another window while the agent borrows the keyboard."""

    THEIRS, THEIR_NEXT = 30, 40

    def __init__(self, *, they_switch: bool) -> None:
        super().__init__(deaf=True)
        self.front = self.THEIRS
        self.they_switch = they_switch
        self.polite_input_enabled = True
        self.pointer_mode = "relative"
        self.restore_foreground_after_input = True
        self.restore_cursor_after_input = True
        self.alt_tab_after_input = False
        self._lease_interrupted = False
        self.their_last_input = 5

    def SetForegroundWindow(self, hwnd: int) -> bool:
        super().SetForegroundWindow(hwnd)
        if hwnd == self.TASKBAR and self.they_switch:
            asyncio.get_running_loop().call_soon(setattr, self, "front", self.THEIR_NEXT)
        return True

    def IsWindow(self, _hwnd: int) -> bool:
        return True

    def _last_input_tick(self) -> int:
        return self.their_last_input

    def _cursor_position(self) -> tuple[int, int]:
        return (0, 0)

    def _send(self, inputs: list[object]) -> None:
        super()._send(inputs)
        self._mark_agent_input()


@pytest.mark.parametrize(
    ("they_switch", "left_in_front"),
    [(False, BorrowedDesktop.THEIRS), (True, BorrowedDesktop.THEIR_NEXT)],
)
def test_waking_kenshi_is_not_taken_for_somebody_taking_over(
    they_switch: bool, left_in_front: int
) -> None:
    desktop = BorrowedDesktop(they_switch=they_switch)

    async def press() -> None:
        async with desktop.safety_input_lease():
            await desktop.execute_safety(KeyAction(key="space"))

    asyncio.run(press())

    assert desktop.heard == [False, True]
    assert desktop._lease_interrupted is they_switch
    assert desktop.front == left_in_front


def test_a_window_they_chose_before_the_wake_is_the_one_they_get_back() -> None:
    desktop = BorrowedDesktop(they_switch=False)

    async def press() -> None:
        async with desktop.safety_input_lease():
            desktop.front = desktop.THEIR_NEXT
            desktop.their_last_input += 1
            await desktop.execute_safety(KeyAction(key="space"))

    asyncio.run(press())

    assert desktop.heard == [False, True]
    assert desktop._lease_interrupted
    assert desktop.front == desktop.THEIR_NEXT
