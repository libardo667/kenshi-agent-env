# Static evidence

The exact Kenshi 1.0.65 x64 executable, Steam build, KenshiLib 0.4.0 checkout,
library artifact, and header tree are fingerprinted in `call_sites.json`.
KenshiLib declares `ForgottenGUI::showTradeWindow` at RVA `0x7905D0` and the
`inventoryWindowsOpen` map keyed by owner `hand`. Current source requests a
pair, waits for two exact open windows in later telemetry, and never treats the
call return as proof that either window appeared.

For movement, KenshiLib declares `InventorySection::getItemAt` at RVA
`0x745AF0`, `Inventory::removeItemDontDestroy_returnsItem` at RVA `0x749800`,
and `Inventory::tryAddItem` at RVA `0x74AB10`. Current source measures source
and destination state, attempts rollback, and reports partial movement when
later destination counts contradict a false `tryAddItem` result.

Whether a transfer is paid for is Kenshi's `InventoryGUI::isTradingForMoney` at
declared RVA `0x70ECA0`, asked of the two windows. Disassembled in the installed
Steam 1.0.65 build on 2026-12-29, where this class sits `0x6A0` higher than the
declared RVAs: each open window carries a payment mark; `_showTradeWindow` sets
it on both windows for `TW_MONEY_TRADING`, and for `TW_AUTO` only when the other
party is an awake character; looting, and a window opened on its own, leave it
clear. The check is true when either window is marked, so the customer's own mark
would also answer for a crate or a body opened beside a shop. Project code
therefore also requires that the other window belongs to an awake person.

`InventoryGUI::getNPCTrader` at RVA `0x70D060`, used before, never looks at that
mark: it returns the first non-player character behind any open window. For a
container inside a shop, `Inventory::getCallbackCharacter` returns the shop's
keeper. In run `20261229-alarm-03` that charged 2,610 cats for looting a Long
Cleaver, paid into the crate that held it.

A transfer also carries the name and the price of one that the agent was shown,
and the mod refuses it when either no longer holds, before anything moves.

Project-owned simplified pricing uses the item's virtual `getValueSingle`, the
actual destination quantity change, and `Inventory::takeMoney` at RVA
`0x744C20`, slot by slot. Until 2026-12-30 this path skipped Kenshi's checks for
theft, stolen goods and banned goods, so nobody ever noticed any of them. It now
makes them as described in `../crime_and_ownership`. It does not reproduce
haggling, faction prices, or the rules for uniforms.

The retired `InventoryGUI::RClickAutoTrade` path is not an authority. Three
historical live calls crashed with an ABI contradiction: disassembly indicated
pointer parameters where the KenshiLib declaration exposed slot and boolean
values. Rather than guessing through more crashes, current source deletes that
call and states the narrower model-level behavior it owns.
