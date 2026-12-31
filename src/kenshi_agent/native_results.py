"""What the mod's one-word results mean to somebody deciding what to do next.

The mod answers with a short code. Some codes are clear only to whoever wrote
them: a transfer refused with `no_room` was retried twice into the same full
backpack in the live run of 2026-12-29. Every path that repeats one of these
codes to the planner adds its meaning from here.
"""

from __future__ import annotations

from .core.telemetry import NativeCommandAcknowledgement, NativeCommandStatus

_MEANINGS: dict[str, str] = {
    "machine_output_full": (
        "Its output is full, so there is nothing to do there until some is taken "
        "out. Whoever still has the order waits, and sets out without being told "
        "again once there is room. Read who still has this order."
    ),
    "machine_inputs_empty": (
        "It has run out of an input, so there is nothing to do there until it is "
        "supplied."
    ),
    "machine_cannot_produce": (
        "Kenshi says this machine cannot produce as it is set up, so there is "
        "nothing to do there."
    ),
    "machine_in_use": (
        "Others have every place at it for now. Whoever still has the order waits "
        "where they are, and sets out without being told again once there is a "
        "place, unless they get another order. Read who still has this order. "
        "Another machine may have room now."
    ),
    "order_waiting": (
        "There is nothing to do for this order right now. Whoever still has it "
        "stands waiting, and carries on with it once they can, unless they get "
        "another order. Read who still has this order."
    ),
    "resource_operator_accepted": (
        "Kenshi gave at least one of them a place at it. Whoever it had no place "
        "for waits for one if they still have the order, so read who is working it "
        "and who still has this order."
    ),
    "item_partly_transferred": (
        "Only some of them moved. The rest stayed where they were, most likely "
        "because the receiving inventory has no space for more until something is "
        "moved out. Somebody else may have room."
    ),
    "not_that_many": (
        "There are fewer of these goods there than were asked for, so nothing "
        "moved. Read how many there are now."
    ),
    "goods_changed": (
        "Something else is in that slot now, so nothing moved. Read what is there."
    ),
    "price_changed": (
        "These goods no longer cost what they did when they were chosen, so nothing "
        "moved and nobody paid. Read the price again."
    ),
    "cant_afford": (
        "Whoever receives the goods has too little money for that many, so "
        "nothing moved. A smaller number may do."
    ),
    "payment_check_unavailable": (
        "The mod could not ask Kenshi whether these goods have to be paid for, so "
        "nothing moved. Moving goods will not work until the mod is repaired."
    ),
    "thief_detected": (
        "Somebody noticed the theft. The item they noticed stayed where it was, "
        "and every inventory was closed. What came out of earlier slots was taken. "
        "Guards nearby may come, so read who is around and who is wanted now."
    ),
    "selling_stolen_item_detected": (
        "The buyer noticed that the goods were stolen, refused them, and every "
        "inventory was closed. What was sold from earlier slots was paid for. "
        "Guards nearby may come, so read who is around and who is wanted now."
    ),
    "illegal_goods": (
        "The law of this town bans these goods, so the buyer refused them and every "
        "inventory was closed. Somebody who deals in such goods, or another town, "
        "may take them."
    ),
    "thats_mine": (
        "The seller is wearing that and does not sell it, so nothing moved."
    ),
    "out_of_trade_range": (
        "They are too far apart, so nothing happened. Taking what belongs to "
        "somebody else means standing closer than trading does."
    ),
    "no_room": (
        "The receiving inventory has no space for this item, so nothing moved. "
        "Repeating it will be refused again until something is moved out. "
        "Somebody else may have room."
    ),
    "destination_refused_item": (
        "The receiving inventory would not take this item, so nothing moved."
    ),
    "source_inventory_not_open": (
        "The inventory it would come from is no longer open, so nothing moved. "
        "Read which inventories are open now and choose from those."
    ),
    "destination_inventory_not_open": (
        "The inventory it would go to is no longer open, so nothing moved. When "
        "several people are sent to loot one thing, each who arrives takes the "
        "place of the one before. Read who is open now and give it to them."
    ),
    "place_entered": (
        "Everybody who was sent is inside now, so the people, goods and machines "
        "in here can be seen."
    ),
    "movement_stalled": (
        "The mod saw no progress for ten seconds while the game was running, so it "
        "stopped following the order. Something may be in the way, or whoever it "
        "was watching may be busy with something else. Read where everybody is now."
    ),
    "order_refused": (
        "Nobody who was asked could do this, so nothing was ordered and they carry "
        "on with what they were doing."
    ),
    "context_task_started": (
        "Kenshi has taken the order up. What comes of it, such as a window opening, "
        "a wound closing or goods landing in a pack, follows while the game runs, so "
        "read whether it did."
    ),
    "place_door_reached": (
        "Everybody is at the door, and every way in is locked for now. A shop locks "
        "up for the night and opens again by day."
    ),
    "survey_still_running": (
        "A survey of the ground is still under way and has to finish first, which "
        "takes less than half a minute while the game runs. Nothing was ordered."
    ),
    "trade_window_timeout": (
        "Kenshi was asked for the trade window and never opened it, so there is "
        "nothing to trade in yet."
    ),
    "replaced_by_newer_order": (
        "A later order was accepted, so the mod stopped following this one."
    ),
    "item_count_changed": (
        "Goods moved, but the two inventories do not add up to what was asked "
        "for. Read both before relying on either count."
    ),
}


_ENDINGS: dict[NativeCommandStatus, str] = {
    NativeCommandStatus.ACCEPTED: "The order was given",
    NativeCommandStatus.COMPLETED: "The order went through",
    NativeCommandStatus.REJECTED: "The order was not carried out",
    NativeCommandStatus.CANCELLED: "The order ended unfinished",
}


def tell_native_answer(
    answer: NativeCommandAcknowledgement,
    *,
    already_told: NativeCommandAcknowledgement | None = None,
) -> str:
    """What became of an order, its code and what the code means."""

    return (
        f"{_ENDINGS[answer.status]}: {answer.reason}."
        f"{explain_native_result(answer, already_told=already_told)}"
    )


def explain_native_result(
    answer: NativeCommandAcknowledgement,
    *,
    already_told: NativeCommandAcknowledgement | None = None,
) -> str:
    """The meaning of an answer, with a leading space, or nothing if it is plain.

    Kenshi has whoever cannot carry an order out say why, over their head. Those
    are its own words, in the language the game is played in. A whole squad can
    say the same thing, so whoever does is named together. An order's last answer
    names the same people as its first, so they are left out once told.
    """

    told = [meaning] if (meaning := _MEANINGS.get(answer.reason)) else []
    known = already_told.refusals if already_told is not None else []
    who_said: dict[str, list[str]] = {}
    for refusal in answer.refusals:
        if refusal not in known:
            who_said.setdefault(refusal.line, []).append(refusal.character_name)
    told += [
        f"{_together(names)} refused"
        + (f': "{line}"' if line else ", and Kenshi did not say why.")
        for line, names in who_said.items()
    ]
    return "".join(f" {part}" for part in told)


def _together(names: list[str]) -> str:
    *others, last = names
    return f"{', '.join(others)} and {last}" if others else last
