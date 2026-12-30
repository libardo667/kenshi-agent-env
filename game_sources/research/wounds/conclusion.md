---
schema_version: 1
subsystem: wounds
title: What heals, worsens, knocks out and kills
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
source_refs: [point_of_no_return, is_robotic]
inferred_signature_confidence: high
portable_test_refs: [wound_telemetry_portable_contract]
live_probe_ids: [trade_01_collapse]
crash_ids: []
contradiction_ids: []
remaining_uncertainty:
  - Stun damage, bandaging and the knockout timer have not been read live yet.
  - The rates and the toughness range are set at run time and were not read.
supersedes:
  - native/KenshiAgentTelemetry/KenshiAgentTelemetry.cpp note on untreated damage beside body_parts
---

# Conclusion

## Source-proven

Only treated damage heals. A part with more than 20% of its maximum left open
gets worse on its own, except in a bed, on a robotic part that is not vital, or on
a self-healing part whose owner is awake. Stun counts against health. A vital part
below the knockout point knocks its owner out until every vital part is back
above zero and the knockout timer has run out. Blood and starvation do so too.

## Test-proven

The mod writes each value under its own name, and the agent, its adviser and the
run record all receive every squad member's wounds.

## Live-proven

Untreated wounds worsened and a bandaged person healed in one live run, without a
retained bundle, so this is not classified as durably live-proven.

## Withheld

Withhold how fast a wound worsens, and how long somebody will stay down when a
vital part has to heal first.
