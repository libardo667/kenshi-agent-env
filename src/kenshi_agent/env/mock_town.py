"""The little town the mock world is set in, and the orders it can carry out.

An iron deposit, a general store that locks up for the night, a bar that does
not, and one person who can walk, dig, buy and sell. Orders are answered the way
the game mod answers them: accepted first, then finished by what happens in the
world, under the mod's own words for how each one ended.

Prices, the size of the deposit and the shape of what is reported were read off
a real town in Kenshi. Distances and speeds were picked so that a whole errand
takes seconds to watch.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import cast

from ..core.operation import (
    Action,
    CloseActiveInterfaceAction,
    ExitCurrentBuildingAction,
    GoToPlaceAction,
    OpenTradeWindowAction,
    ProduceResourceOutputAction,
    TransferItemAction,
)
from ..core.telemetry import (
    ContextActionKind,
    Disposition,
    InventorySectionView,
    InventorySlotItem,
    LawStanding,
    MachineProduction,
    MachineState,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NearbyEntity,
    OpenInventory,
    Place,
    ResourceOutputItem,
    SellingRisk,
    Vec3,
    WorldTarget,
)
from ..operation_definitions import (
    NATIVE_RESOURCE_TASK_RELEASED_RESULT,
    definition_for,
    native_wire_command_for,
    wire_fields_for,
)

WANDERER_ID = "mock:wanderer"
ORE = "Raw Iron"
MEAL = "Dried Meat"
FIRST_AID_KIT = "Basic First Aid Kit"

WALKING_UNITS_PER_MINUTE = 10.0
MINUTES_TO_DIG_ONE = 20.0
# Kenshi keeps trading windows to arm's length. The mod asks the game itself.
TRADE_REACH = 15.0
ACKNOWLEDGEMENTS_KEPT = 16


@dataclass(frozen=True, slots=True)
class Goods:
    name: str
    base_value: int
    sell_value: int
    weight: float
    item_type: int = 4


NOTHING_ON_RECORD = LawStanding(
    crime=None, jail=None, slavery=None, escaped_prisoner=False
)

GOODS = {
    goods.name: goods
    for goods in (
        Goods(ORE, base_value=92, sell_value=92, weight=8.0),
        Goods(MEAL, base_value=67, sell_value=16, weight=0.5),
        Goods(FIRST_AID_KIT, base_value=76, sell_value=76, weight=2.0),
    )
}


@dataclass(slots=True)
class Keeper:
    id: str
    name: str
    money: int
    goods: Counter[str]


@dataclass(frozen=True, slots=True)
class Building:
    id: str
    name: str
    use: str
    residents: str
    position: Vec3
    keeper: Keeper
    # Minutes after midnight. None for a place that never shuts.
    opening_hours: tuple[int, int] | None = None

    @property
    def door(self) -> Vec3:
        return Vec3(x=self.position.x, y=0.0, z=self.position.z - 24.0)

    def is_open(self, minute_of_day: int) -> bool:
        if self.opening_hours is None:
            return True
        opens, closes = self.opening_hours
        return opens <= minute_of_day < closes


@dataclass(slots=True)
class Deposit:
    id: str = "mock:iron-deposit"
    name: str = "Iron Resource"
    position: Vec3 = field(default_factory=lambda: Vec3(x=-150.0, y=0.0, z=60.0))
    stock: int = 0
    capacity: int = 5
    dug: float = 0.0


@dataclass(slots=True)
class Order:
    """One order the town has taken on, and how it stands."""

    command_id: str
    action: Action
    based_on: int
    acknowledged_at: int
    status: NativeCommandStatus = NativeCommandStatus.ACCEPTED
    reason: str = "issued"
    ended_at: int | None = None

    def acknowledgement(self) -> NativeCommandAcknowledgement:
        definition = definition_for(self.action)
        assert definition is not None
        fields = {
            name: value
            for name, value in wire_fields_for(self.action).items()
            if name in NativeCommandAcknowledgement.model_fields
        }
        rejected = self.status is NativeCommandStatus.REJECTED
        return NativeCommandAcknowledgement.model_validate(
            {
                **fields,
                "command_id": self.command_id,
                "command": native_wire_command_for(definition),
                "status": self.status,
                "reason": self.reason,
                "selected_character_ids": [WANDERER_ID],
                "based_on_telemetry_sequence": self.based_on,
                "acknowledged_at_telemetry_sequence": self.acknowledged_at,
                "accepted_at_telemetry_sequence": (
                    None if rejected else self.acknowledged_at
                ),
                "terminal_at_telemetry_sequence": self.ended_at,
            }
        )


def _place_name(action: GoToPlaceAction) -> str:
    return action.place_id.removeprefix("mock:").replace("-", " ")


def what_is_happening(order: Order) -> str:
    """The order still being carried out, for the picture of the town."""

    action = order.action
    if isinstance(action, GoToPlaceAction):
        return f"walking to the {_place_name(action)}"
    if isinstance(action, ProduceResourceOutputAction):
        return "digging for iron"
    return action.kind.replace("_", " ")


def what_happened(order: Order) -> str | None:
    """One line on how an order ended, for the picture of the town."""

    action = order.action
    if order.status is NativeCommandStatus.REJECTED:
        return f"Refused: {order.reason.replace('_', ' ')}"
    if order.status is NativeCommandStatus.CANCELLED:
        return f"Gave up: {order.reason.replace('_', ' ')}"
    if isinstance(action, GoToPlaceAction):
        name = _place_name(action)
        if order.reason == "place_door_reached":
            return f"Found the {name} locked"
        return f"Went into the {name}"
    if isinstance(action, ProduceResourceOutputAction):
        return f"Dug iron ({action.minimum_output_quantity} at the deposit)"
    if isinstance(action, TransferItemAction):
        goods = f"{action.quantity} {action.item_name}"
        if not action.unit_price:
            return f"Picked up {goods}"
        paid = action.quantity * action.unit_price
        buying = action.destination_owner_id == WANDERER_ID
        return f"Bought {goods} for {paid}" if buying else f"Sold {goods} for {paid}"
    if isinstance(action, ExitCurrentBuildingAction):
        return "Went outside"
    return None


def _distance(first: Vec3, second: Vec3) -> float:
    return math.dist((first.x, first.z), (second.x, second.z))


class MockTown:
    """Where everybody is, what they hold, and the order being carried out."""

    def __init__(self, *, carrying: Counter[str], money: int) -> None:
        self.position = Vec3(x=0.0, y=0.0, z=0.0)
        self.inside: Building | None = None
        self.carrying = carrying
        self.money = money
        self.digging = False
        self.deposit = Deposit()
        self.store = Building(
            id="mock:general-store",
            name="General Store",
            use="shop",
            residents="Shop trade goods",
            position=Vec3(x=140.0, y=0.0, z=-30.0),
            keeper=Keeper(
                id="mock:storekeeper",
                name="Trade Goods",
                money=4000,
                goods=Counter({MEAL: 12, FIRST_AID_KIT: 3}),
            ),
            opening_hours=(6 * 60, 20 * 60),
        )
        self.bar = Building(
            id="mock:bar",
            name="Bar",
            use="bar",
            residents="Bar hub",
            position=Vec3(x=230.0, y=0.0, z=130.0),
            keeper=Keeper(
                id="mock:barman",
                name="Barman",
                money=1500,
                goods=Counter({MEAL: 8}),
            ),
        )
        self.buildings = (self.store, self.bar)
        # Whose inventory is open beside the wanderer's own.
        self.trading_with: Keeper | Deposit | None = None
        self.orders: list[Order] = []

    # Orders

    @property
    def current_order(self) -> Order | None:
        return next(
            (
                order
                for order in reversed(self.orders)
                if order.status is NativeCommandStatus.ACCEPTED
            ),
            None,
        )

    def take_order(
        self,
        action: Action,
        *,
        command_id: str,
        based_on: int,
        sequence: int,
    ) -> Order:
        """Answer one order, and finish it at once if it takes no time."""

        order = Order(
            command_id=command_id,
            action=action,
            based_on=based_on,
            acknowledged_at=sequence,
        )
        refusal = self._refusal(action)
        if refusal is not None:
            self._end(order, NativeCommandStatus.REJECTED, refusal, sequence)
        elif isinstance(action, OpenTradeWindowAction):
            self.trading_with = self._owner(action.second_owner_id)
            self._end(order, NativeCommandStatus.COMPLETED, "trade_window_open", sequence)
        elif isinstance(action, CloseActiveInterfaceAction):
            self.trading_with = None
            self._end(
                order, NativeCommandStatus.COMPLETED, "active_interface_closed", sequence
            )
        elif isinstance(action, TransferItemAction):
            self._move_goods(action)
            self._end(order, NativeCommandStatus.COMPLETED, "item_transferred", sequence)
        else:
            standing = self.current_order
            if standing is not None:
                self._end(
                    standing,
                    NativeCommandStatus.CANCELLED,
                    "replaced_by_newer_order",
                    sequence,
                )
            self.digging = False
            self.trading_with = None
        self.orders = [*self.orders, order][-ACKNOWLEDGEMENTS_KEPT:]
        return order

    def _end(
        self, order: Order, status: NativeCommandStatus, reason: str, sequence: int
    ) -> None:
        order.status = status
        order.reason = reason
        order.ended_at = sequence

    def _refusal(self, action: Action) -> str | None:
        """Why the town will not take this order, in the mod's words."""

        if isinstance(action, GoToPlaceAction):
            return None if self._building(action.place_id) else "target_lifetime_changed"
        if isinstance(action, ProduceResourceOutputAction):
            return None if action.target_id == self.deposit.id else "target_lifetime_changed"
        if isinstance(action, ExitCurrentBuildingAction):
            return None if self.inside is not None else "not_indoors"
        if isinstance(action, OpenTradeWindowAction):
            owner = self._owner(action.second_owner_id)
            if owner is None:
                return "target_lifetime_changed"
            return None if self._within_reach(owner) else "out_of_trade_range"
        if isinstance(action, TransferItemAction):
            return self._transfer_refusal(action)
        return None

    def advance(self, minutes: float, *, minute_of_day: int, sequence: int) -> None:
        """Carry the current order on by this much game time."""

        order = self.current_order
        if order is None:
            return
        action = order.action
        if isinstance(action, GoToPlaceAction):
            building = self._building(action.place_id)
            assert building is not None
            if self._walk_to(building.door, minutes):
                if building.is_open(minute_of_day):
                    self.inside = building
                    self.position = building.position
                    self._end(order, NativeCommandStatus.COMPLETED, "place_entered", sequence)
                else:
                    self._end(
                        order, NativeCommandStatus.COMPLETED, "place_door_reached", sequence
                    )
        elif isinstance(action, ExitCurrentBuildingAction):
            assert self.inside is not None
            self.position = self.inside.door
            self.inside = None
            self._end(order, NativeCommandStatus.COMPLETED, "left_current_building", sequence)
        elif isinstance(action, ProduceResourceOutputAction):
            self._dig(order, action.minimum_output_quantity, minutes, sequence)
        if self.trading_with is not None and not self._within_reach(self.trading_with):
            # A window opened on the way does not follow them.
            self.trading_with = None

    def _dig(self, order: Order, wanted: int, minutes: float, sequence: int) -> None:
        deposit = self.deposit
        if not self._walk_to(deposit.position, minutes):
            return
        if deposit.stock >= deposit.capacity:
            self._end(order, NativeCommandStatus.CANCELLED, "machine_output_full", sequence)
            self.digging = False
            return
        if not self.digging:
            # They have only just arrived. The digging starts from here.
            self.digging = True
            return
        deposit.dug += minutes / MINUTES_TO_DIG_ONE
        while deposit.dug >= 1.0 and deposit.stock < deposit.capacity:
            deposit.dug -= 1.0
            deposit.stock += 1
        if deposit.stock >= wanted:
            deposit.dug = 0.0
            self.digging = False
            self._end(
                order,
                NativeCommandStatus.COMPLETED,
                NATIVE_RESOURCE_TASK_RELEASED_RESULT,
                sequence,
            )

    def _walk_to(self, goal: Vec3, minutes: float) -> bool:
        """Walk that way for this long. True once they are there."""

        if self.inside is not None:
            self.position = self.inside.door
            self.inside = None
        left = _distance(self.position, goal)
        step = WALKING_UNITS_PER_MINUTE * minutes
        if left <= step:
            self.position = goal
            return True
        share = step / left
        self.position = Vec3(
            x=self.position.x + (goal.x - self.position.x) * share,
            y=0.0,
            z=self.position.z + (goal.z - self.position.z) * share,
        )
        return False

    # Trading

    def _building(self, place_id: str) -> Building | None:
        return next((found for found in self.buildings if found.id == place_id), None)

    def _owner(self, owner_id: str) -> Keeper | Deposit | None:
        if owner_id == self.deposit.id:
            return self.deposit
        return next(
            (
                building.keeper
                for building in self.buildings
                if building.keeper.id == owner_id
            ),
            None,
        )

    def _within_reach(self, owner: Keeper | Deposit) -> bool:
        if isinstance(owner, Deposit):
            return _distance(self.position, owner.position) <= TRADE_REACH
        return self.inside is not None and self.inside.keeper is owner

    def _goods_of(self, owner_id: str) -> Counter[str]:
        if owner_id == WANDERER_ID:
            return self.carrying
        owner = self._owner(owner_id)
        assert owner is not None
        if isinstance(owner, Deposit):
            return Counter({ORE: owner.stock})
        return owner.goods

    def _transfer_refusal(self, action: TransferItemAction) -> str | None:
        other = self.trading_with
        open_now = {WANDERER_ID} | ({other.id} if other is not None else set())
        if action.source_owner_id not in open_now:
            return "source_inventory_not_open"
        if other is None or action.destination_owner_id not in open_now:
            return "destination_inventory_not_open"
        held = self._goods_of(action.source_owner_id)[action.item_name]
        if held < 1:
            return "goods_changed"
        if action.quantity > held:
            return "not_that_many"
        if action.unit_price != self._price(action):
            return "price_changed"
        if isinstance(other, Deposit) and action.destination_owner_id == other.id:
            return "destination_refused_item"
        cost = action.unit_price * action.quantity
        purse = (
            self.money
            if action.destination_owner_id == WANDERER_ID
            else cast(Keeper, other).money
        )
        return "cant_afford" if cost > purse else None

    def _price(self, action: TransferItemAction) -> int:
        if not isinstance(self.trading_with, Keeper):
            return 0
        goods = GOODS[action.item_name]
        buying = action.destination_owner_id == WANDERER_ID
        return goods.base_value if buying else goods.sell_value

    def _move_goods(self, action: TransferItemAction) -> None:
        other = self.trading_with
        assert other is not None
        buying = action.destination_owner_id == WANDERER_ID
        moved = action.quantity if buying else -action.quantity
        self.carrying[action.item_name] += moved
        if isinstance(other, Deposit):
            other.stock -= moved
            return
        other.goods[action.item_name] -= moved
        paid = action.unit_price * moved
        self.money -= paid
        other.money += paid

    # What an observer is told

    def places(self, minute_of_day: int) -> list[Place]:
        return sorted(
            (
                Place(
                    id=building.id,
                    name=building.name,
                    use=building.use,
                    residents=building.residents,
                    keeper=building.keeper.name,
                    faction="Drifters",
                    public=True,
                    for_sale=False,
                    locked=not building.is_open(minute_of_day),
                    squad_inside_ids=[WANDERER_ID] if self.inside is building else [],
                    distance=_distance(self.position, building.position),
                )
                for building in self.buildings
            ),
            key=lambda place: place.distance,
        )

    def world_targets(self) -> list[WorldTarget]:
        deposit = self.deposit
        workers = [WANDERER_ID] if self.digging else []
        full = deposit.stock >= deposit.capacity
        return [
            WorldTarget(
                id=deposit.id,
                name=deposit.name,
                kind="natural_resource",
                position=deposit.position,
                distance=_distance(self.position, deposit.position),
                context_actions=[ContextActionKind.OPERATE],
                default_task="operate_machinery",
                mining_resource_level=1.0,
                operator_capacity=1,
                current_operator_ids=workers,
                current_operators_complete=True,
                output_inventory=(
                    [
                        ResourceOutputItem(
                            name=ORE,
                            quantity=deposit.stock,
                            item_type=GOODS[ORE].item_type,
                        )
                    ]
                    if deposit.stock
                    else []
                ),
                output_inventory_complete=True,
                machine=MachineState(
                    function="mine",
                    needs_operating=True,
                    needs_work_now=not full,
                    operator_capacity=1,
                    current_operator_ids=workers,
                    current_operators_complete=True,
                    power_wanted=0.0,
                    power_on=True,
                    has_power=True,
                    production=MachineProduction(
                        state="full" if full else "normal",
                        output_item=ORE,
                        output_quantity=deposit.stock,
                        output_capacity=deposit.capacity,
                        output_full=full,
                        output_empty=deposit.stock == 0,
                        inputs_empty=False,
                    ),
                ),
            )
        ]

    def people(self) -> list[NearbyEntity]:
        """The keeper of the building they are in. Walls hide everybody else."""

        if self.inside is None:
            return []
        keeper = self.inside.keeper
        return [
            NearbyEntity(
                id=keeper.id,
                name=keeper.name,
                kind="character",
                is_animal=False,
                has_vendor_list=True,
                is_squad_leader=True,
                shop_inventory_owner=True,
                faction="Drifters",
                disposition=Disposition.NEUTRAL,
                distance=10.0,
                position=Vec3(x=self.position.x + 10.0, y=0.0, z=self.position.z),
                visible=True,
                conscious=True,
                law=NOTHING_ON_RECORD,
                protected_by_law=True,
            )
        ]

    def open_inventories(self) -> list[OpenInventory]:
        other = self.trading_with
        if other is None:
            return []
        return [
            self._inventory(
                WANDERER_ID,
                "Wanderer",
                section="main",
                money=self.money,
                player_owned=True,
            ),
            self._inventory(
                other.id,
                other.name,
                section="output" if isinstance(other, Deposit) else "main",
                money=0 if isinstance(other, Deposit) else other.money,
                kind="building" if isinstance(other, Deposit) else "character",
            ),
        ]

    def _inventory(
        self,
        owner_id: str,
        owner_name: str,
        *,
        section: str,
        money: int,
        kind: str = "character",
        player_owned: bool = False,
    ) -> OpenInventory:
        buyer = self.trading_with
        held = [
            (GOODS[name], count)
            for name, count in sorted(self._goods_of(owner_id).items())
            if count > 0
        ]
        return OpenInventory.model_validate(
            {
                "owner_id": owner_id,
                "owner_name": owner_name,
                "owner_kind": kind,
                "player_owned": player_owned,
                "money": money,
                "total_weight": sum(goods.weight * count for goods, count in held),
                "within_trade_range": True,
                "asks_payment": kind == "character" and not player_owned,
                "sections": [
                    InventorySectionView(
                        name=section,
                        width=8,
                        height=10,
                        items=[
                            InventorySlotItem(
                                item_name=goods.name,
                                item_sell_value=goods.sell_value,
                                item_base_value=goods.base_value,
                                item_quantity=count,
                                item_type=goods.item_type,
                                stolen=False,
                                selling=(
                                    [
                                        SellingRisk(
                                            into_id=buyer.id,
                                            unnoticed_chance=1.0,
                                            refused_as_illegal=False,
                                        )
                                    ]
                                    if player_owned
                                    and buyer is not None
                                    and not isinstance(buyer, Deposit)
                                    else []
                                ),
                                x=column * 2,
                                y=0,
                                w=2,
                                h=2,
                            )
                            for column, (goods, count) in enumerate(held)
                        ],
                    )
                ],
            }
        )

    def acknowledgements(self) -> list[NativeCommandAcknowledgement]:
        return [order.acknowledgement() for order in self.orders]
