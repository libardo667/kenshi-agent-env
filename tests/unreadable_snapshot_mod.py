"""A stand-in for the mod that still obeys, but whose snapshot does not validate."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from kenshi_agent.core.telemetry import (
    GameState,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
    TelemetrySnapshot,
)


class UnreadableSnapshotMod:
    def __init__(self, folder: Path) -> None:
        self.telemetry_path = folder / "telemetry.latest.json"
        self.request_path = folder / "native_command.request.json"
        self.paused = False
        self.sequence = 1
        self._answered: list[NativeCommandAcknowledgement] = []
        self.publish()

    def publish(self) -> None:
        self.sequence += 1
        payload = TelemetrySnapshot(
            sequence=self.sequence,
            captured_at=datetime.now(UTC),
            identity_session_id="session-1",
            capabilities=["game.pause"],
            game=GameState(loaded=True, paused=self.paused),
            controller_commands=NativeControlState(
                available=True, commands=self._answered
            ),
        ).model_dump(mode="json")
        payload["roster"] = [{"id": "somebody", "name": "Somebody", "work": {"odd": 1}}]
        written = self.telemetry_path.with_suffix(".tmp")
        written.write_text(json.dumps(payload), encoding="utf-8")
        written.replace(self.telemetry_path)

    async def answer(self) -> None:
        while True:
            if self.request_path.exists():
                request = json.loads(self.request_path.read_text(encoding="utf-8"))
                self.request_path.unlink()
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
