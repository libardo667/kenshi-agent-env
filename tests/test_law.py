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
    TakenInto,
    TakingRisk,
    TelemetrySnapshot,
    UIState,
)
from kenshi_agent.law import NOT_REPORTED, law_changes, roster_law_digest, told_chance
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


def _taking(crime: str | None, chance: float, into: str = "Beep") -> TakingRisk:
    return TakingRisk(
        into_id=f"id-{into.lower()}", crime=crime, unnoticed_chance=chance
    )


def _taken(into: str = "Beep", *, reach: bool | None = True) -> TakenInto:
    return TakenInto(id=f"id-{into.lower()}", within_reach=reach)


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
    goods = _item(taking=[_taking(crime, chance)])
    offers = _transfers(
        _window("Barman", goods, taken_into=[_taken()]), _window("Beep", ours=True)
    )

    assert len(offers) == 1
    assert told in offers[0].description


def test_each_of_the_squad_is_told_their_own_odds_and_their_own_reach() -> None:
    """Kenshi judges whoever receives the goods, not whoever is selected."""

    goods = _item(
        taking=[
            _taking("stealing", 0.9),
            _taking("stealing", 0.05, "Ruka"),
            _taking(None, 1.0, "Slowline"),
        ]
    )
    squad = [_window(name, ours=True) for name in ("Beep", "Ruka", "Slowline")]

    def told(*taken: TakenInto, selected_in_range: bool = True) -> dict[str, str]:
        barman = _window(
            "Barman",
            goods,
            taken_into=list(taken),
            within_trade_range=selected_in_range,
        )
        return {
            offer.target.label.rpartition(" ")[2]: offer.description
            for offer in _transfers(barman, *squad)
            if offer.target is not None
        }

    everybody = told(_taken("Beep"), _taken("Ruka"), _taken("Slowline"))
    assert "90%" in everybody["Beep"] and "5%" not in everybody["Beep"]
    assert "5%" in everybody["Ruka"] and "90%" not in everybody["Ruka"]
    assert "no crime" in everybody["Slowline"]
    # Beep is selected and too far away. The other two are close enough.
    assert set(
        told(
            _taken("Beep", reach=False),
            _taken("Ruka"),
            _taken("Slowline", reach=None),
            selected_in_range=False,
        )
    ) == {"Ruka", "Slowline"}


def test_goods_go_for_money_to_one_and_as_theft_to_another() -> None:
    """The price belongs to the trade between two inventories, not to the shop."""

    goods = _item(taking=[_taking("stealing", 0.5, "Ruka")])
    offers = {
        offer.target.label: offer
        for offer in _transfers(
            _window("Trader", goods, asks_payment=True, taken_into=[_taken("Ruka")]),
            _window("Beep", ours=True),
            _window("Ruka", ours=True),
        )
        if offer.target is not None
    }

    assert "pays 92 cats" in offers["Raw Iron to Beep"].description
    assert "stealing" not in offers["Raw Iron to Beep"].description
    assert "pays" not in offers["Raw Iron to Ruka"].description
    assert "stealing" in offers["Raw Iron to Ruka"].description


def test_a_theft_is_offered_however_bad_the_odds() -> None:
    hopeless = _item(taking=[_taking("stealing", 0.0)])

    assert len(_transfers(
        _window("Barman", hopeless, taken_into=[_taken()]), _window("Beep", ours=True)
    )) == 1


def test_selling_says_whose_the_goods_are_and_what_the_buyer_would_do() -> None:
    offers = _transfers(
        _window("Beep", _stolen(taking=[]), ours=True),
        _window("Trader", asks_payment=True),
    )

    assert len(offers) == 1
    description = offers[0].description
    assert "It was stolen from 'Barman' of Shek Kingdom." in description
    assert "50% chance for each slot that the buyer does not notice" in description
    assert "this buyer refuses it" in description


def test_plain_goods_are_offered_without_a_word_about_the_law() -> None:
    plain = _item(
        selling=[
            SellingRisk(
                into_id="id-trader", unnoticed_chance=1.0, refused_as_illegal=False
            )
        ]
    )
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
    stolen = _stolen(taking=[], selling=[])
    elsewhere = _stolen(x=2, taking=[], selling=[], stolen_from="Shek Guard")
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


def test_a_locked_door_says_what_opening_it_means() -> None:
    """On 31 December 2026 a squad ended up in jail over `open_door` on a shut shop."""

    theirs = Owner(faction="Shek", player_owned=False, protected_by_law=True)
    outlaws = Owner(faction="Dust", player_owned=False, protected_by_law=False)

    def told(order: str, owner: Owner, locked: bool | None) -> str:
        door = DiscoveredObject(
            id="id-door",
            name="General Shop",
            category="BUILDING",
            distance=3.0,
            owner=owner,
            locked=locked,
            advertised_tasks=[AdvertisedTask(value=2, name=order, source="menu")],
        )
        observation = _observation(screen="world", nearby_entities=[], discovered_objects=[door])
        (offer,) = (
            offer
            for offer in enumerate_affordance_set(observation).offers
            if offer.semantic == order.lower()
        )
        return offer.description

    assert "picking the lock" in told("OPEN_DOOR", theirs, True)
    for order in ("OPEN_DOOR", "PICK_LOCK"):
        assert "a crime, with a bounty of 1,000 cats" in told(order, theirs, True)
    # A chest has a lock too, and the mod does not call it a door.
    assert "a crime, with a bounty of 1,000 cats" in told("PICK_LOCK", theirs, None)
    assert "crime" not in told("PICK_LOCK", outlaws, True)
    assert "picking the lock" in told("OPEN_DOOR", outlaws, True)
    assert "crime" not in told("OPEN_DOOR", outlaws, True)
    assert "breaks it open" in told("BASH_DOOR_PLAYER_ORDER", theirs, True)
    assert "not known whether" in told("BASH_DOOR_PLAYER_ORDER", theirs, True)
    assert "not known whether" not in told("BASH_DOOR_PLAYER_ORDER", outlaws, True)
    # Other orders on that door do not touch the lock the way a thief does.
    for order in ("LOCK_DOOR", "CLOSE_DOOR", "LOOK_AT"):
        assert "It is locked." in told(order, theirs, True)
        assert "crime" not in told(order, theirs, True)
    # An open door, or a mod that does not say, is no reason to warn anybody.
    assert "lock" not in told("OPEN_DOOR", theirs, False)
    assert "lock" not in told("OPEN_DOOR", theirs, None)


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
    assert member["carries_stolen"] == [
        {
            "item": "Katana",
            "quantity": 1,
            "from": "Barman",
            "faction": "Shek Kingdom",
        }
    ]
    assert member["carries_banned_here"] == [{"item": "Hashish", "quantity": 1}]
    assert record["law"]["bounties"][0]["amount"] == 2500
    assert [item["name"] for item in record["stolen_goods"]] == ["Katana"]

    # Told once, and the many things nobody minds do not crowd out the few.
    telemetry = planner["telemetry"]
    assert "law" not in telemetry["roster"][0]
    assert telemetry["nearby_entities"][0]["law"] == "clean"
    shown = telemetry["ui"]["open_inventories"][0]["sections"][0]["items"][0]
    assert not {"stolen", "stolen_from", "taking", "selling"} & shown.keys()


def test_a_full_load_of_loot_is_counted_instead_of_listed() -> None:
    ore = InventoryItem(
        name="Raw Iron", item_quantity=2, stolen=True, stolen_from="Miner", illegal_here=True
    )
    other = ore.model_copy(update={"stolen_from": "Guard"})
    honest = InventoryItem(name="Raw Iron", item_quantity=5, stolen=False)
    beep = _beep(inventory=[ore] * 60 + [other, honest])
    member = roster_law_digest([beep])["members"][0]

    assert [(entry["from"], entry["quantity"]) for entry in member["carries_stolen"]] == [
        ("Miner", 120),
        ("Guard", 2),
    ]
    assert member["carries_banned_here"] == [{"item": "Raw Iron", "quantity": 122}]


def test_what_the_mod_did_not_say_is_unknown_rather_than_innocent() -> None:
    older = roster_law_digest([_beep(None), _beep(CLEAN)])
    newer = roster_law_digest([_beep(CLEAN)])

    assert [member["record"] for member in older["members"]] == ["unknown", "clean"]
    assert older["note"] == NOT_REPORTED
    assert "note" not in newer


def test_changes_with_the_law_are_reported_once_when_they_happen() -> None:
    outlaw = _outlaw()
    free = outlaw.model_copy(deep=True)
    assert free.jail is not None
    free.jail.free_to_go = True
    free.jail.hours_left = 0.0
    captive = free.model_copy(deep=True)
    assert captive.jail is not None
    captive.jail.hours_left = None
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
    # Somebody who was never sentenced has served nothing.
    assert law_changes(_beep(outlaw), _beep(captive)) == ["Beep is free to go"]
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
