from __future__ import annotations

from dataclasses import replace

from ..affordances import (
    AffordanceOffer,
    AffordanceSelection,
    enumerate_affordance_set,
    offered_affordances,
    selection_for,
)
from ..config import PlanningConfig
from ..core.observation import Observation
from ..core.operation import (
    IdempotencyPolicy,
    PauseAction,
    SetSpeedAction,
    StopAction,
)
from ..core.planning import (
    Condition,
    ConditionKind,
    ConditionOperator,
    ConditionPath,
    PlanEnvelope,
    PlannerDecision,
    PlannerOutput,
    PlanStep,
    RiskBudget,
)
from ..core.telemetry import TelemetrySnapshot
from .base import Planner, PreparedPlannerInput
from .plan_proposal import compile_plan_proposal

# Only what this planner knows how to recognise as something to eat.
FOOD = frozenset({"Dried Meat", "Greenfruit", "Riceweed", "Ration Pack", "Bread"})
# What it expects a meal to cost until it has seen a price.
EXPECTED_MEAL_PRICE = 70


class HeuristicPlanner(Planner):
    """A few plain rules that play without a model: earn, then buy food.

    It reads the same menu a model is given and answers in the same form, so
    everything after the choice is what a model's choice goes through. Used for
    the demo, for smoke tests and as a baseline to compare models against.
    """

    def __init__(
        self,
        planning: PlanningConfig | None = None,
        *,
        meals_wanted: int = 3,
        ore_per_trip: int = 2,
    ) -> None:
        self.planning = planning or PlanningConfig()
        self.meals_wanted = meals_wanted
        self.ore_per_trip = ore_per_trip
        self._meal_price = EXPECTED_MEAL_PRICE
        self._ore: set[str] = set()
        # Places that turned out to have nothing to eat.
        self._no_food_in: set[str] = set()

    def prepare_input(
        self,
        observation: Observation,
        *,
        context_id: str,
    ) -> PreparedPlannerInput:
        prepared = super().prepare_input(observation, context_id=context_id)
        # The base class says no menu was handed over. This planner reads it.
        return replace(
            prepared,
            affordance_set=enumerate_affordance_set(observation).as_evidence(
                context_id=context_id
            ),
        )

    async def decide(self, observation: Observation) -> PlannerOutput:
        continuous = self._continuous_setup_plan(observation)
        if continuous is not None:
            return continuous
        telemetry = observation.telemetry
        assert telemetry is not None
        meals = self._carried(telemetry, FOOD)
        if meals >= self.meals_wanted and not telemetry.ui.open_inventories:
            return PlannerDecision(
                intent="Stop: the pack holds enough to eat.",
                rationale=f"{meals} meals are in the pack; {self.meals_wanted} were wanted.",
                action=StopAction(reason=f"Objective met: {meals} meals in the pack."),
                confidence=1.0,
            )
        choice = self._choose(telemetry, offered_affordances(observation), meals)
        if choice is not None:
            why, selection = choice
            return compile_plan_proposal(
                {
                    "objective": why,
                    "steps": [{"selection": selection.model_dump(mode="json")}],
                },
                observation=observation,
                context_id=f"heuristic-{observation.step_index}",
                planning=self.planning,
            ).plan
        return PlannerDecision(
            intent="Stop: there is nothing here for this planner to do.",
            rationale=(
                "Nothing on the menu is something these few rules know how to use."
            ),
            action=StopAction(reason="No offered choice fits the built-in rules."),
            confidence=1.0,
        )

    @staticmethod
    def _carried(telemetry: TelemetrySnapshot, names: frozenset[str] | set[str]) -> int:
        primary = telemetry.primary_character()
        if primary is None:
            return 0
        return sum(item.quantity for item in primary.inventory if item.name in names)

    def _choose(
        self,
        telemetry: TelemetrySnapshot,
        offers: tuple[AffordanceOffer, ...],
        meals: int,
    ) -> tuple[str, AffordanceSelection] | None:
        """The next thing to do, with the reason for it."""

        if telemetry.ui.open_inventories:
            return self._trade(telemetry, offers, meals)

        self._ore |= {
            target.machine.production.output_item
            for target in telemetry.world_targets
            if target.machine is not None and target.machine.production is not None
        }
        ore = self._carried(telemetry, self._ore)
        purse = telemetry.game.money or 0
        meals_short = self.meals_wanted - meals
        if ore >= self.ore_per_trip or purse >= meals_short * self._meal_price:
            return self._go_shopping(telemetry, offers)

        waiting = {
            target.id: sum(item.quantity for item in target.output_inventory)
            for target in telemetry.world_targets
        }
        for offer in offers:
            if (
                offer.semantic == "open_trade_window"
                and offer.target is not None
                and ore + waiting.get(offer.target.target_id, 0) >= self.ore_per_trip
            ):
                return "Collect the ore that has been dug.", selection_for(offer)
        for offer in offers:
            if offer.semantic == "produce_resource_output":
                return (
                    f"Dig ore to sell: {purse} cats will not buy {meals_short} meals.",
                    selection_for(offer),
                )
        return None

    def _go_shopping(
        self,
        telemetry: TelemetrySnapshot,
        offers: tuple[AffordanceOffer, ...],
    ) -> tuple[str, AffordanceSelection] | None:
        here = next(
            (
                place
                for place in telemetry.places
                if telemetry.primary_character_id in place.squad_inside_ids
            ),
            None,
        )
        if here is not None and here.id not in self._no_food_in:
            traders = {entity.id for entity in telemetry.nearby_entities}
            for offer in offers:
                if (
                    offer.semantic == "open_trade_window"
                    and offer.target is not None
                    and offer.target.target_id in traders
                ):
                    return f"See what {offer.target.label} buys and sells.", selection_for(offer)
        by_id = {place.id: place for place in telemetry.places}
        ways_in = [
            (by_id[offer.target.target_id], offer)
            for offer in offers
            if offer.semantic == "go_inside" and offer.target is not None
        ]
        ways_in = [
            (place, offer)
            for place, offer in ways_in
            if place.public
            and place.use in {"shop", "bar"}
            and place.id not in self._no_food_in
        ]
        if not ways_in:
            return None
        place, offer = min(ways_in, key=lambda way: way[0].distance)
        return f"Look for food at the {place.name}, the nearest one open.", selection_for(offer)

    def _trade(
        self,
        telemetry: TelemetrySnapshot,
        offers: tuple[AffordanceOffer, ...],
        meals: int,
    ) -> tuple[str, AffordanceSelection] | None:
        """What to do with two inventories side by side."""

        purse = telemetry.game.money or 0
        moves = [
            offer for offer in offers if offer.operation_kind == "transfer_item"
        ]
        windows = {window.owner_id: window for window in telemetry.ui.open_inventories}
        meals_short = self.meals_wanted - meals
        for offer in moves:
            wanted = offer.operation_arguments
            source = windows[str(wanted["source_owner_id"])]
            buyer = windows[str(wanted["destination_owner_id"])]
            name = str(wanted["item_name"])
            price = int(str(wanted["unit_price"]))
            limit = next(
                (int(spec.maximum or 1) for spec in offer.parameters if spec.name == "quantity"),
                1,
            )
            if source.player_owned and name in self._ore and buyer.asks_payment:
                count = min(limit, buyer.money // price if price else 0)
                why = f"Sell the ore for {price} cats a piece."
            elif buyer.player_owned and name in self._ore and not source.asks_payment:
                count = limit
                why = "Collect the ore that has been dug."
            else:
                continue
            if count > 0:
                return why, self._some(offer, count)
        for offer in moves:
            wanted = offer.operation_arguments
            buyer = windows[str(wanted["destination_owner_id"])]
            if not buyer.player_owned or wanted["item_name"] not in FOOD or meals_short <= 0:
                continue
            price = int(str(wanted["unit_price"]))
            limit = next(
                (int(spec.maximum or 1) for spec in offer.parameters if spec.name == "quantity"),
                1,
            )
            count = min(limit, meals_short, purse // price if price else meals_short)
            self._meal_price = price or self._meal_price
            if count > 0:
                return f"Buy food at {price} cats a meal.", self._some(offer, count)
        if meals_short > 0 and not any(
            offer.operation_arguments["item_name"] in FOOD for offer in moves
        ):
            self._no_food_in |= {
                place.id
                for place in telemetry.places
                if telemetry.primary_character_id in place.squad_inside_ids
            }
        for offer in offers:
            if offer.semantic == "return_to_world":
                return "Done here, so close the window.", selection_for(offer)
        return None

    @staticmethod
    def _some(offer: AffordanceOffer, count: int) -> AffordanceSelection:
        return selection_for(offer, quantity=count) if offer.parameters else selection_for(offer)

    @classmethod
    def _continuous_setup_plan(
        cls,
        observation: Observation,
    ) -> PlanEnvelope | PlannerDecision | None:
        """Return a small causal plan for the deterministic mock setup seam."""

        telemetry = observation.telemetry
        if telemetry is None:
            return PlannerDecision(
                intent="Stop rather than create a plan from absent telemetry.",
                rationale="Continuous plans require an observable causal state.",
                action=StopAction(reason="No telemetry available."),
                confidence=1.0,
            )
        if telemetry.game.elapsed_minutes is None:
            return PlannerDecision(
                intent="Stop because game-time budget cannot be enforced.",
                rationale="Continuous plan budgets require observed elapsed game time.",
                action=StopAction(reason="Game-time telemetry unavailable."),
                confidence=1.0,
            )

        steps: list[PlanStep] = []
        if telemetry.game.paused is True:
            steps.append(
                PlanStep(
                    step_id="resume",
                    action=PauseAction(paused=False),
                    preconditions=[
                        cls._field_condition(
                            ConditionPath.TELEMETRY_GAME_PAUSED,
                            True,
                            "game.pause",
                        )
                    ],
                    success_conditions=[
                        cls._field_condition(
                            ConditionPath.TELEMETRY_GAME_PAUSED,
                            False,
                            "game.pause",
                        )
                    ],
                    timeout_seconds=2.0,
                    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
                    on_success=(
                        "normalize_speed"
                        if telemetry.game.speed_multiplier is not None
                        and telemetry.game.speed_multiplier != 1.0
                        else None
                    ),
                )
            )
        if (
            telemetry.game.speed_multiplier is not None
            and telemetry.game.speed_multiplier != 1.0
        ):
            steps.append(
                PlanStep(
                    step_id="normalize_speed",
                    action=SetSpeedAction(speed=1),
                    preconditions=[
                        cls._field_condition(
                            ConditionPath.TELEMETRY_GAME_PAUSED,
                            False,
                            "game.pause",
                        )
                    ],
                    success_conditions=[
                        cls._field_condition(
                            ConditionPath.TELEMETRY_GAME_SPEED_MULTIPLIER,
                            1.0,
                            "game.speed",
                        )
                    ],
                    timeout_seconds=2.0,
                    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
                )
            )
        if not steps:
            return None

        return PlanEnvelope(
            schema_version="1.0",
            plan_id=f"heuristic_setup_{observation.step_index}",
            plan_version=1,
            objective="Resume a causally observed stable world at normal playback.",
            control_mode=observation.control_mode,
            based_on_revision=observation.world_revision,
            assumptions=[
                Condition(
                    kind=ConditionKind.TELEMETRY_FRESH,
                    operator=ConditionOperator.EQUALS,
                    expected=True,
                    max_age_seconds=3.0,
                )
            ],
            steps=steps,
            entry_step_id=steps[0].step_id,
            max_actions=len(steps),
            max_wall_seconds=8.0,
            max_game_seconds=10.0,
            risk_budget=RiskBudget(
                max_pointer_actions=0,
                max_purchase_actions=0,
                max_native_assisted_actions=0,
            ),
        )

    @staticmethod
    def _field_condition(
        path: ConditionPath,
        expected: str | int | float | bool,
        capability: str,
    ) -> Condition:
        return Condition(
            kind=ConditionKind.FIELD,
            path=path,
            operator=ConditionOperator.EQUALS,
            expected=expected,
            max_age_seconds=3.0,
            required_capabilities=[capability],
        )
