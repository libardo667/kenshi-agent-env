#pragma once

#include <cstddef>
#include <cstring>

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
    template <class InventoryT, class ItemT, class DataT>
    ItemMove MoveItems(
        InventoryT& source,
        InventoryT& destination,
        ItemT* item,
        DataT* data,
        int quantity)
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
        int leftover = 0;
        if (!destination.tryAddItem(taken, 1))
        {
            leftover = taken->quantity;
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

    // What makes two items interchangeable to whoever is trading them: the same
    // kind at the same prices. A worse-made sword of the same kind is not.
    template <class DataT>
    struct Goods
    {
        template <class ItemT>
        explicit Goods(const ItemT& item)
            : data(item.getGameData()),
              sellValue(item.getValueSingle(true)),
              baseValue(item.getValueSingle(false))
        {
        }

        template <class ItemT>
        bool Include(const ItemT* item) const
        {
            return item != NULL && item->quantity > 0 &&
                item->getGameData() == data &&
                item->getValueSingle(true) == sellValue &&
                item->getValueSingle(false) == baseValue;
        }

        DataT* data;
        int sellValue;
        int baseValue;
    };

    template <class SectionT, class DataT>
    int CountGoods(const SectionT& section, const Goods<DataT>& goods)
    {
        int count = 0;
        for (size_t index = 0; index < section.getItems().size(); ++index)
        {
            if (goods.Include(section.getItems()[index].item))
                count += section.getItems()[index].item->quantity;
        }
        return count;
    }

    // Move `quantity` of the same goods out of one section, starting with the
    // slot that was named.
    //
    // Kenshi does not stack everything: raw iron takes a slot apiece in a pack.
    // Selling fourteen pieces one slot at a time was fourteen decisions, and
    // the agent that had to make them sold one and forgot the rest.
    //
    // An item belongs to the destination once it has moved, or no longer exists
    // because it joined a stack there, so the next one is looked up afresh.
    template <class InventoryT, class SectionT, class ItemT, class DataT>
    ItemMove MoveGoods(
        InventoryT& source,
        InventoryT& destination,
        const SectionT& section,
        ItemT* named,
        const Goods<DataT>& goods,
        int quantity)
    {
        ItemMove total;
        ItemT* item = named;
        while (item != NULL && total.arrived < quantity)
        {
            const int wanted = quantity - total.arrived;
            const ItemMove move = MoveItems(
                source,
                destination,
                item,
                goods.data,
                wanted < item->quantity ? wanted : item->quantity);
            total.arrived += move.arrived;
            if (std::strcmp(move.result, "item_transferred") != 0)
            {
                const bool miscounted =
                    std::strcmp(move.result, "item_count_changed") == 0;
                total.result = total.arrived > 0 && !miscounted
                    ? "item_partly_transferred"
                    : move.result;
                return total;
            }
            item = NULL;
            for (size_t index = 0;
                 item == NULL && index < section.getItems().size();
                 ++index)
            {
                if (goods.Include(section.getItems()[index].item))
                    item = section.getItems()[index].item;
            }
        }
        total.result = total.arrived == quantity
            ? "item_transferred"
            : "item_partly_transferred";
        return total;
    }
}
