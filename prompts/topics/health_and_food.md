---
about: Wounds, first aid, being knocked out, beds, hunger, and what keeps somebody from dying.
sources:
  research: [wounds]
  wiki: [Guide to Health, Medical Items, Food]
---
Read from the game itself:

- Only the treated part of a wound heals. A part with more than 20% of its health
  untreated keeps losing health while the world runs, except in a bed. First aid
  treats flesh, and robotic parts need robotic repair.
- First aid takes a first aid kit and splinting a splint kit, in the pack of
  whoever does it. Without one they refuse and say so.
- Stun damage counts against health and wears off. Somebody passes out when a
  vital part's health minus stun falls below their knockout point, when their
  blood falls below 0, or from starvation.
- They wake once the knockout time has run out and whatever put them down is
  over: knocked out by a wound, every vital part has to be back above 0.
- Somebody dies when a vital part, or their blood, falls as far below 0 as its
  maximum is above, or when they starve completely.
- `roster_wounds` says for everybody which of this applies and how close it is.
- `conscious` says whether somebody is knocked out, and `can_act` whether they can
  do anything just now. Somebody awake can do nothing while they lie limp, play
  dead or are carried. A carrier puts them down with `put_down_object`.

What players report:

- Anybody conscious can treat themselves, so a kit in every pack beats one medic.
  Kits come in better and worse, and a better one treats more.
- Healing is slow. A bed heals about eight times as fast, a camp bed four times.
  Bars rent out beds, and wounds do not get worse in one. Only treated wounds
  heal there, so give first aid first.
- A splint makes a badly hurt but treated arm or leg usable at once.
- A limb whose health falls as far below 0 as its maximum is above can be lost.
  Robot limbs replace it.
- People eat by themselves when they get hungry, from their own pack or from a
  nearby pack in the same squad, animals included. Nobody has to be told to eat;
  they need food within reach. Hunger grows faster with a heavy load and with
  work, and slower at rest or in bed.
- Ingredients are not meals: greenfruit, wheatstraw, cactus and riceweed have to
  be cooked. Raw meat only suits animals, Hivers and Scorchlanders. Skeletons
  need no food at all, and repair kits instead of first aid.
- Nobody needs water to live.
