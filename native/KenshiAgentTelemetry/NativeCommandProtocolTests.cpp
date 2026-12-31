#include <boost/property_tree/json_parser.hpp>
#include <boost/property_tree/ptree.hpp>

#include <cmath>
#include <exception>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>

// Compile the exact production implementation into this small console target.
// The VS2010-era solution has no shared-library indirection, and this keeps the
// conformance executable on the same parser and serializer the DLL uses.
#include "NativeCommandProtocol.cpp"
#include "NativeCommandTiming.cpp"
#include "NativeMovementSemantics.cpp"
#include "RequestFileWatch.h"
#include "ResourceProductionSemantics.h"
#include "WorldTargetProtocol.cpp"
#include "GameplayCapabilities.generated.h"
#include "InventoryScreenSemantics.h"
#include "InventoryTransferSemantics.h"
#include "LawSemantics.h"
#include "RuntimeContextMenuSemantics.h"
#include "WoundTelemetry.h"

namespace
{
    std::string ReadFile(const std::string& path)
    {
        std::ifstream input(path.c_str(), std::ios::in | std::ios::binary);
        if (!input)
            return std::string();
        std::ostringstream payload;
        payload << input.rdbuf();
        return payload.str();
    }

    bool EqualDouble(double left, double right)
    {
        return std::fabs(left - right) < 0.000000001;
    }

    int Fail(const std::string& message)
    {
        std::cerr << "Native command protocol conformance failed: "
                  << message << std::endl;
        return 1;
    }

    int TestNativeMovementPauseTiming()
    {
        using KenshiAgentTelemetry::NativeMovementPauseWindow;
        using KenshiAgentTelemetry::ObserveNativeMovementPause;

        if (KenshiAgentTelemetry::NATIVE_MOVEMENT_CONTINUOUS_PAUSE_LIMIT_MS <=
            KenshiAgentTelemetry::TELEMETRY_SNAPSHOT_INTERVAL_MS)
        {
            return Fail(
                "movement pause limit cannot expose one accepted snapshot");
        }

        NativeMovementPauseWindow window;
        KenshiAgentTelemetry::ResetNativeMovementPauseWindow(window);
        const unsigned long acceptedAt = 1000UL;
        if (ObserveNativeMovementPause(window, true, acceptedAt))
            return Fail("movement cancelled on its first paused update");

        // Simulate player-interface updates until the next 500 ms telemetry
        // publication. The accepted command must remain observable.
        unsigned long now = acceptedAt + 16UL;
        const unsigned long firstSnapshot =
            acceptedAt + KenshiAgentTelemetry::TELEMETRY_SNAPSHOT_INTERVAL_MS;
        while (now <= firstSnapshot)
        {
            if (ObserveNativeMovementPause(window, true, now))
                return Fail("movement cancelled before its accepted snapshot");
            now += 16UL;
        }

        // The controller receives that snapshot, acquires its bounded input
        // turn, and begins the first pulse without cancellation.
        if (ObserveNativeMovementPause(window, false, firstSnapshot + 1250UL))
            return Fail("unpausing did not reset the initial pause window");

        // Re-pausing between two bounded pulses starts a fresh window rather
        // than inheriting time from command acceptance.
        const unsigned long betweenPulses = firstSnapshot + 3250UL;
        if (ObserveNativeMovementPause(window, true, betweenPulses))
            return Fail("movement cancelled at the first bounded re-pause");
        if (ObserveNativeMovementPause(window, true, betweenPulses + 1250UL))
            return Fail("movement cancelled during a bounded pulse gap");
        if (ObserveNativeMovementPause(window, false, betweenPulses + 1750UL))
            return Fail("next pulse did not reset the pause window");

        // A genuinely abandoned continuously paused order still names its
        // terminal reason at the exact wall-clock boundary.
        const unsigned long abandonedAt = betweenPulses + 3000UL;
        if (ObserveNativeMovementPause(window, true, abandonedAt))
            return Fail("abandoned pause cancelled before its limit");
        if (ObserveNativeMovementPause(
                window,
                true,
                abandonedAt +
                    KenshiAgentTelemetry::
                        NATIVE_MOVEMENT_CONTINUOUS_PAUSE_LIMIT_MS -
                    1UL))
        {
            return Fail("abandoned pause cancelled one millisecond early");
        }
        if (!ObserveNativeMovementPause(
                window,
                true,
                abandonedAt +
                    KenshiAgentTelemetry::
                        NATIVE_MOVEMENT_CONTINUOUS_PAUSE_LIMIT_MS))
        {
            return Fail("abandoned pause did not cancel at its limit");
        }

        return 0;
    }

    int TestGameplayCapabilities()
    {
        std::ostringstream withoutConditional;
        KenshiAgentTelemetry::AppendGameplayCapabilities(
            withoutConditional,
            false);
        const std::string baseline = withoutConditional.str();
        if (baseline.empty() ||
            baseline[0] != '[' ||
            baseline[baseline.size() - 1] != ']')
        {
            return Fail("gameplay capabilities were not serialized as an array");
        }
        if (baseline.find("\"game.pause\"") == std::string::npos ||
            baseline.find("\"control.perform_context_action\"") ==
                std::string::npos ||
            baseline.find("\"ui.context_menu.orders\"") ==
                std::string::npos ||
            baseline.find("\"world.context_target_screen_positions\"") ==
                std::string::npos)
        {
            return Fail("required gameplay capabilities were not serialized");
        }
        if (baseline.find("\"nearby.shop_owners\"") != std::string::npos)
        {
            return Fail("conditional capability leaked into the baseline set");
        }

        std::ostringstream withConditional;
        KenshiAgentTelemetry::AppendGameplayCapabilities(
            withConditional,
            true);
        if (withConditional.str().find("\"nearby.shop_owners\"") ==
            std::string::npos)
        {
            return Fail("conditional gameplay capability was not serialized");
        }
        return 0;
    }

    int CheckResearchCallSite(
        const std::string& researchRoot,
        const std::string& subsystem,
        const std::string& symbol,
        const std::string& rva)
    {
        const std::string path =
            researchRoot + "/" + subsystem + "/call_sites.json";
        const std::string payload = ReadFile(path);
        if (payload.empty())
            return Fail("could not read canonical research fixture " + path);

        try
        {
            std::istringstream input(payload);
            boost::property_tree::ptree evidence;
            boost::property_tree::read_json(input, evidence);
            if (evidence.get<int>("schema_version") != 1 ||
                evidence.get<std::string>("subsystem") != subsystem ||
                evidence.get<std::string>("executable.version").empty() ||
                evidence.get<std::string>("executable.sha256").size() != 64U)
            {
                return Fail(
                    "canonical research fixture lost its exact identity: " +
                    subsystem);
            }

            bool found = false;
            const boost::property_tree::ptree& sites =
                evidence.get_child("sites");
            for (boost::property_tree::ptree::const_iterator it = sites.begin();
                 it != sites.end();
                 ++it)
            {
                if (it->second.get<std::string>("symbol") == symbol &&
                    it->second.get<std::string>("rva") == rva)
                {
                    found = true;
                    break;
                }
            }
            if (!found)
            {
                return Fail(
                    "canonical research fixture lost native call site " +
                    symbol + " at " + rva);
            }
        }
        catch (const std::exception& error)
        {
            return Fail(
                "could not parse canonical research fixture " + path +
                ": " + error.what());
        }
        return 0;
    }

    int TestResearchEvidence(const std::string& researchRoot)
    {
        int result = CheckResearchCallSite(
            researchRoot,
            "context_menu_orders",
            "ContextMenu::showContextMenu",
            "0x7A5960");
        if (result != 0)
            return result;
        result = CheckResearchCallSite(
            researchRoot,
            "inventory_transfer",
            "ForgottenGUI::showTradeWindow",
            "0x7905D0");
        if (result != 0)
            return result;
        result = CheckResearchCallSite(
            researchRoot,
            "body_shift",
            "PlayerInterface::recruit",
            "0x6920A0");
        if (result != 0)
            return result;
        return CheckResearchCallSite(
            researchRoot,
            "prospecting_window",
            "ProspectingWindow::showT",
            "0x48E260");
    }

    int TestProtocol2WorldModelFixtures(const std::string& fixtureRoot)
    {
        const std::string validPath =
            fixtureRoot + "/valid_multiple_platoons_and_commands.json";
        const std::string validPayload = ReadFile(validPath);
        if (validPayload.empty())
            return Fail("could not read Protocol 2.0 valid fixture");

        try
        {
            std::istringstream input(validPayload);
            boost::property_tree::ptree world;
            boost::property_tree::read_json(input, world);
            if (world.get<std::string>("protocol_version") != "2.0.0" ||
                world.count("squad") != 0U ||
                world.count("native_control") != 0U ||
                world.get_child("platoons.items").size() != 2U ||
                world.get_child(
                    "controller_commands.retained_commands.items").size() != 2U)
            {
                return Fail(
                    "Protocol 2.0 valid fixture lost its breaking topology");
            }
        }
        catch (const std::exception& error)
        {
            return Fail(
                "could not parse Protocol 2.0 valid fixture: " +
                std::string(error.what()));
        }

        const std::string oldPath =
            fixtureRoot + "/invalid_old_1_x_shape.json";
        const std::string oldPayload = ReadFile(oldPath);
        if (oldPayload.empty())
            return Fail("could not read Protocol 2.0 old-shape fixture");
        try
        {
            std::istringstream input(oldPayload);
            boost::property_tree::ptree oldWorld;
            boost::property_tree::read_json(input, oldWorld);
            if (oldWorld.get<std::string>("protocol_version") == "2.0.0" ||
                oldWorld.count("squad") != 1U ||
                oldWorld.get<std::string>("native_control.active_command_id").empty() ||
                oldWorld.count("roster") != 0U ||
                oldWorld.count("controller_commands") != 0U)
            {
                return Fail(
                    "Protocol 2.0 old-shape fixture no longer pins the rejected names");
            }
        }
        catch (const std::exception& error)
        {
            return Fail(
                "could not parse Protocol 2.0 old-shape fixture: " +
                std::string(error.what()));
        }
        return 0;
    }

    int TestPlayerTopologyFixture(const std::string& fixtureRoot)
    {
        const std::string path =
            fixtureRoot + "/valid_player_topology.json";
        const std::string payload = ReadFile(path);
        if (payload.empty())
            return Fail("could not read current player-topology fixture");

        try
        {
            std::istringstream input(payload);
            boost::property_tree::ptree topology;
            boost::property_tree::read_json(input, topology);
            const boost::property_tree::ptree& roster =
                topology.get_child("roster");
            boost::property_tree::ptree::const_iterator rosterIt =
                roster.begin();
            const boost::property_tree::ptree& work =
                rosterIt->second.get_child("work");
            const boost::property_tree::ptree& ordinaryOrders =
                work.get_child("ordinary_orders");
            if (topology.get<std::string>("protocol_version") != "2.0.0" ||
                topology.count("squad") != 0U ||
                topology.count("native_control") != 0U ||
                topology.get_child("controller_commands.commands").size() != 0U ||
                roster.size() != 3U ||
                rosterIt->second.count("selected") != 0U ||
                rosterIt->second.count("task_state") != 0U ||
                work.count("orders") != 0U ||
                work.count("permajobs") != 0U ||
                work.count("ordinary_orders") != 1U ||
                work.count("jobs") != 1U ||
                work.count("permanent_jobs") != 1U ||
                work.count("current_activity") != 1U ||
                ordinaryOrders.get_child("items").size() != 1U ||
                ordinaryOrders.get<std::string>("completeness") != "complete" ||
                ordinaryOrders.get<int>("known_total") != 1 ||
                work.get_child("jobs.items").size() != 0U ||
                work.get<int>("jobs.known_total") != 0 ||
                topology.get_child("platoons").size() != 2U ||
                topology.get<std::string>("active_platoon_id") !=
                    "platoon-beta" ||
                topology.get<std::string>("primary_character_id") !=
                    "character-beta-primary" ||
                topology.get_child("selected_character_ids").size() != 2U ||
                !topology.get<bool>("roster_complete") ||
                !topology.get<bool>("platoons_complete") ||
                !topology.get<bool>("selected_character_ids_complete"))
            {
                return Fail(
                    "current player-topology fixture lost a distinct authority");
            }
            ++rosterIt;
            if (rosterIt == roster.end() ||
                rosterIt->second.get<std::string>("id") !=
                    topology.get<std::string>("primary_character_id"))
            {
                return Fail(
                    "player-topology fixture no longer proves primary is not roster order");
            }
        }
        catch (const std::exception& error)
        {
            return Fail(
                "could not parse current player-topology fixture: " +
                std::string(error.what()));
        }
        return 0;
    }

    int TestInventoryScreenSemantics()
    {
        using KenshiAgentTelemetry::IsRegisteredShopInventoryOpen;
        using KenshiAgentTelemetry::IsTradePairWithinAuthoringDistance;
        using KenshiAgentTelemetry::IsTradeInventoryOpen;

        if (!IsTradePairWithinAuthoringDistance(30.0f, 0.0f, 0.0f) ||
            !IsTradePairWithinAuthoringDistance(18.0f, 6.0f, 18.0f) ||
            IsTradePairWithinAuthoringDistance(30.01f, 0.0f, 0.0f) ||
            IsTradePairWithinAuthoringDistance(25.0f, 20.0f, 0.0f))
        {
            return Fail(
                "trade-window authoring distance did not fail closed in 3D");
        }

        for (int ordinaryOwnerInventory = 0;
             ordinaryOwnerInventory <= 1;
             ++ordinaryOwnerInventory)
        {
            for (int shopInventoryObject = 0;
                 shopInventoryObject <= 1;
                 ++shopInventoryObject)
            {
                const bool expected = shopInventoryObject != 0;
                const bool actual = IsRegisteredShopInventoryOpen(
                    ordinaryOwnerInventory != 0,
                    shopInventoryObject != 0);
                if (actual != expected)
                {
                    return Fail(
                        "shop trade authority did not follow the registered "
                        "inventory object");
                }
            }
        }

        for (int anyInventory = 0; anyInventory <= 1; ++anyInventory)
        {
            for (int transientTrader = 0; transientTrader <= 1; ++transientTrader)
            {
                for (int registeredShop = 0; registeredShop <= 1; ++registeredShop)
                {
                    const bool expected =
                        anyInventory != 0 &&
                        (transientTrader != 0 || registeredShop != 0);
                    const bool actual = IsTradeInventoryOpen(
                        anyInventory != 0,
                        transientTrader != 0,
                        registeredShop != 0);
                    if (actual != expected)
                    {
                        return Fail(
                            "trade classification violated inventory and "
                            "shop-owner authority");
                    }
                }
            }
        }
        return 0;
    }

    const int FAKE_KIND = 0;
    const int OTHER_FAKE_KIND = 0;

    struct FakeFaction
    {
        explicit FakeFaction(const std::string& called)
            : notARealFaction(false), fundamentalNPCType(0), isPlayer(NULL),
              name(called)
        {
        }
        const std::string& getName() { return name; }
        bool notARealFaction;
        int fundamentalNPCType;
        const int* isPlayer;
        std::string name;
    };

    struct FakeThing
    {
        FakeThing(const std::string& called, FakeFaction* side)
            : name(called), faction(side)
        {
        }
        std::string getName() const { return name; }
        FakeFaction* getFaction() const { return faction; }
        std::string name;
        FakeFaction* faction;
    };

    struct FakeHand
    {
        FakeHand() : type(11), thing(NULL) {}
        explicit FakeHand(FakeThing* what) : type(1), thing(what) {}
        FakeThing* getRootObjectBase() const { return thing; }
        bool operator==(const FakeHand& other) const
        {
            return type == other.type && thing == other.thing;
        }
        int type;
        FakeThing* thing;
    };

    struct FakeItem
    {
        explicit FakeItem(int count, int value = 100)
            : isEquipped(false), quantity(count), price(value), type(1),
              name("Raw Iron"), kind(&FAKE_KIND)
        {
        }
        bool isStolen(bool) const { return owner.type != 11; }
        const FakeHand& getProperOwner() const { return owner; }
        void setProperOwner(const FakeHand& whose) { owner = whose; }
        void notifyTheftFrom(FakeThing* robbed)
        {
            if (owner.type == 11)
                owner = FakeHand(robbed);
        }
        static FakeHand findProperOwner(FakeThing* holder)
        {
            return holder == NULL ? FakeHand() : FakeHand(holder);
        }
        FakeHand owner;
        bool isEquipped;
        bool isValid() const { return true; }
        std::string getName() const { return name; }
        int getItemType() const { return type; }
        const int* getGameData() const { return kind; }
        int getValueSingle(bool isPlayer) const
        {
            return isPlayer ? price / 4 : price;
        }
        int quantity;
        int price;
        int type;
        std::string name;
        const int* kind;
    };

    struct FakeSection
    {
        struct SectionItem { FakeItem* item; };

        explicit FakeSection(FakeItem* held)
        {
            SectionItem entry;
            entry.item = held;
            items.push_back(entry);
        }
        const std::vector<SectionItem>& getItems() const { return items; }

        std::vector<SectionItem> items;
    };

    // One pack and one worn slot, in an inventory that keeps Kenshi's own
    // conventions for adding and removing, as read from the running game.
    struct FakeInventory
    {
        FakeInventory(int count, int capacity)
            : stack(count), worn(0), taken(0), room(capacity), realStock(count),
              dropped(0), misplaced(false), keeps(false), invents(false),
              wearsWhatItGets(false), money(0), holder(NULL), pack(&stack),
              body(&worn)
        {
            sectionsInSearchOrder.push_back(&body);
            sectionsInSearchOrder.push_back(NULL);
            sectionsInSearchOrder.push_back(&pack);
        }

        FakeThing* getOwner() { return holder; }

        // A shop's window follows its keeper's real stock only through this.
        void _sectionUpdateItemCallback(FakeItem* item, int before)
        {
            realStock += item->quantity - before;
        }

        FakeItem* removeItemDontDestroy_returnsItem(
            FakeItem* item, int howMany, bool returnCopyIfSomeLeft)
        {
            if (misplaced)
                return returnCopyIfSomeLeft ? item : NULL;
            taken.owner = item->owner;
            if (keeps)
            {
                taken.quantity = howMany;
                return &taken;
            }
            if (howMany >= item->quantity)
            {
                taken.quantity = item->quantity;
                item->quantity = 0;
                realStock -= taken.quantity;
                return &taken;
            }
            item->quantity -= howMany;
            taken.quantity = howMany;
            return returnCopyIfSomeLeft ? &taken : NULL;
        }

        FakeSection* getSection(const std::string& name)
        {
            return name == "pack" ? &pack : NULL;
        }

        int getMoney() const { return money; }
        void takeMoney(int amount) { money -= amount; }
        bool hasRoomForItem(const int*) { return stack.quantity < room; }

        bool tryAddItem(FakeItem* item, int quantity)
        {
            lastOwner = item->owner;
            if (wearsWhatItGets)
            {
                worn.quantity += quantity + item->quantity - 1;
                item->quantity = 0;
                return true;
            }
            const int before = stack.quantity;
            const int wanted = quantity + item->quantity - 1;
            const int space = room - before;
            const int placed = wanted < space ? wanted : space;
            stack.quantity += placed + (invents ? 1 : 0);
            _sectionUpdateItemCallback(&stack, before);
            item->quantity = wanted - placed;
            return item->quantity == 0;
        }

        bool addItem(FakeItem* item, int quantity, bool dropOnFail, bool)
        {
            if (tryAddItem(item, quantity))
                return true;
            if (dropOnFail)
                dropped += item->quantity;
            return false;
        }

        FakeItem stack;
        FakeItem worn;
        FakeItem taken;
        int room;
        int realStock;
        int dropped;
        bool misplaced;
        bool keeps;
        bool invents;
        bool wearsWhatItGets;
        int money;
        FakeThing* holder;
        // Whose the last thing was that somebody tried to put in here.
        FakeHand lastOwner;
        FakeSection pack;
        FakeSection body;
        std::vector<FakeSection*> sectionsInSearchOrder;

    private:
        // The sections point into this object.
        FakeInventory(const FakeInventory&);
        FakeInventory& operator=(const FakeInventory&);
    };

    // Between friends nobody minds.
    struct NobodyMinds
    {
        typedef FakeHand Owner;
        const char* Stops(FakeItem*) { return NULL; }
        void ChangeOwner(FakeItem*) {}
    };

    // Runs the watch over the write stamp each frame sees, and says which
    // frame, counting from 1, first reported a new request. 0 is never.
    int FrameThatSawARequest(
        unsigned long long atStart,
        const unsigned long long* frames,
        int count)
    {
        KenshiAgentTelemetry::RequestFileWatch watch;
        watch.Arm(atStart);
        int seen = 0;
        for (int frame = 0; frame < count; ++frame)
        {
            if (!watch.Changed(frames[frame]))
                continue;
            if (seen != 0)
                return -1;
            seen = frame + 1;
        }
        return seen;
    }

    int TestRequestsAreNeverTakenForLeftovers()
    {
        const int frameCount = 8;
        // Whether or not an earlier session left a file, and however soon the
        // answer to the first telemetry arrives, it is seen once, on the frame
        // after its stamp first held still.
        for (int leftover = 0; leftover < 2; ++leftover)
        {
            const unsigned long long atStart = leftover == 0 ? 0 : 100;
            for (int written = 0; written < frameCount - 1; ++written)
            {
                unsigned long long frames[frameCount];
                for (int frame = 0; frame < frameCount; ++frame)
                    frames[frame] = frame < written ? atStart : 200;
                const int seen =
                    FrameThatSawARequest(atStart, frames, frameCount);
                if (seen != written + 2)
                {
                    std::ostringstream detail;
                    detail << "a request written before frame " << written + 1
                           << (leftover == 0 ? " with no" : " over a")
                           << " leftover file was seen on frame " << seen;
                    return Fail(detail.str());
                }
            }

            unsigned long long untouched[frameCount];
            for (int frame = 0; frame < frameCount; ++frame)
                untouched[frame] = atStart;
            if (FrameThatSawARequest(atStart, untouched, frameCount) != 0)
                return Fail("a request left by an earlier session was replayed");
        }

        // Replaced while it was still settling: read once, when it stops.
        const unsigned long long rewritten[] = { 100, 200, 201, 202, 202, 202 };
        if (FrameThatSawARequest(100, rewritten, 6) != 5)
            return Fail("a request was read while it was still being written");

        // One request after another, and a moment with no file between them.
        KenshiAgentTelemetry::RequestFileWatch watch;
        if (watch.Changed(50) || watch.Changed(50))
            return Fail("a watch that was never armed reported a request");
        watch.Arm(100);
        const unsigned long long session[] = { 200, 200, 0, 200, 300, 300, 300 };
        const bool expected[] = { false, true, false, false, false, true, false };
        for (int frame = 0; frame < 7; ++frame)
        {
            if (watch.Changed(session[frame]) != expected[frame])
                return Fail("requests in one session were not seen once each");
        }
        return 0;
    }

    int TestItemsAreConservedByTransfers()
    {
        const int& kind = FAKE_KIND;
        NobodyMinds law;
        // Every stack, request and amount of room up to a few items.
        for (int held = 1; held <= 6; ++held)
        for (int asked = 1; asked <= held; ++asked)
        for (int space = 0; space <= 7; ++space)
        {
            FakeInventory source(held, 6);
            FakeInventory destination(2, 2 + space);
            const KenshiAgentTelemetry::ItemMove move =
                KenshiAgentTelemetry::MoveItems(
                    source, destination, &source.stack, &kind, asked, law);
            const int expected = asked < space ? asked : space;
            const char* result = expected == asked
                ? "item_transferred"
                : expected > 0 ? "item_partly_transferred"
                               : "destination_refused_item";
            if (source.stack.quantity != held - expected ||
                source.realStock != held - expected ||
                destination.stack.quantity != 2 + expected ||
                destination.realStock != 2 + expected ||
                source.dropped != 0 || move.arrived != expected ||
                std::string(move.result) != result)
            {
                std::ostringstream detail;
                detail << "moving " << asked << " of " << held
                       << " into room for " << space << " left "
                       << source.stack.quantity << " (really "
                       << source.realStock << ") and gave "
                       << destination.stack.quantity - 2 << " ("
                       << move.result << ")";
                return Fail(detail.str());
            }
        }

        // An item that is not where it claims to be is left alone.
        for (int asked = 2; asked <= 5; asked += 3)
        {
            FakeInventory source(5, 5);
            FakeInventory destination(0, 20);
            source.misplaced = true;
            const std::string result = KenshiAgentTelemetry::MoveItems(
                source, destination, &source.stack, &kind, asked, law).result;
            if (result != "source_would_not_release_item" ||
                source.stack.quantity != 5 || destination.stack.quantity != 0)
            {
                return Fail("an item that was never taken was handed over");
            }
        }

        // What somebody wears is as much theirs as what they carry: taken off
        // to be handed over, or put straight on by whoever receives it.
        for (int spare = 0; spare <= 2; ++spare)
        for (int putsItOn = 0; putsItOn <= 1; ++putsItOn)
        {
            FakeInventory source(spare, 5);
            FakeInventory destination(spare, 5);
            source.worn.quantity = 1;
            destination.wearsWhatItGets = putsItOn == 1;
            const KenshiAgentTelemetry::ItemMove move =
                KenshiAgentTelemetry::MoveItems(
                    source, destination, &source.worn, &kind, 1, law);
            if (std::string(move.result) != "item_transferred" ||
                move.arrived != 1 || source.worn.quantity != 0 ||
                source.stack.quantity != spare ||
                destination.stack.quantity + destination.worn.quantity !=
                    spare + 1)
            {
                return Fail(
                    std::string("handing over something worn ended as ") +
                    move.result);
            }
        }

        // Something else in the same inventory is not part of the count.
        {
            FakeInventory holder(3, 5);
            holder.worn.quantity = 4;
            holder.worn.kind = &OTHER_FAKE_KIND;
            if (KenshiAgentTelemetry::CountItems(holder, &kind) != 3)
                return Fail("another kind of item was counted");
        }

        // Whichever side is wrong, it is not a transfer.
        for (int wrong = 0; wrong < 3; ++wrong)
        {
            FakeInventory source(5, 5);
            FakeInventory destination(0, wrong == 2 ? 3 : 20);
            destination.invents = wrong == 0;
            source.keeps = wrong == 1;
            // Has no space to take the rest back, so it is dropped.
            if (wrong == 2)
                source.room = 0;
            if (std::string(KenshiAgentTelemetry::MoveItems(
                    source, destination, &source.stack, &kind, 5, law).result) !=
                "item_count_changed")
            {
                return Fail("counts that do not add up passed as a transfer");
            }
        }
        return 0;
    }

    // Kenshi gives some goods a slot each, so a number is made up from slots.
    int TestGoodsAreGatheredFromEverySlotThatHoldsThem()
    {
        using namespace KenshiAgentTelemetry;
        NobodyMinds law;
        FakeFaction shopkeepers("Trade Ninjas");
        FakeThing keeper("Barman", &shopkeepers);
        for (int differs = 0; differs < 4; ++differs)
        for (int first = 0; first <= 2; ++first)
        for (int second = 1; second <= 2; ++second)
        for (int third = 0; third <= 2; ++third)
        for (int asked = 1; asked <= first + second + third; ++asked)
        for (int space = 0; space <= 7; ++space)
        {
            FakeInventory source(first, 20);
            FakeInventory destination(1, 1 + space);
            // Between them lies one thing that differs in a single fact.
            FakeItem other(3);
            if (differs == 0)
                other.price = 60;
            else if (differs == 1)
                other.name = "Iron Plates";
            else if (differs == 2)
                other.type = 2;
            else
                other.owner = FakeHand(&keeper);
            FakeItem named(second);
            FakeItem last(third);
            FakeItem* const others[] = { &other, &named, &last };
            for (int slot = 0; slot < 3; ++slot)
            {
                FakeSection::SectionItem entry;
                entry.item = others[slot];
                source.pack.items.push_back(entry);
            }
            const Goods goods(named);
            if (CountGoods(source.pack, goods) != first + second + third)
                return Fail("goods in several slots were not counted together");
            const ItemMove move = MoveGoods(
                source, destination, "pack", &named, goods, asked, 0, law);
            const int expected = asked < space ? asked : space;
            const char* result = expected == asked
                ? "item_transferred"
                : expected > 0 ? "item_partly_transferred"
                               : "destination_refused_item";
            const int left =
                source.stack.quantity + named.quantity + last.quantity;
            // The slot that was named goes first.
            const int fromNamed = second < expected ? second : expected;
            const bool namedFirst = space < asked ||
                named.quantity == second - fromNamed;
            if (move.arrived != expected ||
                destination.stack.quantity != 1 + expected ||
                left != first + second + third - expected ||
                other.quantity != 3 || source.dropped != 0 || !namedFirst ||
                std::string(move.result) != result)
            {
                std::ostringstream detail;
                detail << "moving " << asked << " from slots of " << first
                       << ", " << second << " and " << third
                       << " into room for " << space << " gave "
                       << move.arrived << " and left " << left << " ("
                       << move.result << ")";
                return Fail(detail.str());
            }
        }

        // What reads the same is the same, also when Kenshi keeps two records
        // of it: the agent sees one choice of two, and must get two.
        {
            FakeInventory shop(1, 20);
            FakeInventory buyer(0, 20);
            FakeItem twin(1);
            twin.kind = &OTHER_FAKE_KIND;
            FakeSection::SectionItem entry;
            entry.item = &twin;
            shop.pack.items.push_back(entry);
            const Goods goods(shop.stack);
            if (CountGoods(shop.pack, goods) != 2)
                return Fail("goods that read the same were counted apart");
        }

        // Counts that do not add up are never called a partial success.
        FakeInventory source(1, 20);
        FakeInventory destination(0, 20);
        destination.invents = true;
        FakeItem named(1);
        FakeSection::SectionItem entry;
        entry.item = &named;
        source.pack.items.push_back(entry);
        if (std::string(MoveGoods(
                source, destination, "pack", &named,
                Goods(named), 2, 0, law).result) != "item_count_changed")
        {
            return Fail("invented goods passed as a transfer");
        }
        return 0;
    }

    // Nothing is moved or charged that was not shown, whoever is the shop.
    int TestAnOrderIsCarriedOutAsShownOrNotAtAll()
    {
        using namespace KenshiAgentTelemetry;
        const int BUYING = 1;
        const int SELLING = 2;
        NobodyMinds law;
        const int shownPrices[] = { 0, 25, 100 };
        const int purses[] = { 0, 74, 75, 299, 300 };
        for (int trade = 0; trade <= 2; ++trade)
        for (int renamed = 0; renamed <= 1; ++renamed)
        for (int shown = 0; shown < 3; ++shown)
        for (int purse = 0; purse < 5; ++purse)
        for (int space = 0; space <= 4; ++space)
        for (int asked = 1; asked <= 5; ++asked)
        {
            FakeInventory giver(4, 20);
            FakeInventory receiver(1, 1 + space);
            giver.money = 1000;
            receiver.money = purses[purse];
            const ItemMove move = MoveAsShown(
                giver, receiver, "pack", &giver.stack,
                trade == BUYING, trade == SELLING,
                renamed ? "Iron Plates" : "Raw Iron",
                shownPrices[shown], asked, law);

            // One is worth 100, for which a shop pays 25.
            const int price = trade == BUYING ? 100 : trade == SELLING ? 25 : 0;
            const char* result = "item_transferred";
            if (renamed)
                result = "goods_changed";
            else if (shownPrices[shown] != price)
                result = "price_changed";
            else if (asked > 4)
                result = "not_that_many";
            else if (price * asked > purses[purse])
                result = "cant_afford";
            else if (space == 0)
                result = "no_room";
            else if (space < asked)
                result = "item_partly_transferred";
            const bool moves = !renamed && shownPrices[shown] == price &&
                asked <= 4 && price * asked <= purses[purse];
            const int arrived = !moves ? 0 : asked < space ? asked : space;
            if (std::string(move.result) != result ||
                move.arrived != arrived ||
                giver.stack.quantity != 4 - arrived ||
                receiver.stack.quantity != 1 + arrived ||
                receiver.money != purses[purse] - price * arrived ||
                giver.money != 1000 + price * arrived)
            {
                std::ostringstream detail;
                detail << "asked for " << asked << " at " << shownPrices[shown]
                       << " in trade " << trade << " with "
                       << purses[purse] << " cats and room for " << space
                       << ": " << move.arrived << " arrived, "
                       << receiver.money << " cats left (" << move.result
                       << ", not " << result << ")";
                return Fail(detail.str());
            }
        }
        return 0;
    }

    struct FakeTime
    {
        FakeTime() : passed(0.0), unset(true) {}
        double getHoursPassed() const { return passed; }
        bool isUnset() const { return unset; }
        double passed;
        bool unset;
    };

    struct FakeBounty
    {
        FakeBounty() : amount(0), crimes(0), bountyHasBeenClaimedOnce(false) {}
        int amount;
        unsigned int crimes;
        bool bountyHasBeenClaimedOnce;
        FakeTime bountyAssignmentStartedTime;
    };

    // Ordered by when they were added, to have one right answer to compare.
    typedef std::vector<std::pair<FakeFaction*, FakeBounty> > FakeBounties;

    struct FakeRecord
    {
        FakeRecord()
            : committingCrime(0), crimeAgainstFaction(NULL),
              crimeExpiry(0.0f), prisonSentenceToServe(0.0f)
        {
        }
        void setCrime(int crime, FakeFaction* against, const FakeHand& whom)
        {
            committingCrime = crime;
            crimeAgainstFaction = against;
            crimeAgainst = whom;
        }
        FakeBounties bounties;
        int committingCrime;
        FakeFaction* crimeAgainstFaction;
        FakeHand crimeAgainst;
        float crimeExpiry;
        FakeTime prisonSentenceBeganTime;
        float prisonSentenceToServe;
    };

    struct FakeVerdict
    {
        explicit FakeVerdict(int answer) : value(answer) {}
        int toInt() const { return value; }
        int value;
    };

    struct FakeStanding
    {
        FakeStanding()
            : apparent(NULL), isSlaveOf(NULL), isEscapedPrisoner(false)
        {
        }
        FakeFaction* getApparentFaction() { return apparent; }
        FakeFaction* apparent;
        FakeFaction* isSlaveOf;
        bool isEscapedPrisoner;
    };

    struct FakePerson : public FakeThing
    {
        explicit FakePerson(
            const std::string& called = "", FakeFaction* side = NULL)
            : FakeThing(called, side), valid(true), player(false), out(false),
              dead(false), animal(false), backpack(false), law(false),
              mayLoot(false), free(false), inSomething(0), slaveState(0),
              noticesAt(0), judged(0), unnoticed(1.0f)
        {
        }
        bool isValid() const { return valid; }
        bool isPlayerCharacter() const { return player; }
        bool isUnconcious() const { return out; }
        bool isDead() const { return dead; }
        const int* isAnimal() const { return animal ? &FAKE_KIND : NULL; }
        const int* hasABackpackOn() const
        {
            return backpack ? &FAKE_KIND : NULL;
        }
        bool isLawEnforcement() { return law; }
        int isSlave() { return slaveState; }
        bool isPrisonerFreeToGo() { return free; }
        FakeStanding* getStateBroadcast() { return &standing; }
        FakeHand getHandle() { return FakeHand(this); }
        bool isItOkForMeToLoot(FakeThing*, FakeItem*) { return mayLoot; }
        float getStealingSuccessChance(FakeThing*, FakeItem*, FakePerson**)
        {
            return unnoticed;
        }
        float getFencingSuccessChance(FakeItem*, FakeThing*)
        {
            return unnoticed;
        }
        // The first look at which something is noticed; 0 is never.
        bool Notices() { return ++judged == noticesAt; }
        bool ImStealingDoYouNotice(FakeThing*, FakeItem*) { return Notices(); }
        bool stolenGoodsDetectionCheck(FakeItem* item, FakePerson*)
        {
            return item->isStolen(true) && Notices();
        }
        FakeVerdict smugglingTradeCheck(FakeItem* item, FakePerson*)
        {
            return FakeVerdict(item->type == CONTRABAND ? 0 : 1);
        }
        static const int CONTRABAND = 99;
        bool valid, player, out, dead, animal, backpack, law, mayLoot, free;
        int inSomething;
        int slaveState;
        int noticesAt;
        int judged;
        float unnoticed;
        FakeStanding standing;
        FakeRecord crimes;
        FakeHand inWhat;
        FakeHand slaveOwner;
    };

    struct FakeOwner
    {
        explicit FakeOwner(const int* what) : building(what) {}
        const int* getBuilding() const { return building; }
        const int* building;
    };

    // As in Kenshi, a money trade marks both windows, and either mark counts.
    struct FakeWindow
    {
        FakeWindow(FakePerson* who, bool money, FakeInventory* goods = NULL)
            : person(who), what(who), forMoney(money), inventory(goods)
        {
        }
        FakePerson* getCallbackCharacter() { return person; }
        FakeThing* getCallbackObject() const { return what; }
        FakeInventory* getInventory() { return inventory; }
        static bool TradingForMoney(FakeWindow* one, FakeWindow* other)
        {
            return one->forMoney || other->forMoney;
        }
        FakePerson* person;
        FakeThing* what;
        bool forMoney;
        FakeInventory* inventory;
    };

    // Money passes only between the squad and somebody awake who trades for it.
    int TestOnlyAPersonWhoTradesForMoneyIsPaid()
    {
        using namespace KenshiAgentTelemetry;
        for (int bits = 0; bits < 256; ++bits)
        {
            const bool crate = (bits & 1) != 0;
            const bool trade = (bits & 2) != 0;
            FakePerson keeper;
            keeper.out = (bits & 4) != 0;
            keeper.dead = (bits & 8) != 0;
            keeper.player = (bits & 16) != 0;
            keeper.valid = (bits & 32) == 0;
            FakePerson customer;
            customer.player = (bits & 64) == 0;
            // The squad's side can be a building too: its own storage.
            const bool storage = (bits & 128) != 0;
            // A crate's window names the shop's keeper, and carries no mark of
            // its own; the customer's keeps the mark of the trade beside it.
            FakeWindow theirs(&keeper, trade && !crate);
            FakeWindow ours(&customer, trade);
            const int building = 0;
            const FakeOwner theirOwner(crate ? &building : NULL);
            const FakeOwner ourOwner(storage ? &building : NULL);
            const bool paid = IsBoughtAndSold(
                &theirs,
                PersonBehind<FakePerson>(theirOwner, theirs),
                &ours,
                PersonBehind<FakePerson>(ourOwner, ours),
                &FakeWindow::TradingForMoney);
            // Only the second bit may be set.
            if (paid != (bits == 2))
            {
                std::ostringstream detail;
                detail << "payment was " << (paid ? "" : "not ")
                       << "asked in trade case " << bits;
                return Fail(detail.str());
            }
        }
        return 0;
    }

    typedef KenshiAgentTelemetry::TradeLaw<
        FakePerson, FakeWindow, FakeHand, int> FakeLaw;

    // A deed is a crime unless exactly one of Kenshi's exceptions says so.
    int TestWhoTheLawProtects()
    {
        using namespace KenshiAgentTelemetry;
        FakeFaction ours("Nameless");
        FakePerson passerBy("Beep", &ours);
        passerBy.standing.apparent = &ours;
        if (IsProtectedFrom(static_cast<FakeFaction*>(NULL), passerBy))
            return Fail("the law protected what is nobody's");
        for (int bits = 0; bits < 128; ++bits)
        {
            FakeFaction owner("Holy Nation");
            FakePerson doer("Beep", &ours);
            doer.standing.apparent = &ours;
            owner.notARealFaction = (bits & 1) != 0;
            owner.fundamentalNPCType = (bits & 2) != 0 ? 8 : 9;
            if ((bits & 4) != 0)
                doer.faction = &owner;
            doer.law = (bits & 8) != 0;
            doer.inSomething = (bits & 16) != 0 ? 2 : 1;
            // Dressed as one of them. That helps nobody who was ever a slave.
            if ((bits & 32) != 0)
                doer.standing.apparent = &owner;
            doer.slaveState = (bits & 64) != 0 ? 3 : 0;
            const bool expected = (bits & 15) == 0 && (bits & 96) != 32;
            const bool inACell = (bits & 16) != 0;
            const Ownership shown(&owner, doer);
            if (IsProtectedFrom(&owner, doer) != expected ||
                IsCrimeNow(&owner, doer) != (expected && !inACell) ||
                shown.isProtected != expected ||
                shown.somebodys == owner.notARealFaction)
            {
                std::ostringstream detail;
                detail << "the law was read wrongly in case " << bits;
                return Fail(detail.str());
            }
        }
        return 0;
    }

    int TestWhatCountsAsTaking()
    {
        using namespace KenshiAgentTelemetry;
        for (int bits = 0; bits < 128; ++bits)
        {
            const int player = 0;
            FakeFaction theirs("Shek Kingdom");
            FakePerson holder("Goat", &theirs);
            FakeWindow window(&holder, false);
            const bool paid = (bits & 1) != 0;
            const bool camping = (bits & 2) != 0;
            theirs.notARealFaction = (bits & 4) != 0;
            theirs.isPlayer = (bits & 8) != 0 ? &player : NULL;
            if ((bits & 16) != 0)
                holder.faction = NULL;
            holder.animal = (bits & 32) != 0;
            holder.backpack = (bits & 64) != 0;
            const bool expected = (bits & 31) == 0 && (bits & 96) != 32;
            if (IsTaking<FakePerson>(window, paid, camping) != expected)
            {
                std::ostringstream detail;
                detail << "taking was " << (expected ? "missed" : "seen")
                       << " in case " << bits;
                return Fail(detail.str());
            }
        }
        return 0;
    }

    // Three slots of one apiece change hands until somebody notices, and
    // everything up to then is moved, marked and paid for: no more, no less.
    int TestNobodyIsRobbedOrCheatedUnnoticed()
    {
        using namespace KenshiAgentTelemetry;
        const int TAKING = 0;
        const int SELLING = 1;
        const int GIVING = 2;
        for (int deed = TAKING; deed <= GIVING; ++deed)
        for (int noticesAt = 0; noticesAt <= 4; ++noticesAt)
        for (int asleep = 0; asleep <= 1; ++asleep)
        for (int mayLoot = 0; mayLoot <= 1; ++mayLoot)
        {
            FakeFaction ours("Nameless");
            FakeFaction theirs("Shek Kingdom");
            FakePerson squad("Beep", &ours);
            FakePerson keeper("Barman", &theirs);
            squad.player = true;
            squad.mayLoot = mayLoot == 1;
            keeper.out = asleep == 1;
            FakePerson& giver = deed == TAKING ? keeper : squad;
            FakePerson& receiver = deed == TAKING ? squad : keeper;
            receiver.noticesAt = noticesAt;
            FakeInventory source(1, 20);
            FakeInventory destination(0, 20);
            source.holder = &giver;
            destination.holder = &receiver;
            destination.money = 1000;
            FakeItem second(1);
            FakeItem third(1);
            FakeItem* const more[] = { &second, &third };
            for (int slot = 0; slot < 2; ++slot)
            {
                FakeSection::SectionItem entry;
                entry.item = more[slot];
                source.pack.items.push_back(entry);
            }
            if (deed == SELLING)
            {
                FakeThing* const robbed = &keeper;
                source.stack.owner = FakeHand(robbed);
                second.owner = FakeHand(robbed);
                third.owner = FakeHand(robbed);
            }
            FakeWindow from(&giver, false, &source);
            FakeWindow to(&receiver, false, &destination);
            FakeLaw law(from, to, false, deed == SELLING, deed == TAKING);
            const ItemMove move = MoveAsShown(
                source, destination, "pack", &source.stack,
                false, deed == SELLING, "Raw Iron",
                deed == SELLING ? 25 : 0, 3, law);

            const bool noticed =
                deed != GIVING && noticesAt > 0 && noticesAt <= 3;
            const int moved = noticed ? noticesAt - 1 : 3;
            const char* const result = !noticed ? "item_transferred"
                : deed == TAKING ? "thief_detected"
                                 : "selling_stolen_item_detected";
            const int crime = deed != TAKING ? 0
                : asleep == 0 ? STEALING : mayLoot == 1 ? 0 : LOOTING;
            const int left = source.stack.quantity + second.quantity +
                third.quantity;
            const int paid = deed == SELLING ? 25 * moved : 0;
            const bool marked = destination.lastOwner.thing == &keeper;
            const bool keptClean = deed == SELLING ||
                (source.stack.owner.type == 11 && second.owner.type == 11 &&
                 third.owner.type == 11);
            if (std::string(move.result) != result || move.arrived != moved ||
                destination.stack.quantity != moved || left != 3 - moved ||
                source.money != paid || destination.money != 1000 - paid ||
                squad.crimes.committingCrime != crime ||
                (crime != 0 &&
                 (squad.crimes.crimeAgainstFaction != &theirs ||
                  squad.crimes.crimeAgainst.thing != &keeper)) ||
                (moved > 0 && marked != (deed != GIVING)) || !keptClean ||
                EndsTheTrade(result) != noticed)
            {
                std::ostringstream detail;
                detail << "deed " << deed << " noticed at " << noticesAt
                       << " moved " << move.arrived << " as " << move.result
                       << " with crime " << squad.crimes.committingCrime;
                return Fail(detail.str());
            }
        }

        // A crate that nobody lives by has nobody to notice, but the goods
        // still belong to somebody.
        {
            FakeFaction theirs("Shek Kingdom");
            FakePerson squad("Beep", NULL);
            FakeThing crate("Storage Box", &theirs);
            squad.player = true;
            squad.noticesAt = 1;
            FakeInventory source(1, 20);
            FakeInventory destination(0, 20);
            source.holder = &crate;
            FakeWindow from(NULL, false, &source);
            FakeWindow to(&squad, false, &destination);
            FakeLaw law(from, to, false, false, true);
            const ItemMove move = MoveAsShown(
                source, destination, "pack", &source.stack, false, false,
                "Raw Iron", 0, 1, law);
            if (move.arrived != 1 || squad.crimes.committingCrime != 0 ||
                destination.lastOwner.thing != &crate)
            {
                return Fail("an unwatched crate was not emptied as a theft");
            }
        }

        // What does not fit goes back without a mark of theft.
        {
            FakeFaction theirs("Shek Kingdom");
            FakePerson squad("Beep", NULL);
            FakePerson body("Hungry Bandit", &theirs);
            squad.player = true;
            FakeInventory source(3, 20);
            FakeInventory destination(0, 1);
            source.holder = &body;
            FakeWindow from(&body, false, &source);
            FakeWindow to(&squad, false, &destination);
            FakeLaw law(from, to, false, false, true);
            const ItemMove move = MoveAsShown(
                source, destination, "pack", &source.stack, false, false,
                "Raw Iron", 0, 3, law);
            if (move.arrived != 1 || source.stack.quantity != 2 ||
                destination.lastOwner.thing != &body ||
                source.lastOwner.type != 11)
            {
                return Fail("goods that never left were marked as stolen");
            }
        }

        // A keeper sells neither what they wear nor what is banned here.
        {
            FakePerson squad("Beep", NULL);
            FakePerson keeper("Barman", NULL);
            squad.player = true;
            FakeInventory shop(1, 20);
            FakeInventory pack(1, 20);
            shop.stack.isEquipped = true;
            FakeWindow theirs(&keeper, true, &shop);
            FakeWindow oursOpen(&squad, true, &pack);
            FakeLaw buying(theirs, oursOpen, true, false, false);
            FakeLaw selling(oursOpen, theirs, false, true, false);
            pack.stack.type = FakePerson::CONTRABAND;
            const char* const worn = buying.Stops(&shop.stack);
            const char* const banned = selling.Stops(&pack.stack);
            shop.stack.isEquipped = false;
            if (worn == NULL || std::string(worn) != "thats_mine" ||
                EndsTheTrade(worn) || banned == NULL ||
                std::string(banned) != "illegal_goods" ||
                !EndsTheTrade(banned) || buying.Stops(&shop.stack) != NULL)
            {
                return Fail("a keeper traded what no keeper trades");
            }
        }
        return 0;
    }

    // Only the owner, or somebody on their side, can clear a theft.
    int TestStolenGoodsCanBeHandedBack()
    {
        FakeFaction ours("Nameless");
        FakeFaction theirs("Shek Kingdom");
        FakeFaction others("Holy Nation");
        FakePerson squad("Beep", &ours);
        FakePerson robbed("Barman", &theirs);
        FakePerson friendly("Guard", &theirs);
        FakePerson stranger("Paladin", &others);
        FakePerson* const receivers[] =
            { &robbed, &friendly, &stranger, &squad };
        for (int who = 0; who < 4; ++who)
        for (int selling = 0; selling <= 1; ++selling)
        {
            FakeInventory pack(1, 20);
            FakeInventory destination(0, 20);
            destination.holder = receivers[who];
            pack.stack.owner = FakeHand(&robbed);
            FakeWindow from(&squad, false, &pack);
            FakeWindow to(receivers[who], false, &destination);
            FakeLaw law(from, to, false, selling == 1, false);
            law.ChangeOwner(&pack.stack);
            const bool cleared = pack.stack.owner.type == 11;
            if (cleared != (who < 2 && selling == 0))
                return Fail("a theft was cleared by the wrong hands");
        }
        return 0;
    }

    float HoursForBounty(int amount)
    {
        return amount >= 10000 ? 999999.0f : amount * 0.04f;
    }

    std::string OneLine(const std::string& path)
    {
        std::string text = ReadFile(path);
        while (!text.empty() &&
               (text[text.size() - 1] == '\n' || text[text.size() - 1] == '\r'))
        {
            text.erase(text.size() - 1);
        }
        return text;
    }

    // The agent's own tests read the same two files.
    int TestLawTelemetry(const std::string& fixtures)
    {
        using namespace KenshiAgentTelemetry;
        FakeFaction shek("Shek Kingdom");
        FakeFaction holy("The \"Holy\" Nation");
        FakePerson victim("Barman", &shek);
        FakeThing cage("Prisoner Cage", &shek);
        FakePerson outlaw("Beep", NULL);
        std::ostringstream clean;
        AppendLaw(clean, &JsonEscape, outlaw, &HoursForBounty);
        const std::string nothing =
            "\"law\":{\"bounties\":[],\"crime\":null,\"jail\":null,"
            "\"slavery\":null,\"escaped_prisoner\":false}";
        if (clean.str() != nothing)
            return Fail("somebody blameless read " + clean.str());

        FakeBounty small;
        small.amount = 2500;
        small.crimes = (1u << 3) | (1u << 5);
        small.bountyAssignmentStartedTime.passed = 40.0;
        FakeBounty large;
        large.amount = 10000;
        large.crimes = 1u << 16;
        large.bountyHasBeenClaimedOnce = true;
        // Left behind by a lookup, or already paid off.
        FakeBounty none;
        outlaw.crimes.bounties.push_back(std::make_pair(&shek, small));
        outlaw.crimes.bounties.push_back(std::make_pair(&holy, none));
        outlaw.crimes.bounties.push_back(std::make_pair(&holy, large));
        outlaw.crimes.setCrime(3, &shek, FakeHand(&victim));
        outlaw.crimes.crimeExpiry = 2.5f;
        outlaw.inSomething = 2;
        outlaw.inWhat = FakeHand(&cage);
        outlaw.crimes.prisonSentenceToServe = 50.0f;
        outlaw.crimes.prisonSentenceBeganTime.unset = false;
        outlaw.crimes.prisonSentenceBeganTime.passed = 20.0;
        outlaw.slaveState = 2;
        outlaw.standing.isSlaveOf = &holy;
        outlaw.slaveOwner = FakeHand(&victim);
        outlaw.standing.isEscapedPrisoner = true;
        std::ostringstream json;
        json << "{";
        AppendLaw(json, &JsonEscape, outlaw, &HoursForBounty);
        json << "}";
        if (json.str() != OneLine(fixtures + "/outlaw.json"))
            return Fail("an outlaw read " + json.str());

        FakePerson thief("Beep", NULL);
        thief.player = true;
        thief.unnoticed = 0.25f;
        victim.unnoticed = 0.5f;
        FakeItem loot(1);
        loot.owner = FakeHand(&victim);
        FakeWindow window(&victim, false);
        std::ostringstream item;
        item << "{";
        AppendTheft(item, &JsonEscape, Theft(loot));
        // A squadmate who receives the same goods is judged by themselves.
        FakePerson clumsy("Ruka", NULL);
        clumsy.player = true;
        clumsy.unnoticed = 0.05f;
        item << "\"taking\":[";
        AppendTaking(item, "id-beep", &thief, window, &loot);
        item << ",";
        AppendTaking(item, "id-ruka", &clumsy, window, &loot);
        item << "],\"selling\":[";
        AppendSelling(item, "id-trader", victim, thief, &loot, true);
        item << "]}";
        if (item.str() != OneLine(fixtures + "/stolen_item.json"))
            return Fail("stolen goods read " + item.str());

        // No end in sight, and none needed.
        const char* const sentences[] =
            { "\"hours_left\":null,\"free_to_go\":false",
              "\"hours_left\":null,\"free_to_go\":false",
              "\"hours_left\":null,\"free_to_go\":true",
              "\"hours_left\":0,\"free_to_go\":true" };
        for (int sentence = 0; sentence < 4; ++sentence)
        {
            FakePerson prisoner("Beep", NULL);
            prisoner.inSomething = 2;
            prisoner.crimes.prisonSentenceToServe = 999999.0f;
            prisoner.crimes.prisonSentenceBeganTime.unset =
                sentence == 1 || sentence == 2;
            prisoner.free = sentence >= 2;
            std::ostringstream jail;
            AppendLaw(jail, &JsonEscape, prisoner, &HoursForBounty);
            if (jail.str().find(sentences[sentence]) == std::string::npos)
                return Fail("a sentence read " + jail.str());
        }
        return 0;
    }

    int TestWhatTakingAndSellingRisk()
    {
        using namespace KenshiAgentTelemetry;
        FakeFaction ours("Nameless");
        FakeFaction theirs("Shek Kingdom");
        FakePerson squad("Beep", &ours);
        FakePerson keeper("Barman", &theirs);
        squad.standing.apparent = &ours;
        squad.player = true;
        FakeItem item(1);
        const float reckoned[] =
            { -0.5f, 0.25f, 1.5f, std::numeric_limits<float>::quiet_NaN() };
        const char* const shown[] = { "0", "0.25", "1", "0" };
        for (int chance = 0; chance < 4; ++chance)
        for (int outlaws = 0; outlaws <= 1; ++outlaws)
        for (int asleep = 0; asleep <= 1; ++asleep)
        {
            squad.unnoticed = reckoned[chance];
            keeper.unnoticed = reckoned[chance];
            keeper.out = asleep == 1;
            theirs.fundamentalNPCType = outlaws == 1 ? 8 : 0;
            FakeWindow window(&keeper, false);
            std::ostringstream json;
            AppendTaking(json, "beep", &squad, window, &item);
            json << " ";
            AppendSelling(json, "keeper", keeper, squad, &item, asleep == 1);
            const std::string crime = outlaws == 1 ? "null"
                : asleep == 1 ? "\"looting\"" : "\"stealing\"";
            const std::string expected =
                "{\"into_id\":\"beep\",\"crime\":" + crime +
                ",\"unnoticed_chance\":" + shown[chance] +
                "} {\"into_id\":\"keeper\",\"unnoticed_chance\":" +
                shown[chance] +
                ",\"refused_as_illegal\":" +
                (asleep == 1 ? "true" : "false") + "}";
            if (json.str() != expected)
                return Fail("a risk read " + json.str());
        }
        // Nobody lives by this crate, so nobody can mind or notice.
        FakeWindow crate(NULL, false);
        std::ostringstream json;
        squad.unnoticed = 0.0f;
        AppendTaking(json, "beep", &squad, crate, &item);
        // And nobody is judged when goods go from one container to the next.
        FakePerson* nobody = NULL;
        FakeWindow watched(&keeper, false);
        AppendTaking(json, "beep", nobody, watched, &item);
        const std::string harmless =
            "{\"into_id\":\"beep\",\"crime\":null,\"unnoticed_chance\":1}";
        if (json.str() != harmless + harmless)
            return Fail("goods nobody watches read " + json.str());
        return 0;
    }

    struct FakeBodyPart
    {
        float flesh, fleshStun, bandaging, juryRigging, wearDamage;
        float _maxHealth, age, HPMult;
        bool fatal, robot, selfHealing;
        bool isRobotic() const { return robot; }
    };

    struct FakeMedical
    {
        float knockoutTimer;
        bool sub50KO;
        float pointOfNoReturn() const { return -12.0f; }
    };

    int TestWoundFacts()
    {
        const FakeBodyPart stomach = {
            20.0f, 35.0f, 8.0f, 3.0f, 10.0f, 200.0f, 0.5f, 1.5f,
            true, false, true};
        const FakeMedical medical = {42.0f, true};
        std::ostringstream json;
        KenshiAgentTelemetry::AppendWoundFacts(json, stomach);
        KenshiAgentTelemetry::AppendKnockoutFacts(json, medical);
        const std::string expected =
            "\"current_hp\":20,\"max_hp\":140,\"stun_damage\":35,"
            "\"treated_hp\":8,\"splinted_hp\":3,\"wear_damage\":10,"
            "\"vital\":true,\"robotic\":false,\"self_healing\":true,"
            "\"knockout_seconds\":42,\"knockout_point\":-12,"
            "\"held_down_by_wounds\":true,";
        if (json.str() != expected)
            return Fail("wound facts read " + json.str());
        return 0;
    }

    // The way Kenshi goes about one order: everybody is checked, and whoever
    // cannot do it says so and is passed over.
    void CheckLikeKenshi(
        KenshiAgentTelemetry::NativeOrderRefusals& refusals,
        const std::string& id,
        const std::string& line,
        bool refused)
    {
        refusals.CheckStarted();
        if (!line.empty())
            refusals.Said(line);
        if (refusals.Listening())
            refusals.CheckFinished(id, "name of " + id, refused);
    }

    int TestOrderRefusals()
    {
        KenshiAgentTelemetry::NativeOrderRefusals refusals;
        const std::string noKit = "I don't have a splint kit.";
        std::vector<std::string> party;
        party.push_back("ruka");
        party.push_back("beep");

        // What the player orders by hand is nobody's answer to the mod.
        CheckLikeKenshi(refusals, "ruka", noKit, true);
        refusals.Begin();
        if (!refusals.All().empty() || refusals.EveryoneRefused(party))
            return Fail("a refusal to the player answered the mod");

        // Talk outside the check, or by somebody who then does it, is no refusal.
        refusals.Said("Nice weather.");
        CheckLikeKenshi(refusals, "beep", "Fine.", false);
        // Kenshi checks the same person twice for one order.
        CheckLikeKenshi(refusals, "ruka", noKit, true);
        CheckLikeKenshi(refusals, "ruka", noKit, true);
        if (refusals.All().size() != 1 ||
            refusals.All()[0].characterId != "ruka" ||
            refusals.All()[0].characterName != "name of ruka" ||
            refusals.All()[0].line != noKit ||
            refusals.EveryoneRefused(party))
        {
            return Fail("one of two people refusing was recorded wrongly");
        }

        // Somebody who refuses without a word does not borrow another's words.
        CheckLikeKenshi(refusals, "beep", "", true);
        if (refusals.All().size() != 2 || refusals.All()[1].line != "" ||
            !refusals.EveryoneRefused(party))
        {
            return Fail("two people refusing was recorded wrongly");
        }
        if (refusals.EveryoneRefused(std::vector<std::string>()))
            return Fail("an order given to nobody was refused by everybody");

        refusals.End();
        CheckLikeKenshi(refusals, "ruka", noKit, true);
        if (!refusals.All().empty())
            return Fail("a refusal outlived its order");
        return 0;
    }

    int TestRuntimeContextMenuSemantics()
    {
        using namespace KenshiAgentTelemetry;

        RuntimeContextMenuTargetOwnership ownership;
        std::vector<int> taskTypeValues;
        RuntimeContextMenuObservation closed = ResolveRuntimeContextMenu(
            false,
            ownership,
            taskTypeValues,
            2);
        if (closed.open || closed.captured ||
            closed.probe != RUNTIME_CONTEXT_MENU_CLOSED)
        {
            return Fail("a closed context menu produced runtime orders");
        }

        UpdateRuntimeContextMenuTargetOwnership(
            ownership,
            true,
            true,
            "entity-target",
            "Iron Resource");
        taskTypeValues.push_back(87);
        taskTypeValues.push_back(9999);
        RuntimeContextMenuObservation exact = ResolveRuntimeContextMenu(
            true,
            ownership,
            taskTypeValues,
            2);
        if (!exact.open || !exact.captured ||
            exact.probe != RUNTIME_CONTEXT_MENU_CAPTURED ||
            exact.targetId != "entity-target" ||
            exact.taskTypeValues.size() != 2 ||
            exact.taskTypeValues[0] != 87 ||
            exact.taskTypeValues[1] != 9999 ||
            !exact.taskTypeValuesComplete)
        {
            return Fail(
                "an exact context menu did not preserve game-owned task IDs");
        }

        RuntimeContextMenuObservation bounded = ResolveRuntimeContextMenu(
            true,
            ownership,
            taskTypeValues,
            1);
        if (!bounded.captured || bounded.taskTypeValues.size() != 1 ||
            bounded.taskTypeValues[0] != 87 ||
            bounded.taskTypeValuesComplete)
        {
            return Fail("context menu order truncation was not explicit");
        }

        UpdateRuntimeContextMenuTargetOwnership(
            ownership,
            true,
            false,
            "entity-stale-target",
            "Stale Resource");
        RuntimeContextMenuObservation invalidTarget = ResolveRuntimeContextMenu(
            true,
            ownership,
            taskTypeValues,
            2);
        if (invalidTarget.captured ||
            invalidTarget.probe != RUNTIME_CONTEXT_MENU_INVALID_TARGET)
        {
            return Fail("an invalid context-menu target exposed orders");
        }

        UpdateRuntimeContextMenuTargetOwnership(
            ownership,
            true,
            true,
            "entity-target",
            "Iron Resource");
        UpdateRuntimeContextMenuTargetOwnership(
            ownership,
            false,
            true,
            "entity-target",
            "Iron Resource");
        if (ownership.captured || !ownership.targetId.empty())
            return Fail("closing a context menu retained its target authority");

        return 0;
    }

    int TestResourceProductionSemantics()
    {
        using namespace KenshiAgentTelemetry;

        if (EvaluateResourceProduction(false, 0, 5, false, false) !=
            RESOURCE_PRODUCTION_OUTPUT_UNKNOWN)
        {
            return Fail("unknown output inventory did not fail closed");
        }
        if (EvaluateResourceProduction(true, 0, 5, false, false) !=
            RESOURCE_PRODUCTION_APPROACHING)
        {
            return Fail("pre-task resource production did not remain pending");
        }
        if (EvaluateResourceProduction(true, 0, 5, true, false) !=
            RESOURCE_PRODUCTION_WORKING)
        {
            return Fail("an exact operating goal was mistaken for output");
        }
        if (EvaluateResourceProduction(true, 4, 5, true, true) !=
            RESOURCE_PRODUCTION_WORKING)
        {
            return Fail("partial output completed before the requested yield");
        }
        if (EvaluateResourceProduction(true, 5, 5, true, true) !=
            RESOURCE_PRODUCTION_OUTPUT_READY)
        {
            return Fail("produced output did not complete the option");
        }
        if (EvaluateResourceProduction(true, 0, 5, false, true) !=
            RESOURCE_PRODUCTION_TASK_ENDED)
        {
            return Fail("lost work after task observation did not fail");
        }
        if (EvaluateResourceTaskRelease(false, false, false) !=
            RESOURCE_TASK_RELEASE_NOT_OWNED)
        {
            return Fail("adopted resource work was claimed by the command");
        }
        if (EvaluateResourceTaskRelease(true, false, false) !=
            RESOURCE_TASK_RELEASE_REQUESTED)
        {
            return Fail("owned resource work did not request release");
        }
        if (EvaluateResourceTaskRelease(true, true, false) !=
            RESOURCE_TASK_RELEASE_WAITING)
        {
            return Fail("resource work completed without stable inactivity");
        }
        if (EvaluateResourceTaskRelease(true, true, true) !=
            RESOURCE_TASK_RELEASE_CONFIRMED)
        {
            return Fail("stably released resource work did not reach its terminal");
        }

        ResourceTaskReleaseConfirmationWindow releaseWindow;
        ResetResourceTaskReleaseConfirmationWindow(releaseWindow);
        if (ObserveResourceTaskReleaseConfirmation(
                releaseWindow,
                false,
                1000UL))
        {
            return Fail("resource release completed on its first inactive frame");
        }
        if (ObserveResourceTaskReleaseConfirmation(
                releaseWindow,
                false,
                1000UL + RESOURCE_TASK_RELEASE_CONFIRMATION_MS - 1UL))
        {
            return Fail("resource release completed before its stability window");
        }
        if (!ObserveResourceTaskReleaseConfirmation(
                releaseWindow,
                false,
                1000UL + RESOURCE_TASK_RELEASE_CONFIRMATION_MS))
        {
            return Fail("stable resource release did not confirm on time");
        }
        if (ObserveResourceTaskReleaseConfirmation(
                releaseWindow,
                true,
                5000UL))
        {
            return Fail("resumed resource work retained release confirmation");
        }
        return 0;
    }

    int TestNativeCommandRevisionTransportWindow()
    {
        using KenshiAgentTelemetry::IsNativeCommandRevisionWithinTransportWindow;

        if (!IsNativeCommandRevisionWithinTransportWindow(100ULL, 100ULL) ||
            !IsNativeCommandRevisionWithinTransportWindow(100ULL, 102ULL) ||
            !IsNativeCommandRevisionWithinTransportWindow(100ULL, 104ULL))
        {
            return Fail(
                "ordinary cross-process command transit was rejected as stale");
        }
        if (IsNativeCommandRevisionWithinTransportWindow(100ULL, 105ULL))
            return Fail("an expired native command crossed its revision window");
        if (IsNativeCommandRevisionWithinTransportWindow(101ULL, 100ULL))
            return Fail("a future native command basis was accepted");
        return 0;
    }

    int TestNativeDirectionCompletion()
    {
        using KenshiAgentTelemetry::HasReachedFixedDirectionDestination;

        if (!HasReachedFixedDirectionDestination(
                0.0f,
                0.0f,
                17.8447f,
                24.1157f,
                16.15f,
                39.099f))
        {
            return Fail(
                "live-calibrated forward overshoot did not reach its plane");
        }
        if (HasReachedFixedDirectionDestination(
                0.0f,
                0.0f,
                0.0f,
                30.0f,
                30.0f,
                0.0f))
        {
            return Fail("purely sideways movement completed a direction");
        }
        if (HasReachedFixedDirectionDestination(
                0.0f,
                0.0f,
                0.0f,
                30.0f,
                0.0f,
                17.9f))
        {
            return Fail("short movement outside tolerance completed a direction");
        }
        if (!HasReachedFixedDirectionDestination(
                0.0f,
                0.0f,
                0.0f,
                30.0f,
                0.0f,
                18.0f))
        {
            return Fail("ordinary destination tolerance was not preserved");
        }
        if (!HasReachedFixedDirectionDestination(
                0.0f,
                0.0f,
                0.0f,
                30.0f,
                20.0f,
                30.0f))
        {
            return Fail("crossing the destination plane did not complete");
        }

        return 0;
    }

    int TestNativeGroupCharacterCompletion()
    {
        using KenshiAgentTelemetry::HasGroupReachedDestination;
        using KenshiAgentTelemetry::NativeMovementPosition;

        std::vector<NativeMovementPosition> positions(2);
        positions[0].x = 3.0f;
        positions[0].z = 4.0f;
        positions[1].x = 20.0f;
        positions[1].z = 0.0f;
        float farthestX = 0.0f;
        float farthestZ = 0.0f;
        if (HasGroupReachedDestination(
                positions,
                0.0f,
                0.0f,
                farthestX,
                farthestZ))
        {
            return Fail("one arrived member masked a distant squadmate");
        }
        if (farthestX != 20.0f || farthestZ != 0.0f)
            return Fail("group stall ownership did not follow the farthest member");

        positions[1].x = 6.0f;
        positions[1].z = 8.0f;
        if (!HasGroupReachedDestination(
                positions,
                0.0f,
                0.0f,
                farthestX,
                farthestZ))
        {
            return Fail("a fully arrived group did not complete");
        }
        std::vector<NativeMovementPosition> empty;
        if (HasGroupReachedDestination(
                empty,
                0.0f,
                0.0f,
                farthestX,
                farthestZ))
        {
            return Fail("an empty selection completed a group walk");
        }

        positions[0].x = 30.0f;
        positions[0].z = 0.0f;
        positions[1].x = 100.0f;
        positions[1].z = 0.0f;
        if (HasGroupReachedDestination(
                positions,
                30.0f,
                0.0f,
                farthestX,
                farthestZ))
        {
            return Fail(
                "a member beyond another member's destination plane completed group travel");
        }
        if (farthestX != 100.0f || farthestZ != 0.0f)
            return Fail("group travel stall ownership lost its distant member");

        return 0;
    }

    // Walks people along one line to where they will stand, a frame every
    // 100 ms, each starting after `idleFrames`. Answers how far away the last
    // of them was when the group was called arrived, or -1 for never.
    float FarthestAtGroupArrival(
        std::vector<float> at,
        const std::vector<float>& stand,
        int idleFrames,
        int heldUpFrame,
        bool lastNeverStops,
        float reach = KenshiAgentTelemetry::WALK_DESTINATION_TOLERANCE,
        bool sameSideOfWall = true,
        size_t shutOutFrom = static_cast<size_t>(-1))
    {
        using namespace KenshiAgentTelemetry;
        NativeMovementStallWindow window;
        ResetNativeMovementStallWindow(window);
        for (int frame = 1; frame <= 95; ++frame)
        {
            std::vector<NativeMovementPosition> positions(at.size());
            float farthest = 0.0f;
            for (size_t member = 0; member < at.size(); ++member)
            {
                const bool heldUp =
                    frame >= heldUpFrame && frame < heldUpFrame + 5;
                bool walking = false;
                if (frame > idleFrames && !heldUp && at[member] > stand[member])
                {
                    at[member] -= 5.0f;
                    if (at[member] < stand[member])
                        at[member] = stand[member];
                    walking = at[member] > stand[member];
                }
                if (lastNeverStops && member + 1 == at.size())
                    walking = true;
                positions[member].x = at[member];
                positions[member].walking = walking;
                positions[member].sameSideOfWall =
                    sameSideOfWall && member < shutOutFrom;
                if (at[member] > farthest)
                    farthest = at[member];
            }
            float farthestX = 0.0f;
            float farthestZ = 0.0f;
            if (ObserveNativeGroupArrival(
                    window,
                    positions,
                    0.0f,
                    0.0f,
                    reach,
                    static_cast<unsigned long>(frame) * 100UL,
                    farthestX,
                    farthestZ))
            {
                return farthest;
            }
        }
        return -1.0f;
    }

    int TestNativeGroupArrival()
    {
        using KenshiAgentTelemetry::WALK_TO_PERSON_REACH;
        // How far from The Hub's centre three people stood after walking there.
        std::vector<float> stand;
        stand.push_back(2.0f);
        stand.push_back(7.0f);
        stand.push_back(14.0f);

        // Wherever they start, however slowly they set off, and whether or not
        // something holds them up for half a second on the way.
        for (int start = 14; start <= 94; start += 4)
        for (int idle = 0; idle <= 15; idle += 5)
        for (int heldUp = 1; heldUp <= 21; heldUp += 2)
        {
            std::vector<float> from;
            for (int member = 0; member < 3; ++member)
                from.push_back(static_cast<float>(start + 2 * member));
            const float farthest =
                FarthestAtGroupArrival(from, stand, idle, heldUp, false);
            if (farthest != 14.0f)
            {
                std::ostringstream detail;
                detail << "three people from " << start << " away, setting off "
                       << "after " << idle << " frames and held up at frame "
                       << heldUp << ", arrived with the last " << farthest
                       << " away";
                return Fail(detail.str());
            }
        }

        if (FarthestAtGroupArrival(stand, stand, 0, 0, false) != 14.0f)
            return Fail("a group already standing there never arrived");
        if (FarthestAtGroupArrival(stand, stand, 0, 0, true) != -1.0f)
            return Fail("a group arrived with somebody still walking up");
        std::vector<float> stuck(stand);
        stuck[2] = 40.0f;
        if (FarthestAtGroupArrival(stuck, stuck, 0, 0, false) != -1.0f)
            return Fail("somebody stuck beyond their group was called arrived");
        std::vector<float> outside(3, 30.0f);
        if (FarthestAtGroupArrival(outside, outside, 0, 0, false) != -1.0f)
            return Fail("a group arrived where none of them got to");
        const std::vector<float> alone(1, 14.0f);
        if (FarthestAtGroupArrival(alone, alone, 0, 0, false) != -1.0f)
            return Fail("one person was given the space of a group");

        // Across a shop counter: 19 units from the Hub's barman is as near as
        // Kenshi brings anybody, however long they take to set off.
        for (int idle = 0; idle <= 15; idle += 5)
        for (int people = 1; people <= 3; ++people)
        {
            std::vector<float> counter;
            for (int member = 0; member < people; ++member)
                counter.push_back(19.0f + 8.0f * static_cast<float>(member));
            const std::vector<float> from(people, 90.0f);
            if (FarthestAtGroupArrival(
                    from, counter, idle, 0, false, WALK_TO_PERSON_REACH) !=
                counter.back())
            {
                return Fail("people at the counter never reached the barman");
            }
        }
        for (int away = 13; away <= 155; away += 6)
        {
            const std::vector<float> wall(1, static_cast<float>(away));
            if (FarthestAtGroupArrival(
                    wall, wall, 0, 0, false, WALK_TO_PERSON_REACH, false) !=
                -1.0f)
            {
                return Fail("somebody outside the bar reached the barman");
            }
        }
        // One of them at the counter does not speak for those shut outside.
        for (int people = 2; people <= 6; ++people)
        for (int away = 13; away <= 24 + 12 * (people - 1); away += 6)
        {
            std::vector<float> split(people, static_cast<float>(away));
            split[0] = 10.0f;
            if (FarthestAtGroupArrival(
                    split, split, 0, 0, false, WALK_TO_PERSON_REACH) < 0.0f)
            {
                return Fail("a group that was all inside never arrived");
            }
            if (FarthestAtGroupArrival(
                    split, split, 0, 0, false, WALK_TO_PERSON_REACH, true, 1) !=
                -1.0f)
            {
                return Fail("people shut outside arrived with the one inside");
            }
        }
        return 0;
    }

    // One party outside and inside a building spanning x 0 to 100, whose door
    // is at x=100 and whose keeper is at x=20. Everybody carries out the first
    // of their queued orders, as Kenshi has them do.
    struct FakeParty
    {
        enum Order { WALK_IN, TALK };

        struct Member
        {
            Member(float at, float stride)
                : x(at), speed(stride), talkingSince(-1), talkedOutside(false),
                  furthest(at) {}
            float x;
            float speed;
            std::vector<Order> orders;
            int talkingSince;
            bool talkedOutside;
            float furthest;
        };

        std::vector<Member> members;
        bool takesOrders;

        FakeParty() : takesOrders(true) {}

        unsigned int Size() const
        {
            return static_cast<unsigned int>(members.size());
        }
        bool IsInside(unsigned int index) const
        {
            return members[index].x <= 100.0f;
        }
        bool TookOrder(unsigned int index) const
        {
            return !members[index].orders.empty();
        }
        void OrderEveryone()
        {
            for (size_t index = 0; index < members.size(); ++index)
                members[index].orders.assign(takesOrders ? 1 : 0, TALK);
        }
        void WalkInThenOrder(unsigned int index)
        {
            members[index].orders.assign(1, WALK_IN);
            members[index].orders.push_back(TALK);
        }
        void Frame(int frame)
        {
            for (size_t index = 0; index < members.size(); ++index)
            {
                Member& member = members[index];
                if (member.orders.empty())
                    continue;
                if (member.orders.front() == TALK)
                {
                    if (member.talkingSince < 0)
                    {
                        member.talkingSince = frame;
                        member.talkedOutside = !IsInside(
                            static_cast<unsigned int>(index));
                    }
                    continue;
                }
                member.x -= member.speed;
                if (member.x <= 100.0f)
                {
                    member.x = 100.0f;
                    member.orders.erase(member.orders.begin());
                }
                if (member.x > member.furthest)
                    member.furthest = member.x;
            }
        }
    };

    int TestNativeOrderThroughDoor()
    {
        // Somebody beside the keeper, somebody far off, somebody who cannot
        // move, in every order they might be listed in.
        for (int first = 0; first < 3; ++first)
        for (int second = 0; second < 3; ++second)
        {
            if (first == second)
                continue;
            const int listed[] = { first, second, 3 - first - second };
            FakeParty party;
            for (int index = 0; index < 3; ++index)
            {
                party.members.push_back(
                    listed[index] == 0 ? FakeParty::Member(25.0f, 5.0f)
                    : listed[index] == 1 ? FakeParty::Member(1000.0f, 5.0f)
                    : FakeParty::Member(400.0f, 0.0f));
            }
            KenshiAgentTelemetry::OrderPartyThroughDoor(party);
            for (int frame = 0; frame < 600; ++frame)
                party.Frame(frame);
            for (int index = 0; index < 3; ++index)
            {
                const FakeParty::Member& member = party.members[index];
                if (listed[index] == 0 &&
                    (member.talkingSince != 0 || member.furthest != 25.0f))
                {
                    return Fail("somebody beside the keeper was called away");
                }
                if (listed[index] == 1 &&
                    (member.talkingSince < 0 || member.talkedOutside))
                {
                    return Fail("somebody outside was not brought in first");
                }
                if (listed[index] == 2 && member.talkingSince >= 0)
                    return Fail("somebody stuck outside skipped the door");
            }
        }
        // Kenshi made something else of the order, so there is none to queue.
        FakeParty jobs;
        jobs.takesOrders = false;
        jobs.members.push_back(FakeParty::Member(1000.0f, 5.0f));
        KenshiAgentTelemetry::OrderPartyThroughDoor(jobs);
        if (!jobs.members[0].orders.empty())
            return Fail("an order Kenshi did not take was queued behind a door");
        return 0;
    }

    // People walking down a line to 0. Kenshi drops the order of each at some
    // points on the way, once each, and nobody gets past a wall.
    struct FakeWalkers
    {
        std::vector<float> at;
        std::vector<bool> ordered;
        std::vector<std::vector<float> > dropsAt;
        float wall;
        int fighting;
        int sentOn;

        std::vector<KenshiAgentTelemetry::NativeMovementPosition> Positions()
            const
        {
            std::vector<KenshiAgentTelemetry::NativeMovementPosition>
                positions(at.size());
            for (size_t member = 0; member < at.size(); ++member)
            {
                positions[member].x = at[member];
                positions[member].walking = ordered[member];
            }
            return positions;
        }

        std::vector<bool> GotThere() const
        {
            return KenshiAgentTelemetry::WhoGotThere(
                Positions(),
                0.0f,
                0.0f,
                KenshiAgentTelemetry::WALK_DESTINATION_TOLERANCE);
        }

        bool IsFreeToWalk(unsigned int index) const
        {
            return !ordered[index] && static_cast<int>(index) != fighting;
        }

        void SendOn(unsigned int index)
        {
            ordered[index] = true;
            ++sentOn;
        }

        void Step()
        {
            for (size_t member = 0; member < at.size(); ++member)
            {
                if (!ordered[member])
                    continue;
                at[member] -= 5.0f;
                if (at[member] <= wall)
                {
                    at[member] = wall;
                    ordered[member] = false;
                }
                std::vector<float>& drops = dropsAt[member];
                if (!drops.empty() && at[member] <= drops.front())
                {
                    drops.erase(drops.begin());
                    ordered[member] = false;
                }
            }
        }

        void Walk(int frames)
        {
            KenshiAgentTelemetry::NativeWalkOnRecord record;
            for (int frame = 0; frame < frames; ++frame)
            {
                KenshiAgentTelemetry::SendOnWhoStoppedShort(
                    *this, record, Positions(), GotThere());
                Step();
            }
        }
    };

    FakeWalkers ThreeWalkersFrom(float start, float wall)
    {
        FakeWalkers walkers;
        walkers.at.assign(3, start);
        walkers.ordered.assign(3, true);
        walkers.dropsAt.resize(3);
        walkers.wall = wall;
        walkers.fighting = -1;
        walkers.sentOn = 0;
        return walkers;
    }

    int TestNativeWalkOnAfterDroppedOrder()
    {
        // Wherever each of them is dropped, and up to twice, everybody arrives.
        for (int first = 295; first >= 15; first -= 10)
        for (int apart = 0; apart <= 60; apart += 20)
        for (int again = 15; again <= 45; again += 15)
        {
            FakeWalkers walkers = ThreeWalkersFrom(300.0f, 0.0f);
            for (int member = 0; member < 3; ++member)
            {
                const float drop = static_cast<float>(first - member * apart);
                walkers.dropsAt[member].push_back(drop);
                if (drop - again > 0.0f)
                    walkers.dropsAt[member].push_back(drop - again);
            }
            walkers.Walk(200);
            for (unsigned int member = 0; member < 3; ++member)
            {
                if (!walkers.GotThere()[member])
                {
                    std::ostringstream detail;
                    detail << "somebody whose order was dropped from " << first
                           << " on was left standing at " << walkers.at[member];
                    return Fail(detail.str());
                }
            }
        }

        // Nobody is sent at a wall for ever, or on once they are there.
        FakeWalkers blocked = ThreeWalkersFrom(300.0f, 100.0f);
        blocked.Walk(1000);
        if (blocked.sentOn != 3)
            return Fail("people at a wall were not sent on exactly once each");
        FakeWalkers arrived = ThreeWalkersFrom(300.0f, 0.0f);
        arrived.Walk(1000);
        if (arrived.sentOn != 0)
            return Fail("somebody who had arrived was sent on");

        // Nor is anybody called away from a fight.
        FakeWalkers attacked = ThreeWalkersFrom(300.0f, 0.0f);
        for (int member = 0; member < 3; ++member)
            attacked.dropsAt[member].push_back(150.0f);
        attacked.fighting = 1;
        attacked.Walk(200);
        if (attacked.at[1] != 150.0f || attacked.sentOn != 2)
            return Fail("somebody was sent on out of a fight");
        return 0;
    }

    // People on their way to one keeper, who talks to whoever got there last:
    // each new talk shuts whatever the one before had opened.
    struct FakeCallers
    {
        struct Caller
        {
            int arrives;
            bool talks;
            bool comesAlong;
        };

        std::vector<Caller> callers;
        int talking;
        int talks;
        bool strangerTalks;

        FakeCallers() : talking(-1), talks(0), strangerTalks(false) {}

        unsigned int Size() const
        {
            return static_cast<unsigned int>(callers.size());
        }
        bool WantsToTalk(unsigned int index) const
        {
            return callers[index].talks;
        }
        bool IsTalkOpen() const
        {
            return strangerTalks || talking >= 0;
        }
        bool IsTalking(unsigned int index) const
        {
            return talking == static_cast<int>(index);
        }
        void ComeAlong(unsigned int index)
        {
            callers[index].talks = false;
            callers[index].comesAlong = true;
        }
        void Frame(int frame)
        {
            // Whoever comes next takes the conversation over.
            for (unsigned int index = 0; index < Size(); ++index)
            {
                if (callers[index].talks && frame >= callers[index].arrives)
                {
                    callers[index].talks = false;
                    talking = static_cast<int>(index);
                    strangerTalks = false;
                    ++talks;
                    return;
                }
            }
        }
    };

    // Parties of one to three, who arrive in every order or not at all.
    int TestNativeOnePersonTalks()
    {
        const int NEVER = 1000;
        const int arrivals[] = { 0, 1, 7, NEVER };
        for (int first = 0; first < 4; ++first)
        for (int second = 0; second < 4; ++second)
        for (int third = 0; third < 4; ++third)
        for (size_t size = 1; size <= 3; ++size)
        for (int stranger = 0; stranger < 2; ++stranger)
        {
            const int times[] = {
                arrivals[first], arrivals[second], arrivals[third] };
            FakeCallers party;
            // Somebody who was sent on their own is talking to the same person.
            party.strangerTalks = stranger == 1;
            bool anybodyArrives = false;
            for (size_t index = 0; index < size; ++index)
            {
                FakeCallers::Caller caller = { times[index], true, false };
                party.callers.push_back(caller);
                anybodyArrives = anybodyArrives || times[index] != NEVER;
            }
            bool settled = false;
            for (int frame = 0; frame < 20; ++frame)
            {
                if (!settled)
                    settled = KenshiAgentTelemetry::LetOnePersonTalk(party);
                party.Frame(frame);
            }
            if (party.talks != (anybodyArrives ? 1 : 0))
                return Fail("a party did not hold exactly one conversation");
            if (settled != anybodyArrives)
                return Fail("a party was forgotten before anybody had talked");
            for (unsigned int index = 0; index < size; ++index)
            {
                if (anybodyArrives &&
                    party.callers[index].comesAlong == party.IsTalking(index))
                {
                    return Fail("somebody neither talked nor came along");
                }
            }
        }
        return 0;
    }

    bool IsSamePerson(const int& left, const int& right)
    {
        return left == right;
    }

    struct RefusedBy
    {
        const int* answers;

        bool operator()(const int& person) const
        {
            return answers[person] == 2;
        }
    };

    // Every three orders in a row to three people, to talk or not, where each
    // of them is not asked (0), takes the order (1) or refuses it (2). Each
    // person belongs with whoever took the same last order, and nobody else.
    int TestNativePartiesSentToTalk()
    {
        const unsigned int KINDS = 54;
        for (unsigned int run = 0; run < KINDS * KINDS * KINDS; ++run)
        {
            const unsigned int orders[] = {
                run % KINDS, run / KINDS % KINDS, run / KINDS / KINDS };
            std::vector<KenshiAgentTelemetry::SentToTalk<int> > parties;
            int lastTaken[] = { -1, -1, -1 };
            bool isTogether[] = { false, false, false };
            for (int order = 0; order < 3; ++order)
            {
                const unsigned int who = orders[order] / 2;
                const int answers[] = {
                    static_cast<int>(who % 3),
                    static_cast<int>(who / 3 % 3),
                    static_cast<int>(who / 9) };
                const bool isTalk = orders[order] % 2 == 1;
                std::vector<int> asked;
                int taken = 0;
                for (int person = 0; person < 3; ++person)
                {
                    if (answers[person] != 0)
                        asked.push_back(person);
                    if (answers[person] == 1)
                    {
                        lastTaken[person] = order;
                        ++taken;
                    }
                }
                isTogether[order] = isTalk && taken > 1;
                RefusedBy hasRefused = { answers };
                KenshiAgentTelemetry::RememberOrderToPerson(
                    parties,
                    asked,
                    100 + order,
                    isTalk,
                    IsSamePerson,
                    hasRefused);
            }
            size_t expected = 0;
            for (int order = 0; order < 3; ++order)
            {
                std::vector<int> people;
                for (int person = 0; person < 3; ++person)
                {
                    if (isTogether[order] && lastTaken[person] == order)
                        people.push_back(person);
                }
                if (people.empty())
                    continue;
                if (expected >= parties.size() ||
                    parties[expected].target != 100 + order ||
                    parties[expected].people != people)
                {
                    return Fail("a party sent to talk was forgotten or mixed up");
                }
                ++expected;
            }
            if (expected != parties.size())
                return Fail("somebody was kept in a party they had left");
        }
        return 0;
    }

    struct FakeOrdered
    {
        unsigned int size;
        unsigned int atIt;

        unsigned int Size() const
        {
            return size;
        }
        bool IsAtIt(unsigned int index) const
        {
            return (atIt & (1u << index)) != 0;
        }
    };

    int TestNativeOrderAlreadyCarriedOut()
    {
        for (unsigned int size = 0; size <= 3; ++size)
        {
            for (unsigned int atIt = 0; atIt < (1u << size); ++atIt)
            {
                FakeOrdered party = { size, atIt };
                if (KenshiAgentTelemetry::IsEverybodyAtIt(party) !=
                    (size > 0 && atIt == (1u << size) - 1))
                {
                    return Fail("an order was held back from somebody not at it");
                }
            }
        }
        return 0;
    }

    // Every party of up to three, each inside or outside and gathered or not.
    int TestNativePlaceVisit()
    {
        using KenshiAgentTelemetry::EvaluateNativePlaceVisit;
        using KenshiAgentTelemetry::NativeMovementPosition;
        for (unsigned int size = 0; size <= 3; ++size)
        {
            for (unsigned int inside = 0; inside < (1u << size); ++inside)
            {
                std::vector<NativeMovementPosition> party;
                for (unsigned int index = 0; index < size; ++index)
                {
                    NativeMovementPosition person;
                    person.x = 0.0f;
                    person.z = 0.0f;
                    person.walking = false;
                    person.sameSideOfWall = (inside & (1u << index)) != 0;
                    party.push_back(person);
                }
                const bool everybodyInside =
                    size > 0 && inside == (1u << size) - 1;
                for (int flags = 0; flags < 4; ++flags)
                {
                    const bool open = (flags & 1) != 0;
                    const bool gathered = (flags & 2) != 0;
                    const KenshiAgentTelemetry::NativePlaceVisit visit =
                        EvaluateNativePlaceVisit(open, party, gathered);
                    if ((visit == KenshiAgentTelemetry::PLACE_VISIT_ENTERED) !=
                        everybodyInside)
                    {
                        return Fail(
                            "being inside was not judged by everybody inside");
                    }
                    if (visit == KenshiAgentTelemetry::PLACE_VISIT_AT_DOOR &&
                        (open || !gathered))
                    {
                        return Fail(
                            "a visit ended outside a door that opens, or "
                            "before everybody got there");
                    }
                    if (!open && gathered &&
                        visit == KenshiAgentTelemetry::PLACE_VISIT_CONTINUE)
                    {
                        return Fail("a visit to a locked building never ends");
                    }
                }
            }
        }
        return 0;
    }

    int TestNativeMapTravelEntry()
    {
        using KenshiAgentTelemetry::EvaluateNativeMapTravel;
        using KenshiAgentTelemetry::MAP_TRAVEL_CANCEL_UNCONFIRMED;
        using KenshiAgentTelemetry::MAP_TRAVEL_COMPLETE;
        using KenshiAgentTelemetry::MAP_TRAVEL_CONTINUE;
        using KenshiAgentTelemetry::MAP_TRAVEL_ISSUE_INTERIOR_ORDER;

        if (EvaluateNativeMapTravel(
                false,
                true,
                false,
                true,
                false) != MAP_TRAVEL_ISSUE_INTERIOR_ORDER)
        {
            return Fail(
                "an exterior gate waypoint masqueraded as settlement arrival");
        }
        if (EvaluateNativeMapTravel(
                true,
                true,
                false,
                true,
                false) != MAP_TRAVEL_ISSUE_INTERIOR_ORDER)
        {
            return Fail(
                "town-border membership bypassed the gated entry boundary");
        }
        if (EvaluateNativeMapTravel(
                true,
                true,
                true,
                false,
                true) != MAP_TRAVEL_CONTINUE)
        {
            return Fail(
                "a transient wall crossing completed an unfinished interior leg");
        }
        if (EvaluateNativeMapTravel(
                true,
                true,
                true,
                true,
                false) != MAP_TRAVEL_ISSUE_INTERIOR_ORDER)
        {
            return Fail(
                "a wall crossing bypassed the controller-owned interior leg");
        }
        if (EvaluateNativeMapTravel(
                true,
                true,
                true,
                true,
                true) != MAP_TRAVEL_COMPLETE)
        {
            return Fail(
                "a completed interior leg with exact wall proof did not complete");
        }
        if (EvaluateNativeMapTravel(
                true,
                true,
                false,
                true,
                true) != MAP_TRAVEL_COMPLETE)
        {
            return Fail(
                "a completed exact-town interior leg depended on optional wall geometry");
        }
        if (EvaluateNativeMapTravel(
                true,
                false,
                false,
                false,
                false) != MAP_TRAVEL_COMPLETE)
        {
            return Fail("exact membership did not complete an ungated town");
        }
        if (EvaluateNativeMapTravel(
                false,
                true,
                true,
                false,
                true) != MAP_TRAVEL_CONTINUE)
        {
            return Fail("inside-walls state from another town completed travel");
        }
        if (EvaluateNativeMapTravel(
                false,
                true,
                false,
                true,
                true) != MAP_TRAVEL_CANCEL_UNCONFIRMED)
        {
            return Fail(
                "an exhausted interior leg invented unconfirmed town entry");
        }
        return 0;
    }

    int TestNativeMovementStallTiming()
    {
        using KenshiAgentTelemetry::NativeMovementStallWindow;
        using KenshiAgentTelemetry::ObserveNativeMovementStall;

        NativeMovementStallWindow window;
        KenshiAgentTelemetry::ResetNativeMovementStallWindow(window);
        if (ObserveNativeMovementStall(window, false, 0.0f, 0.0f, 1000UL))
            return Fail("movement stalled on its first observation");
        if (ObserveNativeMovementStall(
                window,
                false,
                0.5f,
                0.0f,
                1000UL +
                    KenshiAgentTelemetry::NATIVE_MOVEMENT_STALL_LIMIT_MS -
                    1UL))
        {
            return Fail("sub-threshold movement stalled one millisecond early");
        }
        if (!ObserveNativeMovementStall(
                window,
                false,
                0.5f,
                0.0f,
                1000UL +
                    KenshiAgentTelemetry::NATIVE_MOVEMENT_STALL_LIMIT_MS))
        {
            return Fail("blocked movement did not stall at its exact limit");
        }

        KenshiAgentTelemetry::ResetNativeMovementStallWindow(window);
        ObserveNativeMovementStall(window, false, 0.0f, 0.0f, 2000UL);
        if (ObserveNativeMovementStall(window, false, 1.0f, 0.0f, 7000UL))
            return Fail("meaningful progress incorrectly stalled");
        if (ObserveNativeMovementStall(
                window,
                false,
                1.0f,
                0.0f,
                7000UL +
                    KenshiAgentTelemetry::NATIVE_MOVEMENT_STALL_LIMIT_MS -
                    1UL))
        {
            return Fail("progress did not reset the stall interval");
        }

        // A deliberate controller pause does not count against movement time.
        if (ObserveNativeMovementStall(window, true, 1.0f, 0.0f, 50000UL))
            return Fail("paused movement was classified as stalled");
        if (ObserveNativeMovementStall(window, false, 1.0f, 0.0f, 51000UL))
            return Fail("movement stalled immediately after a pause");

        return 0;
    }

    int TestNativeOutdoorConfirmation()
    {
        using KenshiAgentTelemetry::NativeOutdoorConfirmationWindow;
        using KenshiAgentTelemetry::ObserveNativeOutdoorConfirmation;

        NativeOutdoorConfirmationWindow window;
        KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(window);
        if (ObserveNativeOutdoorConfirmation(window, false, 1000UL))
            return Fail("first outdoor frame completed a building exit");
        if (ObserveNativeOutdoorConfirmation(
                window,
                false,
                1000UL +
                    KenshiAgentTelemetry::NATIVE_OUTDOOR_CONFIRMATION_MS -
                    1UL))
        {
            return Fail("building exit completed before outdoor confirmation");
        }
        if (!ObserveNativeOutdoorConfirmation(
                window,
                false,
                1000UL +
                    KenshiAgentTelemetry::NATIVE_OUTDOOR_CONFIRMATION_MS))
        {
            return Fail("stable outdoor state did not complete at its limit");
        }

        // A nested/intermediate indoor handle resets a transient outdoor gap.
        if (ObserveNativeOutdoorConfirmation(window, true, 2000UL))
            return Fail("an indoor state completed a building exit");
        if (ObserveNativeOutdoorConfirmation(window, false, 2100UL))
            return Fail("outdoor confirmation did not restart after indoors");
        return 0;
    }

    int TestResolvedIndoorMembership()
    {
        using KenshiAgentTelemetry::HasResolvedIndoorBuilding;

        if (!HasResolvedIndoorBuilding(true, true, true))
            return Fail("a valid resolved building was not classified indoors");
        if (HasResolvedIndoorBuilding(true, false, false))
        {
            return Fail(
                "a stale valid handle without a building was classified indoors");
        }
        if (HasResolvedIndoorBuilding(true, true, false))
            return Fail("an invalid resolved building was classified indoors");
        if (HasResolvedIndoorBuilding(false, true, true))
            return Fail("an invalid handle was classified indoors");
        return 0;
    }

    int TestNativeExitDestinationCompletion()
    {
        using KenshiAgentTelemetry::HasReachedResolvedExitDestination;

        if (HasReachedResolvedExitDestination(
                0.0f,
                0.0f,
                100.0f,
                50.0f,
                0.5f,
                0.0f))
        {
            return Fail("an exit completed without meaningful movement");
        }
        if (HasReachedResolvedExitDestination(
                0.0f,
                0.0f,
                100.0f,
                50.0f,
                96.9f,
                50.0f))
        {
            return Fail("an exit completed outside its tight door tolerance");
        }
        if (!HasReachedResolvedExitDestination(
                0.0f,
                0.0f,
                100.0f,
                50.0f,
                97.0f,
                50.0f))
        {
            return Fail("a reached native outside-door point did not complete");
        }
        if (!HasReachedResolvedExitDestination(
                0.0f,
                0.0f,
                100.0f,
                50.0f,
                100.0f,
                50.0f))
        {
            return Fail("an exact native outside-door point did not complete");
        }
        return 0;
    }

    int TestNativeCameraFollowPolicy()
    {
        using KenshiAgentTelemetry::ShouldMaintainCameraFollow;

        if (!ShouldMaintainCameraFollow(true, true, true))
            return Fail("an exact active selection did not maintain camera follow");
        if (ShouldMaintainCameraFollow(false, true, true))
            return Fail("an inactive command maintained camera follow");
        if (ShouldMaintainCameraFollow(true, false, true))
            return Fail("an unresolved selection maintained camera follow");
        if (ShouldMaintainCameraFollow(true, true, false))
            return Fail("a mismatched selection maintained camera follow");
        return 0;
    }

    int TestTrailingCameraPose()
    {
        using KenshiAgentTelemetry::NativeTrailingCameraPose;
        using KenshiAgentTelemetry::TryComputeTrailingCameraPose;

        NativeTrailingCameraPose north;
        if (!TryComputeTrailingCameraPose(
                0.0f,
                0.0f,
                0.0f,
                100.0f,
                0.0f,
                0.0f,
                30.0f,
                north))
        {
            return Fail("a northbound walk had no trailing camera pose");
        }
        const float quaternionLength =
            static_cast<float>(std::sqrt(
                north.w * north.w +
                north.x * north.x +
                north.y * north.y +
                north.z * north.z));
        if (std::fabs(quaternionLength - 1.0f) > 0.0001f ||
            std::fabs(north.facingX) > 0.0001f ||
            !(north.facingY < 0.0f) ||
            !(north.facingZ > 0.0f) ||
            !(north.w > 0.9f) ||
            !(north.x > 0.0f) ||
            std::fabs(north.y) > 0.0001f ||
            std::fabs(north.z) > 0.0001f ||
            std::fabs(north.zoom + 30.0f) > 0.0001f)
        {
            return Fail(
                "northbound trailing camera was not pitched down from behind");
        }

        NativeTrailingCameraPose turningEast;
        if (!TryComputeTrailingCameraPose(
                0.0f,
                0.0f,
                0.0f,
                1000.0f,
                12.0f,
                0.0f,
                30.0f,
                turningEast) ||
            !(turningEast.facingX > 0.9f) ||
            std::fabs(turningEast.facingZ) > 0.0001f ||
            !(turningEast.y > 0.0f))
        {
            return Fail(
                "trailing camera ignored a live turn toward the east");
        }

        NativeTrailingCameraPose stationary;
        if (TryComputeTrailingCameraPose(
                5.0f,
                5.0f,
                5.0f,
                5.0f,
                0.0f,
                0.0f,
                30.0f,
                stationary))
        {
            return Fail("a zero-length journey invented a camera direction");
        }
        return 0;
    }

    int TestNaturalResourceAssessment()
    {
        using KenshiAgentTelemetry::AssessNaturalResource;
        using KenshiAgentTelemetry::NaturalResourceAssessment;
        using KenshiAgentTelemetry::NaturalResourceTargetSnapshot;
        using KenshiAgentTelemetry::SelectNearestNaturalResourceTargets;

        const NaturalResourceAssessment constructedMine =
            AssessNaturalResource(true, true, false, true);
        const NaturalResourceAssessment naturalMine =
            AssessNaturalResource(true, false, true, true);
        if (!constructedMine.structurallyRecognized ||
            !naturalMine.structurallyRecognized)
        {
            return Fail("a reviewed mining resource disappeared");
        }

        if (AssessNaturalResource(false, true, true, true)
                .structurallyRecognized ||
            AssessNaturalResource(true, false, false, true)
                .structurallyRecognized ||
            AssessNaturalResource(true, true, false, false)
                .structurallyRecognized)
        {
            return Fail("a structurally invalid resource was recognized");
        }

        std::vector<NaturalResourceTargetSnapshot> candidates;
        NaturalResourceTargetSnapshot far;
        far.id = "far";
        far.distance = 300.0;
        candidates.push_back(far);
        NaturalResourceTargetSnapshot nearest;
        nearest.id = "nearest";
        nearest.distance = 10.0;
        nearest.hasScreenPosition = true;
        nearest.screenX = 0.4;
        nearest.screenY = 0.6;
        candidates.push_back(nearest);
        NaturalResourceTargetSnapshot duplicateNearest = nearest;
        duplicateNearest.distance = 20.0;
        candidates.push_back(duplicateNearest);
        NaturalResourceTargetSnapshot middle;
        middle.id = "middle";
        middle.distance = 100.0;
        candidates.push_back(middle);

        const std::vector<NaturalResourceTargetSnapshot> selected =
            SelectNearestNaturalResourceTargets(candidates, 2);
        if (selected.size() != 2 ||
            selected[0].id != "nearest" ||
            selected[1].id != "middle")
        {
            return Fail(
                "world targets were not deduplicated and retained nearest-first");
        }
        const std::string serialized =
            KenshiAgentTelemetry::SerializeNaturalResourceTarget(selected[0]);
        if (serialized.find(
                "\"screen_position\":{\"x\":0.4,\"y\":0.6}") ==
            std::string::npos)
        {
            return Fail(
                "a current world-target screen position was not serialized");
        }

        if (serialized.find("\"machine\":null") == std::string::npos)
            return Fail("something that is not a machine claimed to be one");

        KenshiAgentTelemetry::MachineSnapshot deposit;
        deposit.present = true;
        deposit.function = "natural_mine";
        deposit.needsOperating = true;
        deposit.needsWorkNow = true;
        deposit.operatorCapacity = 3;
        deposit.currentOperatorsComplete = true;
        deposit.produces = true;
        deposit.productionState =
            KenshiAgentTelemetry::MACHINE_PRODUCTION_FULL;
        deposit.outputItem = "Raw Iron";
        deposit.outputQuantity = 5;
        deposit.outputCapacity = 5;
        deposit.outputFull = true;
        KenshiAgentTelemetry::MachineSnapshot::Input input;
        input.item = "Water";
        input.amount = 1.5;
        input.capacity = 4;
        deposit.inputs.push_back(input);
        std::ostringstream machineJson;
        KenshiAgentTelemetry::AppendMachine(machineJson, deposit);
        if (machineJson.str() !=
            "\"machine\":{\"function\":\"natural_mine\","
            "\"needs_operating\":true,\"needs_work_now\":false,"
            "\"operator_capacity\":3,\"current_operator_ids\":[],"
            "\"current_operators_complete\":true,\"power_wanted\":0,"
            "\"power_on\":false,\"has_power\":false,"
            "\"production\":{\"state\":\"full\","
            "\"output_item\":\"Raw Iron\",\"output_quantity\":5,"
            "\"output_capacity\":5,\"output_full\":true,"
            "\"output_empty\":false,\"inputs_empty\":false,\"inputs\":[{\"item\":\"Water\","
            "\"amount\":1.5,\"capacity\":4}]}}")
        {
            return Fail("a full ore deposit was not reported as Kenshi has it");
        }

        using KenshiAgentTelemetry::MachineIdleReason;
        std::vector<std::string> sent;
        sent.push_back("ruka");
        sent.push_back("zill");
        // `deposit` is full and has an input loaded.
        if (std::string(MachineIdleReason(true, deposit, sent)) !=
            "machine_output_full")
        {
            return Fail("a full machine was not blamed for idle workers");
        }
        if (!std::string(MachineIdleReason(false, deposit, sent)).empty())
        {
            return Fail(
                "a failed order to empty a full machine was told to empty it");
        }
        KenshiAgentTelemetry::MachineSnapshot idle = deposit;
        idle.outputFull = false;
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine just emptied was still called full");
        idle.productionState = KenshiAgentTelemetry::MACHINE_PRODUCTION_NORMAL;
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine with work to do was blamed for a stall");
        idle.productionState =
            KenshiAgentTelemetry::MACHINE_PRODUCTION_IMPOSSIBLE;
        if (std::string(MachineIdleReason(true, idle, sent)) !=
            "machine_cannot_produce")
        {
            return Fail("a machine that cannot produce was not reported");
        }
        // Kenshi's recorded state lags behind the inputs in both directions.
        idle.productionState = KenshiAgentTelemetry::MACHINE_PRODUCTION_STARVED;
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine just supplied was still called starved");
        idle.productionState = KenshiAgentTelemetry::MACHINE_PRODUCTION_NORMAL;
        idle.inputs[0].amount = 0.0;
        idle.inputsEmpty = true;
        if (std::string(MachineIdleReason(true, idle, sent)) !=
            "machine_inputs_empty")
        {
            return Fail("a machine out of an input was not reported");
        }
        std::ostringstream emptyJson;
        KenshiAgentTelemetry::AppendMachine(emptyJson, idle);
        if (emptyJson.str().find("\"inputs_empty\":true") == std::string::npos)
            return Fail("a missing input was not reported as Kenshi has it");
        idle.inputs.clear();
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine that takes no inputs was called starved");

        idle.operatorCapacity = 2;
        idle.currentOperatorIds.push_back("carp");
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine with a place left was called taken");
        idle.currentOperatorIds.push_back("fence");
        if (std::string(MachineIdleReason(true, idle, sent)) !=
            "machine_in_use")
        {
            return Fail("a machine other people had taken was not reported");
        }
        if (!std::string(MachineIdleReason(false, idle, sent)).empty())
            return Fail("an order to empty a machine was refused a place at it");
        idle.currentOperatorsComplete = false;
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine was called taken by people nobody could name");
        idle.currentOperatorsComplete = true;
        idle.currentOperatorIds[1] = "zill";
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("a machine was called taken by the people sent to it");
        // Kenshi counts no output for a research bench, and it can be taken too.
        idle.currentOperatorIds[1] = "fence";
        idle.produces = false;
        if (std::string(MachineIdleReason(true, idle, sent)) !=
            "machine_in_use")
        {
            return Fail("a taken machine that makes nothing was not reported");
        }
        idle.operatorCapacity = 0;
        if (!std::string(MachineIdleReason(true, idle, sent)).empty())
            return Fail("something nobody can operate was called taken");
        idle.produces = true;

        using KenshiAgentTelemetry::StoppedOrderReason;
        KenshiAgentTelemetry::StoppedPeople people;
        if (std::string(StoppedOrderReason("machine_in_use", people)) !=
            "movement_stalled")
        {
            return Fail("somebody stuck on the way was told the machine is taken");
        }
        people.someoneArrived = true;
        if (std::string(StoppedOrderReason("machine_output_full", people)) !=
            "machine_output_full")
        {
            return Fail("somebody at a full machine was called stuck");
        }
        if (std::string(StoppedOrderReason("", people)) != "movement_stalled")
            return Fail("a stop with no known reason was given one");
        people.someoneArrived = false;
        people.someoneWaits = true;
        if (std::string(StoppedOrderReason("machine_in_use", people)) !=
            "machine_in_use")
        {
            return Fail("somebody waiting far away for a place was called stuck");
        }
        if (std::string(StoppedOrderReason("", people)) != "movement_stalled")
            return Fail("one who waits hid another who is stuck");
        people.everybodyIdle = true;
        if (std::string(StoppedOrderReason("", people)) != "order_waiting")
            return Fail("an order Kenshi still holds was called stuck");
        people.someoneWaits = false;
        people.nobodyHoldsAnOrder = true;
        if (std::string(StoppedOrderReason("", people)) !=
            "order_not_retained")
        {
            return Fail("an order Kenshi let go was not reported");
        }

        idle.powerWanted = std::numeric_limits<double>::quiet_NaN();
        std::ostringstream oddJson;
        KenshiAgentTelemetry::AppendMachine(oddJson, idle);
        if (oddJson.str().find("\"power_wanted\":0,") == std::string::npos)
            return Fail("a number JSON cannot hold reached the snapshot");

        if (!KenshiAgentTelemetry::IsWorldTargetScanAtCapacity(128, 128) ||
            KenshiAgentTelemetry::IsWorldTargetScanAtCapacity(127, 128))
        {
            return Fail("world-target scan capacity was reported incorrectly");
        }
        return 0;
    }

    int TestStableCharacterIdentityAcrossContainerChanges()
    {
        const std::string loaded =
            KenshiAgentTelemetry::FormatStableCharacterIdentity(
                0x51ULL,
                0x02ULL,
                1U,
                1U,
                0x4fed2800U,
                1U,
                0x873b1f00U);
        const std::string active =
            KenshiAgentTelemetry::FormatStableCharacterIdentity(
                0x51ULL,
                0x02ULL,
                1U,
                0x14U,
                0x2a7bfc40U,
                1U,
                0x873b1f00U);
        if (loaded != active)
        {
            return Fail(
                "character identity changed when only its handle container changed");
        }

        const std::string firstObject =
            KenshiAgentTelemetry::FormatStableHandleIdentity(
                0x51ULL,
                0x02ULL,
                1U,
                1U,
                0x4fed2800U,
                1U,
                0x873b1f00U);
        const std::string secondObject =
            KenshiAgentTelemetry::FormatStableHandleIdentity(
                0x51ULL,
                0x02ULL,
                1U,
                0x14U,
                0x2a7bfc40U,
                1U,
                0x873b1f00U);
        if (firstObject == secondObject)
        {
            return Fail(
                "ordinary handle identity lost its container generation fence");
        }
        return 0;
    }

    int TestStableCharacterIdentityRegistryAcrossPlatoonMove()
    {
        KenshiAgentTelemetry::StableCharacterIdentityRegistry registry;
        const std::string before = registry.Resolve(
            0x12345000ULL,
            17,
            "entity-before-platoon-move");
        const std::string after = registry.Resolve(
            0x12345000ULL,
            17,
            "entity-after-platoon-move");
        if (before != after)
            return Fail("player identity changed while the live Character object remained valid");

        const std::string reused = registry.Resolve(
            0x12345000ULL,
            18,
            "entity-pointer-reused");
        if (reused != "entity-pointer-reused")
            return Fail("a reused Character address inherited the prior object's identity");

        registry.Clear();
        const std::string nextSession = registry.Resolve(
            0x12345000ULL,
            18,
            "entity-next-session");
        if (nextSession != "entity-next-session")
            return Fail("player identity registry survived an explicit session reset");
        return 0;
    }
}

int main(int argc, char** argv)
{
    if (argc != 5)
    {
        return Fail(
            "expected native-command, research, Protocol 2.0, and current telemetry fixture directories");
    }
    const int topologyResult = TestPlayerTopologyFixture(argv[4]);
    if (topologyResult != 0)
        return topologyResult;
    const int protocol2Result = TestProtocol2WorldModelFixtures(argv[3]);
    if (protocol2Result != 0)
        return protocol2Result;
    const int researchResult = TestResearchEvidence(argv[2]);
    if (researchResult != 0)
        return researchResult;
    const int capabilityResult = TestGameplayCapabilities();
    if (capabilityResult != 0)
        return capabilityResult;
    const int inventoryScreenResult = TestInventoryScreenSemantics();
    if (inventoryScreenResult != 0)
        return inventoryScreenResult;
    const int requestWatchResult = TestRequestsAreNeverTakenForLeftovers();
    if (requestWatchResult != 0)
        return requestWatchResult;
    const int gatheringResult =
        TestGoodsAreGatheredFromEverySlotThatHoldsThem();
    if (gatheringResult != 0)
        return gatheringResult;
    const int asShownResult = TestAnOrderIsCarriedOutAsShownOrNotAtAll();
    if (asShownResult != 0)
        return asShownResult;
    const int paymentResult = TestOnlyAPersonWhoTradesForMoneyIsPaid();
    if (paymentResult != 0)
        return paymentResult;
    const int itemTransferResult = TestItemsAreConservedByTransfers();
    if (itemTransferResult != 0)
        return itemTransferResult;
    const int protectionResult = TestWhoTheLawProtects();
    if (protectionResult != 0)
        return protectionResult;
    const int takingResult = TestWhatCountsAsTaking();
    if (takingResult != 0)
        return takingResult;
    const int noticedResult = TestNobodyIsRobbedOrCheatedUnnoticed();
    if (noticedResult != 0)
        return noticedResult;
    const int handedBackResult = TestStolenGoodsCanBeHandedBack();
    if (handedBackResult != 0)
        return handedBackResult;
    const int lawTelemetryResult = TestLawTelemetry(argv[4]);
    if (lawTelemetryResult != 0)
        return lawTelemetryResult;
    const int riskResult = TestWhatTakingAndSellingRisk();
    if (riskResult != 0)
        return riskResult;
    const int woundFactsResult = TestWoundFacts();
    if (woundFactsResult != 0)
        return woundFactsResult;
    const int orderRefusalsResult = TestOrderRefusals();
    if (orderRefusalsResult != 0)
        return orderRefusalsResult;
    const int runtimeContextMenuResult = TestRuntimeContextMenuSemantics();
    if (runtimeContextMenuResult != 0)
        return runtimeContextMenuResult;
    const int resourceProductionResult = TestResourceProductionSemantics();
    if (resourceProductionResult != 0)
        return resourceProductionResult;
    const int revisionWindowResult =
        TestNativeCommandRevisionTransportWindow();
    if (revisionWindowResult != 0)
        return revisionWindowResult;
    const int timingResult = TestNativeMovementPauseTiming();
    if (timingResult != 0)
        return timingResult;
    const int completionResult = TestNativeDirectionCompletion();
    if (completionResult != 0)
        return completionResult;
    const int groupCompletionResult = TestNativeGroupCharacterCompletion();
    if (groupCompletionResult != 0)
        return groupCompletionResult;
    const int groupArrivalResult = TestNativeGroupArrival();
    if (groupArrivalResult != 0)
        return groupArrivalResult;
    const int walkOnResult = TestNativeWalkOnAfterDroppedOrder();
    if (walkOnResult != 0)
        return walkOnResult;
    const int onePersonTalksResult = TestNativeOnePersonTalks();
    if (onePersonTalksResult != 0)
        return onePersonTalksResult;
    const int partiesSentToTalkResult = TestNativePartiesSentToTalk();
    if (partiesSentToTalkResult != 0)
        return partiesSentToTalkResult;
    const int alreadyCarriedOutResult = TestNativeOrderAlreadyCarriedOut();
    if (alreadyCarriedOutResult != 0)
        return alreadyCarriedOutResult;
    const int throughDoorResult = TestNativeOrderThroughDoor();
    if (throughDoorResult != 0)
        return throughDoorResult;
    const int placeVisitResult = TestNativePlaceVisit();
    if (placeVisitResult != 0)
        return placeVisitResult;
    const int mapTravelResult = TestNativeMapTravelEntry();
    if (mapTravelResult != 0)
        return mapTravelResult;
    const int stallResult = TestNativeMovementStallTiming();
    if (stallResult != 0)
        return stallResult;
    const int outdoorResult = TestNativeOutdoorConfirmation();
    if (outdoorResult != 0)
        return outdoorResult;
    const int indoorMembershipResult = TestResolvedIndoorMembership();
    if (indoorMembershipResult != 0)
        return indoorMembershipResult;
    const int exitDestinationResult = TestNativeExitDestinationCompletion();
    if (exitDestinationResult != 0)
        return exitDestinationResult;
    const int cameraFollowResult = TestNativeCameraFollowPolicy();
    if (cameraFollowResult != 0)
        return cameraFollowResult;
    const int trailingCameraResult = TestTrailingCameraPose();
    if (trailingCameraResult != 0)
        return trailingCameraResult;
    const int naturalResourceResult = TestNaturalResourceAssessment();
    if (naturalResourceResult != 0)
        return naturalResourceResult;
    const int stableCharacterResult =
        TestStableCharacterIdentityAcrossContainerChanges();
    if (stableCharacterResult != 0)
        return stableCharacterResult;
    const int stableCharacterRegistryResult =
        TestStableCharacterIdentityRegistryAcrossPlatoonMove();
    if (stableCharacterRegistryResult != 0)
        return stableCharacterRegistryResult;

    const std::string fixtureDirectory = argv[1];
    const std::string separator =
        (!fixtureDirectory.empty() &&
         (fixtureDirectory[fixtureDirectory.size() - 1] == '\\' ||
          fixtureDirectory[fixtureDirectory.size() - 1] == '/'))
            ? ""
            : "\\";
    const std::string prefix = fixtureDirectory + separator;

    KenshiAgentTelemetry::NativeCommandRequest direction;
    std::string rejectionReason;
    const std::string directionPayload =
        ReadFile(prefix + "valid_direction_request.json");
    if (directionPayload.empty())
        return Fail("could not read valid_direction_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            directionPayload,
            direction,
            rejectionReason))
    {
        return Fail(
            "valid targetless direction was rejected as " + rejectionReason);
    }
    if (direction.command != "move_in_direction" ||
        !direction.targetId.empty() ||
        !EqualDouble(direction.bearingDegrees, 90.0) ||
        !EqualDouble(direction.distanceUnits, 250.0))
    {
        return Fail("valid direction did not retain its targetless vector");
    }

    KenshiAgentTelemetry::NativeCommandRequest targeted;
    const std::string targetedPayload =
        ReadFile(prefix + "valid_targeted_request.json");
    if (targetedPayload.empty())
        return Fail("could not read valid_targeted_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            targetedPayload,
            targeted,
            rejectionReason))
    {
        return Fail("valid targeted request was rejected as " + rejectionReason);
    }
    if (targeted.command != "move_to_character" ||
        targeted.selectedCharacterIds.size() != 2 ||
        targeted.selectedCharacterIds[0] != "entity-selected" ||
        targeted.selectedCharacterIds[1] != "entity-companion" ||
        targeted.targetId != "entity-destination" ||
        targeted.bearingDegrees != 0.0 ||
        targeted.distanceUnits != 0.0)
    {
        return Fail("targeted request did not retain its exact identity");
    }

    KenshiAgentTelemetry::NativeCommandRequest mapTravel;
    const std::string mapTravelPayload =
        ReadFile(prefix + "valid_map_travel_request.json");
    if (mapTravelPayload.empty())
        return Fail("could not read valid_map_travel_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            mapTravelPayload,
            mapTravel,
            rejectionReason))
    {
        return Fail(
            "valid map-travel request was rejected as " + rejectionReason);
    }
    if (mapTravel.command != "travel_to_map_destination" ||
        mapTravel.selectedCharacterIds.size() != 2 ||
        mapTravel.selectedCharacterIds[0] != "entity-selected" ||
        mapTravel.selectedCharacterIds[1] != "entity-companion" ||
        mapTravel.targetId != "entity-known-town" ||
        mapTravel.bearingDegrees != 0.0 ||
        mapTravel.distanceUnits != 0.0)
    {
        return Fail("map travel did not retain its exact known destination");
    }

    KenshiAgentTelemetry::NativeCommandRequest placeVisit;
    const std::string placeVisitPayload =
        ReadFile(prefix + "valid_go_to_place_request.json");
    if (placeVisitPayload.empty())
        return Fail("could not read valid_go_to_place_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            placeVisitPayload,
            placeVisit,
            rejectionReason))
    {
        return Fail(
            "valid place request was rejected as " + rejectionReason);
    }
    if (placeVisit.command != "go_to_place" ||
        placeVisit.selectedCharacterIds.size() != 2 ||
        placeVisit.targetId != "entity-bar")
    {
        return Fail("a place request did not keep its building");
    }

    KenshiAgentTelemetry::NativeCommandRequest squadRegroup;
    const std::string squadRegroupPayload =
        ReadFile(prefix + "valid_squad_regroup_request.json");
    if (squadRegroupPayload.empty())
        return Fail("could not read valid_squad_regroup_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            squadRegroupPayload,
            squadRegroup,
            rejectionReason))
    {
        return Fail(
            "valid squad-regroup request was rejected as " + rejectionReason);
    }
    if (squadRegroup.command != "regroup_with_squad_member" ||
        squadRegroup.selectedCharacterId != "entity-bark" ||
        squadRegroup.targetId != "entity-plant" ||
        squadRegroup.bearingDegrees != 0.0 ||
        squadRegroup.distanceUnits != 0.0)
    {
        return Fail("squad regroup did not retain its exact actor and target");
    }

    KenshiAgentTelemetry::NativeCommandRequest squadSelection;
    const std::string squadSelectionPayload =
        ReadFile(prefix + "valid_squad_selection_request.json");
    if (squadSelectionPayload.empty())
        return Fail("could not read valid_squad_selection_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            squadSelectionPayload,
            squadSelection,
            rejectionReason))
    {
        return Fail(
            "valid squad-selection request was rejected as " + rejectionReason);
    }
    if (squadSelection.command != "select_squad_member" ||
        squadSelection.selectedCharacterIds.size() != 2 ||
        squadSelection.selectedCharacterIds[0] != "entity-bark" ||
        squadSelection.selectedCharacterIds[1] != "entity-plant" ||
        squadSelection.targetId != "entity-plant" ||
        squadSelection.bearingDegrees != 0.0 ||
        squadSelection.distanceUnits != 0.0)
    {
        return Fail("squad selection did not retain its basis and exact target");
    }

    KenshiAgentTelemetry::NativeCommandRequest approach;
    const std::string approachPayload =
        ReadFile(prefix + "valid_approach_request.json");
    if (approachPayload.empty())
        return Fail("could not read valid_approach_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            approachPayload,
            approach,
            rejectionReason))
    {
        return Fail("valid approach request was rejected as " + rejectionReason);
    }
    if (approach.command != "approach_confirmed_vendor" ||
        approach.targetId != "entity-dialogue-target" ||
        approach.bearingDegrees != 0.0 ||
        approach.distanceUnits != 0.0)
    {
        return Fail("approach request did not retain its exact target");
    }

    KenshiAgentTelemetry::NativeCommandRequest buildingExit;
    const std::string buildingExitPayload =
        ReadFile(prefix + "valid_exit_building_request.json");
    if (buildingExitPayload.empty())
        return Fail("could not read valid_exit_building_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            buildingExitPayload,
            buildingExit,
            rejectionReason))
    {
        return Fail(
            "valid building-exit request was rejected as " + rejectionReason);
    }
    if (buildingExit.command != "exit_current_building" ||
        !buildingExit.targetId.empty() ||
        buildingExit.bearingDegrees != 0.0 ||
        buildingExit.distanceUnits != 0.0)
    {
        return Fail("valid building exit did not remain parameterless");
    }

    // Interface cleanup is game-wide. It cannot depend on a selected
    // character, because a blocking interface may survive selection or roster
    // loss and still needs a planner-reachable exit.
    KenshiAgentTelemetry::NativeCommandRequest interfaceClose;
    const std::string interfaceClosePayload =
        ReadFile(prefix + "valid_close_active_interface_request.json");
    if (interfaceClosePayload.empty())
        return Fail("could not read valid_close_active_interface_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            interfaceClosePayload,
            interfaceClose,
            rejectionReason))
    {
        return Fail(
            "valid empty-selection interface close was rejected as " +
            rejectionReason);
    }
    if (interfaceClose.command != "close_active_interface" ||
        !interfaceClose.selectedCharacterIds.empty() ||
        !interfaceClose.targetId.empty())
    {
        return Fail("interface close lost its game-wide recipient shape");
    }

    // Recruitment confirmation is global UI and must remain reachable during
    // the editor's intentionally empty-roster interval.
    KenshiAgentTelemetry::NativeCommandRequest characterEditorConfirm;
    const std::string characterEditorConfirmPayload =
        ReadFile(prefix + "valid_confirm_character_editor_request.json");
    if (characterEditorConfirmPayload.empty())
        return Fail("could not read valid_confirm_character_editor_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            characterEditorConfirmPayload,
            characterEditorConfirm,
            rejectionReason))
    {
        return Fail(
            "valid empty-selection character editor confirmation was rejected as " +
            rejectionReason);
    }
    if (characterEditorConfirm.command != "confirm_character_editor" ||
        !characterEditorConfirm.selectedCharacterIds.empty() ||
        !characterEditorConfirm.targetId.empty())
    {
        return Fail("character editor confirmation lost its global UI shape");
    }

    KenshiAgentTelemetry::NativeCommandRequest dialogueOption;
    const std::string dialogueOptionPayload =
        ReadFile(prefix + "valid_dialogue_option_request.json");
    if (dialogueOptionPayload.empty())
        return Fail("could not read valid_dialogue_option_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            dialogueOptionPayload,
            dialogueOption,
            rejectionReason))
    {
        return Fail(
            "valid dialogue-option request was rejected as " +
            rejectionReason);
    }
    if (dialogueOption.command != "select_dialogue_option" ||
        dialogueOption.targetId != "entity-mercenary-captain" ||
        dialogueOption.dialogueOptionIndex != 0 ||
        dialogueOption.dialogueOptionText !=
            "1. I'm looking to hire some bodyguards")
    {
        return Fail("dialogue option lost its exact target, index, or caption");
    }

    // Startup has no selected recipient. Continue is targetless; exact load
    // and new-game requests retain identities from SaveManager's own address
    // spaces rather than smuggling labels through targetId.
    KenshiAgentTelemetry::NativeCommandRequest continueGame;
    const std::string continuePayload =
        ReadFile(prefix + "valid_continue_game_request.json");
    if (continuePayload.empty() ||
        !KenshiAgentTelemetry::ParseNativeCommandRequest(
            continuePayload,
            continueGame,
            rejectionReason))
    {
        return Fail(
            "valid native Continue request was rejected as " + rejectionReason);
    }
    if (continueGame.command != "continue_game" ||
        !continueGame.selectedCharacterIds.empty() ||
        !continueGame.saveName.empty() ||
        !continueGame.gameStartId.empty())
    {
        return Fail("native Continue gained a synthetic startup address");
    }

    KenshiAgentTelemetry::NativeCommandRequest loadGame;
    const std::string loadPayload =
        ReadFile(prefix + "valid_load_game_request.json");
    if (loadPayload.empty() ||
        !KenshiAgentTelemetry::ParseNativeCommandRequest(
            loadPayload,
            loadGame,
            rejectionReason))
    {
        return Fail(
            "valid exact native load request was rejected as " + rejectionReason);
    }
    if (loadGame.command != "load_game" ||
        loadGame.saveName != "KenshiAgentScenario" ||
        !loadGame.gameStartId.empty())
    {
        return Fail("native load lost its exact save identity");
    }

    KenshiAgentTelemetry::NativeCommandRequest newGame;
    const std::string newGamePayload =
        ReadFile(prefix + "valid_new_game_request.json");
    if (newGamePayload.empty() ||
        !KenshiAgentTelemetry::ParseNativeCommandRequest(
            newGamePayload,
            newGame,
            rejectionReason))
    {
        return Fail(
            "valid exact native new-game request was rejected as " +
            rejectionReason);
    }
    if (newGame.command != "new_game" ||
        !newGame.saveName.empty() ||
        newGame.gameStartId != "kae-03-broke-pair")
    {
        return Fail("native new game lost its exact Game Start identity");
    }

    KenshiAgentTelemetry::NativeCommandRequest contextAction;
    const std::string contextActionPayload =
        ReadFile(prefix + "valid_context_action_request.json");
    if (contextActionPayload.empty())
        return Fail("could not read valid_context_action_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            contextActionPayload,
            contextAction,
            rejectionReason))
    {
        return Fail(
            "valid context-action request was rejected as " + rejectionReason);
    }
    if (contextAction.command != "perform_context_action" ||
        contextAction.contextAction != "operate" ||
        contextAction.targetId != "entity-natural-resource" ||
        contextAction.bearingDegrees != 0.0 ||
        contextAction.distanceUnits != 0.0)
    {
        return Fail("valid context action did not retain its exact target");
    }

    KenshiAgentTelemetry::NativeCommandRequest firstAid;
    const std::string firstAidPayload =
        ReadFile(prefix + "valid_first_aid_context_action_request.json");
    if (firstAidPayload.empty())
        return Fail("could not read valid_first_aid_context_action_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            firstAidPayload,
            firstAid,
            rejectionReason))
    {
        return Fail(
            "valid first-aid request was rejected as " + rejectionReason);
    }
    if (firstAid.command != "perform_context_action" ||
        firstAid.contextAction != "first_aid" ||
        firstAid.targetId != "entity-injured-squadmate")
    {
        return Fail("first-aid context action lost its exact semantic target");
    }

    // Body shift names its recipient in target_id. The empty selection is the
    // total-loss shape and must cross the native parser, not merely Python's
    // model, or the recovery command is unreachable when it matters.
    KenshiAgentTelemetry::NativeCommandRequest bodyShift;
    const std::string bodyShiftPayload =
        ReadFile(prefix + "valid_body_shift_request.json");
    if (bodyShiftPayload.empty())
        return Fail("could not read valid_body_shift_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            bodyShiftPayload,
            bodyShift,
            rejectionReason))
    {
        return Fail(
            "valid empty-selection body shift was rejected as " +
            rejectionReason);
    }
    if (bodyShift.command != "shift_into_body" ||
        !bodyShift.selectedCharacterIds.empty() ||
        bodyShift.targetId != "entity-body-to-enter")
    {
        return Fail("body shift lost its target-owned recipient shape");
    }

    KenshiAgentTelemetry::NativeCommandRequest resourceProduction;
    const std::string resourceProductionPayload =
        ReadFile(prefix + "valid_resource_production_request.json");
    if (resourceProductionPayload.empty())
        return Fail("could not read valid_resource_production_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            resourceProductionPayload,
            resourceProduction,
            rejectionReason))
    {
        return Fail(
            "valid resource-production request was rejected as " +
            rejectionReason);
    }
    if (resourceProduction.command != "produce_resource_output" ||
        resourceProduction.targetId != "entity-natural-resource" ||
        resourceProduction.minimumOutputQuantity != 5)
    {
        return Fail(
            "valid resource production did not retain its exact target");
    }

    // Parsed here because the Python fixture test parses it too, and only one
    // of those two was catching a rule stated in both languages. A trade window
    // carries Kenshi's own window type in the action field; the parser rejected
    // it as malformed for three live runs while Python happily produced it.
    KenshiAgentTelemetry::NativeCommandRequest tradeWindow;
    const std::string tradeWindowPayload =
        ReadFile(prefix + "valid_open_trade_window_request.json");
    if (tradeWindowPayload.empty())
        return Fail("could not read valid_open_trade_window_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            tradeWindowPayload,
            tradeWindow,
            rejectionReason))
    {
        return Fail(
            "valid trade-window request was rejected as " + rejectionReason);
    }
    if (tradeWindow.command != "open_trade_window" ||
        tradeWindow.destinationId.empty() ||
        tradeWindow.contextAction != "auto")
    {
        return Fail("valid trade window did not retain both parties and its type");
    }

    // Time control, parsed here for the same reason: the rule lives in this
    // parser and in Python's projection, and a command added to one and not the
    // other is how a well-formed request came back `malformed_request` three
    // live runs running.
    KenshiAgentTelemetry::NativeCommandRequest pauseRequest;
    const std::string pausePayload =
        ReadFile(prefix + "valid_pause_request.json");
    if (pausePayload.empty())
        return Fail("could not read valid_pause_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            pausePayload,
            pauseRequest,
            rejectionReason))
    {
        return Fail("valid pause request was rejected as " + rejectionReason);
    }
    if (pauseRequest.command != "pause" ||
        !pauseRequest.pauseRequested ||
        pauseRequest.speedMultiplier != 0.0)
    {
        return Fail("valid pause did not retain its requested state");
    }

    KenshiAgentTelemetry::NativeCommandRequest speedRequest;
    const std::string speedPayload =
        ReadFile(prefix + "valid_set_speed_request.json");
    if (speedPayload.empty())
        return Fail("could not read valid_set_speed_request.json");
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            speedPayload,
            speedRequest,
            rejectionReason))
    {
        return Fail("valid set_speed request was rejected as " + rejectionReason);
    }
    if (speedRequest.command != "set_speed" ||
        speedRequest.speedMultiplier != 3.0)
    {
        return Fail("valid set_speed did not retain its multiplier");
    }

    // A speed with no multiplier names no rate, and a pause carrying one is
    // saying two things at once. Both are malformed rather than defaulted,
    // because a defaulted rate is a guess about what the planner meant.
    KenshiAgentTelemetry::NativeCommandRequest degenerate;
    std::string speedWithoutRate = speedPayload;
    const size_t ratePosition = speedWithoutRate.find("\"speed_multiplier\": 3.0");
    if (ratePosition == std::string::npos)
        return Fail("set_speed fixture no longer carries a readable multiplier");
    speedWithoutRate.replace(
        ratePosition,
        std::string("\"speed_multiplier\": 3.0").size(),
        "\"speed_multiplier\": 0.0");
    if (KenshiAgentTelemetry::ParseNativeCommandRequest(
            speedWithoutRate,
            degenerate,
            rejectionReason))
    {
        return Fail("set_speed without a multiplier was accepted");
    }

    const std::string naturalResourcePayload =
        ReadFile(prefix + "valid_natural_resource.json");
    if (naturalResourcePayload.empty())
    {
        return Fail(
            "could not read valid_natural_resource.json");
    }
    KenshiAgentTelemetry::NaturalResourceTargetSnapshot naturalResource;
    naturalResource.id = "entity-natural-resource";
    naturalResource.name = "Copper Resource";
    naturalResource.positionX = 10.0;
    naturalResource.positionY = 0.0;
    naturalResource.positionZ = 20.0;
    naturalResource.distance = 30.0;
    naturalResource.miningResourceLevel = 0.8;
    naturalResource.operatorCapacityKnown = true;
    naturalResource.operatorCapacity = 2;
    naturalResource.currentOperatorsComplete = true;
    naturalResource.currentOperatorIds.push_back("character-paste");
    naturalResource.outputInventoryComplete = true;
    KenshiAgentTelemetry::NaturalResourceTargetSnapshot::OutputItem outputItem;
    outputItem.name = "Raw Copper";
    outputItem.quantity = 1;
    outputItem.itemType = 23;
    naturalResource.outputInventory.push_back(outputItem);
    // As the live mod sends it: every ore deposit is a machine.
    naturalResource.machine.present = true;
    naturalResource.machine.function = "natural_mine";
    naturalResource.machine.needsOperating = true;
    naturalResource.machine.needsWorkNow = true;
    naturalResource.machine.operatorCapacity = 2;
    naturalResource.machine.currentOperatorsComplete = true;
    naturalResource.machine.currentOperatorIds.push_back("character-paste");
    naturalResource.machine.produces = true;
    naturalResource.machine.productionState =
        KenshiAgentTelemetry::MACHINE_PRODUCTION_NORMAL;
    naturalResource.machine.outputItem = "Raw Copper";
    naturalResource.machine.outputQuantity = 1;
    naturalResource.machine.outputCapacity = 5;
    const std::string naturalResourceSerialized =
        KenshiAgentTelemetry::SerializeNaturalResourceTarget(
            naturalResource);
    std::string naturalResourceExpected = naturalResourcePayload;
    while (!naturalResourceExpected.empty() &&
           (naturalResourceExpected[naturalResourceExpected.size() - 1] == '\r' ||
            naturalResourceExpected[naturalResourceExpected.size() - 1] == '\n'))
    {
        naturalResourceExpected.erase(naturalResourceExpected.size() - 1);
    }
    if (naturalResourceSerialized != naturalResourceExpected)
    {
        return Fail(
            "serialized natural resource diverged from fixture");
    }

    // An unprobed target must be distinguishable from one that affords
    // nothing, so the probed flag travels beside the list rather than the
    // reader inferring emptiness.
    const std::string probedResourcePayload =
        ReadFile(prefix + "valid_probed_natural_resource.json");
    if (probedResourcePayload.empty())
    {
        return Fail(
            "could not read valid_probed_natural_resource.json");
    }
    KenshiAgentTelemetry::NaturalResourceTargetSnapshot probedResource =
        naturalResource;
    probedResource.advertisedTasksProbed = true;
    probedResource.owner.somebodys = true;
    probedResource.owner.faction = "Shek Kingdom";
    probedResource.owner.isProtected = true;
    probedResource.advertisedTasks.push_back(
        KenshiAgentTelemetry::AdvertisedTask(
            26,
            "LOOT_TARGET",
            KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
    probedResource.advertisedTasks.push_back(
        KenshiAgentTelemetry::AdvertisedTask(
            87,
            "OPERATE_MACHINERY",
            KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
    const std::string probedResourceSerialized =
        KenshiAgentTelemetry::SerializeNaturalResourceTarget(probedResource);
    std::string probedResourceExpected = probedResourcePayload;
    while (!probedResourceExpected.empty() &&
           (probedResourceExpected[probedResourceExpected.size() - 1] == '\r' ||
            probedResourceExpected[probedResourceExpected.size() - 1] == '\n'))
    {
        probedResourceExpected.erase(probedResourceExpected.size() - 1);
    }
    if (probedResourceSerialized != probedResourceExpected)
    {
        return Fail(
            "serialized probed natural resource diverged from fixture");
    }

    // A menu should not duplicate one task value even if Kenshi returns it more
    // than once.
    {
        std::vector<KenshiAgentTelemetry::AdvertisedTask> merged;
        KenshiAgentTelemetry::MergeAdvertisedTask(
            merged,
            KenshiAgentTelemetry::AdvertisedTask(
                26,
                "LOOT_TARGET",
                KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
        KenshiAgentTelemetry::MergeAdvertisedTask(
            merged,
            KenshiAgentTelemetry::AdvertisedTask(
                26,
                "LOOT_TARGET",
                KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
        KenshiAgentTelemetry::MergeAdvertisedTask(
            merged,
            KenshiAgentTelemetry::AdvertisedTask(
                16,
                "ATTACK_ENEMIES",
                KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
        if (merged.size() != 2)
            return Fail("advertised task merge did not deduplicate by value");
        if (merged[0].value != 26 ||
            merged[0].source != KenshiAgentTelemetry::AdvertisedTaskSource::MENU)
        {
            return Fail("menu task provenance was not preserved");
        }
        if (merged[1].value != 16 ||
            merged[1].source != KenshiAgentTelemetry::AdvertisedTaskSource::MENU)
        {
            return Fail("second menu task was not preserved");
        }
    }

    if (!KenshiAgentTelemetry::IsWithinTargetProbeBudget(0, 16) ||
        !KenshiAgentTelemetry::IsWithinTargetProbeBudget(15, 16) ||
        KenshiAgentTelemetry::IsWithinTargetProbeBudget(16, 16) ||
        KenshiAgentTelemetry::IsWithinTargetProbeBudget(17, 16) ||
        KenshiAgentTelemetry::IsWithinTargetProbeBudget(0, 0))
    {
        return Fail("target probe budget did not bound probing exactly");
    }

    KenshiAgentTelemetry::NativeCommandRequest invalid;
    const std::string invalidPayload =
        ReadFile(prefix + "invalid_direction_target_request.json");
    if (invalidPayload.empty())
        return Fail("could not read invalid_direction_target_request.json");
    if (KenshiAgentTelemetry::ParseNativeCommandRequest(
            invalidPayload,
            invalid,
            rejectionReason))
    {
        return Fail("direction request carrying a target was accepted");
    }
    if (rejectionReason != "malformed_request")
        return Fail("invalid direction did not fail as malformed_request");

    // A transfer says how many, however many that is. Nothing else does.
    const struct { const char* file; const char* quantity; bool accepted; }
        quantities[] = {
            { "valid_transfer_item_request.json", "2", true },
            { "valid_transfer_item_request.json", "2000000", true },
            { "valid_transfer_item_request.json", "0", false },
            { "valid_transfer_item_request.json", "-1", false },
            { "valid_pause_request.json", "0", true },
            { "valid_pause_request.json", "1", false },
        };
    for (size_t index = 0; index < sizeof(quantities) / sizeof(quantities[0]); ++index)
    {
        std::string payload = ReadFile(prefix + quantities[index].file);
        const std::string key = "\"quantity\": ";
        const size_t start = payload.find(key);
        if (start == std::string::npos)
            return Fail(std::string("no quantity in ") + quantities[index].file);
        const size_t digits = start + key.size();
        payload.replace(
            digits,
            payload.find_first_not_of("-0123456789", digits) - digits,
            quantities[index].quantity);
        KenshiAgentTelemetry::NativeCommandRequest counted;
        if (KenshiAgentTelemetry::ParseNativeCommandRequest(
                payload, counted, rejectionReason) !=
            quantities[index].accepted)
        {
            return Fail(
                std::string("a quantity of ") + quantities[index].quantity +
                " in " + quantities[index].file + " was judged wrongly");
        }
    }

    const std::string acknowledgementPayload =
        ReadFile(prefix + "valid_direction_acknowledgement.json");
    if (acknowledgementPayload.empty())
        return Fail("could not read valid_direction_acknowledgement.json");
    std::istringstream expectedInput(acknowledgementPayload);
    boost::property_tree::ptree expected;
    boost::property_tree::read_json(expectedInput, expected);

    KenshiAgentTelemetry::NativeCommandAcknowledgement acknowledgement;
    acknowledgement.commandId =
        expected.get<std::string>("command_id");
    acknowledgement.command =
        expected.get<std::string>("command");
    acknowledgement.status =
        expected.get<std::string>("status");
    acknowledgement.reason =
        expected.get<std::string>("reason");
    acknowledgement.targetId =
        expected.get<std::string>("target_id");
    acknowledgement.contextAction =
        expected.get<std::string>("context_action");
    acknowledgement.bearingDegrees =
        expected.get<double>("bearing_degrees");
    acknowledgement.distanceUnits =
        expected.get<double>("distance_units");
    acknowledgement.minimumOutputQuantity =
        expected.get<unsigned int>("minimum_output_quantity");
    acknowledgement.selectedCharacterId =
        expected.get_child("selected_character_ids").begin()->second.data();
    acknowledgement.basedOnTelemetrySequence =
        expected.get<unsigned long long>("based_on_telemetry_sequence");
    acknowledgement.acknowledgedAtTelemetrySequence =
        expected.get<unsigned long long>(
            "acknowledged_at_telemetry_sequence");
    acknowledgement.hasAcceptedSequence = true;
    acknowledgement.acceptedAtTelemetrySequence =
        expected.get<unsigned long long>("accepted_at_telemetry_sequence");

    const std::string serialized =
        KenshiAgentTelemetry::SerializeNativeCommandAcknowledgement(
            acknowledgement);
    std::istringstream actualInput(serialized);
    boost::property_tree::ptree actual;
    boost::property_tree::read_json(actualInput, actual);
    if (actual.get<std::string>("command_id") !=
            expected.get<std::string>("command_id") ||
        actual.get<std::string>("command") !=
            expected.get<std::string>("command") ||
        actual.get<std::string>("target_id") != "" ||
        actual.get<std::string>("context_action") != "" ||
        !EqualDouble(actual.get<double>("bearing_degrees"), 90.0) ||
        !EqualDouble(actual.get<double>("distance_units"), 250.0) ||
        actual.get<unsigned int>("minimum_output_quantity") != 1 ||
        actual.get_child("selected_character_ids").begin()->second.data() !=
            "entity-selected" ||
        actual.get<unsigned long long>("accepted_at_telemetry_sequence") != 8)
    {
        return Fail(
            "serialized direction acknowledgement diverged from the fixture");
    }

    const std::string refusedPayload =
        ReadFile(prefix + "valid_refused_acknowledgement.json");
    if (refusedPayload.empty())
        return Fail("could not read valid_refused_acknowledgement.json");
    KenshiAgentTelemetry::NativeCommandAcknowledgement refused;
    refused.commandId = "cmd-0123456789abcdef0123456789abcdef";
    refused.command = "perform_character_order";
    refused.status = "rejected";
    refused.reason = "order_refused";
    refused.targetId = "entity-patient";
    refused.contextAction = "splint_order";
    refused.selectedCharacterIds.push_back("entity-ruka");
    refused.selectedCharacterIds.push_back("entity-beep");
    refused.refusals.resize(2);
    refused.refusals[0].characterId = "entity-ruka";
    refused.refusals[0].characterName = "Ruka";
    refused.refusals[0].line = "I don't have a splint kit.";
    refused.refusals[1].characterId = "entity-beep";
    refused.refusals[1].characterName = "Beep";
    refused.basedOnTelemetrySequence = 7;
    refused.acknowledgedAtTelemetrySequence = 8;
    refused.hasTerminalSequence = true;
    refused.terminalAtTelemetrySequence = 8;
    std::istringstream refusedExpectedInput(refusedPayload);
    std::istringstream refusedActualInput(
        KenshiAgentTelemetry::SerializeNativeCommandAcknowledgement(refused));
    boost::property_tree::ptree refusedExpected;
    boost::property_tree::ptree refusedActual;
    boost::property_tree::read_json(refusedExpectedInput, refusedExpected);
    boost::property_tree::read_json(refusedActualInput, refusedActual);
    if (refusedExpected != refusedActual)
        return Fail("a refused order was not serialized as the fixture has it");

    KenshiAgentTelemetry::NativeCommandAcknowledgement groupAcknowledgement;
    groupAcknowledgement.commandId =
        "cmd-fedcba9876543210fedcba9876543210";
    groupAcknowledgement.command = "travel_to_map_destination";
    groupAcknowledgement.status = "accepted";
    groupAcknowledgement.reason = "issued";
    groupAcknowledgement.targetId = "entity-known-town";
    groupAcknowledgement.selectedCharacterIds.push_back("entity-selected");
    groupAcknowledgement.selectedCharacterIds.push_back("entity-companion");
    groupAcknowledgement.basedOnTelemetrySequence = 20;
    groupAcknowledgement.acknowledgedAtTelemetrySequence = 21;
    groupAcknowledgement.hasAcceptedSequence = true;
    groupAcknowledgement.acceptedAtTelemetrySequence = 21;
    const std::string groupSerialized =
        KenshiAgentTelemetry::SerializeNativeCommandAcknowledgement(
            groupAcknowledgement);
    std::istringstream groupInput(groupSerialized);
    boost::property_tree::ptree groupActual;
    boost::property_tree::read_json(groupInput, groupActual);
    const boost::property_tree::ptree& groupSelected =
        groupActual.get_child("selected_character_ids");
    boost::property_tree::ptree::const_iterator groupSelectedIt =
        groupSelected.begin();
    if (groupSelected.size() != 2 ||
        groupSelectedIt->second.data() != "entity-selected")
    {
        return Fail(
            "serialized group acknowledgement lost its exact selection basis");
    }
    ++groupSelectedIt;
    if (groupSelectedIt->second.data() != "entity-companion")
        return Fail("serialized group acknowledgement reordered its selection basis");

    KenshiAgentTelemetry::NativeCommandAcknowledgement titleAcknowledgement;
    titleAcknowledgement.commandId =
        "cmd-bbbbbbbbbbbbbbbbbbbbbbbbbbbbb004";
    titleAcknowledgement.command = "load_game";
    titleAcknowledgement.status = "accepted";
    titleAcknowledgement.reason = "title_screen_action_issued";
    titleAcknowledgement.saveName = "KenshiAgentScenario";
    titleAcknowledgement.basedOnTelemetrySequence = 30;
    titleAcknowledgement.acknowledgedAtTelemetrySequence = 31;
    titleAcknowledgement.hasAcceptedSequence = true;
    titleAcknowledgement.acceptedAtTelemetrySequence = 31;
    const std::string titleSerialized =
        KenshiAgentTelemetry::SerializeNativeCommandAcknowledgement(
            titleAcknowledgement);
    std::istringstream titleInput(titleSerialized);
    boost::property_tree::ptree titleActual;
    boost::property_tree::read_json(titleInput, titleActual);
    if (!titleActual.get_child("selected_character_ids").empty() ||
        titleActual.get<std::string>("save_name") !=
            "KenshiAgentScenario" ||
        !titleActual.get<std::string>("game_start_id").empty())
    {
        return Fail(
            "serialized title acknowledgement invented a selected recipient");
    }

    const char* const singleTargetSquadCommands[] = {
        "add_squad_member_to_selection",
        "remove_squad_member_from_selection",
        "select_platoon",
        "split_character_to_new_platoon",
        "clear_character_jobs"
    };
    const char* const wireTailEmptyDest =
        "\"context_action\":\"\","
        "\"bearing_degrees\":0.0,"
        "\"distance_units\":0.0,"
        "\"minimum_output_quantity\":1,"
        "\"destination_id\":\"\","
        "\"section_name\":\"\","
        "\"save_name\":\"\","
        "\"game_start_id\":\"\","
        "\"slot_x\":0,"
        "\"slot_y\":0,"
        "\"dialogue_option_index\":-1,"
        "\"dialogue_option_text\":\"\","
        "\"paused\":false,"
        "\"speed_multiplier\":0.0,"
        "\"quantity\":0,"
        "\"item_name\":\"\","
        "\"unit_price\":0}";
    for (unsigned int idx = 0; idx < 5; ++idx)
    {
        std::ostringstream squadPayload;
        squadPayload << "{"
            << "\"schema_version\":\"1.6\","
            << "\"command_id\":\"cmd-ccccccccccccccccccccccccccccccc" << idx << "\","
            << "\"command\":\"" << singleTargetSquadCommands[idx] << "\","
            << "\"control_mode\":\"native_assisted\","
            << "\"identity_session_id\":\"session-test\","
            << "\"based_on_revision\":{"
            << "\"telemetry_sequence\":40,"
            << "\"capability_epoch\":1,"
            << "\"observed_at_monotonic\":12.5,"
            << "\"frame_sequence\":100},"
            << "\"selected_character_ids\":[\"entity-zill\",\"entity-slowline\"],"
            << "\"target_id\":\"entity-ruka\","
            << wireTailEmptyDest;
        KenshiAgentTelemetry::NativeCommandRequest parsedSquad;
        if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
                squadPayload.str(),
                parsedSquad,
                rejectionReason) ||
            parsedSquad.command != singleTargetSquadCommands[idx] ||
            parsedSquad.targetId != "entity-ruka")
        {
            return Fail(
                std::string("failed to parse valid ") +
                singleTargetSquadCommands[idx]);
        }
    }

    const std::string validAssignPayload =
        "{"
        "\"schema_version\":\"1.6\","
        "\"command_id\":\"cmd-ccccccccccccccccccccccccccccccc4\","
        "\"command\":\"assign_character_to_platoon\","
        "\"control_mode\":\"native_assisted\","
        "\"identity_session_id\":\"session-test\","
        "\"based_on_revision\":{"
        "\"telemetry_sequence\":40,"
        "\"capability_epoch\":1,"
        "\"observed_at_monotonic\":12.5,"
        "\"frame_sequence\":100},"
        "\"selected_character_ids\":[\"entity-zill\"],"
        "\"target_id\":\"entity-ruka\","
        "\"context_action\":\"\","
        "\"bearing_degrees\":0.0,"
        "\"distance_units\":0.0,"
        "\"minimum_output_quantity\":1,"
        "\"destination_id\":\"platoon-Nameless_0\","
        "\"section_name\":\"\","
        "\"save_name\":\"\","
        "\"game_start_id\":\"\","
        "\"slot_x\":0,"
        "\"slot_y\":0,"
        "\"dialogue_option_index\":-1,"
        "\"dialogue_option_text\":\"\","
        "\"paused\":false,"
        "\"speed_multiplier\":0.0,"
        "\"quantity\":0,"
        "\"item_name\":\"\","
        "\"unit_price\":0}";
    KenshiAgentTelemetry::NativeCommandRequest parsedAssign;
    if (!KenshiAgentTelemetry::ParseNativeCommandRequest(
            validAssignPayload,
            parsedAssign,
            rejectionReason) ||
        parsedAssign.destinationId != "platoon-Nameless_0")
    {
        return Fail("failed to parse valid assign_character_to_platoon");
    }

    const std::string missingDestAssignPayload =
        std::string("{") +
        "\"schema_version\":\"1.6\","
        "\"command_id\":\"cmd-ccccccccccccccccccccccccccccccc5\","
        "\"command\":\"assign_character_to_platoon\","
        "\"control_mode\":\"native_assisted\","
        "\"identity_session_id\":\"session-test\","
        "\"based_on_revision\":{"
        "\"telemetry_sequence\":40,"
        "\"capability_epoch\":1,"
        "\"observed_at_monotonic\":12.5,"
        "\"frame_sequence\":100},"
        "\"selected_character_ids\":[\"entity-zill\"],"
        "\"target_id\":\"entity-ruka\"," +
        wireTailEmptyDest;
    KenshiAgentTelemetry::NativeCommandRequest invalidAssign;
    if (KenshiAgentTelemetry::ParseNativeCommandRequest(
            missingDestAssignPayload,
            invalidAssign,
            rejectionReason) ||
        rejectionReason != "malformed_request")
    {
        return Fail(
            "assign_character_to_platoon without destination_id was accepted");
    }

    const char* const squadFixtureFiles[] = {
        "valid_add_squad_selection_request.json",
        "valid_remove_squad_selection_request.json",
        "valid_select_platoon_request.json",
        "valid_assign_platoon_request.json",
        "valid_split_platoon_request.json",
        "valid_clear_character_jobs_request.json",
        "valid_object_order_request.json"
    };
    const char* const squadFixtureCommands[] = {
        "add_squad_member_to_selection",
        "remove_squad_member_from_selection",
        "select_platoon",
        "assign_character_to_platoon",
        "split_character_to_new_platoon",
        "clear_character_jobs",
        "perform_object_order"
    };
    for (unsigned int fIdx = 0; fIdx < 7; ++fIdx)
    {
        const std::string fixturePayload =
            ReadFile(prefix + squadFixtureFiles[fIdx]);
        KenshiAgentTelemetry::NativeCommandRequest parsedFixture;
        if (fixturePayload.empty() ||
            !KenshiAgentTelemetry::ParseNativeCommandRequest(
                fixturePayload,
                parsedFixture,
                rejectionReason) ||
            parsedFixture.command != squadFixtureCommands[fIdx])
        {
            return Fail(
                std::string("failed to parse golden fixture ") +
                squadFixtureFiles[fIdx]);
        }
    }

    const std::string emptyActionObjectOrderPayload =
        std::string("{") +
        "\"schema_version\":\"1.6\","
        "\"command_id\":\"cmd-ccccccccccccccccccccccccccccccc6\","
        "\"command\":\"perform_object_order\","
        "\"control_mode\":\"native_assisted\","
        "\"identity_session_id\":\"session-test\","
        "\"based_on_revision\":{"
        "\"telemetry_sequence\":40,"
        "\"capability_epoch\":1,"
        "\"observed_at_monotonic\":12.5,"
        "\"frame_sequence\":100},"
        "\"selected_character_ids\":[\"entity-zill\"],"
        "\"target_id\":\"entity-bar-bed-01\"," +
        wireTailEmptyDest;
    KenshiAgentTelemetry::NativeCommandRequest invalidObjectOrder;
    if (KenshiAgentTelemetry::ParseNativeCommandRequest(
            emptyActionObjectOrderPayload,
            invalidObjectOrder,
            rejectionReason) ||
        rejectionReason != "malformed_request")
    {
        return Fail(
            "perform_object_order without context_action was accepted");
    }

    // A new command never waits for an order that is being carried out. Only a
    // survey holds others back, and never the clock it is waiting for.
    const char* const everyTrackedCommand[] = {
        "approach_confirmed_vendor",
        "move_to_character",
        "regroup_with_squad_member",
        "move_in_direction",
        "travel_to_map_destination",
        "go_to_place",
        "exit_current_building",
        "perform_context_action",
        "perform_character_order",
        "perform_object_order",
        "produce_resource_output",
        "open_trade_window",
        "select_dialogue_option",
        "confirm_character_editor",
        "survey_local_resources"
    };
    const unsigned int trackedCount =
        sizeof(everyTrackedCommand) / sizeof(everyTrackedCommand[0]);
    for (unsigned int tracked = 0; tracked < trackedCount; ++tracked)
    {
        const std::string trackedCommand = everyTrackedCommand[tracked];
        if (!KenshiAgentTelemetry::IsKnownNativeCommand(trackedCommand))
            return Fail("not a native command: " + trackedCommand);
        for (unsigned int next = 0; next < trackedCount; ++next)
        {
            const bool waits = KenshiAgentTelemetry::NativeCommandMustWaitFor(
                trackedCommand,
                everyTrackedCommand[next]);
            if (waits != (trackedCommand == "survey_local_resources"))
            {
                return Fail(
                    std::string(everyTrackedCommand[next]) +
                    (waits ? " waits for " : " does not wait for ") +
                    trackedCommand);
            }
        }
        if (KenshiAgentTelemetry::NativeCommandMustWaitFor(
                trackedCommand, "pause") ||
            KenshiAgentTelemetry::NativeCommandMustWaitFor(
                trackedCommand, "set_speed"))
        {
            return Fail("the clock waits for " + trackedCommand);
        }
    }

    std::cout
        << "Native protocol fixtures and semantics passed."
        << std::endl;
    return 0;
}
