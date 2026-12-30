# Kenshi Agent Environment

Kenshi Agent Environment lets a language model choose actions in a live game.<br>
It’s for engineers testing how agents act when the world changes between observation and execution.<br>
You can [watch it play a small made-up town](#try-it-without-the-game) without owning the game.

![Ruka and Slowline stand at a table in a bar in Kenshi. A recruit named Meathead says "My price is 6000 Cats" and the squad has 352. Below, the agent's own words: "The squad cannot afford the recruit, so I will end the recruitment attempt and pivot to exploring Squin for profitable opportunities to build up funds." It chose "Sorry, not interested" and Kenshi reported the conversation closed.](docs/images/live-decision.jpg)

*One turn from a live run on 30 December 2026. The picture is the frame the model was
given, and the quoted words come from that run's log.*

A target can move or disappear while the model decides. The runtime rechecks
the chosen action against fresh state before sending it to the native mod.
Agents acting in the physical world face the same risk of acting on stale observations.

The run log helps answer three questions. Was the action accepted? Did the world change?
Does the log contain enough evidence to tell?

This is experimental software for supervised runs with disposable saves. It is not
a general-purpose Kenshi bot.

## Try it without the game

You need Git and [uv](https://docs.astral.sh/uv/), and nothing else: no Kenshi, no Windows, no
API key.

```bash
git clone https://github.com/libardo667/kenshi-agent-env
cd kenshi-agent-env
uv run kenshi-agent run
```

![The demo, seen from above: a wanderer digs iron at a deposit, walks to the general store and finds it locked for the night, then sells the iron in the bar and buys three meals.](docs/images/demo.gif)

A wanderer has twenty cats, Kenshi's money, and nothing to eat. The town has a deposit to
dig, a store that locks at eight and a bar that stays open. It takes about twenty seconds. The
terminal shows each decision as it is made, and the pictures and the full log land in
`runs/<run-id>/`.

The town is a stand-in written for this repository, not Kenshi. It answers a handful of
orders in the same words the mod uses, so everything around it is the real thing: the
same menu of actions, the same rechecks, the same log. By default a short set of rules
picks from the menu. To let a model do it, put an OpenRouter key in `.env` (start from
`.env.example`) and run:

```bash
KENSHI_AGENT_PLANNER=openrouter uv run --extra openai kenshi-agent run
```

The rules only know how to get three meals. A model can be sent after something else with
`--objective "…"`. `config/default.yaml` holds the town's settings: try starting with more
money, or in the morning.

## How a turn works

```mermaid
flowchart TD
    game["Kenshi and the mod"] -- "what is there now, and a picture" --> menu["List what can be done"]
    menu --> model["The model picks one"]
    model --> check{"Still true?"}
    check -- "no" --> menu
    check -- "yes" --> order["Give the order"]
    order --> game
    order --> log["Write down what was asked,<br>accepted and changed"]
```

1. The native mod publishes the current state: the squad and who is selected, nearby
   people, buildings and things, inventories, conversations, and how earlier orders went.
2. The runtime captures a matching screenshot and lists the actions that state allows.
3. The model chooses from that list and says why.
4. The runtime reads fresh state and refuses the action if its target, selection, or
   other requirements changed.
5. The mod gives Kenshi the order and reports whether the game accepted it and how it
   ended.
6. The runtime logs the observation, decision, order and result. A live run finishes by
   confirming that the game is paused.

The model never writes key presses, screen coordinates or retry loops. The demo and live
runs go through the same steps; only what answers the orders differs. The town also holds
still while the agent thinks between orders, and Kenshi does not.

## What the agent can do in Kenshi

- go to a building and inside it, walk to a person, move in a direction, travel to a
  place on the map, and regroup the squad;
- select people, split the squad into platoons, and clear jobs;
- give the orders Kenshi's own right-click menu would show for a person or a thing, such
  as bandaging somebody;
- talk to people, answer them, and trade;
- mine and collect resources, loot, and move items between open inventories;
- pause, change the game's speed, and wait;
- see whose things are whose, what counts as theft, and who in the squad is wanted or
  jailed, and break the law if it chooses to;
- take over an eligible nearby character's body; and
- keep campaign memories and notes between runs, and ask a stronger model for advice.

The [interaction catalog](docs/generated/INTERACTION_CATALOG.md) is generated from the
code and lists every one of them. [What the live runs have shown](docs/RUN_EVIDENCE.md)
says which have been seen working in the game, and what is still unproven.

## Play it live

A live run needs Kenshi on Windows, RE_Kenshi, the mod in this repository, and this
repository under WSL. [Running it with Kenshi](docs/LIVE_KENSHI.md) covers the setup, the
first run, changing the objective while it plays, and playing on a second computer.

## Inspect one run without the game

A controller can acknowledge a command and advance the world clock while nothing
changes for the agent. Compare the receipt with the later observation before
drawing conclusions about the action. The repository includes one turn from a live run,
in which a squad sells three Copper in a bar:

```bash
uv run --frozen python -m kenshi_agent.tooling.reporting_surface tests/fixtures/run_bundles/copper_sale/events.jsonl
```

The [sample report](docs/generated/REPORTING_SURFACE.md) shows the answer. Substitute a
run’s own `events.jsonl` to investigate it.

Append `--json --require-pairs` to that command for aggregate command counts and an exit status.
Zero means every command ID in this log has one consistent receipt and later
outcome. One indicates missing, ambiguous or incomplete evidence, including
an empty set of commands. Two indicates an unreadable or malformed event stream.
Events without a command ID, including runtime-only stops, have separate counts.
A `no_op` can be a consistent pair. This checks recorded observations and
cannot certify live gameplay.

The portable checks for this use the demo's runner and remove, duplicate, contradict and
reorder events in temporary logs:

```bash
uv run --frozen --extra dev pytest tests/test_action_evidence.py
```

You can also have an agent choose for itself at every point where a recorded one did,
to compare two models or two prompts on the same situations. Set
`log_full_observations: true` under `runtime` in the config before recording, then:

```bash
uv run kenshi-agent run --mode replay --log runs/<run-id>/events.jsonl
```

Nothing is carried out, and the recorded world goes its own way whatever is ordered.

## How it was built

I’m Levi Banks. I designed the boundary between choosing an action and
executing it, and decided what a run must show before I count an effect.
Claude Code and Codex wrote most of the code. The agent discussions are
private. The [integration record](https://github.com/libardo667/evogen/blob/main/docs/INTEGRATION_CHECKPOINT.md)
records reviewer objections to the Kenshi adapter and how they were tested.
`./dev verify-portable` checks the reporting logic. A live result still
needs observations from the game.

## Working on the code

Run the complete portable gate from the repository root:

```bash
./dev verify-portable
```

The command installs the locked development dependencies, runs tests, Ruff, and
mypy, validates reverse-engineering evidence, regenerates schemas and documentation,
checks their bytes for staleness, and rejects whitespace errors. GitHub Actions runs
that same command on CPython 3.11, 3.12, 3.13 and 3.14. Files under `schemas/` and
`docs/generated/` are generated from the current models and registries. Do not edit
them by hand.

Before adding controller-authored behavior for an inferred engine rule, start from
the [reverse-engineering evidence guide](game_sources/research/README.md) and the
[reverse-engineering issue form](.github/ISSUE_TEMPLATE/reverse-engineering-evidence.yml).
Each subsystem gets the same validated six-file package; the generated
[research index](docs/generated/RESEARCH_EVIDENCE_INDEX.md) shows the current
conclusions and withheld boundaries.

What the agent knows about Kenshi is in `prompts/topics`, one file for each side of the
game. The model always sees one line about every topic. A topic opens in full when the game
makes it matter, or when the model asks for it. To correct or add one, edit or add a
Markdown file there: `about` is the line that is always visible, and `sources` names the
research packages and wiki articles that its claims come from. Topics have no length limit.
For a topic that should open by itself, also add its condition to `OPENS_BY_ITSELF` in
`src/kenshi_agent/topics.py`.

Where to read more:

- [how the code is put together](ARCHITECTURE.md)
- [the native mod and its protocol](native/KenshiAgentTelemetry/README.md)
- [every `./dev` command](docs/generated/DEV_CLI.md)
- [operation definitions](docs/generated/OPERATION_DEFINITIONS.md)
- [the Protocol 2.0 world model](docs/PROTOCOL_2_WORLD_MODEL_DECISION.md)
- [the optional EvoGen adapter](docs/EVOGEN_SUBJECT.md)

Finished plans and past milestones are kept for their history only: the
[architecture reconstruction](docs/ARCHITECTURE_RECONSTRUCTION.md), its
[Stage 8 acceptance report](docs/reconstruction/stage_8_acceptance.md), the
[interaction-scope plan](docs/archive/KENSHI_INTERACTION_SCOPE_ORDER_LIFECYCLE_PLAN.md),
the [body-shift plan](docs/archive/KENSHI_BODY_SHIFT_PLAN.md) and the
[EvoGen adapter milestone](docs/archive/EVOGEN_G15_CHECKPOINT.md).

```text
src/kenshi_agent/          Python runtime, planning, actions, and tools
native/                    Kenshi native mod and command protocol
game_sources/              Captured Kenshi declarations and research evidence
config/                    Demo and live configuration
prompts/                   Planner and memory prompts, and the guide to the game
knowledge/                 Strategy reference material
scenarios/                 Authored starts and saved fixtures
schemas/                   Generated data schemas
docs/                      Guides, evidence, and generated reports
tests/                     Portable tests
runs/                      Local run logs; ignored by Git
```

## License

GPL-3.0-or-later. The native mod links against GPL-licensed KenshiLib. Kenshi is owned
by Lo-Fi Games. This unofficial project does not include Kenshi game assets or game
binaries. The screenshot above shows Lo-Fi Games' work.
