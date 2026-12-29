#pragma once

#include <cstddef>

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
}
