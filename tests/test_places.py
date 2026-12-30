"""The buildings around the squad, and going into one."""

import asyncio
import json
from itertools import chain, combinations
from pathlib import Path

import pytest
from operation_test_support import execute_operation
from test_affordances import _observation
from test_live_env import _authorized_for, native_vendor_environment

from kenshi_agent.advisor import advisor_world_payload
from kenshi_agent.affordances import (
    enumerate_affordance_set,
    offered_affordances,
)
from kenshi_agent.core.affordance import AffordanceSourceCompletenessStatus
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import GoToPlaceAction
from kenshi_agent.core.telemetry import (
    CharacterState,
    Place,
    TelemetrySnapshot,
    UIState,
)
from kenshi_agent.core.transport import CommandDispatchContext
from kenshi_agent.planner_context import render_planner_payload

PLACE_CAPABILITIES = [
    "control.go_to_place",
    "game.pause",
    "identity.stable_handles",
    "world.places",
]
SQUAD = ("actor-1", "actor-2", "actor-3")


def _subsets(items: tuple[str, ...]) -> list[tuple[str, ...]]:
    return list(
        chain.from_iterable(combinations(items, size) for size in range(len(items) + 1))
    )


def _place(place_id: str, *, inside: tuple[str, ...] = (), **fields: object) -> Place:
    return Place.model_validate(
        {
            "id": place_id,
            "name": "Longhouse",
            "public": True,
            "for_sale": False,
            "locked": False,
            "squad_inside_ids": list(inside),
            "distance": 100.0,
            **fields,
        }
    )


def _town(
    places: list[Place],
    *,
    selected: tuple[str, ...] = SQUAD[:1],
    unconscious: tuple[str, ...] = (),
    down: tuple[str, ...] = (),
) -> Observation:
    observation = _observation(
        capabilities=PLACE_CAPABILITIES,
        roster=[
            CharacterState(
                id=member,
                name=member,
                alive=True,
                conscious=member not in unconscious,
                down=member in down,
            )
            for member in SQUAD
        ],
        primary_character_id=selected[0] if selected else None,
        selected_character_ids=list(selected),
    )
    assert observation.telemetry is not None
    observation.telemetry.places = places
    observation.telemetry.places_complete = True
    return observation


def _offered_place_ids(observation: Observation) -> list[str]:
    return [
        str(offer.operation_arguments["place_id"])
        for offer in offered_affordances(observation)
        if offer.operation_kind == "go_to_place"
    ]


@pytest.mark.parametrize("selected", _subsets(SQUAD))
def test_a_place_is_offered_until_everybody_selected_is_in_it(
    selected: tuple[str, ...],
) -> None:
    places = [
        _place("place-" + "+".join(inside), inside=inside) for inside in _subsets(SQUAD)
    ]

    offered = _offered_place_ids(_town(places, selected=selected))

    assert sorted(offered) == sorted(
        place.id
        for place in places
        if any(member not in place.squad_inside_ids for member in selected)
    )


def test_only_somebody_who_cannot_move_at_all_holds_the_order_back() -> None:
    places = [_place("bar")]

    assert _offered_place_ids(_town(places, unconscious=("actor-1",))) == []
    # Somebody on the ground can still crawl, and the unselected are not asked.
    assert _offered_place_ids(_town(places, down=("actor-1",))) == ["bar"]
    assert _offered_place_ids(_town(places, unconscious=("actor-2",))) == ["bar"]


def test_a_whole_city_is_offered() -> None:
    places = [_place(f"place-{index}", distance=float(index)) for index in range(700)]
    observation = _town(places)

    assert len(_offered_place_ids(observation)) == len(places)
    # What was offered is also written to the run record.
    evidence = enumerate_affordance_set(observation).as_evidence(context_id="pc-1")
    assert sum(offer.operation_kind == "go_to_place" for offer in evidence.offers) == 700


def test_the_planner_can_tell_places_apart() -> None:
    observation = _town(
        [
            _place("bar", name="Bar", use="bar", keeper="Carp", distance=40.0),
            _place("shop", name="General Shop", use="shop", keeper="Moss"),
            _place("house", locked=True, public=False),
        ]
    )

    described = {
        offer.operation_arguments["place_id"]: (offer.semantic, offer.description)
        for offer in offered_affordances(observation)
        if offer.operation_kind == "go_to_place"
    }

    assert described["bar"] == (
        "go_inside",
        "Go into the bar 'Bar', run by Carp. 40 units away.",
    )
    assert described["shop"][1].startswith("Go into the shop 'General Shop', run by Moss.")
    semantic, description = described["house"]
    assert semantic == "go_to_locked_door"
    assert "locked" in description


MAP_AND_PLACE_CAPABILITIES = [
    *PLACE_CAPABILITIES,
    "control.travel_to_map_destination",
    "world.known_map_destinations",
]
# Every flag that says whether a list the choices are made from is whole. Taken
# from the models, so a list added later is held to the same rule.
LIST_FLAGS = sorted(
    [("telemetry", name) for name in TelemetrySnapshot.model_fields if name.endswith("_complete")]
    + [("ui", name) for name in UIState.model_fields if name.endswith("_complete")]
)


# The lists each kind of choice is made from.
MADE_FROM = {
    "body_shift": {"nearby_entities"},
    "character_orders": {"nearby_entities", "world_targets"},
    "characters": {"nearby_entities", "platoons", "roster", "selected_character_ids"},
    "context_orders": {"discovered_objects", "nearby_entities", "world_targets"},
    "dialogue_targets": {"nearby_entities"},
    "item_transfers": {"open_inventories"},
    "map": {"known_map_destinations"},
    "native_and_composite": {
        "roster",
        "selected_character_ids",
        "visible_controls",
        "world_targets",
    },
    "places": {"places"},
    "trade_windows": {"discovered_objects", "nearby_entities", "roster", "world_targets"},
}


def _listed(changed: dict[tuple[str, str], bool | None]) -> Observation:
    """A town whose mod says every list is whole, except where it is changed."""

    observation = _town([])
    assert observation.telemetry is not None
    snapshot = observation.telemetry.model_dump(mode="json")
    snapshot["capabilities"] = [
        *MAP_AND_PLACE_CAPABILITIES,
        "platoons.membership",
        "ui.visible_controls",
    ]
    snapshot["platoons"] = [
        {"id": "squad", "name": "Squad", "member_ids": list(SQUAD)},
    ]
    for member in snapshot["roster"]:
        member["platoon_id"] = "squad"
    for owner, name in LIST_FLAGS:
        fields = snapshot if owner == "telemetry" else snapshot["ui"]
        fields[name] = True
        if (owner, name) in changed:
            fields[name] = changed[owner, name]
            if fields[name] is None:
                del fields[name]
    return observation.model_copy(
        update={"telemetry": TelemetrySnapshot.model_validate(snapshot)}
    )


def _told(observation: Observation) -> dict[str, str]:
    """What is not listed in full, as the evidence and both models read it."""

    evidence = enumerate_affordance_set(observation).as_evidence(context_id="pc-1")
    recorded = {
        source.source_adapter: source.status.value
        for source in evidence.source_completeness
        if source.status is not AffordanceSourceCompletenessStatus.COMPLETE
    }
    assert json.loads(render_planner_payload(observation))["partly_known"] == recorded
    assert advisor_world_payload(observation)["partly_known"] == recorded
    return recorded


def test_nothing_is_said_when_every_list_is_whole() -> None:
    assert _told(_listed({})) == {}


@pytest.mark.parametrize("flag", LIST_FLAGS, ids=lambda flag: flag[1])
def test_a_list_nobody_vouched_for_is_never_taken_for_the_whole_world(
    flag: tuple[str, str],
) -> None:
    cut_short = _told(_listed({flag: False}))
    not_said = _told(_listed({flag: None}))

    made_from_it = {
        kind for kind, lists in MADE_FROM.items() if flag[1].removesuffix("_complete") in lists
    }
    assert made_from_it
    assert cut_short == dict.fromkeys(made_from_it, "truncated")
    # Squads have always been reported as not whole when the mod is silent.
    expected = "truncated" if flag[1] == "platoons_complete" else "unknown"
    assert not_said == dict.fromkeys(cut_short, expected)
    # Not knowing is the weaker claim, so it wins when both are true of one kind.
    others = {other: False for other in LIST_FLAGS if other != flag}
    if expected == "unknown":
        both = _told(_listed({**others, flag: None}))
        assert {name for name, status in both.items() if status == "unknown"} == set(cut_short)


@pytest.mark.parametrize(
    ("source_name", "missing"),
    [
        ("places", "world.places"),
        ("places", "control.go_to_place"),
        ("map", "world.known_map_destinations"),
        ("map", "control.travel_to_map_destination"),
    ],
)
def test_a_mod_that_reports_nothing_is_not_an_empty_world(
    source_name: str, missing: str
) -> None:
    observation = _listed({})
    assert observation.telemetry is not None
    observation.telemetry.capabilities.remove(missing)

    assert _told(observation) == {source_name: "unknown"}


def test_the_planner_and_the_adviser_both_see_every_place() -> None:
    places = [
        _place("bar", name="Bar", use="bar", keeper="Carp"),
        _place("home", public=False, residents="Shek family"),
    ]
    observation = _town(places)
    expected = [place.model_dump(mode="json") for place in places]

    assert json.loads(render_planner_payload(observation))["telemetry"]["places"] == expected
    assert advisor_world_payload(observation)["places"] == expected


def test_a_short_context_keeps_the_nearest_places() -> None:
    places = [_place(f"place-{index:03}", distance=float(index)) for index in range(200)]
    observation = _town(places)
    whole = render_planner_payload(observation)

    kept = json.loads(
        render_planner_payload(
            observation,
            max_chars=len(whole) - 10_000,
            max_context_chars=len(whole),
        )
    )["telemetry"]["places"]

    assert 0 < len(kept) < len(places)
    assert [place["id"] for place in kept] == [place.id for place in places[: len(kept)]]


def test_going_to_a_place_sends_one_order_for_that_building(tmp_path: Path) -> None:
    async def scenario() -> None:
        environment, telemetry, controller = native_vendor_environment(tmp_path)
        telemetry.capabilities = PLACE_CAPABILITIES
        telemetry.places = [_place("entity-bar"), _place("entity-shop")]
        initial = await environment.reset()
        action = GoToPlaceAction(place_id="entity-shop")

        transition = await execute_operation(
            environment,
            action,
            command=CommandDispatchContext(
                command_id="cmd-" + "d" * 32,
                based_on_revision=initial.world_revision,
                **_authorized_for(initial, action),
            ),
        )

        assert transition.receipt.executed
        assert controller.request is not None
        assert controller.request.command == "go_to_place"
        assert controller.request.target_id == "entity-shop"
        assert controller.request.selected_character_ids == ["entity-selected"]
        assert controller.actions == []

    asyncio.run(scenario())
