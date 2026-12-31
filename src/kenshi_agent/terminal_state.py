from __future__ import annotations

from collections.abc import Iterable

from .control.base import InputController

TERMINAL_WINDOW_EVENT_PREFIX = "terminal_window_detected: "

# Whole titles: these are read off every window on the desktop, and somebody may
# have a page about a Kenshi crash open in a browser.
CRASH_WINDOW_TITLES = frozenset(
    {
        "bad stuff",
        "kenshi has crashed",
        "re_kenshi crash reporter",
    }
)
# Steam shows these about any game, so they can appear while Kenshi runs well.
_STEAM_ERROR_TITLES = frozenset({"steam - error", "steam dll error"})


def terminal_window_title(controller: InputController) -> str | None:
    """The title of a window that keeps Kenshi from starting or continuing."""

    return _visible_title(controller, CRASH_WINDOW_TITLES | _STEAM_ERROR_TITLES)


def crash_window_title(controller: InputController) -> str | None:
    """The title of a window that Kenshi shows only once it has crashed."""

    return _visible_title(controller, CRASH_WINDOW_TITLES)


def _visible_title(controller: InputController, titles: frozenset[str]) -> str | None:
    for title in controller.visible_window_titles():
        if title.strip().casefold() in titles:
            return title
    return None


def terminal_window_event(title: str) -> str:
    return TERMINAL_WINDOW_EVENT_PREFIX + title


def terminal_window_from_events(events: Iterable[str]) -> str | None:
    for event in events:
        if event.startswith(TERMINAL_WINDOW_EVENT_PREFIX):
            return event.removeprefix(TERMINAL_WINDOW_EVENT_PREFIX)
    return None
