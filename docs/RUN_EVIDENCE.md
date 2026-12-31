# What the live runs have shown

This page names the live runs behind the claims in this repository, and says what is
still unproven. Each run speaks for the build it was made on, so recheck on your own build
before relying on it. For what each action promises and how well that is supported, read the
generated [interaction catalog](generated/INTERACTION_CATALOG.md); it takes its status
from the [proof ledger](reconstruction/interaction_proof_status.json).

An action counts as live-proven here only when a named run shows Kenshi's own later state
agreeing with it. Sending an order, or having it accepted, is not enough.

## Runs with evidence in the repository

**Going into buildings, 30 December 2026** (`20261230-town-01`). In Squin, all 13 orders to go
into an open building ended with everybody who was sent inside. All 5 orders to go to a shop
that was locked for the night ended at its door.
[Orders and results](reconstruction/go_to_place_20261230.json).

**Selling in a bar, 30 December 2026** (`20261230-trade-01`). Three Copper went to Carp at 186
each and the squad's money rose from 72 to 630. This one turn is kept as a complete log
excerpt, which the [sample report](generated/REPORTING_SURFACE.md) reads.

**Jail and a theft, 30 December 2026** (`20261230-law-02`). Three wanted people served their
time in a Shek Kingdom jail. Each was let out within ten seconds and no longer had a bounty.
One then stole a Cotton from a locked shop: it was marked as stolen, a bounty of 2,500 cats
followed at once, and the thief was knocked out.
[Standings and the theft](../game_sources/research/crime_and_ownership/live_evidence/20261230-law-02.json).

**A locked shop door, 31 December 2026** (`20261231-refusals-01`). One order to open the
door of a shop that had shut for the night picked its lock. It cost 2,000 cats of bounty, and
guards knocked out and jailed the whole squad. The agent had not been told that the door was
locked.
[Standings and orders](../game_sources/research/crime_and_ownership/live_evidence/20261231-refusals-01.json).

**Three people and one barman, 31 December 2026** (`20261231-carried-01`). Three selected
people were sent to talk to a barman and did so in turn, so the third closed the trade
window that the second had opened. Earlier all three had stopped halfway to a shop, because
Kenshi dropped the order to walk there. The mod now lets one of them talk. With the same
three people that kept the trade window open. It also sends on whoever is dropped, which has
not been seen in a live world yet.
[Goals and windows](../game_sources/research/context_menu_orders/live_evidence/20261231-carried-01.json)
and [the same with one person talking](../game_sources/research/context_menu_orders/live_evidence/20261231-group-orders-by-hand.json).

**A splint kit, 31 December 2026** (`20261231-refused-01`). Slowline was ordered to splint
Zill's broken arm and refused: "I don't have a splint kit." The agent walked to a shop, bought
one for 221 of its 252 cats, went back and splinted the arm. Zill later woke up. Ruka got first
aid and was still unconscious when the run ended.
[Orders, money and wounds](../game_sources/research/context_menu_orders/live_evidence/20261231-refused-01.json).

**Digging, walking and selling, 10 August 2026**
(`native-mining-local-trade-regression-20260810-r1`). Native productive work created one
Copper, collection moved it into Slowline's inventory, and walking reduced the distance to
Barman from 312.47 to 16.73 before the trade request. The sale raised funds from 20,000 to
20,195 cats. All 12 action receipts recorded zero primitive input, and no plan used a generic
resource `operate` or a planner-authored `wait`.
[Requests, acknowledgements, telemetry, hashes and the movement-stall caveat](reconstruction/native_mining_local_trade_20260810.json).

**Game speed while working, 10 August 2026** (`playback-phase-policy-20260810-r4`). A
1,887-unit walk to a resource stayed at 1x while nobody had been accepted as its operator, 5x
began only after Ruka appeared in the resource's exact operator set, and a separate 1x
request completed before the work ended.
[Reduced evidence, with the excluded interrupted attempts](reconstruction/playback_phase_policy_20260810.json).

**Squad and platoons, 9 August 2026** (`player-topology-20260809T161112Z`). Two nonempty
platoons, tab and exact-selection changes, and save/load restoration of membership, primary
character and selection. Kenshi reset the active tab on load, so the exporter reports the
active platoon separately instead of claiming it persisted.

**Orders, jobs and current activity, 9 August 2026** (`task-channels-20260809T172100Z`). One
ordinary order stayed in the queue beside separate current activity, while Jobs and permanent
Jobs stayed empty. The run does not show who issued an order merely because names match.

**Who is working a deposit, 9 August 2026** (`resource-operators-20260809T201826Z`). Ribs and
Hand were both selected and both received the exact resource order, but a deposit with room for
one accepted only Ribs. A selected or ordered character is not an operator.

**Starting the game, 10 August 2026** (`native-launch-20260810T024659Z`). A fresh launch, an
exact save load, and a confirmed pause, all through the mod.
[Reduced evidence](reconstruction/native_launch_20260810.json).

The [mod's README](../native/KenshiAgentTelemetry/README.md#evidence-classification) gives the
binary hashes and exact limits of the August runs.

Live runs have also covered equipped-item looting, squadmate transfers, human handoff,
emergency stop and a confirmed final pause. Character orders and taking over another body were
seen in supervised sessions, but no named run preserves either complete chain of proof. Other
runs made since August 2026 have not been summarised here.

## What is still unproven

- Groups: which member of a group ends up in a conversation, a group leaving from different
  buildings, who responds to a threat, and what happens to a long journey when the selection
  changes on the way.
- Buildings: a door that locks or unlocks during the walk, a broken door, and a private
  house whose people object to visitors.
- Ownership and the law: a theft that Kenshi's roll gives away, selling stolen goods, banned
  goods and an arrest after a theft. The rules for them come from
  [reading Kenshi's own code](../game_sources/research/crime_and_ownership/conclusion.md) and
  are tested away from the game.
- Replacing an order that is still being carried out with a new one.
- Recovering a run after the whole squad is lost, by taking over another body.
- Progress of work at a deposit. No percentage is exported, because the native fields that
  look like progress have no proven meaning, range or rollover for natural resources.

Many controls visible in Kenshi are not offered to the model. The old pointer-based gameplay
handlers were removed instead of being kept as a fallback.

## What the telemetry does and does not say

The 2.0 telemetry contract exports the complete player `roster`, named `platoons` and their
exact membership, `active_platoon_id`, `primary_character_id`, and the complete
`selected_character_ids` set as separate facts. The primary character is never inferred from
roster order.

Each character's `work` record keeps Kenshi's ordinary order queue, configured Jobs, permanent
Jobs and current activity apart. Empty Jobs do not prove that ordinary work is absent. Unknown
task targets, queue positions and ordinary-queue totals that cannot be counted remain null.

Natural resources report the engine's exact operator capacity, the complete set of accepted
operators, and the exact output waiting to be collected.

Orders are sent when their request file changes; there is no trigger hotkey and no mouse
coordinate. Emergency stop and the final host-safety fallback stay a separate input boundary,
for when the native side cannot be trusted to stop itself. For command ownership and protocol
history, see the [Protocol 2.0 world-model decision](PROTOCOL_2_WORLD_MODEL_DECISION.md).

## Checking your own build

In the published evidence, `%LOCALAPPDATA%` replaces personal Windows path prefixes,
including those in recorded commands. Substitute your own paths before use. The capability
manifest hashes the redacted copies where referenced. Recorded binary hashes are unchanged.

To compare your own build with the installed mod, pass both DLL paths:

```bash
uv run --frozen python scripts/check_native_provenance.py --built "<build DLL>" --installed "<installed DLL>"
```
