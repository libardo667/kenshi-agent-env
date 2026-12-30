# ABI notes

`Character`, `BountyManager`, `Bounty`, `StateBroadcastData` and `Item` are read
in place through KenshiLib 0.4.0 member declarations, and the inspected functions
use the same offsets: `committingCrime` `0x58`, `crimeAgainstFaction` `0x60`,
`crimeExpiry` `0x90`, `prisonSentenceBeganTime` `0x98` and `prisonSentenceToServe`
`0xA0` in `BountyManager`, `notARealFaction` `0x1D0` and `fundamentalNPCType`
`0x34` in `Faction`, `properOwner` `0x140` and `isEquipped` `0x129` in `Item`,
`_iBuyIllegalGoods` `0xED` in `Platoon`.

`isItOkForMeToLoot`, `ImStealingDoYouNotice`, `stolenGoodsDetectionCheck` and
`smugglingTradeCheck` are virtual and go through Kenshi's own table. The last
returns a `YesNoMaybe` through a hidden pointer, as a class with constructors does.

Only a transfer writes: it records the crime, lets the owner react, and marks the
goods. Reading telemetry inserts nothing into the bounty map or an item's data.
No pointer outlives a frame.
