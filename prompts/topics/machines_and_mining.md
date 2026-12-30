---
about: Ore, wells, farms, furnaces and workbenches; how to get goods out of them and turn them into money.
sources:
  research: [resource_operators, task_channels, inventory_transfer]
  wiki: [Trade Goods]
---
- Kenshi's machines all work alike: ore deposits, wells, farms, furnaces,
  workbenches and generators. People operate one, some need inputs or power, and
  what it makes piles up inside it. A `machine` entry in telemetry is the game's
  own reading.
- When `output_full` is true the machine has stopped, and sending or leaving
  people on it earns nothing. Empty it first: `loot_target` opens it beside that
  person's own inventory, then `transfer_item` moves the goods across. It takes a
  `quantity`, so move all you mean to in one step rather than a piece at a time.
- Ore is bulky, so a full backpack takes only part of it. Use somebody with room,
  or make room, then put people back to work.
- Income comes from carrying the output off and selling it, so a mining plan is
  work, collect, repeat, sell.
- A missing input (`inputs_empty`) or missing power stops a machine the same way,
  until somebody supplies it.
- On a natural resource, `operate` gives a standing job that goes on after the
  first person is accepted. That suits people who mine in the background while
  others do something else, and `clear_character_jobs` ends it.
  `produce_resource_output` runs one watched cycle of one item and then releases
  the job.
- A machine only takes as many people as `operator_capacity`. Whoever is sent
  beyond that queues up and makes nothing; `current_operator_ids` says who was
  really accepted.
- Other people's machines are theirs. An offer says whose a thing is.
