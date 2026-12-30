"""The one place that decides what the playing model sees.

An observation arrives describing the world. What reaches a planner is that plus
everything the run knows about itself: what it recently did and how that turned
out, what durable memory makes relevant now, which continuity writes are
degraded, whether an advisor brief may be requested, and the answer to any read
the last planner call asked for.

Assembling that in one place is what keeps an observation model from importing
recall, affordance enumeration, or advisor state to describe itself.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Callable
from typing import Any

from .affordances import (
    AffordanceEnumeration,
    enumerate_affordance_set,
    partly_known_sources,
)
from .config import PlanningConfig
from .continuity import ContinuityLedger
from .continuity_service import ContinuityService
from .core.advisor import AdvisorAvailability
from .core.observation import Observation
from .law import leave_out_what_is_plain, roster_law_digest
from .nutrition import (
    model_facing_telemetry_payload,
    roster_nutrition_digest,
)
from .observation_budget import budget_observation_payload
from .topics import TopicShelf
from .wounds import roster_wound_digest


def planner_affordance_digest(
    observation: Observation,
    *,
    affordance_set: AffordanceEnumeration | None = None,
) -> list[dict[str, Any]]:
    """Project the one runtime-authored action surface for the playing model."""

    enumeration = affordance_set or enumerate_affordance_set(observation)
    offers = enumeration.offers
    semantic_counts = Counter(offer.semantic for offer in offers)
    digest: list[dict[str, Any]] = []
    for offer in offers:
        projected = offer.planner_digest()
        target_id_required = semantic_counts[offer.semantic] > 1
        projected["target_id_required"] = target_id_required
        target = projected.get("target")
        if isinstance(target, dict) and not target_id_required:
            # A target id is a disambiguator in the planner language, not a
            # second copy of runtime identity. Asking the model to reproduce a
            # 100-character engine handle when the semantic already names one
            # exact offer created deterministic transcription failures. Keep
            # label and kind visible for reasoning; runtime resolution still
            # binds the sole current offer to its full engine-owned identity.
            target["target_id"] = None
        digest.append(projected)
    return digest


def planner_nutrition_digest(observation: Observation) -> dict[str, Any]:
    """Interpret the native nutrition reserve for the player roster."""

    if observation.telemetry is None:
        return {}
    return roster_nutrition_digest(
        observation.telemetry.roster,
        observation.telemetry.selected_character_ids,
    )


def planner_wound_digest(observation: Observation) -> dict[str, Any]:
    """Explain the squad's wounds: what heals, what worsens, and who is out."""

    if observation.telemetry is None:
        return {}
    return roster_wound_digest(observation.telemetry.roster)


def planner_law_digest(observation: Observation) -> dict[str, Any]:
    """Explain how the squad stands with the law, and what it carries that is not its."""

    if observation.telemetry is None:
        return {}
    return roster_law_digest(observation.telemetry.roster)


def _planner_json(value: Any) -> str:
    """Render the canonical compact planner document."""

    # pragma: no mutate start
    return json.dumps(
        value,
        separators=(",", ":"),
        # `json.dumps` treats None exactly like False for this flag.
        ensure_ascii=False,
    )
    # pragma: no mutate end


def _strip_widget_prefix(widget_name: str | None) -> str | None:
    if not widget_name:
        return None
    if "_" in widget_name:
        prefix, suffix = widget_name.split("_", 1)
        if prefix and suffix and all(
            ch in "0123456789ABCDEFabcdef," for ch in prefix
        ):
            return suffix
    return widget_name


def _project_open_windows(visible_controls: Any) -> list[dict[str, Any]]:
    """Project open UI windows and their semantic controls without pointer bounds."""

    if not isinstance(visible_controls, list):
        return []
    windows: dict[str, dict[str, Any]] = {}
    for raw in visible_controls:
        if not isinstance(raw, dict):
            continue
        window_name = raw.get("window")
        if not isinstance(window_name, str) or not window_name:
            continue
        role = raw.get("role")
        if role not in {"text", "button"}:
            continue
        entry = windows.setdefault(
            window_name,
            {"window": window_name, "texts": [], "controls": []},
        )
        label = raw.get("label") if isinstance(raw.get("label"), str) else ""
        section = (
            raw.get("section")
            if isinstance(raw.get("section"), str) and raw.get("section")
            else None
        )
        if role == "text":
            if not label or label == window_name:
                continue
            rendered = (
                f"{section}: {label}"
                if section and section != label and not label.startswith(section)
                else label
            )
            if rendered not in entry["texts"]:
                entry["texts"].append(rendered)
        elif role == "button":
            control_name = (
                _strip_widget_prefix(
                    raw.get("widget_name")
                    if isinstance(raw.get("widget_name"), str)
                    else None
                )
                or label
            )
            button_info: dict[str, Any] = {
                "control": control_name,
                "enabled": bool(raw.get("enabled", True)),
            }
            if label and _strip_widget_prefix(label) != control_name:
                button_info["label"] = label
            if section:
                button_info["section"] = section
            if raw.get("selected") is not None:
                button_info["selected"] = bool(raw.get("selected"))
            entry["controls"].append(button_info)

    projected: list[dict[str, Any]] = []
    for entry in windows.values():
        window_payload: dict[str, Any] = {"window": entry["window"]}
        if entry["texts"]:
            window_payload["texts"] = entry["texts"]
        if entry["controls"]:
            window_payload["controls"] = entry["controls"]
        if len(window_payload) > 1:
            projected.append(window_payload)
    return projected


def _xz_coords(position: Any) -> tuple[float, float] | None:
    if not isinstance(position, dict):
        return None
    x = position.get("x")
    z = position.get("z")
    if (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and isinstance(z, (int, float))
        and not isinstance(z, bool)
    ):
        return float(x), float(z)
    return None


def _drop_repeated_machines(telemetry: dict[str, Any]) -> None:
    """State each machine's reading once, and nothing for what is not a machine."""

    already_shown: set[object] = set()
    for listed in ("world_targets", "discovered_objects"):
        for entry in telemetry.get(listed) or ():
            if not isinstance(entry, dict) or "machine" not in entry:
                continue
            if entry["machine"] is None or entry.get("id") in already_shown:
                del entry["machine"]
            else:
                already_shown.add(entry.get("id"))


def _project_planner_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Remove deterministic runtime mechanics from the playing-model view."""

    telemetry = payload.get("telemetry")
    if not isinstance(telemetry, dict):
        return payload
    telemetry["capabilities"] = []
    _drop_repeated_machines(telemetry)
    leave_out_what_is_plain(telemetry)
    roster = telemetry.get("roster")
    if isinstance(roster, list):
        primary_id = telemetry.get("primary_character_id")
        selected_ids = set(telemetry.get("selected_character_ids") or ())
        primary_coords: tuple[float, float] | None = None
        for character in roster:
            if isinstance(character, dict) and character.get("id") == primary_id:
                primary_coords = _xz_coords(character.get("position"))
                break
        selected_coords: list[tuple[float, float]] = []
        for character in roster:
            if not isinstance(character, dict):
                continue
            # roster_wounds says all of this, with what it means.
            character.pop("body_parts", None)
            coords = _xz_coords(character.get("position"))
            if primary_coords is not None and coords is not None:
                character["distance_from_primary"] = (
                    0.0
                    if character.get("id") == primary_id
                    else round(
                        math.hypot(
                            coords[0] - primary_coords[0],
                            coords[1] - primary_coords[1],
                        ),
                        1,
                    )
                )
            else:
                character["distance_from_primary"] = None
            if character.get("id") in selected_ids and coords is not None:
                selected_coords.append(coords)
        if len(selected_coords) >= 2:
            max_spread = 0.0
            for idx, (x1, z1) in enumerate(selected_coords):
                for x2, z2 in selected_coords[idx + 1 :]:
                    max_spread = max(max_spread, math.hypot(x1 - x2, z1 - z2))
            telemetry["selection_max_spread_units"] = round(max_spread, 1)
        elif len(selected_coords) == 1:
            telemetry["selection_max_spread_units"] = 0.0
        else:
            telemetry["selection_max_spread_units"] = None
    ui = telemetry.get("ui")
    if isinstance(ui, dict) and ui.get("visible_controls") is not None:
        open_windows = _project_open_windows(ui.get("visible_controls"))
        if open_windows:
            ui["open_windows"] = open_windows
        ui["visible_controls"] = []
    native = telemetry.get("controller_commands")
    if isinstance(native, dict):
        native.update(
            {
                "commands": [],
                "last_command_sequence": 0,
                "last_command": None,
                "last_result": None,
                "last_target": None,
                "last_target_id": None,
            }
        )
    return payload


def render_planner_payload(
    observation: Observation,
    *,
    affordance_set: AffordanceEnumeration | None = None,
    max_chars: int | None = None,
    max_context_chars: int | None = None,
    measure: Callable[[str], int] = len,
    measurement: str = "characters",
) -> str:
    """Render one authored observation within its soft and hard envelopes."""

    payload = observation.model_dump(mode="json", exclude={"screenshot_path"})
    payload["telemetry"] = model_facing_telemetry_payload(payload.get("telemetry"))
    payload["affordances"] = planner_affordance_digest(
        observation,
        affordance_set=affordance_set,
    )
    payload["partly_known"] = partly_known_sources(observation)
    payload["roster_nutrition"] = planner_nutrition_digest(observation)
    payload["roster_wounds"] = planner_wound_digest(observation)
    payload["roster_law"] = planner_law_digest(observation)
    payload = _project_planner_payload(payload)
    if max_chars is None and max_context_chars is None:
        return _planner_json(payload)
    if max_chars is None:
        assert max_context_chars is not None
        max_chars = max_context_chars
    if max_context_chars is None:
        max_context_chars = max_chars

    text = _planner_json(payload)
    return budget_observation_payload(
        payload,
        full_text=text,
        max_chars=min(max_chars, max_context_chars),
        hard_max_chars=max_context_chars,
        measure=measure,
        measurement=measurement,
    )


class PlannerContextAssembler:
    """Decorate a world observation into the payload a planner may read."""

    def __init__(
        self,
        *,
        continuity: ContinuityService,
        ledger: ContinuityLedger,
        planning_config: PlanningConfig,
        advisor_availability: Callable[[Observation], AdvisorAvailability],
        topics: TopicShelf | None = None,
    ) -> None:
        self._continuity = continuity
        self._ledger = ledger
        self._planning_config = planning_config
        self._advisor_availability = advisor_availability
        self._topics = topics

    def decorate(self, observation: Observation) -> Observation:
        """Return the same world, described with everything the run knows."""

        authority = self._continuity.authority
        updates: dict[str, object] = {
            "recent_action_outcomes": self._ledger.recent_action_outcomes,
            "recent_plan_outcomes": self._ledger.recent_plan_outcomes,
            "recent_continuity_receipts": self._continuity.recent_receipts,
            "recent_fieldbook_receipts": self._continuity.recent_fieldbook_receipts,
            "continuity_writes_degraded_reason": authority.writes_degraded_reason,
            "continuity_reads_degraded_reason": authority.reads_degraded_reason,
            "memory_search": self._continuity.pending_memory_search,
            "fieldbook_read": self._continuity.pending_fieldbook_read,
            "fieldbook_projects": [],
            "active_fieldbook_project": None,
        }
        if self._topics is not None:
            updates["topics"] = self._topics.guide(observation.telemetry)
        recalled = self._continuity.recall(observation)
        if recalled is not None:
            updates["memories"] = recalled.records
            updates["memory_recall"] = recalled.summary
            updates["continuity_reads_degraded_reason"] = recalled.reads_degraded_reason
            updates["continuity_writes_degraded_reason"] = recalled.writes_degraded_reason
            projects, active = self._continuity.fieldbook_index(observation)
            updates["fieldbook_projects"] = projects
            updates["active_fieldbook_project"] = active
            # The index read can quarantine reads, so re-read the reasons after it.
            if authority.reads_degraded_reason is not None:
                updates["continuity_reads_degraded_reason"] = authority.reads_degraded_reason
                updates["continuity_writes_degraded_reason"] = authority.writes_degraded_reason
        decorated = observation.model_copy(update=updates)
        return decorated.model_copy(
            update={"advisor": self._advisor_availability(decorated)}
        )
