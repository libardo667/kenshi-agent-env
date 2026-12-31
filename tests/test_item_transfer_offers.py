"""What the transfer adapter offers, and what it declines to offer.

`_item_transfer_offers` had no test at all while it was the operation being
proven live, which is how a run reached a shopkeeper, advertised three carried
items, and refused all three.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

import pytest
from pydantic import ValidationError

from kenshi_agent.affordances import (
    AffordanceChoiceError,
    AffordanceSelection,
    bind_affordance,
    enumerate_affordance_set,
    offered_affordances,
    resolve_selection,
    selection_for,
)
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import ControlMode, TransferItemAction
from kenshi_agent.core.telemetry import (
    CharacterState,
    GameState,
    InventorySectionView,
    InventorySlotItem,
    OpenInventory,
    TelemetrySnapshot,
    UIState,
    Vec3,
)
from kenshi_agent.core.transport import NativeCommandRequest
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.operation_binders import BindingFailure, bind_transfer_item
from kenshi_agent.operation_definitions import (
    NATIVE_TRANSFER_CAPABILITY,
    wire_fields_for,
)


def _item(name: str, x: int, y: int, quantity: int = 1) -> InventorySlotItem:
    return InventorySlotItem(
        item_name=name,
        item_sell_value=10,
        item_base_value=10,
        item_quantity=quantity,
        item_type=1,
        x=x,
        y=y,
        w=1,
        h=1,
    )


def _inventory(
    owner_id: str,
    owner_name: str,
    *,
    player_owned: bool,
    sections: list[InventorySectionView],
    within_trade_range: bool | None = True,
) -> OpenInventory:
    return OpenInventory(
        owner_id=owner_id,
        owner_name=owner_name,
        owner_kind="character",
        player_owned=player_owned,
        money=1000,
        total_weight=1.0,
        sections=sections,
        within_trade_range=within_trade_range,
        asks_payment=False,
    )


def _observation(inventories: list[OpenInventory]) -> Observation:
    return Observation(
        run_id="transfer-offer-test",
        step_index=1,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(telemetry_sequence=7, capability_epoch=1),
        telemetry=TelemetrySnapshot(
            sequence=7,
            identity_session_id="session-transfer-offer-test",
            capabilities=[
                NATIVE_TRANSFER_CAPABILITY,
                "identity.stable_handles",
                "ui.inventory",
            ],
            game=GameState(loaded=True, paused=True, speed_multiplier=1.0),
            roster=[
                CharacterState(
                    id="entity-fish",
                    name="Fish",
                    alive=True,
                    conscious=True,
                    down=False,
                    position=Vec3(x=0, y=0, z=0),
                )
            ],
                ui=UIState(
                    active_screen="inventory",
                    modal_open=True,
                    dialogue_open=False,
                    open_inventories=inventories,
                    open_inventories_complete=True,
                ),
                primary_character_id="entity-fish",
                selected_character_ids=["entity-fish"],
        ),
        telemetry_stale=False,
        telemetry_age_seconds=0.1,
    )


def _transfer_semantics(inventories: list[OpenInventory]) -> set[str]:
    return {
        offer.semantic
        for offer in offered_affordances(_observation(inventories))
        if offer.operation_kind == "transfer_item"
    }


def _transfer_offers(inventories: list[OpenInventory]):
    return [
        offer
        for offer in offered_affordances(_observation(inventories))
        if offer.operation_kind == "transfer_item"
    ]


def _carried(*items: InventorySlotItem) -> list[InventorySectionView]:
    return [
        InventorySectionView(
            name="backpack_content", equipped=False, width=20, height=20, items=list(items)
        )
    ]


def _fish(**kwargs: object) -> OpenInventory:
    return _inventory(
        "entity-fish",
        "Fish",
        player_owned=True,
        sections=_carried(_item("Rice Bowl", 0, 0)),
        **kwargs,  # type: ignore[arg-type]
    )


def _barman(**kwargs: object) -> OpenInventory:
    return _inventory(
        "entity-barman",
        "Barman",
        player_owned=False,
        sections=_carried(_item("Water", 6, 4), _item("Foodcube", 14, 5)),
        **kwargs,  # type: ignore[arg-type]
    )


def test_both_directions_are_offered_between_two_reachable_inventories() -> None:
    semantics = _transfer_semantics([_fish(), _barman()])

    assert semantics == {"transfer_item"}


def test_reach_is_what_removes_the_offers_rather_than_an_empty_world() -> None:
    """Asserted against the same pair in reach, so silence cannot pass this.

    Both halves of this ran green while the fixture was building no offers at
    all, which is the only reason they are written as a difference.
    """

    in_reach = _transfer_offers([_fish(), _barman()])
    assert len(in_reach) == 3

    out_of_reach = _transfer_offers(
        [_fish(), _barman(within_trade_range=False)]
    )
    assert out_of_reach == []


def test_unknown_reach_is_silence_rather_than_a_denial() -> None:
    offers = _transfer_offers(
        [_fish(within_trade_range=None), _barman(within_trade_range=None)]
    )

    assert len(offers) == 3


def test_worn_gear_is_offered_because_a_body_is_mostly_wearing_it() -> None:
    """Equipped sections are transferable, and hiding them broke looting.

    This replaces a test asserting the opposite. That refusal was inherited
    from a crash blamed on equipment, which turned out to be a return-convention
    mismatch that crashed every transfer regardless of section. Measured live:
    an unconscious character offered a Katana and ragged Halfpants, both worn,
    and nothing else -- so refusing worn gear refused the whole corpse.
    """

    armed = _inventory(
        "entity-burn",
        "Burn",
        player_owned=False,
        sections=[
            InventorySectionView(
                name="back", equipped=True, width=2, height=2, items=[_item("Katana", 0, 0)]
            ),
            InventorySectionView(
                name="legs",
                equipped=True,
                width=4,
                height=4,
                items=[_item("Halfpants", 0, 0)],
            ),
        ],
    )

    offers = _transfer_offers([_fish(), armed])

    assert {offer.operation_arguments["item_name"] for offer in offers} >= {
        "Katana",
        "Halfpants",
    }

def _priced(
    name: str, slot: int, *, quantity: int, sells_for: int, costs: int
) -> InventorySlotItem:
    return _item(name, slot, 0, quantity).model_copy(
        update={"item_sell_value": sells_for, "item_base_value": costs}
    )


def _miner() -> OpenInventory:
    """Raw iron fills a slot apiece, and one sword is worse than the others."""

    return _inventory(
        "entity-fish",
        "Fish",
        player_owned=True,
        sections=_carried(
            _priced("Raw Iron", 0, quantity=1, sells_for=95, costs=380),
            _priced("Katana", 1, quantity=1, sells_for=50, costs=200),
            _priced("Raw Iron", 2, quantity=1, sells_for=95, costs=380),
            _priced("Katana", 3, quantity=1, sells_for=20, costs=80),
            _priced("Raw Iron", 4, quantity=2, sells_for=95, costs=380),
        ),
    )


def test_goods_that_fill_several_slots_are_one_offer_with_a_number_to_choose() -> None:
    observation = _observation([_miner(), _barman()])
    from_fish = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_arguments.get("source_owner_id") == "entity-fish"
    ]

    assert Counter(offer.operation_arguments["item_name"] for offer in from_fish) == {
        "Raw Iron": 1,
        "Katana": 2,
    }
    iron = next(offer for offer in from_fish if offer.parameters)
    assert [(spec.name, spec.minimum, spec.maximum) for spec in iron.parameters] == [
        ("quantity", 1, 4)
    ]

    for quantity in range(1, 5):
        bound = bind_affordance(selection_for(iron, quantity=quantity), observation)
        assert wire_fields_for(bound.operation)["quantity"] == quantity

    with pytest.raises(AffordanceChoiceError, match="exceeds its offered maximum"):
        bind_affordance(selection_for(iron, quantity=5), observation)


def test_a_transfer_is_not_bound_to_more_than_is_there() -> None:
    action = TransferItemAction(
        source_owner_id="entity-fish",
        destination_owner_id="entity-barman",
        section_name="backpack_content",
        slot_x=0,
        slot_y=0,
        item_name="Raw Iron",
        quantity=5,
        unit_price=0,
    )

    bound = bind_transfer_item(action, _observation([_miner(), _barman()]))

    assert isinstance(bound, BindingFailure)
    assert "has 4 'Raw Iron'" in bound.reason


@pytest.mark.parametrize(
    ("fixture", "quantity", "accepted"),
    [
        ("valid_transfer_item_request.json", 1, True),
        ("valid_transfer_item_request.json", 2_000_000, True),
        ("valid_transfer_item_request.json", 0, False),
        ("valid_pause_request.json", 0, True),
        ("valid_pause_request.json", 1, False),
    ],
)
def test_a_transfer_and_only_a_transfer_says_how_many(
    fixture: str, quantity: int, accepted: bool
) -> None:
    folder = Path(__file__).parent / "fixtures" / "native_commands"
    request = json.loads((folder / fixture).read_text(encoding="utf-8"))
    request["quantity"] = quantity

    with nullcontext() if accepted else pytest.raises(ValidationError):
        NativeCommandRequest.model_validate(request)


def test_only_goods_that_are_paid_for_have_a_price() -> None:
    goods = _carried(_priced("Raw Iron", 0, quantity=1, sells_for=95, costs=380))
    barman = _barman().model_copy(update={"sections": goods, "asks_payment": True})
    # What the mod reports for a crate in his shop while he is trading.
    crate = barman.model_copy(
        update={
            "owner_id": "entity-crate",
            "owner_name": "Small Crate",
            "owner_kind": "building",
            "asks_payment": False,
        }
    )
    descriptions = {
        (
            offer.operation_arguments["source_owner_id"],
            offer.operation_arguments["destination_owner_id"],
        ): offer.description
        for offer in offered_affordances(_observation([_miner(), barman, crate]))
        if offer.operation_arguments.get("item_name") == "Raw Iron"
    }

    assert len(descriptions) == 6
    selling = descriptions.pop(("entity-fish", "entity-barman"))
    buying = descriptions.pop(("entity-barman", "entity-fish"))
    assert selling.endswith("'Barman' pays 95 cats for each and has 1000.")
    assert buying.endswith("'Fish' pays 380 cats for each and has 1000.")
    assert not any("cats" in text for text in descriptions.values())


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"item_base_value": 2600},
        # Of no concern to a buyer.
        {"item_sell_value": 1},
        {"asks_payment": False},
    ],
)
def test_goods_are_only_bought_at_the_price_that_was_shown(change: dict[str, object]) -> None:
    def shop(**changes: object) -> Observation:
        paid = changes.pop("asks_payment", True)
        katana = _priced("Katana", 0, quantity=1, sells_for=100, costs=400)
        barman = _barman().model_copy(
            update={
                "sections": _carried(katana.model_copy(update=changes)),
                "asks_payment": paid,
            }
        )
        return _observation([_miner(), barman])

    chosen = next(
        offer
        for offer in offered_affordances(shop())
        if offer.operation_arguments.get("source_owner_id") == "entity-barman"
    )
    assert "pays 400 cats" in chosen.description
    order = bind_affordance(selection_for(chosen), shop()).operation
    assert wire_fields_for(order)["unit_price"] == 400

    bound = bind_transfer_item(order, shop(**change))

    changed = "item_base_value" in change or "asks_payment" in change
    assert isinstance(bound, BindingFailure) is changed
    if isinstance(bound, BindingFailure):
        assert "not 400" in bound.reason


def test_affordance_set_keeps_transfer_mechanics_private() -> None:
    enumeration = enumerate_affordance_set(_observation([_fish(), _barman()]))
    event = enumeration.as_evidence(context_id="pc-1")
    transfers = [offer for offer in event.offers if offer.operation_kind == "transfer_item"]

    assert len(transfers) == 3
    assert all(offer.semantic == "transfer_item" for offer in transfers)
    assert all(offer.selection_target_id.startswith("inventory-transfer-") for offer in transfers)
    assert all(
        {target.role for target in offer.applicable_targets}
        == {"source_inventory", "destination_inventory"}
        for offer in transfers
    )
    serialized = json.dumps(event.model_dump(mode="json"), sort_keys=True)
    for forbidden in (
        "slot_x",
        "slot_y",
        "section_name",
        "backpack_content",
        "description",
        "label",
        "operation_arguments",
    ):
        assert forbidden not in serialized


def test_transfer_definition_admits_partial_transfer_and_labels_target_mismatch() -> None:
    from kenshi_agent.operation_definitions import TRANSFER_ITEM_DEFINITION

    assert TRANSFER_ITEM_DEFINITION.native_terminal_success_reasons == frozenset(
        {"item_transferred", "item_partly_transferred"}
    )

    observation = _observation([_fish(), _barman()])
    with pytest.raises(AffordanceChoiceError) as exc_info:
        resolve_selection(
            AffordanceSelection(semantic="transfer_item", target_id="entity-barman"),
            observation,
        )
    message = str(exc_info.value)
    assert "is offered, but not on 'entity-barman'" in message
    assert "inventory-transfer-" in message
    assert "to Fish)" in message or "to Barman)" in message


def test_a_transfer_offer_says_how_many_are_in_the_stack() -> None:
    deposit = _inventory(
        "entity-deposit",
        "Iron Resource",
        player_owned=False,
        sections=[
            InventorySectionView(
                name="out",
                width=4,
                height=4,
                items=[_item("Raw Iron", 0, 0, 5), _item("Stone", 1, 0)],
            )
        ],
    )

    described = [
        offer.description
        for offer in offered_affordances(_observation([deposit, _fish()]))
        if offer.operation_kind == "transfer_item"
    ]

    assert any("'Raw Iron' x5 from 'Iron Resource'" in text for text in described)
    assert any("'Stone' from 'Iron Resource'" in text for text in described)


def test_a_transfer_that_failed_reports_the_mods_own_answer() -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from kenshi_agent.core.telemetry import (
        NativeCommandAcknowledgement,
        NativeCommandStatus,
    )
    from kenshi_agent.core.transport import ActionReceipt, Transition
    from kenshi_agent.execution.handlers.movement import AtomicMovementHandler
    from kenshi_agent.execution.types import OperationStatus
    from kenshi_agent.operation_definitions import TRANSFER_ITEM_DEFINITION

    async def run(reason: str, status: NativeCommandStatus) -> Any:
        acknowledgement = NativeCommandAcknowledgement.model_construct(
            command_id="cmd-0123456789abcdef0123456789abcdef",
            command="transfer_item",
            status=status,
            reason=reason,
        )
        transition = Transition.model_construct(
            receipt=ActionReceipt.model_construct(
                native_acknowledgement=acknowledgement
            ),
            observation=_observation([]),
            terminated=False,
            success=None,
        )

        async def operation(*_: object, **__: object) -> Transition:
            return transition

        handler = AtomicMovementHandler(operation, verify_native_terminal=True)
        return await handler.execute(
            cast(
                Any,
                SimpleNamespace(
                    operation=None,
                    definition=TRANSFER_ITEM_DEFINITION,
                ),
            ),
            cast(
                Any,
                SimpleNamespace(
                    command=object(), token=None, progress=lambda *_, **__: None
                ),
            ),
        )

    full = asyncio.run(run("no_room", NativeCommandStatus.REJECTED))
    assert full.status is OperationStatus.FAILED
    assert "not carried out: no_room" in full.reason
    assert "has no space for this item" in full.reason

    moved = asyncio.run(run("item_transferred", NativeCommandStatus.COMPLETED))
    assert moved.status is OperationStatus.SUCCEEDED
