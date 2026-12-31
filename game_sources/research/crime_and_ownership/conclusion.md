---
schema_version: 1
subsystem: crime_and_ownership
title: Owners, thefts, bounties and jail as Kenshi decides them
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
source_refs: [record_crime, notice_theft, stealing_chance, may_loot, notice_stolen_goods, fencing_chance, refuse_banned_goods, mark_theft, is_stolen, bounty_expiry, free_to_go]
inferred_signature_confidence: high
portable_test_refs: [law_portable_contract]
live_probe_ids: [law_live_sentence_and_theft, law_live_locked_door]
crash_ids: []
contradiction_ids: []
remaining_uncertainty:
  - A theft that fails Kenshi's roll, selling stolen goods and carrying banned goods have not been seen in the game.
  - The share of a bounty that becomes a jail sentence is set at run time. It was seen only in the Shek Kingdom.
  - Who set the bounty and who fought the thief in the one live theft was not recorded.
supersedes:
  - game_sources/research/inventory_transfer/static_evidence.md note that transfers do not reproduce theft, stolen-goods and illegal-goods checks
---

# Conclusion

## Source-proven

Kenshi decides slot by slot whether taking or selling is noticed, records a crime
only against factions that the law protects, and keeps bounties by faction. All of
it can be read without changing the game. The mod's transfers move goods through
the inventory model, which asks nobody, so the mod makes the same calls in the
same order as Kenshi's own trade function.

## Test-proven

The mod's rules for who is protected, what counts as taking, what is moved,
marked and paid for when somebody notices, and what clears a theft are tested
against stand-ins for Kenshi's objects. The mod and the agent agree on the names
of every exported value.

## Live-proven

One run, [20261230-law-02](live_evidence/20261230-law-02.json), shows two things.

- Three people were in a Shek Kingdom jail, each with a bounty of 2,500 cats. When
  the time was served the mod reported them free to go. Within ten seconds each was
  out, and the bounty was gone.
- One of them later took one Cotton from a shop's barrel through the mod. The theft
  was recorded against the shop, the Cotton was marked as stolen from it, and the
  next snapshot had a bounty of 2,500 cats for stealing. The thief was knocked out
  half a minute later.

The Cotton did change hands, so the roll for the taking had passed, and the theft
still had its price.

A second run, [20261231-refusals-01](live_evidence/20261231-refusals-01.json), shows
what `open_door` does to a locked door. Somebody without a bounty got that order for
a shop that had shut for the night. They picked its lock, had a bounty of 1,000 cats
one snapshot later and of 2,000 within twenty seconds. The whole squad was knocked
out and jailed. Each sentence was 20 hours for every 1,000 cats of bounty.

## Withheld

Withhold what guards will do in a particular case once they know of a crime, how long a given bounty puts
somebody in jail, and which orders on people or doors Kenshi will count as a crime
in a particular case.
