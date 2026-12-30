from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from .core.transport import NativeCommandRequest

NATIVE_APPROACH_WIRE_COMMAND: Literal["approach_confirmed_vendor"] = (
    "approach_confirmed_vendor"
)
NATIVE_CONTINUE_GAME_WIRE_COMMAND: Literal["continue_game"] = "continue_game"
NATIVE_LOAD_GAME_WIRE_COMMAND: Literal["load_game"] = "load_game"
NATIVE_NEW_GAME_WIRE_COMMAND: Literal["new_game"] = "new_game"
NATIVE_SQUAD_SELECTION_WIRE_COMMAND: Literal["select_squad_member"] = (
    "select_squad_member"
)
NATIVE_ADD_SQUAD_SELECTION_WIRE_COMMAND: Literal["add_squad_member_to_selection"] = (
    "add_squad_member_to_selection"
)
NATIVE_REMOVE_SQUAD_SELECTION_WIRE_COMMAND: Literal[
    "remove_squad_member_from_selection"
] = "remove_squad_member_from_selection"
NATIVE_SELECT_PLATOON_WIRE_COMMAND: Literal["select_platoon"] = "select_platoon"
NATIVE_ASSIGN_PLATOON_WIRE_COMMAND: Literal["assign_character_to_platoon"] = (
    "assign_character_to_platoon"
)
NATIVE_SPLIT_PLATOON_WIRE_COMMAND: Literal["split_character_to_new_platoon"] = (
    "split_character_to_new_platoon"
)
NATIVE_CLEAR_CHARACTER_JOBS_WIRE_COMMAND: Literal["clear_character_jobs"] = (
    "clear_character_jobs"
)
NATIVE_SQUAD_REGROUP_WIRE_COMMAND: Literal["regroup_with_squad_member"] = (
    "regroup_with_squad_member"
)
NATIVE_DIRECTION_WIRE_COMMAND: Literal["move_in_direction"] = "move_in_direction"
NATIVE_MOVE_WIRE_COMMAND: Literal["move_to_character"] = "move_to_character"
NATIVE_SHIFT_BODY_WIRE_COMMAND: Literal["shift_into_body"] = "shift_into_body"
NATIVE_MAP_TRAVEL_WIRE_COMMAND: Literal["travel_to_map_destination"] = (
    "travel_to_map_destination"
)
NATIVE_GO_TO_PLACE_WIRE_COMMAND: Literal["go_to_place"] = "go_to_place"
NATIVE_EXIT_BUILDING_WIRE_COMMAND: Literal["exit_current_building"] = (
    "exit_current_building"
)
NATIVE_CONTEXT_ACTION_WIRE_COMMAND: Literal["perform_context_action"] = (
    "perform_context_action"
)
NATIVE_CHARACTER_ORDER_WIRE_COMMAND: Literal["perform_character_order"] = (
    "perform_character_order"
)
NATIVE_OBJECT_ORDER_WIRE_COMMAND: Literal["perform_object_order"] = (
    "perform_object_order"
)
NATIVE_PRODUCE_RESOURCE_WIRE_COMMAND: Literal["produce_resource_output"] = (
    "produce_resource_output"
)
NATIVE_TRANSFER_WIRE_COMMAND: Literal["transfer_item"] = "transfer_item"
NATIVE_TRADE_WINDOW_WIRE_COMMAND: Literal["open_trade_window"] = "open_trade_window"
NATIVE_CLOSE_INTERFACE_WIRE_COMMAND: Literal["close_active_interface"] = (
    "close_active_interface"
)
NATIVE_CONFIRM_CHARACTER_EDITOR_WIRE_COMMAND: Literal["confirm_character_editor"] = (
    "confirm_character_editor"
)
NATIVE_ACTIVATE_UI_CONTROL_WIRE_COMMAND: Literal["activate_ui_control"] = (
    "activate_ui_control"
)
NATIVE_DIALOGUE_OPTION_WIRE_COMMAND: Literal["select_dialogue_option"] = (
    "select_dialogue_option"
)
NATIVE_RESOURCE_SURVEY_WIRE_COMMAND: Literal["survey_local_resources"] = (
    "survey_local_resources"
)


def write_native_command_request_atomic(
    path: Path,
    request: NativeCommandRequest,
) -> None:
    """Atomically publish one complete, strictly validated native request."""

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = request.model_dump_json(indent=2).encode("utf-8")
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
