"""What a planner sees of the guide to the game."""

from __future__ import annotations

from pydantic import Field

from .base import StrictModel


class ClosedTopic(StrictModel):
    """A topic that can be opened, and what it is about."""

    name: str = Field(min_length=1, max_length=60)
    about: str = Field(min_length=1, max_length=300)


class OpenTopic(StrictModel):
    """A topic that is open, why it is, and all it says."""

    name: str = Field(min_length=1, max_length=60)
    because: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1)
    # The model opened it, so it stays open for the rest of the run.
    asked_for: bool = False


class TopicGuide(StrictModel):
    """The guide as it lies open right now."""

    open: list[OpenTopic] = Field(default_factory=list)
    closed: list[ClosedTopic] = Field(default_factory=list)
