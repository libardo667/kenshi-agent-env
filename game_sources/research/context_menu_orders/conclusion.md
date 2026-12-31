---
schema_version: 1
subsystem: context_menu_orders
title: Derive target orders from Kenshi's muted context-menu path
proof_status: source_proven
executable:
  product: Kenshi
  version: 1.0.65
  architecture: x64
  steam_build_id: "13871665"
  sha256: a596ab4e407c67b58599c54ffb32dc1bf2b64510cdebd3fa9359ef05a576aeb1
libraries:
  - name: KenshiLib
    version: 0.4.0
    repository_commit: b566d74bf3d74629cc2fb632a97595b8202993f1
    artifact_sha256: d407bf18c807cd3390643227ca4dc3ee4628fedc520870eee250201c04db311d
    headers_sha256: fbfa33a283ed840e70f6f5f6675c2544df89bc18f8901b81eaa7095b466ec4c8
    working_tree_state: KenshiLib 0.4.0 checkout with locally modified library binaries; exact artifact and header hashes are authoritative
source_refs:
  - context_menu_build
  - context_menu_draw
  - selection_validity_predicate
  - task_probability_predicate
  - order_problem_side_effect
  - refusal_words
  - selected_character_dispatch
inferred_signature_confidence: medium
portable_test_refs:
  - portable_probe_semantics
live_probe_ids:
  - character_order_goal_adoption
  - task_probability_removal_squin_regression
  - splint_refused_in_kenshis_words
  - selected_people_talk_in_turn
  - walk_order_dropped_partway
  - one_selected_person_talks
  - full_deposit_keeps_its_worker
  - splint_refusal_led_to_purchase
crash_ids:
  - problem_check_world_load_crashes
  - task_probability_nearby_character_crash
contradiction_ids:
  - selection_filter_admits_every_task
  - odds_and_menu_disagree
  - problem_check_attempts_orders
remaining_uncertainty:
  - No exact retained run bundle A/B compares the muted probe with a player-visible right-click.
  - Historical live observations omit the executable and installed plugin hashes, command ids, and telemetry sequences.
  - Group delivery and world outcomes after task adoption remain unproven.
  - Executable inspection confirms code at each RVA but does not independently recover the inferred C++ signatures.
supersedes:
  - docs/reconstruction/interaction_proof_status.json perform_character_order reverse-engineering prose
  - native/KenshiAgentTelemetry/README.md context-menu reverse-engineering conclusion
---

# Conclusion

## Source-proven

For the exact binary and library fingerprints above, KenshiLib declares separate
menu-construction and menu-drawing entry points. Current native source calls the
saved `ContextMenu::showContextMenu` implementation under a guard, suppresses
`ContextMenuGUI::show`, copies the resulting `ContextMenu::orders`, and uses the
same menu probe again before dispatch. The candidate predicate signatures,
their RVAs, and the final task-dispatch entry point are recorded rather than
being implied by prose.

## Test-proven

Portable tests prove project-owned vocabulary mapping, menu-only source
validation, “not probed” handling, binding, and wire validation. The compiled
native fixture proves the same menu serialization and deduplication semantics.
Neither test class loads Kenshi, validates the ABI, or proves a world change.

## Live-proven

The 2026-08-10 soak and crash archive durably prove that the probability reader
crashed during ambient nearby-character publication. Its reduced artifact pins
the exact run, installed DLL, decisive telemetry, dump exception and stack, and
hashes of omitted raw files. A second exact Squin run with the replacement DLL
reached 17 nearby characters, completed an exact character-target interaction,
and kept publishing through sequence 448 without a crash. That bounded result
live-proves the regression trigger but does not upgrade every context-menu order
or eventual outcome to `live_proven`.

Kenshi lists orders that it then refuses. On 2026-12-31 it listed `SPLINT_ORDER` on
somebody with a broken arm, and the selected person had no splint kit. The order came
back as `order_refused` with that person's own line, "I don't have a splint kit."
([evidence](live_evidence/20261231-splint-refused.json)).

An order goes to everybody selected, and Kenshi does not always carry it through. In
`20261231-carried-01` three people were sent to talk to one barman. They had their
conversations in turn, and the third closed the trade window that the second had
opened. In the same run all three lost an order to walk halfway to a shop, with
nothing sent to them in between ([evidence](live_evidence/20261231-carried-01.json)).
Why Kenshi dropped that order is unknown. Since then the mod lets one person talk
while the others come along, and sends on whoever stops short of where they were
going, never twice from the same spot. Portable tests cover both rules. The first was
then seen with the same three people and the same barman: one talked, the other two
came along, and the trade window stayed open. Kenshi has not dropped a walk since, so
the second has not been seen in a live world yet.

A deposit with room for one took one of the three sent to work there. Sending all three
again, twice, left that one at work
([evidence](live_evidence/20261231-group-orders-by-hand.json)).

The others are not let go. Kenshi keeps an order to work a deposit that is taken or full,
and whoever has it stands waiting, however far away, without a goal. Once the worker was
sent elsewhere, somebody who had waited about 1,900 units off set out without a new
order. The same happened when a full deposit was emptied
([evidence](live_evidence/20261231-waiting-for-a-place-by-hand.json)). The mod reported
these people as `movement_stalled`. It has since been changed to say that the machine is
in use or full, which has not been seen in a live world yet.

A refusal can be put right. In `20261231-refused-01` the splint order was refused as
above, the agent bought a splint kit, and the same order then splinted the arm
([evidence](live_evidence/20261231-refused-01.json)).

## Withheld

Withhold claims that the silent probe is behaviorally identical to every real
right-click, that it is side-effect-free across all targets and game states,
that one accepted order reached every selected recipient, or that task adoption
proves the eventual world outcome. Re-establishing live proof requires a named
bundle with built and installed DLL hashes, pre-dispatch state, exact request,
acknowledgement, later engine evidence, and final disposition.
