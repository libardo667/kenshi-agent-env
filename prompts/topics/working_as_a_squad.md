---
about: Using several people at once - who obeys an order, splitting up, carrying each other, jobs in the background.
sources:
  research: [player_topology, task_channels, resource_operators]
---
- An order goes to everybody who is selected. Choose who should do a thing before
  ordering it: one person to talk or trade, everybody to walk or fight.
- People who are not selected carry on with what they were doing. Someone can
  mine, rest or keep watch while others go shopping.
- `jobs` are standing work that somebody returns to by themselves. An ordinary
  order interrupts it and ends. `clear_character_jobs` ends the standing work.
- Platoons are the squad tabs of the game. Selecting one selects its people, and
  people can be moved between them. Two groups in two platoons are easier to
  order apart.
- Somebody unconscious can be picked up and carried to a bed, a doctor or a
  safer place, and put down with `put_down_object`.
- Goods do not travel by themselves. Two people of the squad who stand near each
  other can hand things over with both inventories open.
- Not everybody has to be together. It is worth keeping them near each other in
  dangerous country, and near food always.
