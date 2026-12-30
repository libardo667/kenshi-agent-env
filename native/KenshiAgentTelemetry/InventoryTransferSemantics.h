#pragma once

#include <cstddef>
#include <cstring>
#include <string>

#include "LawSemantics.h"

namespace KenshiAgentTelemetry
{
    struct ItemMove
    {
        ItemMove() : arrived(0), result("") {}

        // How many reached the destination, for the price.
        int arrived;
        const char* result;
    };

    template <class ItemsT, class DataT>
    int CountItemsInSlot(const ItemsT& items, DataT* data)
    {
        int count = 0;
        for (size_t index = 0; index < items.size(); ++index)
        {
            if (items[index].item != NULL &&
                items[index].item->getGameData() == data)
            {
                count += items[index].item->quantity;
            }
        }
        return count;
    }

    // How many of one kind an inventory holds, worn or carried.
    //
    // Kenshi's own `getNumItems` reads a flat list that things put in a worn
    // slot are never added to. Counting with it called the sale of a worn
    // helmet a mismatch, although the helmet and the money had both moved. The
    // slots are the whole inventory, so they are what is counted.
    template <class InventoryT, class DataT>
    int CountItems(InventoryT& inventory, DataT* data)
    {
        int count = 0;
        for (unsigned int slot = 0;
             slot < inventory.sectionsInSearchOrder.size();
             ++slot)
        {
            if (inventory.sectionsInSearchOrder[slot] != NULL)
            {
                count += CountItemsInSlot(
                    inventory.sectionsInSearchOrder[slot]->getItems(), data);
            }
        }
        return count;
    }

    // Move `quantity` of one stack through Kenshi's inventory model, and count
    // both sides so that nothing can appear or vanish and still be called a
    // success.
    //
    // The conventions, read from the running game on 2026-12-29:
    //
    // `tryAddItem(item, n)` places the item's own count plus n - 1, so n is 1
    // for "all of it". Passing the count again placed 2N - 1 of a stack of N:
    // a stack of 2 arrived as 3, and 5 ore became 6 with 5 still in the mine.
    // When only some fit it answers false and leaves the rest on the item.
    //
    // `removeItemDontDestroy_returnsItem(item, n, copy)` hands over a copy
    // holding what it took when it takes part of a stack. Without `copy` it
    // answers NULL there, after taking it: those items are gone. But when the
    // item is not where it claims to be, `copy` makes it hand back the item
    // itself, still in the source, where it would otherwise refuse. So a copy
    // is asked for only when it is needed, and must not be the item.
    //
    // Taking part of a stack also skips the callback that every other change
    // to a stack makes. A shop shows a copy of its keeper's real stock and
    // follows changes through that callback alone, so without it a customer
    // could buy the same goods again.
    //
    // What moves may change owners on the way: see `TradeLaw`. Only what was
    // taken off is marked, so whatever stays behind is still its owner's.
    template <class InventoryT, class ItemT, class DataT, class LawT>
    ItemMove MoveItems(
        InventoryT& source,
        InventoryT& destination,
        ItemT* item,
        DataT* data,
        int quantity,
        LawT& law)
    {
        ItemMove move;
        const int sourceBefore = CountItems(source, data);
        const int destinationBefore = CountItems(destination, data);
        const int stackBefore = item->quantity;
        const bool takesPart = quantity < stackBefore;
        ItemT* taken = source.removeItemDontDestroy_returnsItem(
            item, quantity, takesPart);
        if (taken == NULL || (takesPart && taken == item))
        {
            move.result = "source_would_not_release_item";
            return move;
        }
        if (takesPart)
            source._sectionUpdateItemCallback(item, stackBefore);
        const typename LawT::Owner ownedBy = taken->getProperOwner();
        law.ChangeOwner(taken);
        int leftover = 0;
        if (!destination.tryAddItem(taken, 1))
        {
            leftover = taken->quantity;
            taken->setProperOwner(ownedBy);
            // Back where it came from. Should that fail too, it is dropped at
            // the owner's feet rather than deleted.
            source.addItem(taken, 1, true, false);
        }
        const int lost = sourceBefore - CountItems(source, data);
        move.arrived = CountItems(destination, data) - destinationBefore;
        if (move.arrived != quantity - leftover || lost != move.arrived)
            move.result = "item_count_changed";
        else if (move.arrived == 0)
            move.result = "destination_refused_item";
        else if (leftover > 0)
            move.result = "item_partly_transferred";
        else
            move.result = "item_transferred";
        return move;
    }

    // The person whose goods a window shows, or NULL when it shows a building.
    //
    // For a crate or shelf inside a shop, `getCallbackCharacter` answers with
    // the shop's keeper. Taking a cleaver out of one was charged as a purchase,
    // and the squad paid 2,610 cats into the crate.
    template <class CharacterT, class HandT, class WindowT>
    CharacterT* PersonBehind(const HandT& owner, WindowT& window)
    {
        if (owner.getBuilding() != NULL)
            return NULL;
        CharacterT* person = window.getCallbackCharacter();
        return person != NULL && person->isValid() ? person : NULL;
    }

    // Whether what passes between these two windows is bought and sold.
    //
    // `tradingForMoney` is Kenshi's own `InventoryGUI::isTradingForMoney`, true
    // when either window was opened for a money trade. The customer's window
    // keeps that mark whatever else is open, so it cannot answer for a building
    // or for somebody lying on the floor: Kenshi itself only ever opens a money
    // trade with a person who is awake.
    template <class WindowT, class CharacterT>
    bool IsBoughtAndSold(
        WindowT* keeperWindow,
        CharacterT* keeper,
        WindowT* customerWindow,
        CharacterT* customer,
        bool (*tradingForMoney)(WindowT*, WindowT*))
    {
        return tradingForMoney != NULL &&
            keeper != NULL && !keeper->isPlayerCharacter() &&
            !keeper->isUnconcious() && !keeper->isDead() &&
            customer != NULL && customer->isPlayerCharacter() &&
            tradingForMoney(keeperWindow, customerWindow);
    }

    // What makes two items interchangeable to whoever is trading them: exactly
    // the facts the agent is shown. A choice of "two of these" must never bring
    // something that is listed under another name or price.
    struct Goods
    {
        template <class ItemT>
        explicit Goods(ItemT& item)
            : name(item.getName()),
              type(static_cast<int>(item.getItemType())),
              sellValue(item.getValueSingle(true)),
              baseValue(item.getValueSingle(false)),
              theft(item)
        {
        }

        template <class ItemT>
        bool Include(ItemT* item) const
        {
            return item != NULL && item->isValid() && item->quantity > 0 &&
                static_cast<int>(item->getItemType()) == type &&
                item->getValueSingle(true) == sellValue &&
                item->getValueSingle(false) == baseValue &&
                item->getName() == name && Theft(*item) == theft;
        }

        std::string name;
        int type;
        int sellValue;
        int baseValue;
        Theft theft;
    };

    template <class SectionT>
    int CountGoods(const SectionT& section, const Goods& goods)
    {
        int count = 0;
        for (size_t index = 0; index < section.getItems().size(); ++index)
        {
            if (goods.Include(section.getItems()[index].item))
                count += section.getItems()[index].item->quantity;
        }
        return count;
    }

    template <class ItemT, class SectionT>
    ItemT* FindGoods(const SectionT* section, const Goods& goods)
    {
        if (section == NULL)
            return NULL;
        for (size_t index = 0; index < section->getItems().size(); ++index)
        {
            if (goods.Include(section->getItems()[index].item))
                return section->getItems()[index].item;
        }
        return NULL;
    }

    // Move `quantity` of the same goods out of one section, starting with the
    // slot that was named.
    //
    // Kenshi does not stack everything: raw iron takes a slot apiece in a pack.
    // Selling fourteen pieces one slot at a time was fourteen decisions, and
    // the agent that had to make them sold one and forgot the rest.
    //
    // An item belongs to the destination once it has moved, or no longer exists
    // because it joined a stack there. So the next one is looked up afresh, and
    // so is the section, in case the inventory was rebuilt around the change.
    //
    // Each slot is its own deed to Kenshi: judged by itself, and paid for
    // before the next one is judged. Whoever notices something wrong ends the
    // trade there and keeps what was fairly bought before it.
    template <class InventoryT, class ItemT, class LawT>
    ItemMove MoveGoods(
        InventoryT& source,
        InventoryT& destination,
        const std::string& sectionName,
        ItemT* named,
        const Goods& goods,
        int quantity,
        int price,
        LawT& law)
    {
        ItemMove total;
        ItemT* item = named;
        while (item != NULL && total.arrived < quantity)
        {
            const char* stopped = law.Stops(item);
            if (stopped != NULL)
            {
                total.result = stopped;
                return total;
            }
            const int wanted = quantity - total.arrived;
            const ItemMove move = MoveItems(
                source,
                destination,
                item,
                item->getGameData(),
                wanted < item->quantity ? wanted : item->quantity,
                law);
            total.arrived += move.arrived;
            if (price > 0 && move.arrived > 0)
            {
                destination.takeMoney(price * move.arrived);
                source.takeMoney(-price * move.arrived);
            }
            if (std::strcmp(move.result, "item_transferred") != 0)
            {
                const bool miscounted =
                    std::strcmp(move.result, "item_count_changed") == 0;
                total.result = total.arrived > 0 && !miscounted
                    ? "item_partly_transferred"
                    : move.result;
                return total;
            }
            item = FindGoods<ItemT>(source.getSection(sectionName), goods);
        }
        total.result = total.arrived == quantity
            ? "item_transferred"
            : "item_partly_transferred";
        return total;
    }

    // One order to move goods, paid for when they are bought or sold, and
    // subject to whoever may notice that they should not change hands.
    //
    // The order says what whoever gave it was shown: the goods' name, and the
    // price of one, 0 for goods that are not paid for. An inventory can change
    // between showing and moving, so anything else in the slot, and any other
    // price, is refused instead of moved or charged.
    //
    // Kenshi asks more to buy than it pays to sell, and those are two different
    // numbers on the same item. Whoever receives the goods pays, for what
    // arrived, also when only part of it fitted.
    template <class InventoryT, class ItemT, class LawT>
    ItemMove MoveAsShown(
        InventoryT& source,
        InventoryT& destination,
        const std::string& sectionName,
        ItemT* named,
        bool buying,
        bool selling,
        const std::string& shownName,
        int shownPrice,
        int quantity,
        LawT& law)
    {
        ItemMove refused;
        const Goods goods(*named);
        const int price =
            buying ? goods.baseValue : selling ? goods.sellValue : 0;
        if (goods.name != shownName)
            refused.result = "goods_changed";
        else if (price != shownPrice)
            refused.result = "price_changed";
        else if (CountGoods(*source.getSection(sectionName), goods) < quantity)
            refused.result = "not_that_many";
        else if (price > 0 &&
                 static_cast<long long>(price) * quantity >
                     destination.getMoney())
            refused.result = "cant_afford";
        else if (!destination.hasRoomForItem(named->getGameData()))
            refused.result = "no_room";
        else
        {
            return MoveGoods(
                source, destination, sectionName, named, goods, quantity,
                price, law);
        }
        return refused;
    }
}
