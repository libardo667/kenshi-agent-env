"""What the agent is told about owners, crimes, bounties and jail.

The two fixtures are what the mod writes; its own portable test produces the same
two files, so neither side can change the names alone.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kenshi_agent.advisor import advisor_state_fingerprint, advisor_world_payload
from kenshi_agent.affordances import AffordanceOffer, enumerate_affordance_set
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.planning import ControlMode
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    CharacterState,
    DiscoveredObject,
    GameState,
    InventoryItem,
    InventorySectionView,
    InventorySlotItem,
    LawStanding,
    NearbyEntity,
    OpenInventory,
    Owner,
    SellingRisk,
    TakingRisk,
    TelemetrySnapshot,
    UIState,
)
from kenshi_agent.law import law_changes, roster_law_digest, told_chance
from kenshi_agent.planner_context import render_planner_payload

NOW = datetime(2026, 12, 30, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures" / "native_telemetry"
CLEAN = LawStanding(crime=None, jail=None, slavery=None, escaped_prisoner=False)


def _outlaw() -> LawStanding:
    payload = json.loads((FIXTURES / "outlaw.json").read_text(encoding="utf-8"))
    return LawStanding.model_validate(payload["law"])


def _item(name: str = "Raw Iron", *, x: int = 0, **facts: Any) -> InventorySlotItem:
    return InventorySlotItem.model_validate(
        {
            "item_name": name,
            "item_sell_value": 23,
            "item_base_value": 92,
            "item_quantity": 1,
            "item_type": 4,
            "stolen": False,
            "x": x,
            "y": 0,
            "w": 1,
            "h": 1,
        }
        | facts
    )


def _stolen(**facts: Any) -> InventorySlotItem:
    payload = json.loads((FIXTURES / "stolen_item.json").read_text(encoding="utf-8"))
    return _item(**(payload | facts))


def _window(
    owner: str, *items: InventorySlotItem, ours: bool = False, **facts: Any
) -> OpenInventory:
    return OpenInventory.model_validate(
        {
            "owner_id": f"id-{owner.lower()}",
            "owner_name": owner,
            "owner_kind": "character",
            "player_owned": ours,
            "money": 1000,
            "total_weight": 1.0,
            "within_trade_range": True,
            "asks_payment": False,
            "sections": [
                InventorySectionView(
                    name="main",
                    width=8,
                    height=8,
                    equipped=facts.pop("worn", False),
                    items=list(items),
                )
            ],
        }
        | facts
    )


def _beep(law: LawStanding | None = CLEAN, **facts: Any) -> CharacterState:
    return CharacterState(id="id-beep", name="Beep", alive=True, conscious=True, law=law, **facts)


def _observation(
    *windows: OpenInventory,
    beep: CharacterState | None = None,
    screen: str = "trade",
    **facts: Any,
) -> Observation:
    return Observation(
        run_id="law",
        step_index=0,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        telemetry_stale=False,
        telemetry=TelemetrySnapshot(
            sequence=1,
            captured_at=NOW,
            source="test",
            identity_session_id="law",
            capabilities=[
                "control.transfer_item",
                "control.perform_character_order",
                "control.perform_object_order",
                "identity.stable_handles",
                "nearby.characters",
                "nearby.orderable_tasks",
                "roster.basic",
                "ui.inventory",
            ],
            game=GameState(loaded=True, paused=True, speed_multiplier=0.0),
            ui=UIState(
                active_screen=screen,
                modal_open=False,
                dialogue_open=False,
                context_menu_open=False,
                open_inventories=list(windows),
                open_inventories_complete=True,
            ),
            roster=[beep or _beep()],
            primary_character_id="id-beep",
            selected_character_ids=["id-beep"],
            selected_character_ids_complete=True,
            **facts,
        ),
    )


def _transfers(*windows: OpenInventory) -> list[AffordanceOffer]:
    return [
        offer
        for offer in enumerate_affordance_set(_observation(*windows)).offers
        if offer.semantic == "transfer_item"
    ]


@pytest.mark.parametrize(
    ("crime", "chance", "told"),
    [
        ("stealing", 0.25, "That is stealing from 'Barman', with a 25% chance for each slot"),
        ("looting", 1.0, "That is looting from 'Barman', with a 100% chance for each slot"),
        (None, 0.4, "taking it is no crime. There is a 40% chance for each slot"),
        (None, 1.0, "taking it is no crime and nobody would notice."),
    ],
)
def test_an_offer_to_take_says_what_that_would_be(
    crime: str | None, chance: float, told: str
) -> None:
    goods = _item(taking=TakingRisk(crime=crime, unnoticed_chance=chance))
    offers = _transfers(_window("Barman", goods), _window("Beep", ours=True))

    assert len(offers) == 1
    assert told in offers[0].description


def test_a_theft_is_offered_however_bad_the_odds() -> None:
    hopeless = _item(taking=TakingRisk(crime="stealing", unnoticed_chance=0.0))

    assert len(_transfers(_window("Barman", hopeless), _window("Beep", ours=True))) == 1


def test_selling_says_whose_the_goods_are_and_what_the_buyer_would_do() -> None:
    offers = _transfers(
        _window("Beep", _stolen(taking=None), ours=True),
        _window("Trader", asks_payment=True),
    )

    assert len(offers) == 1
    description = offers[0].description
    assert "It was stolen from 'Barman' of Shek Kingdom." in description
    assert "50% chance for each slot that the buyer does not notice" in description
    assert "this buyer refuses it" in description


def test_plain_goods_are_offered_without_a_word_about_the_law() -> None:
    plain = _item(selling=SellingRisk(unnoticed_chance=1.0, refused_as_illegal=False))
    offers = _transfers(
        _window("Beep", plain, ours=True), _window("Trader", asks_payment=True)
    )

    assert len(offers) == 1
    for word in ("stolen", "crime", "notice", "refuses"):
        assert word not in offers[0].description


def test_only_what_a_seller_wears_is_left_out() -> None:
    """Kenshi refuses to sell it. A body's clothes and one's own are different."""

    beep = _window("Beep", ours=True)
    coat = _item("Leather Shirt")

    assert not _transfers(_window("Trader", coat, worn=True, asks_payment=True), beep)
    assert _transfers(_window("Trader", coat, asks_payment=True), beep)
    assert _transfers(_window("Body", coat, worn=True), beep)
    assert _transfers(
        _window("Beep", coat, worn=True, ours=True), _window("Trader", asks_payment=True)
    )


def test_stolen_goods_are_not_counted_with_honest_ones() -> None:
    stolen = _stolen(taking=None, selling=None)
    elsewhere = _stolen(x=2, taking=None, selling=None, stolen_from="Shek Guard")
    offers = _transfers(
        _window("Beep", _item(x=1), stolen, elsewhere, _item(x=3), ours=True),
        _window("Chest"),
    )

    assert sorted(
        (offer.parameters[0].maximum if offer.parameters else 1) or 0 for offer in offers
    ) == [1, 1, 2]


def test_people_and_things_say_whose_they_are_where_they_are_chosen() -> None:
    task = AdvertisedTask(value=1, name="KNOCKOUT", source="menu")
    observation = _observation(
        screen="world",
        nearby_entities=[
            NearbyEntity(
                id="id-thief",
                name="Thief",
                conscious=True,
                law=_outlaw(),
                protected_by_law=False,
                advertised_tasks=[task],
                advertised_tasks_probed=True,
            ),
            NearbyEntity(
                id="id-guard",
                name="Guard",
                conscious=True,
                law=CLEAN,
                protected_by_law=True,
                advertised_tasks=[task],
                advertised_tasks_probed=True,
            ),
        ],
        discovered_objects=[
            DiscoveredObject(
                id=f"id-{name}",
                name=name,
                category="BUILDING",
                distance=3.0,
                owner=owner,
                advertised_tasks=[
                    AdvertisedTask(value=2, name="UNLOCK_CONTAINER", source="menu")
                ],
            )
            for name, owner in (
                ("Theirs", Owner(faction="Shek", player_owned=False, protected_by_law=True)),
                ("Outlaws", Owner(faction="Dust", player_owned=False, protected_by_law=False)),
                ("Ours", Owner(faction="Nameless", player_owned=True, protected_by_law=False)),
                ("Nobodys", None),
            )
        ],
    )
    told = {
        offer.target.label: offer.description
        for offer in enumerate_affordance_set(observation).offers
        if offer.semantic in {"knockout", "unlock_container"} and offer.target is not None
    }

    assert "Wanted by The \"Holy\" Nation for 10000 cats." in told["Thief"]
    assert "The law protects" not in told["Thief"]
    assert "The law protects their faction." in told["Guard"]
    assert "Wanted" not in told["Guard"]
    assert "It belongs to Shek, and the law protects them." in told["Theirs"]
    assert "It belongs to Dust." in told["Outlaws"]
    assert "It belongs to the squad." in told["Ours"]
    assert "belongs" not in told["Nobodys"]


def test_agent_adviser_and_record_all_get_everybodys_standing() -> None:
    loot = InventoryItem(
        name="Katana",
        item_quantity=1,
        stolen=True,
        stolen_from="Barman",
        stolen_from_faction="Shek Kingdom",
    )
    hashish = InventoryItem(name="Hashish", stolen=False, illegal_here=True)
    observation = _observation(
        _window("Beep", _item(), ours=True),
        beep=_beep(_outlaw(), inventory=[loot, hashish]),
        nearby_entities=[NearbyEntity(id="id-guard", name="Guard", law=CLEAN)],
    )
    planner = json.loads(render_planner_payload(observation))
    adviser = advisor_world_payload(observation)
    record = observation.log_digest()["telemetry"]["squad"][0]

    assert planner["roster_law"] == adviser["roster_law"]
    member = planner["roster_law"]["members"][0]
    assert member["record"]["wanted"] == [
        {
            "faction": "Shek Kingdom",
            "cats": 2500,
            "for": ["stealing", "assault"],
            "forgotten_in_hours": 60.0,
        },
        {
            "faction": 'The "Holy" Nation',
            "cats": 10000,
            "for": ["uniform_theft"],
            "forgotten_in_hours": "never",
        },
    ]
    assert member["record"]["jail"] == {
        "of": "Shek Kingdom",
        "hours_left": 30.0,
        "free_to_go": False,
    }
    assert member["record"]["slavery"]["state"] == "escaping"
    assert member["record"]["escaped_prisoner"] is True
    assert [entry["item"] for entry in member["carries_stolen"]] == ["Katana"]
    assert member["carries_banned_here"] == ["Hashish"]
    assert record["law"]["bounties"][0]["amount"] == 2500
    assert [item["name"] for item in record["stolen_goods"]] == ["Katana"]

    # Told once, and the many things nobody minds do not crowd out the few.
    telemetry = planner["telemetry"]
    assert "law" not in telemetry["roster"][0]
    assert telemetry["nearby_entities"][0]["law"] == "clean"
    shown = telemetry["ui"]["open_inventories"][0]["sections"][0]["items"][0]
    assert not {"stolen", "stolen_from", "taking", "selling"} & shown.keys()


def test_what_the_mod_did_not_say_is_unknown_rather_than_innocent() -> None:
    records = [
        member["record"]
        for member in roster_law_digest([_beep(None), _beep(CLEAN)])["members"]
    ]

    assert records == ["unknown", "clean"]


def test_changes_with_the_law_are_reported_once_when_they_happen() -> None:
    outlaw = _outlaw()
    free = outlaw.model_copy(deep=True)
    assert free.jail is not None
    free.jail.free_to_go = True
    later = outlaw.model_copy(deep=True)
    assert later.jail is not None
    later.jail.hours_left = 12.0
    later.bounties[0].hours_left = 42.0

    caught = law_changes(_beep(CLEAN), _beep(outlaw))
    assert caught == [
        "Beep committed stealing against Barman",
        "Beep's bounty with Shek Kingdom: 0 -> 2500 cats",
        "Beep's bounty with The \"Holy\" Nation: 0 -> 10000 cats",
        "Beep was locked up by Shek Kingdom",
        "Beep slavery: None -> 'escaping'",
        "Beep is now an escaped prisoner",
    ]
    assert law_changes(_beep(outlaw), _beep(later)) == []
    assert law_changes(_beep(outlaw), _beep(free)) == [
        "Beep has served the sentence and is free to go"
    ]
    assert "Beep is out of the cell" in law_changes(_beep(outlaw), _beep(CLEAN))
    # Kenshi forgetting a crime after a few seconds is no event.
    assert not any("committed" in told for told in law_changes(_beep(outlaw), _beep(CLEAN)))
    assert law_changes(_beep(None), _beep(outlaw)) == []


def test_advice_goes_stale_when_somebody_becomes_wanted_but_not_by_the_hour() -> None:
    outlaw = _outlaw()
    later = outlaw.model_copy(deep=True)
    later.bounties[0].hours_left = 42.0
    clean, wanted, wanted_later = (
        advisor_state_fingerprint(_observation(beep=_beep(law)))
        for law in (CLEAN, outlaw, later)
    )

    assert clean != wanted
    assert wanted == wanted_later


@pytest.mark.parametrize(
    ("chance", "told"),
    [(0.0, "0%"), (0.004, "less than 1%"), (0.5, "50%"), (0.996, "over 99%"), (1.0, "100%")],
)
def test_a_risk_is_never_rounded_away(chance: float, told: str) -> None:
    assert told_chance(chance) == told
