from __future__ import annotations

from collections.abc import Iterable

from .control.base import InputController

TERMINAL_WINDOW_EVENT_PREFIX = "terminal_window_detected: "

# Whole titles: these are read off every window on the desktop, and somebody may
# have a page about a Kenshi crash open in a browser.
_TERMINAL_WINDOW_TITLES = frozenset(
    {
        "bad stuff",
        "kenshi has crashed",
        "re_kenshi crash reporter",
        "steam - error",
        "steam dll error",
    }
)


def terminal_window_title(controller: InputController) -> str | None:
    """Return the exact visible title that proves Kenshi cannot continue."""

    for title in controller.visible_window_titles():
        if title.strip().casefold() in _TERMINAL_WINDOW_TITLES:
            return title
    return None


def terminal_window_event(title: str) -> str:
    return TERMINAL_WINDOW_EVENT_PREFIX + title


def terminal_window_from_events(events: Iterable[str]) -> str | None:
    for event in events:
        if event.startswith(TERMINAL_WINDOW_EVENT_PREFIX):
            return event.removeprefix(TERMINAL_WINDOW_EVENT_PREFIX)
    return None
