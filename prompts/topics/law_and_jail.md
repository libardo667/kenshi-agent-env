---
about: What counts as a crime, bounties, being locked up or enslaved, and how each of those ends.
sources:
  research: [crime_and_ownership]
  wiki: [Bounty, Police Station, Prisoner Cage, Slavery, Changelog]
---
Read from the game itself:

- Against anybody the law protects it is a crime to take their things, attack
  them, pick their locks, loot them while they are unconscious, eat from their
  farms, carry them off, free their slaves or prisoners, or break out of their
  jail. Outlaws are not protected, and nobody's law covers what is not owned.
- A crime only costs something once somebody notices it. The guards then add its
  price to the culprit's bounty: 100 cats for trespassing, 500 for assault or
  looting, 1,000 for picking locks or selling stolen goods, 2,500 for stealing,
  escaping from jail or wearing a stolen uniform, 5,000 for murder, kidnapping,
  smuggling or freeing slaves, and 50,000 for assaulting somebody important.
- Kenshi lists `open_door` on a locked door too, and whoever gets that order picks
  the lock. Seen in the game: one such order, on a shop that had shut for the
  night, cost 2,000 cats, and guards knocked out and jailed the whole squad of three.
- Nothing counts as a crime while whoever does it still sits in a cell. Getting
  out of the cell before the sentence is over does.
- Every faction keeps its own bounties. One is forgotten after an hour for every
  25 cats, and never by itself from 10,000 cats up.
- The higher the bounty, the longer the jail sentence. Above 25,000 cats it has
  no end. Seen in the Shek Kingdom: 20 hours for every 1,000 cats.
- `roster_law` shows how everybody in the squad stands.
- Serving the whole sentence settles it. Seen in the game: three people were let
  out by themselves within seconds of `free_to_go`, and their bounty was gone.

What players report:

- Guards take stolen goods off a prisoner, above all freshly stolen ones, and
  stolen weapons.
- Somebody else can pay a prisoner out. They talk to whoever runs the police
  station and pay about twice the bounty.
- `get_out_of_cage_escape` picks the lock of the cage. It keeps trying until it
  works, and more skill at picking locks makes it quicker. Being caught outside
  adds a bounty for escaping.
- In the towns of the Holy Nation and the United Cities, prisoners can be handed
  to slavers. The Shek Kingdom does not practise slavery.
- An escaped slave is hunted by slavers until people stop recognising them, some
  days later. A change of clothes helps.
- Bringing somebody who is wanted to a police station pays their bounty, and half
  of it when they are dead. It also pleases the faction that wanted them.
