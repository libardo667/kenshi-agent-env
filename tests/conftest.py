"""Keep whoever runs the tests out of them.

A person's `.env` or shell can choose a hosted model and hold its key. Without
this, a test that plays the demo would spend their money.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kenshi_agent import application

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _nobodys_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("KENSHI_AGENT_"):
            monkeypatch.delenv(name)
    # Set rather than removed: a child process that reads `.env` keeps these.
    monkeypatch.setenv("KENSHI_AGENT_PLANNER", "heuristic")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    load = application.load_dotenv

    def load_only_a_tests_own(*, dotenv_path: Path, override: bool) -> bool:
        if dotenv_path.resolve().parent == ROOT:
            return False
        return load(dotenv_path=dotenv_path, override=override)

    monkeypatch.setattr(application, "load_dotenv", load_only_a_tests_own)
