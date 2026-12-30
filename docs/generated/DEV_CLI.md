# `./dev` command reference

Generated from `kenshi_agent.tooling.dev_cli`; do not edit by hand.
Regenerate with `python scripts/export_docs.py`.

## `./dev`

```text
usage: ./dev [-h] {verify-portable,doctor,launch,run,tui,telemetry,affordances,snapshot,recover,stop,scenario,setup,generation-manifest,capability-manifest,trajectory-export,objective,remote} ...

Safe, state-aware Kenshi live development. Use 'run' for the normal launch-and-agent workflow.

positional arguments:
  {verify-portable,doctor,launch,run,tui,telemetry,affordances,snapshot,recover,stop,scenario,setup,generation-manifest,capability-manifest,trajectory-export,objective,remote}
    verify-portable           Run the complete reproducible gate without touching Windows or Kenshi.
    doctor                    Check every launch prerequisite without sending input.
    launch                    Launch Kenshi without starting an agent.
    run                       Use a safe loaded game or launch one, then run the agent.
    tui                       Launch an interactive terminal UI for composing a run configuration.
    telemetry                 Print the current player-readable telemetry as JSON.
    affordances               Show the affordance menu the agent would be offered right now.
    snapshot                  Capture one frame with its matching telemetry evidence.
    recover                   Leave Kenshi safely paused and release stranded display ownership.
    stop                      Safely pause and close Kenshi.
    scenario                  Manage reproducible starts and immutable save fixtures.
    setup                     Apply an explicit reversible host repair.
    generation-manifest       Write a deterministic, redacted generation provenance manifest.
    capability-manifest       Write the exact generated EvoGen capability manifest without launching Kenshi.
    trajectory-export         Export one exact KAE event log into an EvoGen trajectory bundle.
    objective                 Give the agent that is running something else to do.
    remote                    Deploy to, start, steer, watch and pause Kenshi on another computer.

options:
  -h, --help                  show this help message and exit

Examples:
  ./dev doctor
  ./dev run --objective 'Reach Squin' --control live
  ./dev telemetry --watch
  ./dev recover
```

## `./dev verify-portable`

```text
usage: ./dev verify-portable [-h]

Install the locked development environment, run every portable check, and prove checked-in schemas and documentation are current.

options:
  -h, --help        show this help message and exit
```

## `./dev doctor`

```text
usage: ./dev doctor [-h] [--timeout TIMEOUT] [--scenario SCENARIO | --game-start GAME_START]

Check Steam, memory, graphics, display, crash, and selected start state.

options:
  -h, --help               show this help message and exit
  --timeout TIMEOUT        Maximum seconds for bounded readiness checks. (default: 60.0)
  --scenario SCENARIO      Use this exact restored and attested scenario fixture. (default: None)
  --game-start GAME_START  Start this exact bundled authored start and prove its initial state. (default: None)
```

## `./dev launch`

```text
usage: ./dev launch [-h] [--timeout TIMEOUT] [--scenario SCENARIO | --game-start GAME_START | --title] [--resume-launcher] [--focus-display]

Launch Kenshi and optionally load one exact start source.

options:
  -h, --help               show this help message and exit
  --timeout TIMEOUT        Maximum seconds for each bounded startup wait. (default: 60.0)
  --scenario SCENARIO      Use this exact restored and attested scenario fixture. (default: None)
  --game-start GAME_START  Start this exact bundled authored start and prove its initial state. (default: None)
  --title                  Stop at the title screen instead of loading a world. (default: True)
  --resume-launcher        Resume one verified native Kenshi window left by an interruption. (default: False)
  --focus-display          Temporarily switch to the external 1920x1080 display only; the default keeps the internal panel and external display active. (default: False)
```

## `./dev run`

```text
usage: ./dev run [-h] [--timeout TIMEOUT] [--scenario SCENARIO | --game-start GAME_START] [--objective OBJECTIVE] [--campaign CAMPAIGN] [--prompt-file PROMPT_FILE] [--advisor-corpus-file ADVISOR_CORPUS_FILE] [--steps STEPS] [--run-id RUN_ID] [--control {plan-only,live}] [--focus-display]

Run the agent in a fresh or already-loaded world. Ambiguous live state fails closed.

options:
  -h, --help                  show this help message and exit
  --timeout TIMEOUT           Maximum seconds for each bounded startup wait. (default: 60.0)
  --scenario SCENARIO         Use this exact restored and attested scenario fixture. (default: None)
  --game-start GAME_START     Start this exact bundled authored start and prove its initial state. (default: None)
  --objective OBJECTIVE       Override the configured objective for this run. (default: None)
  --campaign CAMPAIGN         Save-lineage identity used for durable memory continuity. (default: None)
  --prompt-file PROMPT_FILE   Planner prompt file override. (default: None)
  --advisor-corpus-file ADVISOR_CORPUS_FILE
                              Advisor corpus file override. (default: None)
  --steps STEPS               Override the configured step ceiling. (default: None)
  --run-id RUN_ID             Exact run identifier; generated when omitted. (default: None)
  --control {plan-only,live}  plan-only sends no gameplay actions; live takes desktop input ownership for the run. (default: plan-only)
  --focus-display             Temporarily switch to the external 1920x1080 display only; the default keeps the internal panel and external display active. (default: False)
```

## `./dev tui`

```text
usage: ./dev tui [-h]

Drive ./dev run through a compact terminal UI and launch with the same safety rules.

options:
  -h, --help        show this help message and exit
```

## `./dev telemetry`

```text
usage: ./dev telemetry [-h] [--watch] [--interval INTERVAL]

options:
  -h, --help           show this help message and exit
  --watch              Emit newline-delimited snapshots until interrupted. (default: False)
  --interval INTERVAL  Seconds between watched snapshots. (default: 1.0)
```

## `./dev affordances`

```text
usage: ./dev affordances [-h] [--watch] [--interval INTERVAL] [--json] [--capture CAPTURE]

options:
  -h, --help           show this help message and exit
  --watch              Re-render whenever the menu changes until interrupted. (default: False)
  --interval INTERVAL  Seconds between telemetry reads while watching. (default: 1.0)
  --json               Emit newline-delimited menu payloads instead of a rendered menu. (default: False)
  --capture CAPTURE    Append every distinct menu to this newline-delimited JSON file. (default: None)
```

## `./dev snapshot`

```text
usage: ./dev snapshot [-h] [--label LABEL]

options:
  -h, --help        show this help message and exit
  --label LABEL     Filesystem-safe evidence label. (default: snapshot)
```

## `./dev recover`

```text
usage: ./dev recover [-h] [--timeout TIMEOUT] [--dismiss-crash]

options:
  -h, --help         show this help message and exit
  --timeout TIMEOUT  Maximum seconds for each bounded recovery wait. (default: 15.0)
  --dismiss-crash    After archiving a visible crash, explicitly dismiss its unsent reporter. (default: False)
```

## `./dev stop`

```text
usage: ./dev stop [-h] [--timeout TIMEOUT] [--save]

options:
  -h, --help         show this help message and exit
  --timeout TIMEOUT  Maximum seconds for safe pause and close confirmation. (default: 15.0)
  --save             Quicksave first, and stay open unless a new save reaches the disk. (default: False)
```

## `./dev scenario`

```text
usage: ./dev scenario [-h] ACTION ...

positional arguments:
  ACTION
    list            List and verify captured fixtures.
    install-starts  Install and verify the exact bundled authored starts.
    capture         Copy one closed save into the immutable fixture store.
    restore         Restore a fixture into the reserved project-owned save slot.

options:
  -h, --help        show this help message and exit
```

## `./dev scenario list`

```text
usage: ./dev scenario list [-h]

options:
  -h, --help  show this help message and exit
```

## `./dev scenario install-starts`

```text
usage: ./dev scenario install-starts [-h]

options:
  -h, --help  show this help message and exit
```

## `./dev scenario capture`

```text
usage: ./dev scenario capture [-h] --source-save SOURCE_SAVE --scenario-id SCENARIO_ID --save-id SAVE_ID --environment {indoor,outdoor} --danger {hostile,safe} --economy {broke,funded} --party {solo,squad} --time-of-day {day,night}

options:
  -h, --help                  show this help message and exit
  --source-save SOURCE_SAVE   Closed Kenshi save directory to copy.
  --scenario-id SCENARIO_ID   New immutable fixture ID.
  --save-id SAVE_ID           Stable source-save identity.
  --environment {indoor,outdoor}
                              Observable environment axis.
  --danger {hostile,safe}     Observable danger axis.
  --economy {broke,funded}    Observable economy axis.
  --party {solo,squad}        Observable party axis.
  --time-of-day {day,night}   Observable time axis.
```

## `./dev scenario restore`

```text
usage: ./dev scenario restore [-h] scenario_id

positional arguments:
  scenario_id  Exact fixture ID to restore.

options:
  -h, --help   show this help message and exit
```

## `./dev setup`

```text
usage: ./dev setup [-h] ACTION ...

positional arguments:
  ACTION
    graphics        Install the canonical live configuration's reversible graphics settings.

options:
  -h, --help        show this help message and exit
```

## `./dev setup graphics`

```text
usage: ./dev setup graphics [-h]

options:
  -h, --help  show this help message and exit
```

## `./dev generation-manifest`

```text
usage: ./dev generation-manifest [-h] --output OUTPUT [--prompt-file PROMPT_FILE] [--advisor-corpus-file ADVISOR_CORPUS_FILE] [--scenario-attestation SCENARIO_ATTESTATION] [--game-start GAME_START] [--script-file SCRIPT_FILE] [--kenshi-executable KENSHI_EXECUTABLE] [--built-dll BUILT_DLL] [--staged-dll STAGED_DLL] [--installed-dll INSTALLED_DLL]

Write one exact KAE generation identity without launching or contacting Kenshi.

options:
  -h, --help                  show this help message and exit
  --output OUTPUT             Atomic JSON output path; its parent directory must already exist.
  --prompt-file PROMPT_FILE   Exact planner prompt override to identify. (default: None)
  --advisor-corpus-file ADVISOR_CORPUS_FILE
                              Exact advisor strategy corpus override to identify. (default: None)
  --scenario-attestation SCENARIO_ATTESTATION
                              Verified scenario attestation whose exact fixture still exists. (default: None)
  --game-start GAME_START     Exact checked-in authored Game Start ID; recorded separately from scenario/save identity. (default: None)
  --script-file SCRIPT_FILE   Required exact decision script when planner.kind is scripted. (default: None)
  --kenshi-executable KENSHI_EXECUTABLE
                              Optional observed Kenshi executable to compare with research authority. (default: None)
  --built-dll BUILT_DLL       Optional native build output to hash. (default: None)
  --staged-dll STAGED_DLL     Optional staged DLL override; repository staging is checked by default. (default: None)
  --installed-dll INSTALLED_DLL
                              Optional exact DLL loaded by Kenshi to hash. (default: None)
```

## `./dev capability-manifest`

```text
usage: ./dev capability-manifest [-h] --generation-id GENERATION_ID --output OUTPUT

Project KAE's operation, protocol, continuity, outcome, recovery, and proof authorities into one canonical capability manifest.

options:
  -h, --help                  show this help message and exit
  --generation-id GENERATION_ID
                              The already-computed 64-character generation identity.
  --output OUTPUT             Atomic JSON output path; its parent directory must already exist.
```

## `./dev trajectory-export`

```text
usage: ./dev trajectory-export [-h] --events EVENTS --generation-manifest GENERATION --capability-manifest CAPABILITY --scenario-id SCENARIO_ID --output OUTPUT

Validate exact source events and linked generation/capability manifests, then atomically publish raw and normalized trajectory evidence.

options:
  -h, --help                  show this help message and exit
  --events EVENTS             Closed source SessionLogger JSONL event file.
  --generation-manifest GENERATION
                              Exact generation manifest linked to the capability manifest.
  --capability-manifest CAPABILITY
                              Exact generated capability manifest linked to the generation.
  --scenario-id SCENARIO_ID   Explicit scenario identity for the exported trajectory.
  --output OUTPUT             New output bundle directory; publication is atomic and never overwrites.
```

## `./dev objective`

```text
usage: ./dev objective [-h] TEXT

Replace the objective of the run in progress. The agent stops waiting, or stops watching the order it gave, and decides again. Orders already given in Kenshi stay, the game keeps playing, and the run keeps its remaining turns.

positional arguments:
  TEXT              What to do now, in quotes.

options:
  -h, --help        show this help message and exit
```

## `./dev remote`

```text
usage: ./dev remote [-h] ACTION ...

Work here while Kenshi and its agent run on another computer over SSH. Set it up by copying config/remote.example.toml to remote.local.toml.

positional arguments:
  ACTION
    status          Show the connection, game, agent, code and mod.
    deploy          Send one commit and rebuild the mod if its source changed.
    start           Start an agent run there. It continues without this connection.
    watch           Follow a run as it happens, reconnecting if the link drops.
    objective       Give the agent that is running something else to do.
    pause           Stop the agent and confirm that Kenshi is paused.

options:
  -h, --help        show this help message and exit
```

## `./dev remote status`

```text
usage: ./dev remote status [-h] [--json]

options:
  -h, --help        show this help message and exit
  --json            Print the state as one JSON object. (default: False)
```

## `./dev remote deploy`

```text
usage: ./dev remote deploy [-h] [--close-game] [revision]

positional arguments:
  revision          Commit to send. (default: HEAD)

options:
  -h, --help        show this help message and exit
  --close-game      If the mod must be rebuilt while Kenshi is open, quicksave and close it. (default: False)
```

## `./dev remote start`

```text
usage: ./dev remote start [-h] [--timeout TIMEOUT] [--scenario SCENARIO | --game-start GAME_START] [--objective OBJECTIVE] [--campaign CAMPAIGN] [--prompt-file PROMPT_FILE] [--advisor-corpus-file ADVISOR_CORPUS_FILE] [--steps STEPS] [--run-id RUN_ID] [--control {plan-only,live}] [--focus-display]

Start one agent run. Takes the same options and environment settings as './dev run'. Prompt and corpus files must be part of the deployed commit.

options:
  -h, --help                  show this help message and exit
  --timeout TIMEOUT           Maximum seconds for each bounded startup wait. (default: 60.0)
  --scenario SCENARIO         Use this exact restored and attested scenario fixture. (default: None)
  --game-start GAME_START     Start this exact bundled authored start and prove its initial state. (default: None)
  --objective OBJECTIVE       Override the configured objective for this run. (default: None)
  --campaign CAMPAIGN         Save-lineage identity used for durable memory continuity. (default: None)
  --prompt-file PROMPT_FILE   Planner prompt file override. (default: None)
  --advisor-corpus-file ADVISOR_CORPUS_FILE
                              Advisor corpus file override. (default: None)
  --steps STEPS               Override the configured step ceiling. (default: None)
  --run-id RUN_ID             Exact run identifier; generated when omitted. (default: None)
  --control {plan-only,live}  plan-only sends no gameplay actions; live takes desktop input ownership for the run. (default: plan-only)
  --focus-display             Temporarily switch to the external 1920x1080 display only; the default keeps the internal panel and external display active. (default: False)
```

## `./dev remote watch`

```text
usage: ./dev remote watch [-h] [run_id]

positional arguments:
  run_id            Run to follow; the latest when omitted. (default: None)

options:
  -h, --help        show this help message and exit
```

## `./dev remote objective`

```text
usage: ./dev remote objective [-h] TEXT

Replace the objective of the run in progress. The agent stops waiting, or stops watching the order it gave, and decides again. Orders already given in Kenshi stay, the game keeps playing, and the run keeps its remaining turns.

positional arguments:
  TEXT              What to do now, in quotes.

options:
  -h, --help        show this help message and exit
```

## `./dev remote pause`

```text
usage: ./dev remote pause [-h] [--timeout TIMEOUT]

options:
  -h, --help         show this help message and exit
  --timeout TIMEOUT  Maximum seconds to wait for the agent to stop. (default: 60.0)
```
