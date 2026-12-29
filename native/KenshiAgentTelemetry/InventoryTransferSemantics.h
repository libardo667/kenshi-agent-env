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

    // Move `quantity` of one stack through Kenshi's inventory model, and count
    // both sides so that nothing can appear or vanish and still be called a
    // success.
    //
    // Two conventions, read from the running game on 2026-12-29:
    //
    // `tryAddItem(item, n)` places the item's own count plus n - 1, so n is 1
    // for "all of it". Passing the count again placed 2N - 1 of a stack of N:
    // a stack of 2 arrived as 3, and 5 ore became 6 with 5 still in the mine.
    // When only some fit it answers false and leaves the rest on the item.
    //
    // `removeItemDontDestroy_returnsItem(item, n, false)` answers NULL when it
    // takes part of a stack, after taking it: those items are gone. With true
    // it hands over a copy that holds exactly what was taken.
    template <class InventoryT, class ItemT, class DataT>
    ItemMove MoveItems(
        InventoryT& source,
        InventoryT& destination,
        ItemT* item,
        DataT* data,
        int quantity,
        bool sourceIsShop,
        bool destinationIsShop)
    {
        ItemMove move;
        const int sourceBefore = source.getNumItems(data);
        const int destinationBefore = destination.getNumItems(data);
        ItemT* taken =
            source.removeItemDontDestroy_returnsItem(item, quantity, true);
        if (taken == NULL)
        {
            move.result = "source_would_not_release_item";
            return move;
        }
        int leftover = 0;
        if (!destination.tryAddItem(taken, 1))
        {
            leftover = taken->quantity;
            // Back where it came from. Should that fail too, it is dropped at
            // the owner's feet rather than deleted.
            source.addItem(taken, 1, true, false);
        }
        const int lost = sourceBefore - source.getNumItems(data);
        const int gained =
            destination.getNumItems(data) - destinationBefore;
        // A shop's stock is a view gathered from several inventories, so the
        // other side is the one to count when a shop is involved.
        move.arrived = destinationIsShop ? lost : gained;
        const bool bothCounted = !sourceIsShop && !destinationIsShop;
        if (move.arrived != quantity - leftover ||
            (bothCounted && lost != gained))
        {
            move.result = "item_count_changed";
        }
        else if (move.arrived == 0)
            move.result = "destination_refused_item";
        else if (leftover > 0)
            move.result = "item_partly_transferred";
        else
            move.result = "item_transferred";
        return move;
    }
}
