"""A stand-in for the mod that still obeys, but whose snapshot does not validate."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kenshi_agent.core.telemetry import (
    GameState,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
    TelemetrySnapshot,
    UIState,
)


class UnreadableSnapshotMod:
    def __init__(
        self,
        folder: Path,
        *,
        at_title: bool = False,
        odd_answers: Callable[[dict[str, Any]], None] | None = None,
        loading_seconds: float = 0.0,
        readable: bool = False,
    ) -> None:
        self.telemetry_path = folder / "telemetry.latest.json"
        self.request_path = folder / "native_command.request.json"
        self.paused = False
        self.at_title = at_title
        self.odd_answers = odd_answers
        # Kenshi reports nothing while it loads.
        self.loading_seconds = loading_seconds
        self.loading = False
        self.readable = readable
        self.sequence = 1
        self._answered: list[NativeCommandAcknowledgement] = []
        self.publish()

    def publish(self) -> None:
        self.sequence += 1
        payload = TelemetrySnapshot(
            sequence=self.sequence,
            captured_at=datetime.now(UTC),
            identity_session_id="session-title" if self.at_title else "session-1",
            capabilities=["control.continue_game" if self.at_title else "game.pause"],
            game=GameState(loaded=not self.at_title, paused=self.paused),
            ui=UIState(
                active_screen="title" if self.at_title else "world",
                modal_open=False,
                dialogue_open=False,
            ),
            controller_commands=NativeControlState(
                available=True, commands=self._answered
            ),
        ).model_dump(mode="json")
        if not self.at_title and not self.readable:
            payload["roster"] = [
                {"id": "somebody", "name": "Somebody", "work": {"odd": 1}}
            ]
        if self.odd_answers is not None:
            self.odd_answers(payload["controller_commands"])
        written = self.telemetry_path.with_suffix(".tmp")
        written.write_text(json.dumps(payload), encoding="utf-8")
        written.replace(self.telemetry_path)

    async def answer(self) -> None:
        while True:
            if self.request_path.exists():
                request = json.loads(self.request_path.read_text(encoding="utf-8"))
                self.request_path.unlink()
                if self.at_title:
                    assert request["command"] == "continue_game"
                    self.loading = True
                    await asyncio.sleep(self.loading_seconds)
                    self.loading = False
                    self.at_title = False
                    self.publish()
                    continue
                assert request["command"] == "pause"
                self.paused = request["paused"]
                now = self.sequence + 1
                self._answered = [
                    NativeCommandAcknowledgement(
                        command_id=request["command_id"],
                        command="pause",
                        status=NativeCommandStatus.COMPLETED,
                        reason="world_paused",
                        target_id="",
                        selected_character_ids=request["selected_character_ids"],
                        based_on_telemetry_sequence=request["based_on_revision"][
                            "telemetry_sequence"
                        ],
                        acknowledged_at_telemetry_sequence=now,
                        accepted_at_telemetry_sequence=now,
                        terminal_at_telemetry_sequence=now,
                    )
                ]
            self.publish()
            await asyncio.sleep(0.01)
