# Running it with Kenshi

Use disposable saves and stay present during live runs. Keep unrelated private
windows off the captured display. This is experimental software; what it has been seen
doing in the game, and what is still unproven, is in [RUN_EVIDENCE.md](RUN_EVIDENCE.md).

## Set up

The supported live setup currently runs Kenshi on Windows from this repository under
WSL. It expects:

- Kenshi installed through Steam;
- RE_Kenshi and the `KenshiAgentTelemetry` native mod;
- CPython 3.11, 3.12, 3.13, or 3.14 on Windows for the live host process;
- the display, graphics, and memory setup checked by `config/live.yaml`; and
- an OpenRouter API key for the default live planner, or credentials for another
  configured planner.

Copy the environment template and add the credentials you use:

```bash
cp .env.example .env
```

From Windows PowerShell, install the editable live runtime:

```powershell
.\scripts\bootstrap_live_windows.ps1 -WithOpenAI
```

Build and install the native mod by following its
[setup instructions](../native/KenshiAgentTelemetry/README.md). The mod is the main
gameplay control interface as well as the source of live telemetry.

Then prepare and check the host:

```bash
./dev scenario install-starts
./dev setup graphics
./dev doctor
./dev launch --title
```

`./dev doctor` only checks the system; it does not send input. `./dev launch` stops if
the required Steam login, graphics profile, display, memory, telemetry, or requested
start state cannot be confirmed. Launch itself does not take over the mouse or
keyboard: the settings handoff is a strict native `WM_COMMAND`, and title/load/pause
transitions are request-file commands handled by the mod.

## Run the agent

`./dev run` is the normal live entrypoint. Start with a planning-only run:

```bash
./dev run \
  --game-start kae-03-broke-pair \
  --objective 'Assess the pair and make one grounded plan.' \
  --campaign first-pair-run \
  --steps 3 \
  --control plan-only
```

`plan-only` reads the game and calls the planner but sends no gameplay actions.

To let the agent act, use a disposable save and choose `live`:

```bash
./dev run \
  --game-start kae-03-broke-pair \
  --objective 'Find useful work and improve their situation.' \
  --campaign first-pair-run \
  --steps 12 \
  --control live
```

The live action path asks for explicit confirmation before entering its supervised
control session. Launch does not take desktop input. Press F12 for an emergency stop;
ordinary human input hands any active supervised control session back to the
operator.

If a run or terminal is interrupted, use:

```bash
./dev recover
```

This pauses Kenshi and releases display ownership. Use `./dev stop` to pause and close
the game through the supported path. If Kenshi has crashed, `./dev stop` keeps the crash
evidence under `runs/crashes` and closes what is left of the game.

For an interactive terminal launcher, run `./dev tui`. Other useful read-only tools
are:

```bash
./dev telemetry --watch
./dev affordances --watch
./dev snapshot --label before-test
```

## Play on another computer

You can write code on one computer while Kenshi and its agent run on another. The agent
always runs beside the game; the SSH connection only sends commits and orders and shows
what is happening. A run continues if the connection drops.

Copy [`config/remote.example.toml`](../config/remote.example.toml) to `remote.local.toml`,
which Git ignores, and fill in how SSH reaches WSL on the computer with Kenshi. That
computer needs its own checkout with the live setup above. Then:

```bash
./dev remote status
./dev remote deploy
./dev remote start --campaign my-save --objective "Reach Squin" --control live
./dev remote watch
./dev remote objective "Buy food for everyone, then head for the Hub"
./dev remote pause
```

`deploy` sends one commit and rebuilds the mod when its source changed. It stops without
changing anything if that computer has work the commit does not contain, or if Kenshi is
open and the mod needs replacing. `--close-game` makes it quicksave and close Kenshi first.
`objective` gives the running agent something else to do, without restarting it; on the
computer with Kenshi, `./dev objective "…"` does the same.
`pause` reports success only once it has seen the agent stop and the game paused.
`status` says when Kenshi has crashed; the next `start` or `deploy` clears it away.

See the [generated `./dev` command reference](generated/DEV_CLI.md) for every
option.

## Run records and campaign memory

Every run gets a directory under `runs/<run-id>/`. Its `events.jsonl` file records
observations, planner choices, action binding, native commands, monitor state,
results, safety events, and finalization. Sending a command is not treated as proof
that the game changed; later telemetry supplies that proof when it is available.

Campaign memory and fieldbook entries are stored in SQLite. Pass `--campaign` when
runs belong to the same ongoing save. Runs without the same campaign name cannot read
each other's saved claims. The `kenshi-agent memory` and `kenshi-agent fieldbook`
commands inspect those records without changing them.

Scenario fixtures are also checked against current telemetry. Naming a scenario or
save is not enough by itself to claim that the expected world is loaded.
