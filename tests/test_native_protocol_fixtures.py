"""Golden native-command documents shared with the C++ conformance target."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from kenshi_agent.core.telemetry import (
    NativeCommandAcknowledgement,
    WorldTarget,
)
from kenshi_agent.core.transport import NativeCommandRequest

REPO = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures" / "native_commands"


def test_python_accepts_targetless_direction_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_direction_request.json").read_bytes()
    )

    assert request.command == "move_in_direction"
    assert request.target_id == ""
    assert request.bearing_degrees == 90.0
    assert request.distance_units == 250.0


def test_python_accepts_targeted_request_fixture_with_no_direction_payload() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_targeted_request.json").read_bytes()
    )

    assert request.command == "move_to_character"
    assert request.selected_character_ids == [
        "entity-selected",
        "entity-companion",
    ]
    assert request.target_id == "entity-destination"
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_exact_known_map_destination_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_map_travel_request.json").read_bytes()
    )

    assert request.command == "travel_to_map_destination"
    assert request.selected_character_ids == [
        "entity-selected",
        "entity-companion",
    ]
    assert request.target_id == "entity-known-town"
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_go_to_place_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_go_to_place_request.json").read_bytes()
    )

    assert request.command == "go_to_place"
    assert request.selected_character_ids == ["entity-selected", "entity-companion"]
    assert request.target_id == "entity-bar"


def test_python_accepts_exact_squad_selection_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_squad_selection_request.json").read_bytes()
    )

    assert request.command == "select_squad_member"
    assert request.selected_character_ids == ["entity-bark", "entity-plant"]
    assert request.target_id == "entity-plant"


def test_python_accepts_object_order_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_object_order_request.json").read_bytes()
    )

    assert request.command == "perform_object_order"
    assert request.selected_character_ids == ["entity-selected"]
    assert request.target_id == "entity-bar-bed-01"
    assert str(request.context_action) == "use_bed_order"


@pytest.mark.parametrize(
    ("fixture", "command", "target_id", "destination_id"),
    [
        (
            "valid_add_squad_selection_request.json",
            "add_squad_member_to_selection",
            "entity-plant",
            "",
        ),
        (
            "valid_remove_squad_selection_request.json",
            "remove_squad_member_from_selection",
            "entity-plant",
            "",
        ),
        (
            "valid_select_platoon_request.json",
            "select_platoon",
            "platoon-Nameless_1",
            "",
        ),
        (
            "valid_assign_platoon_request.json",
            "assign_character_to_platoon",
            "entity-plant",
            "platoon-Nameless_0",
        ),
        (
            "valid_split_platoon_request.json",
            "split_character_to_new_platoon",
            "entity-plant",
            "",
        ),
        (
            "valid_clear_character_jobs_request.json",
            "clear_character_jobs",
            "entity-plant",
            "",
        ),
    ],
)
def test_python_accepts_squad_platoon_and_job_clearing_request_fixtures(
    fixture: str,
    command: str,
    target_id: str,
    destination_id: str,
) -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / fixture).read_bytes()
    )

    assert request.command == command
    assert request.target_id == target_id
    assert request.destination_id == destination_id


def test_python_accepts_exact_dialogue_approach_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_approach_request.json").read_bytes()
    )

    assert request.command == "approach_confirmed_vendor"
    assert request.selected_character_ids == [
        "entity-selected",
        "entity-companion",
    ]
    assert request.target_id == "entity-dialogue-target"
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_parameterless_building_exit_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_exit_building_request.json").read_bytes()
    )

    assert request.command == "exit_current_building"
    assert request.target_id == ""
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_game_wide_interface_close_with_empty_selection() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_close_active_interface_request.json").read_bytes()
    )

    assert request.command == "close_active_interface"
    assert request.selected_character_ids == []
    assert request.target_id == ""


def test_python_accepts_character_editor_confirmation_with_empty_selection() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_confirm_character_editor_request.json").read_bytes()
    )

    assert request.command == "confirm_character_editor"
    assert request.selected_character_ids == []
    assert request.target_id == ""


@pytest.mark.parametrize(
    ("fixture", "command", "save_name", "game_start_id"),
    [
        ("valid_continue_game_request.json", "continue_game", "", ""),
        (
            "valid_load_game_request.json",
            "load_game",
            "KenshiAgentScenario",
            "",
        ),
        (
            "valid_new_game_request.json",
            "new_game",
            "",
            "kae-03-broke-pair",
        ),
    ],
)
def test_python_accepts_exact_native_startup_request_fixtures(
    fixture: str,
    command: str,
    save_name: str,
    game_start_id: str,
) -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / fixture).read_bytes()
    )

    assert request.command == command
    assert request.selected_character_ids == []
    assert request.save_name == save_name
    assert request.game_start_id == game_start_id


def test_python_accepts_exact_context_action_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_context_action_request.json").read_bytes()
    )

    assert request.command == "perform_context_action"
    assert request.context_action == "operate"
    assert request.target_id == "entity-natural-resource"
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_exact_first_aid_context_action_request_fixture() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_first_aid_context_action_request.json").read_bytes()
    )

    assert request.command == "perform_context_action"
    assert request.context_action == "first_aid"
    assert request.target_id == "entity-injured-squadmate"


def test_python_accepts_body_shift_fixture_without_a_selected_recipient() -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / "valid_body_shift_request.json").read_bytes()
    )

    assert request.command == "shift_into_body"
    assert request.selected_character_ids == []
    assert request.target_id == "entity-body-to-enter"


@pytest.mark.parametrize(
    ("fixture", "command"),
    [
        ("valid_resource_production_request.json", "produce_resource_output"),
    ],
)
def test_python_accepts_exact_resource_workflow_request_fixtures(
    fixture: str,
    command: str,
) -> None:
    request = NativeCommandRequest.model_validate_json(
        (FIXTURES / fixture).read_bytes()
    )

    assert request.command == command
    assert request.target_id == "entity-natural-resource"
    assert request.bearing_degrees == 0.0
    assert request.distance_units == 0.0


def test_python_accepts_reviewed_natural_resource_fixture() -> None:
    target = WorldTarget.model_validate_json(
        (FIXTURES / "valid_natural_resource.json").read_bytes()
    )

    assert target.id == "entity-natural-resource"
    assert target.context_actions == ["operate"]
    assert target.machine is not None
    assert target.machine.production is not None
    assert target.machine.production.output_capacity == 5


def test_the_mods_own_protocol_checks_pass(tmp_path: Path) -> None:
    """Build and run the program the laptop build runs, where this computer can.

    A saved example that no longer matched the serializer used to be found only
    by the Windows build. Set BOOST_INCLUDEDIR if Boost is not installed.
    """

    compiler = shutil.which("g++")
    boost = Path(os.environ.get("BOOST_INCLUDEDIR", "/usr/include"))
    if compiler is None or not (boost / "boost/property_tree/ptree.hpp").is_file():
        pytest.skip("needs g++ and the Boost headers")
    program = tmp_path / "protocol_tests"
    built = subprocess.run(
        [
            compiler,
            "-std=c++11",
            "-w",
            f"-I{boost}",
            str(REPO / "native/KenshiAgentTelemetry/NativeCommandProtocolTests.cpp"),
            "-o",
            str(program),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, built.stderr[-4000:]

    fixtures = REPO / "tests/fixtures"
    ran = subprocess.run(
        [
            str(program),
            f"{fixtures / 'native_commands'}/",
            f"{REPO / 'game_sources/research'}/",
            f"{fixtures / 'protocol_2'}/",
            f"{fixtures / 'native_telemetry'}/",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr


def test_python_rejects_direction_request_that_smuggles_a_target() -> None:
    with pytest.raises(ValidationError, match="must not name a target"):
        NativeCommandRequest.model_validate_json(
            (FIXTURES / "invalid_direction_target_request.json").read_bytes()
        )


def test_python_accepts_direction_acknowledgement_with_matching_identity() -> None:
    acknowledgement = NativeCommandAcknowledgement.model_validate_json(
        (FIXTURES / "valid_direction_acknowledgement.json").read_bytes()
    )

    assert acknowledgement.command == "move_in_direction"
    assert acknowledgement.target_id == ""
    assert acknowledgement.bearing_degrees == 90.0
    assert acknowledgement.distance_units == 250.0
