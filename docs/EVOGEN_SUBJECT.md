# EvoGen subject boundary

Install the optional adapter on Python 3.11 through 3.13 and check it with EvoGen's own
doctor:

```bash
uv sync --extra evogen
uv run evogen subject doctor kenshi
```

The portable gate installs this extra on Python 3.11 through 3.13, so the G15 tests and
host conformance checks run there. On Python 3.14 the dependency marker excludes EvoGen;
ordinary KAE tests still run and only EvoGen-dependent tests are skipped.

G15 registers KAE as the optional `kenshi` entry point in
`evogen.subjects`. The integration package is separate from ordinary
`kenshi_agent` imports and imports EvoGen lazily only after the host loads the
entry point. The optional dependency is pinned to EvoGen public commit
`5e72ca364f0a1b2c5b23d41c9af5a2a15099b946` and is constrained to Python below
3.14 because KAE supports Python 3.14 while EvoGen currently does not.

The KAE-owned factories provide the API 1.1 bootstrap, runner, environment
investigator, builder, adversarial reviewer, evaluator, materializer, doctor,
and conformance fixture. Builder, reviewer, evaluator, and materializer are
distinct authorities. Candidates are written to an isolated scratch
workspace, checked for digest integrity and forbidden literals, evaluated on
the symmetric four-category suite, and materialized only through typed
content-addressed artifacts. The candidate runner recomputes the SHA-256 of
the declared source bytes; improved behavior requires that digest to match the
plugin artifact and the exact generated candidate bytes. Tampered or unrelated
bytes remain blocked. A retained child adds only the synthetic-only
`kae_synthetic_observation` capability, with experiment evidence and
implementation references bound to exact content digests.

The runner is intentionally a synthetic proof fixture. It accepts only the
four opaque G15 scenarios, emits typed events with unique identities and
contiguous ordering, writes traces under the host workspace, and records
explicit synthetic/read-only metadata. An execution receipt never certifies a
world effect; a later independent outcome observation carries that distinction.
The adapter does not instantiate KAE live or replay environments, input
controllers, native transport, application launch, save/DLL paths, or G16 run
bundle ingestion.

The capability manifest is projected from KAE's existing generated authority;
no second hand-maintained capability list is introduced. The doctor verifies
that authority, its typed digest, and CAS linkage before returning a complete
empty diagnostic collection. Missing or corrupt authority raises and is
reported as a diagnostic failure.

## Status

G15 is finished and was published on 15 August 2026 in commit `2c2eb36`: optional
packaging, metadata discovery, API 1.1 factories, synthetic runner, adversarial
candidate path, doctor, and host conformance proof are implemented and tested. The
[milestone record](archive/EVOGEN_G15_CHECKPOINT.md) keeps the evidence from that time.
G16, which would read real run bundles, has not been started.

Withheld claims are explicit: this does not prove live Kenshi control, replay
consumption, native/DLL compatibility, save mutation, observer behavior, or
world-effect capability. The adapter's synthetic outcome evidence is not a
live or replay claim.
