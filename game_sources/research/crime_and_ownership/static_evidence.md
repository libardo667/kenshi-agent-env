# Static evidence

Read on 2026-12-30 from two installed 1.0.65 executables: Steam's, fingerprinted
in `call_sites.json`, and the copy that RE_Kenshi starts. Every function below was
compared between the two. All are the same instruction for instruction, except that
the price table in `getBountyForCrime` lies at another address.

## Crimes

`BountyManager::setCrime` (declared `0x8516F0`) records nothing when the doer is
law enforcement or sits in a cell, and nothing against no faction, a faction
marked `notARealFaction`, one whose `fundamentalNPCType` is 8 (outlaws), the
doer's own faction, or the faction the doer passes for, unless the doer is or was
a slave. Otherwise it stores the crime, the faction and the victim, for at least
three seconds. The crime clears when that time runs out.

`getBountyForCrime`, in cats: enslaving and trespassing 100; assault, looting and
farm eating 500; lockpicking and fencing 1,000; stealing, escaping prison and
uniform theft 2,500; murder, freeing slaves, smuggling, terrorism and kidnapping
5,000; assaulting an important person 50,000.

The price is added by `assignBountyForCrimes`, which the dialogue of whoever
enforces the law calls after a crime was noticed. A crime that nobody notices
costs nothing. The chance that Kenshi rolls for a theft covers only the taking
itself. The thief's running crime is a separate record, and somebody who sees it
can still act on it: in run `20261230-law-02` the goods passed the roll and the
bounty came one snapshot later.

## Bounties and jail

Each `Bounty` belongs to one faction and has an amount, one bit for each crime,
and the hour it was assigned. `getBountyExpirationTime` is 0.04 hours for each
cat, and from 10,000 cats a number of hours that Kenshi shows as never. `getPercievedBounty` can insert an entry
into the map while looking, so the mod walks the map instead.

`getPrisonSentenceInHours` gives 16 hours without a bounty, 999,999 above 25,000
cats, and otherwise a share of the bounty that is set at run time.
`Character::isPrisonerFreeToGo` is true for somebody who is no slave once
`prisonSentenceToServe` hours have passed since `prisonSentenceBeganTime`, or
when no sentence was ever stamped.

## Owners

An item records a `properOwner`. `isStolen(true)` is what the game's tooltip and
prices use: there is an owner, it is not the household that holds the item, not
of the same faction, and not of an outlaw or unreal one. `notifyTheftFrom` sets an
owner only when there is none yet.

## Taking and selling

`InventoryGUI::RClickAutoTrade` checks in this order:

1. Whether the two windows are trading for money, or else `isStealing`. The
   latter is false between two inventories of the squad, for an animal without a
   backpack, for a source whose faction is not real, and for camping gear. It also
   answers no for a crate in a shop while a money trade is open beside it, so the
   mod restates the rule and asks about payment first.
2. Whether they are near enough. A thief has to be nearer than a customer.
3. When stealing from a character, or from a crate in a household with a leader:
   the crime is stealing, or looting when that person is unconscious, unless
   `isItOkForMeToLoot` allows it. Then `ImStealingDoYouNotice` rolls
   `getStealingSuccessChance`, and being noticed closes every inventory.
4. When trading: `stolenGoodsDetectionCheck` rolls `getFencingSuccessChance` for
   the receiver, then `smugglingTradeCheck` refuses what the town's trade culture
   bans unless the receiver's squad buys it. Both close every inventory.
5. What was taken is marked with `notifyTheftFrom` for the source's owner. What
   the squad hands back to that owner, or to their faction, loses its mark. What a
   seller wears is not sold.

One right click moves one slot, so each of these is decided slot by slot.

`getStealingSuccessChance` and `getFencingSuccessChance` only read, and can exceed
one. The two checks that use them, and `smugglingTradeCheck`, make people speak
and act, so the mod calls them only while it carries out a transfer.
