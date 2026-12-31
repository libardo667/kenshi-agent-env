#include <Debug.h>
#include <core/Functions.h>
#include <kenshi/CharStats.h>
#include <kenshi/Character.h>
#include <kenshi/CharMovement.h>
#define CharacterMessage KenshiAgentAICharacterMessage
#include <kenshi/AI/AI.h>
#undef CharacterMessage
#include <kenshi/AI/AITaskSystem.h>
// The pinned KenshiLib headers declare taskPriority independently in
// AITaskSystem.h and Tasker.h, byte-identical in both. Rename the Tasker copy
// in this one translation unit, exactly as Platoon.h/Building.h's
// BuildingDesignation is handled below; the plugin passes neither across its
// boundary. Tasker is needed for the order and Job entries - key(), subject,
// and getDescription() all live on it.
#define taskPriority KenshiAgentTaskPriority
#define TP_JUST_ACTION KENSHI_AGENT_TP_JUST_ACTION
#define TP_FLUFF KENSHI_AGENT_TP_FLUFF
#define TP_NON_URGENT KENSHI_AGENT_TP_NON_URGENT
#define TP_URGENT KENSHI_AGENT_TP_URGENT
#define TP_OBEDIENCE KENSHI_AGENT_TP_OBEDIENCE
#define TP_MAX_SIZE KENSHI_AGENT_TP_MAX_SIZE
#include <kenshi/Tasker.h>
#undef taskPriority
#undef TP_JUST_ACTION
#undef TP_FLUFF
#undef TP_NON_URGENT
#undef TP_URGENT
#undef TP_OBEDIENCE
#undef TP_MAX_SIZE
#include <kenshi/Item.h>
#include <kenshi/Inventory.h>
#include <kenshi/MedicalSystem.h>
#include <kenshi/CameraClass.h>
#include <kenshi/Dialogue.h>
#include <kenshi/Faction.h>
#include <kenshi/GameData.h>
#include <kenshi/GameWorld.h>
#include <kenshi/ZoneManager.h>
#include <kenshi/Globals.h>
#include <kenshi/Platoon.h>
#include <kenshi/StateBroadcastData.h>
// The pinned KenshiLib headers declare BuildingDesignation independently in
// Platoon.h and Building.h. Rename the building-header copy in this one
// translation unit; both are ABI-identical enums and this plugin does not pass
// either type across its boundary.
#define BuildingDesignation KenshiAgentBuildingDesignation
#define BD_NONE KENSHI_AGENT_BD_NONE
#define BD_SHOP KENSHI_AGENT_BD_SHOP
#define BD_BARRACKS KENSHI_AGENT_BD_BARRACKS
#define BD_BAR KENSHI_AGENT_BD_BAR
#define BD_HOSPITAL KENSHI_AGENT_BD_HOSPITAL
#define BD_ARMOURY KENSHI_AGENT_BD_ARMOURY
#define BD_TREASURE KENSHI_AGENT_BD_TREASURE
#define BD_PRISON KENSHI_AGENT_BD_PRISON
#define BD_HQ KENSHI_AGENT_BD_HQ
#define BD_RESIDENTIAL KENSHI_AGENT_BD_RESIDENTIAL
#define BD_SLAVE_STORAGE KENSHI_AGENT_BD_SLAVE_STORAGE
#define BD_RESIDENTIAL_SMALL KENSHI_AGENT_BD_RESIDENTIAL_SMALL
#include <kenshi/Building/Building.h>
#undef BuildingDesignation
#undef BD_NONE
#undef BD_SHOP
#undef BD_BARRACKS
#undef BD_BAR
#undef BD_HOSPITAL
#undef BD_ARMOURY
#undef BD_TREASURE
#undef BD_PRISON
#undef BD_HQ
#undef BD_RESIDENTIAL
#undef BD_SLAVE_STORAGE
#undef BD_RESIDENTIAL_SMALL
#include <kenshi/Building/DoorStuff.h>
#include <kenshi/Building/ProductionBuilding.h>
#include <kenshi/SharedKing.h>
#include <kenshi/Town.h>
#include <kenshi/PlayerInterface.h>
#include <kenshi/RootObject.h>
#include <kenshi/SaveManager.h>
#include <kenshi/ShopTrader.h>
#include <kenshi/gui/DialogueWindow.h>
#include <kenshi/gui/CharacterEditWindow.h>
#include <kenshi/gui/ProspectingWindow.h>
#include <kenshi/gui/ForgottenGUI.h>
#include <kenshi/gui/InventoryGUI.h>
#include <kenshi/gui/ManagementScreen.h>
#include <kenshi/gui/TitleScreen.h>
#include <kenshi/gui/ToolTip.h>
#include <kenshi/util/UtilityT.h>
#include <mygui/MyGUI_Button.h>
#include <mygui/MyGUI_ImageBox.h>
#include <mygui/MyGUI_Window.h>
#include <mygui/MyGUI_Gui.h>
#include <mygui/MyGUI_TextBox.h>

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <Windows.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <exception>
#include <iomanip>
#include <algorithm>
#include <deque>
#include <locale>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include "AtomicJsonWriter.h"
#include "GameplayCapabilities.generated.h"
#include "ItemTypeVocabulary.generated.h"
#include "TaskTypeVocabulary.generated.h"
#include "InventoryScreenSemantics.h"
#include "InventoryTransferSemantics.h"
#include "LawSemantics.h"
#include "NativeCommandProtocol.h"
#include "NativeCommandTiming.h"
#include "NativeMovementSemantics.h"
#include "RequestFileWatch.h"
#include "ResourceProductionSemantics.h"
#include "RuntimeContextMenuSemantics.h"
#include "WorldTargetProtocol.h"
#include "WoundTelemetry.h"

// The declaration `kenshi/gui/ContextMenu.h` would have supplied, restated here
// because that header cannot be included.
//
// It defines `class ContextMenu` a second time, byte-identical to the one in
// `kenshi/PlayerInterface.h`, and two identical definitions in one translation
// unit is still a redefinition. Only `show` is needed, and only to take its
// address: `GetRealAddress(&ContextMenuGUI::show)` resolves the linker stub
// KenshiLib.lib exports, and MSVC mangles that from the class name, the
// function name, and the parameter types alone -- not from the bases or the
// members. Nothing here is ever constructed or dereferenced; the pointer is
// taken once at hook time and passed straight back through afterwards.
class ContextMenuGUI
{
public:
    void show(
        const lektor<int>& ordersList,
        const std::string& _name,
        bool offset);
};

namespace
{
    using KenshiAgentTelemetry::IsValidCommandId;
    using KenshiAgentTelemetry::NativeCommandAcknowledgement;
    using KenshiAgentTelemetry::NativeCommandRequest;
    using KenshiAgentTelemetry::NaturalResourceAssessment;
    using KenshiAgentTelemetry::NaturalResourceTargetSnapshot;
    using KenshiAgentTelemetry::ParseNativeCommandRequest;
    using KenshiAgentTelemetry::AssessNaturalResource;
    using KenshiAgentTelemetry::IsWorldTargetScanAtCapacity;
    using KenshiAgentTelemetry::SelectNearestNaturalResourceTargets;
    using KenshiAgentTelemetry::SerializeNativeCommandAcknowledgement;
    using KenshiAgentTelemetry::SerializeNaturalResourceTarget;

    const unsigned int MAX_TRACKED_SHOP_TRADERS = 256;
    const float NEARBY_CHARACTER_RADIUS = 400.0f;
    const int MAX_NEARBY_CHARACTERS = 64;
    const float NEAR_WORLD_CONTEXT_TARGET_RADIUS = 400.0f;
    const float WORLD_CONTEXT_TARGET_RADIUS = 2000.0f;
    const int MAX_NEAR_WORLD_CONTEXT_BUILDINGS = 128;
    const int MAX_OUTER_WORLD_CONTEXT_BUILDINGS = 256;
    // For the searches that want every building of some kind around here. A
    // town has well over a thousand once its furniture is counted, and an ore
    // deposit is a building too: at 256 the deposits outside town were missing
    // for as long as somebody stood in it. The lookups that go through every
    // object category keep the smaller limit, or one miss would repeat a search
    // this size a hundred times.
    const int MAX_SCANNED_BUILDINGS = 8192;
    const float PLACE_SCAN_RADIUS = 3000.0f;
    const unsigned int MAX_WORLD_CONTEXT_TARGETS = 128;
    // Nearest targets asked what they afford, per snapshot. The frontier
    // needs each (kind, task) pair once, not every target every 500ms, and
    // the agent can only act on what is near it. Unprobed targets say so.
    const unsigned int MAX_PROBED_WORLD_TARGETS = 16;
    // Probing builds a context menu and walks the whole task vocabulary per
    // target. Raised from 8 to 32 so crowded bars, town squares, and multi-NPC
    // fights do not leave nearby characters unprobed.
    const unsigned int MAX_PROBED_NEARBY_CHARACTERS = 32;
    // Full-discovery scan. Every object category Kenshi declares is asked, so
    // a category nobody anticipated is found rather than excluded by omission.
    // Anchor spatial categories are also scanned every snapshot in the near
    // band and sorted nearest-first so nearby beds, doors, chests, cages, and
    // ground items never flicker out during category rotation.
    const int MAX_DISCOVERED_PER_CATEGORY = 16;
    // Objects probed per 500ms snapshot, and maximum discovered entries
    // serialized into `discovered_objects` (prioritizing actionable objects).
    const unsigned int MAX_DISCOVERY_PROBES_PER_SNAPSHOT = 96;
    const unsigned int MAX_EMITTED_DISCOVERED_OBJECTS = 128;
    // Categories examined per snapshot, advancing each time so every one is
    // reached within a few snapshots instead of the later ones starving.
    const unsigned int DISCOVERY_CATEGORIES_PER_SNAPSHOT = 24;
    // Characters live in their own index and are the richest target
    // class, so they are scanned every snapshot rather than by rotation.
    const int MAX_DISCOVERED_CHARACTERS = 32;
    const unsigned int MAX_KNOWN_MAP_DESTINATIONS = 64;
    // Raised from 64 after button-priority passes pushed dialogue options -
    // which are TextBox widgets, walked last - out of the export entirely.
    // Prioritizing one role only helps if the cap is not the binding
    // constraint, so give the whole set room rather than trading roles off.
    const unsigned int MAX_VISIBLE_UI_CONTROLS = 224;
    const unsigned int MAX_INVENTORY_ITEMS = 64;
    const unsigned int MAX_VISITED_UI_WIDGETS = 2048;
    const unsigned int MAX_UI_WIDGET_DEPTH = 32;
    const unsigned int MAX_NATIVE_COMMAND_BYTES = 16384;
    const unsigned int MAX_NATIVE_ACKNOWLEDGEMENTS = 16;
    const unsigned int MAX_RUNTIME_CONTEXT_MENU_TASK_TYPES = 64;
    // Kenshi opens at most a handful of inventory windows at once, and a
    // trade is two. These bound the export without bounding real play.
    const unsigned int MAX_OPEN_INVENTORIES = 8;
    const unsigned int MAX_INVENTORY_SECTIONS = 16;
    const unsigned int MAX_INVENTORY_ITEMS_PER_SECTION = 128;
    const unsigned int MAX_RESOURCE_OUTPUT_ITEMS = 128;
    const wchar_t* NATIVE_COMMAND_REQUEST_FILE_W =
        L"native_command.request.json";
    const char* PROTOCOL_VERSION = "2.0.0";

    #include "NativeSessionState.inl"
    #include "NativeWorldDiscovery.inl"
    #include "NativeUiTelemetry.inl"
    #include "NativeCommandMonitor.inl"
    #include "NativeCommandDispatch.inl"
    std::string BuildSnapshot(PlayerInterface* player)
    {
        std::ostringstream json;
        json.imbue(std::locale::classic());
        json << std::setprecision(7);

        Character* selected = player != NULL ? player->selectedCharacter.getCharacter() : NULL;
        // Everything around the squad is searched for from whoever is selected.
        const bool lookedAround = ou != NULL && player != NULL &&
            selected != NULL && selected->isValid();
        const lektor<Character*>* characters = NULL;
        if (player != NULL)
            characters = &player->getAllPlayerCharacters();
        bool rosterComplete = characters != NULL;
        bool platoonsComplete = characters != NULL;
        std::set<std::string> rosterIds;
        std::map<std::string, std::string> characterPlatoonIds;
        std::map<std::string, PlayerPlatoonTopology> platoonsById;
        if (characters != NULL)
        {
            for (unsigned int index = 0; index < characters->size(); ++index)
            {
                Character* character = (*characters)[index];
                if (character == NULL || !character->isValid())
                {
                    rosterComplete = false;
                    platoonsComplete = false;
                    continue;
                }
                const std::string id = StableEntityId(character);
                if (id.empty())
                {
                    rosterComplete = false;
                    platoonsComplete = false;
                    continue;
                }
                rosterIds.insert(id);
                ActivePlatoon* characterPlatoon = character->getPlatoon();
                const std::string platoonId = StablePlatoonId(characterPlatoon);
                if (platoonId.empty())
                {
                    platoonsComplete = false;
                    continue;
                }
                characterPlatoonIds[id] = platoonId;
                PlayerPlatoonTopology& topology = platoonsById[platoonId];
                topology.id = platoonId;
                topology.active = characterPlatoon;
                topology.name = characterPlatoon->getName();
                topology.memberIds.push_back(id);
            }
        }

        ActivePlatoon* activePlatoon = NULL;
        if (player != NULL)
        {
            RootObjectContainer* current = player->getCurrentActivePlatoon();
            if (current != NULL &&
                current->getType() == DataObjectContainer::TYPE_PLATOON)
            {
                activePlatoon = static_cast<ActivePlatoon*>(current);
                const std::string activeId = StablePlatoonId(activePlatoon);
                if (!activeId.empty())
                {
                    PlayerPlatoonTopology& topology = platoonsById[activeId];
                    topology.id = activeId;
                    topology.active = activePlatoon;
                    topology.name = activePlatoon->getName();
                }
                else
                {
                    platoonsComplete = false;
                }
            }
            else if (!rosterIds.empty())
            {
                // A loaded non-empty roster with no resolvable current platoon
                // does not answer which tab is active. Preserve the null value,
                // but mark the topology incomplete rather than laundering it as
                // a known absence.
                platoonsComplete = false;
            }
        }
        for (std::map<std::string, PlayerPlatoonTopology>::iterator it =
                 platoonsById.begin();
             it != platoonsById.end();
             ++it)
        {
            std::sort(it->second.memberIds.begin(), it->second.memberIds.end());
        }

        bool selectedCharacterIdsComplete = player != NULL;
        std::vector<std::string> selectedCharacterIds;
        if (player != NULL)
        {
            for (ogre_unordered_set<hand>::type::const_iterator it =
                     player->selectedCharacters.begin();
                 it != player->selectedCharacters.end();
                 ++it)
            {
                Character* selectedCharacter = it->getCharacter();
                const std::string id = StableEntityId(selectedCharacter);
                if (id.empty() || selectedCharacter == NULL ||
                    !selectedCharacter->isPlayerCharacter() ||
                    rosterIds.find(id) == rosterIds.end())
                {
                    selectedCharacterIdsComplete = false;
                    continue;
                }
                selectedCharacterIds.push_back(id);
            }
        }
        std::sort(selectedCharacterIds.begin(), selectedCharacterIds.end());
        if (std::adjacent_find(
                selectedCharacterIds.begin(),
                selectedCharacterIds.end()) != selectedCharacterIds.end())
        {
            selectedCharacterIdsComplete = false;
            selectedCharacterIds.erase(
                std::unique(
                    selectedCharacterIds.begin(),
                    selectedCharacterIds.end()),
                selectedCharacterIds.end());
        }
        const std::string selectedId = StableEntityId(selected);
        const bool primaryIsExportable =
            !selectedId.empty() &&
            rosterIds.find(selectedId) != rosterIds.end() &&
            std::binary_search(
                selectedCharacterIds.begin(),
                selectedCharacterIds.end(),
                selectedId);
        if (selected != NULL && !primaryIsExportable)
            selectedCharacterIdsComplete = false;

        int money = 0;
        if (selected != NULL)
            money = selected->getMoney();
        else if (characters != NULL && characters->size() > 0 && (*characters)[0] != NULL)
            money = (*characters)[0]->getMoney();

        TownBase* currentTown = NULL;
        std::string currentTownId;
        std::string currentTownName;
        bool insideTownWalls = false;
        if (selected != NULL && selected->isValid())
        {
            TownBase* candidate = selected->getCurrentTownLocation();
            if (candidate != NULL && candidate->isValid())
            {
                const std::string candidateId =
                    StableEntityId(candidate->getHandle());
                const std::string candidateName = candidate->getKnownName();
                if (!candidateId.empty() && !candidateName.empty())
                {
                    currentTown = candidate;
                    currentTownId = candidateId;
                    currentTownName = candidateName;
                    insideTownWalls = selected->amInsideTownWalls() != 0;
                }
            }
        }

        json << "{";
        json << "\"protocol_version\":\"" << PROTOCOL_VERSION << "\",";
        json << "\"sequence\":" << ++g_sequence << ",";
        json << "\"captured_at\":\"" << UtcNowIso8601() << "\",";
        json << "\"source\":\"kenshilib-plugin\",";
        json << "\"identity_session_id\":\""
             << IdentitySessionId() << "\",";
        json << "\"capabilities\":";
        KenshiAgentTelemetry::AppendGameplayCapabilities(
            json,
            g_shopTraderRegistryReady);
        json << ",";

        json << "\"game\":{";
        json << "\"loaded\":" << JsonBool(ou != NULL && ou->initialized) << ",";
        json << "\"paused\":" << JsonBool(ou != NULL && ou->isPaused()) << ",";
        json << "\"speed_multiplier\":"
             << (ou != NULL ? ou->getFrameSpeedMultiplier() : 0.0f) << ",";
        json << "\"money\":" << money << ",";
        json << "\"elapsed_minutes\":";
        if (ou != NULL)
            json << ou->getTimeStamp_inGameHours().getTotalMinutes();
        else
            json << "null";
        json << ",\"location_id\":";
        if (currentTown != NULL)
            json << "\"" << JsonEscape(currentTownId) << "\"";
        else
            json << "null";
        json << ",\"location_name\":";
        if (currentTown != NULL)
            json << "\"" << JsonEscape(currentTownName) << "\"";
        else
            json << "null";
        json << ",\"inside_town_walls\":";
        if (currentTown != NULL)
            json << JsonBool(insideTownWalls);
        else
            json << "null";
        json << "},";

        json << "\"camera\":{";
        if (ou != NULL)
        {
            json << "\"position\":";
            AppendVector3(json, ou->getCameraPos());
            json << ",\"center\":";
            AppendVector3(json, ou->getCameraCenter());
        }
        json << "},";

        const bool dialogueOpen =
            gui != NULL && gui->dialogue != NULL && gui->dialogue->isVisible();
        const bool inventoryOpen = gui != NULL && gui->isAnyInventoryWindowOpen();
        // Trade handles survive their windows. Requiring only some other
        // inventory to be open still mislabeled later character, resource, and
        // corpse inventories as commerce. The trader's exact inventory window
        // must itself still be among the open windows.
        const hand* inventoryTraderHandle =
            gui != NULL ? &gui->inventoryWindowTrader : NULL;
        const bool traderInventoryOpen =
            gui != NULL &&
            inventoryTraderHandle != NULL &&
            !inventoryTraderHandle->isNull() &&
            gui->hasInventoryWindowOpen(*inventoryTraderHandle);
        bool registeredShopInventoryOpen = false;
        if (gui != NULL && g_shopTraderRegistryReady)
        {
            for (unsigned int index = 0;
                 index < g_trackedShopTraderCount;
                 ++index)
            {
                Character* owner = g_trackedShopTraders[index].owner;
                ShopTrader* inventoryObject =
                    g_trackedShopTraders[index].object;
                const bool ownerCharacterInventoryOpen =
                    owner != NULL &&
                    gui->hasInventoryWindowOpen(owner->getHandle());
                const bool shopInventoryObjectOpen =
                    inventoryObject != NULL &&
                    gui->hasInventoryWindowOpen(
                        inventoryObject->getHandle());
                if (KenshiAgentTelemetry::IsRegisteredShopInventoryOpen(
                        ownerCharacterInventoryOpen,
                        shopInventoryObjectOpen))
                {
                    registeredShopInventoryOpen = true;
                    break;
                }
            }
        }
        const bool tradeOpen =
            KenshiAgentTelemetry::IsTradeInventoryOpen(
                inventoryOpen,
                traderInventoryOpen,
                registeredShopInventoryOpen);
        const bool statsWindowOpen = gui != NULL && gui->characterStatsWindowVisible();
        const bool modalMessageOpen = gui != NULL && gui->hasModalMessage();
        const bool floatingDialogOpen = HasOpenFloatingDialogWindow();
        const bool characterEditorOpen =
            gui != NULL && gui->isCharacterEditorMode();
        const bool ordinaryModalOpen =
            dialogueOpen || inventoryOpen || modalMessageOpen;
        ProspectingWindow* prospectingWindow = ProspectingWindow::getSingleton();
        const bool prospectingWindowOpen =
            prospectingWindow != NULL &&
            prospectingWindow->window != NULL &&
            prospectingWindow->window->getVisible();
        // Map, squad, research and factions are not separate screens: they are
        // tabs of one ManagementScreen. Reporting only `active_screen` left all
        // four indistinguishable from the plain world view, so the agent could
        // not tell it had opened the map. Report the window and its current tab
        // and let the caller name the tabs.
        ManagementScreen* management = ManagementScreen::getSingleton();
        const bool managementOpen = management != NULL && management->getVisible();
        const int managementTab = managementOpen ? management->getCurrentTab() : -1;
        const int openInventoryWindows =
            gui != NULL ? gui->getNumOpenInventoryWindows() : 0;
        // Kenshi runs five ToolTip subclasses, and `ForgottenGUI::getToolTip`
        // owns exactly one of them. Hovering an item raises a different
        // object entirely - the static `InventoryGUI::toolTip`, a
        // ToolTipInventory - so the old read reported "no tooltip" truthfully
        // about a tooltip nobody was looking at, while the one carrying the
        // price sat on screen. `tooltip_visible` was false for every step of
        // every run ever recorded, which reads exactly like a game that has
        // no tooltips. Prefer the item tooltip and fall back to the generic
        // one, so a hovered item is seen and non-item tooltips still report.
        ToolTip* tooltip = gui != NULL ? gui->getToolTip() : NULL;
        const int tooltipProbe = ProbeToolTipVisible(tooltip);
        const bool tooltipVisible = tooltipProbe == TOOLTIP_PROBE_VISIBLE;

        json << "\"ui\":{";
        json << "\"active_screen\":\""
             << (characterEditorOpen
                    ? "character_editor"
                    : (dialogueOpen
                    ? "dialogue"
                    : ((modalMessageOpen || floatingDialogOpen)
                        ? "message_box"
                        : (tradeOpen
                            ? "trade"
                            : (inventoryOpen ? "inventory" : "world")))))
             << "\",";
        json << "\"modal_open\":"
             << JsonBool(
                    characterEditorOpen || ordinaryModalOpen || floatingDialogOpen)
             << ",";
        json << "\"character_editor_open\":"
             << JsonBool(characterEditorOpen) << ",";
        json << "\"stats_window_open\":" << JsonBool(statsWindowOpen) << ",";
        json << "\"prospecting_window_open\":"
             << JsonBool(prospectingWindowOpen) << ",";
        json << "\"management_screen_open\":" << JsonBool(managementOpen) << ",";
        json << "\"management_tab\":" << managementTab << ",";
        json << "\"open_inventory_windows\":" << openInventoryWindows << ",";
        AppendOpenInventories(json, gui, selected);
        json << "\"dialogue_open\":" << JsonBool(dialogueOpen) << ",";
        std::string dialogueTargetId;
        json << "\"dialogue_target_id\":";
        if (TryGetDialogueTargetId(dialogueTargetId))
            json << "\"" << JsonEscape(dialogueTargetId) << "\"";
        else
            json << "null";
        json << ",";
        json << "\"dialogue_options\":";
        AppendDialogueOptions(json);
        json << ",";
        json << "\"tooltip_visible\":" << JsonBool(tooltipVisible) << ",";
        json << "\"tooltip_probe\":\"" << ToolTipProbeName(tooltipProbe) << "\",";
        json << "\"tooltip_text\":";
        if (tooltipVisible)
            json << "\"" << JsonEscape(CurrentToolTipText(tooltip)) << "\"";
        else
            json << "null";
        json << ",";
        json << "\"tooltip_lines\":";
        if (tooltipVisible)
            AppendToolTipLines(json, tooltip);
        else
            json << "null";
        json << ",";
        // What this trader charges over an item's base value. Static and
        // argument-free, so every visible cell can carry a usable price
        // without hovering any of them - a hover costs a model round-trip per
        // cell, which is why the cells started carrying their own facts in the
        // first place. Only meaningful while a trade partner is set.
        json << "\"trader_price_multiplier\":";
        if (tradeOpen)
            json << InventoryGUI::getTraderPriceMultiplier();
        else
            json << "null";
        json << ",";
        json << "\"tooltip_source_bounds\":";
        if (!tooltipVisible || !AppendToolTipSourceBounds(json, tooltip))
            json << "null";
        json << ",";
        json << "\"visible_controls\":";
        bool visibleControlsComplete = false;
        const bool visibleControlsAvailable =
            AppendVisibleUIControls(
                json,
                inventoryOpen || tradeOpen,
                visibleControlsComplete,
                selected);
        json << ",\"visible_controls_complete\":";
        if (visibleControlsAvailable)
            json << JsonBool(visibleControlsComplete);
        else
            json << "null";
        json << ",\"context_inventory_target_id\":";
        Building* contextInventoryTarget =
            gui != NULL
                ? gui->inventoryWindowBuilding.getBuilding()
                : NULL;
        if (inventoryOpen &&
            contextInventoryTarget != NULL &&
            contextInventoryTarget->isValid() &&
            gui->hasInventoryWindowOpen(
                contextInventoryTarget->getHandle()))
        {
            json << "\""
                 << JsonEscape(
                        StableEntityId(
                            contextInventoryTarget->getHandle()))
                 << "\"";
        }
        else
        {
            json << "null";
        }
        const KenshiAgentTelemetry::RuntimeContextMenuObservation
            contextMenuObservation = ObserveRuntimeContextMenu(player);
        json << ",\"context_menu_open\":"
             << JsonBool(contextMenuObservation.open);
        json << ",\"context_menu_probe\":\""
             << KenshiAgentTelemetry::RuntimeContextMenuProbeName(
                    contextMenuObservation.probe)
             << "\"";
        json << ",\"context_menu\":";
        if (contextMenuObservation.captured)
        {
            json << "{";
            json << "\"target_id\":\""
                 << JsonEscape(contextMenuObservation.targetId) << "\",";
            json << "\"target_name\":";
            if (!contextMenuObservation.targetName.empty())
            {
                json << "\""
                     << JsonEscape(contextMenuObservation.targetName)
                     << "\"";
            }
            else
            {
                json << "null";
            }
            json << ",\"task_type_values\":[";
            for (unsigned int index = 0;
                 index < contextMenuObservation.taskTypeValues.size();
                 ++index)
            {
                if (index > 0)
                    json << ",";
                json << contextMenuObservation.taskTypeValues[index];
            }
            json << "],\"task_type_values_complete\":"
                 << JsonBool(
                        contextMenuObservation.taskTypeValuesComplete);
            json << "}";
        }
        else
        {
            json << "null";
        }
        json << ",";

        // Diagnostic: a `hand` is (type, container, containerSerial, index,
        // serial), so `container` is part of an object's identity and a
        // character who changes platoon gets a different handle. A selection
        // entry captured before such a move still names the old container, so
        // it resolves to the right character while failing an identity compare
        // against that character's current handle - which is exactly the state
        // where `selected_character_ids` lists someone the squad flags and the
        // game itself do not consider selected.
        //
        // This prints, per selection entry, the stored handle beside the same
        // character's current one, so which field actually moved is a fact
        // rather than an inference.
        json << "\"selection_handle_audit\":[";
        if (player != NULL)
        {
            bool firstAudit = true;
            for (ogre_unordered_set<hand>::type::const_iterator it =
                     player->selectedCharacters.begin();
                 it != player->selectedCharacters.end();
                 ++it)
            {
                Character* entryCharacter = it->getCharacter();
                if (entryCharacter == NULL)
                {
                    if (!firstAudit)
                        json << ",";
                    firstAudit = false;
                    json << "\"unresolvable-entry\"";
                    continue;
                }
                const hand current = entryCharacter->getHandle();
                std::ostringstream row;
                row << StableEntityId(entryCharacter)
                    << " stored=" << it->type
                    << "/" << it->container
                    << "/" << it->containerSerial
                    << "/" << it->index
                    << "/" << it->serial
                    << " current=" << current.type
                    << "/" << current.container
                    << "/" << current.containerSerial
                    << "/" << current.index
                    << "/" << current.serial
                    << " match="
                    << (SameHandleIdentity(*it, current) ? "yes" : "no");
                if (!firstAudit)
                    json << ",";
                firstAudit = false;
                json << "\"" << JsonEscape(row.str()) << "\"";
            }
        }
        json << "]";
        json << "},";

        json << "\"active_platoon_id\":";
        const std::string activePlatoonId = StablePlatoonId(activePlatoon);
        if (!activePlatoonId.empty())
            json << "\"" << JsonEscape(activePlatoonId) << "\"";
        else
            json << "null";
        json << ",\"primary_character_id\":";
        if (primaryIsExportable)
            json << "\"" << JsonEscape(selectedId) << "\"";
        else
            json << "null";
        json << ",\"selected_character_ids\":[";
        for (size_t index = 0; index < selectedCharacterIds.size(); ++index)
        {
            if (index > 0)
                json << ",";
            json << "\"" << JsonEscape(selectedCharacterIds[index]) << "\"";
        }
        json << "],\"selected_character_ids_complete\":"
             << JsonBool(selectedCharacterIdsComplete) << ",";
        json << "\"platoons\":[";
        bool firstPlatoon = true;
        for (std::map<std::string, PlayerPlatoonTopology>::const_iterator it =
                 platoonsById.begin();
             it != platoonsById.end();
             ++it)
        {
            if (!firstPlatoon)
                json << ",";
            firstPlatoon = false;
            json << "{\"id\":\"" << JsonEscape(it->second.id) << "\",";
            json << "\"name\":";
            if (!it->second.name.empty())
                json << "\"" << JsonEscape(it->second.name) << "\"";
            else
                json << "null";
            json << ",\"member_ids\":[";
            for (size_t memberIndex = 0;
                 memberIndex < it->second.memberIds.size();
                 ++memberIndex)
            {
                if (memberIndex > 0)
                    json << ",";
                json << "\""
                     << JsonEscape(it->second.memberIds[memberIndex])
                     << "\"";
            }
            json << "]}";
        }
        json << "],\"platoons_complete\":"
             << JsonBool(platoonsComplete) << ",";

        json << "\"active_shop_trader_count\":";
        if (g_shopTraderRegistryReady)
            json << g_trackedShopTraderCount;
        else
            json << "null";
        json << ",";

        json << "\"controller_commands\":{";
        json << "\"available\":true,";
        json << "\"commands\":[";
        AppendNativeCommandRecords(json);
        json << "],";
        json << "\"last_command_sequence\":" << g_nativeCommandSequence;
        if (!g_lastNativeCommand.empty())
        {
            json << ",\"last_command\":\""
                 << JsonEscape(g_lastNativeCommand) << "\"";
        }
        if (!g_lastNativeCommandResult.empty())
        {
            json << ",\"last_result\":\""
                 << JsonEscape(g_lastNativeCommandResult) << "\"";
        }
        if (!g_lastNativeCommandTarget.empty())
        {
            json << ",\"last_target\":\""
                 << JsonEscape(g_lastNativeCommandTarget) << "\"";
        }
        if (!g_lastNativeCommandTargetId.empty())
        {
            json << ",\"last_target_id\":\""
                 << g_lastNativeCommandTargetId << "\"";
        }
        json << "},";

        json << "\"roster\":[";
        if (characters != NULL)
        {
            bool first = true;
            for (unsigned int index = 0; index < characters->size(); ++index)
            {
                Character* character = (*characters)[index];
                if (character == NULL || !character->isValid())
                    continue;
                const std::string characterId = StableEntityId(character);
                if (characterId.empty())
                    continue;
                if (!first)
                    json << ",";
                first = false;
                const Ogre::Vector3 position = character->getPosition();
                json << "{";
                json << "\"id\":\"" << characterId << "\",";
                json << "\"name\":\"" << JsonEscape(character->getName()) << "\",";
                json << "\"platoon_id\":";
                std::map<std::string, std::string>::const_iterator platoonIt =
                    characterPlatoonIds.find(characterId);
                if (platoonIt != characterPlatoonIds.end())
                    json << "\"" << JsonEscape(platoonIt->second) << "\"";
                else
                    json << "null";
                json << ",";
                json << "\"alive\":" << JsonBool(!character->isDestroyed()) << ",";
                // isUnconcious also says yes for somebody who is carried, lies
                // limp after a blow, or plays dead. That is who can do nothing
                // just now, and not who is knocked out.
                json << "\"conscious\":"
                     << JsonBool(!character->isLiterallyUnconciousNotPretending())
                     << ",";
                json << "\"can_act\":" << JsonBool(!character->isUnconcious()) << ",";
                json << "\"carried\":" << JsonBool(character->isBeingCarried()) << ",";
                json << "\"carrying_id\":";
                Character* load = character->isCarryingSomething
                    ? character->getCarryingObject().getCharacter()
                    : NULL;
                if (load != NULL && load->isValid())
                    json << "\"" << StableEntityId(load) << "\",";
                else
                    json << "null,";
                json << "\"down\":" << JsonBool(character->isDown()) << ",";
                json << "\"crippled\":" << JsonBool(character->isCrippled()) << ",";
                // RE_Kenshi RVA-remapped methods are safe to read on Character
                // across game builds. A raw struct offset is not until this
                // build is seen using it, so the getting-eaten state stays
                // unexported.
                const SlaveStateEnum slaveState = character->isSlave();
                json << "\"enslaved\":"
                     << JsonBool(
                            slaveState == IS_SLAVE ||
                            slaveState == ESCAPING_SLAVE)
                     << ",";
                json << "\"stealth\":"
                     << JsonBool(character->isStealthMode()) << ",";
                // Kenshi's own medical update in this build reads this member at
                // the declared offset; see game_sources/research/wounds.
                json << "\"in_bed\":"
                     << JsonBool(character->inSomething == IN_BED) << ",";
                json << "\"imprisoned\":"
                     << JsonBool(character->inSomething == IN_PRISON) << ",";
                json << "\"position\":";
                AppendVector3(json, position);
                json << ",\"movement_speed\":" << character->getMovementSpeed() << ",";
                const hand& indoorHandle = character->isIndoors();
                Building* indoorBuilding = indoorHandle.getBuilding();
                json << "\"indoors\":"
                     << JsonBool(
                            KenshiAgentTelemetry::HasResolvedIndoorBuilding(
                                indoorHandle.isValid(),
                                indoorBuilding != NULL,
                                indoorBuilding != NULL &&
                                    indoorBuilding->isValid()))
                     << ",";
                json << "\"food_items\":" << character->getNumFoodItems() << ",";
                // Whether anyone is currently fighting this character. The
                // field existed in the schema and was never filled, so it read
                // None forever: an agent could be beaten unconscious without a
                // single observation saying a fight had started.
                json << "\"in_combat\":"
                     << JsonBool(character->isInCombatMode(true, true)) << ",";
                AI* characterAI = character->getAI();
                AITaskSytem* characterTasks =
                    characterAI != NULL
                        ? characterAI->getTaskSystem()
                        : NULL;
                if (characterTasks != NULL)
                {
                    const std::string currentGoal =
                        characterTasks->getCurrentGoalString();
                    if (!currentGoal.empty())
                    {
                        json << "\"current_goal\":\""
                             << JsonEscape(currentGoal) << "\",";
                    }
                }
                // The agent set itself the goal of feeding this character while
                // unable to read whether it was hungry. Hunger and blood are
                // the two numbers the survival loop actually turns on.
                MedicalSystem* medical = character->getMedical();
                if (medical != NULL)
                {
                    json << "\"hunger\":" << medical->hunger << ",";
                    json << "\"blood\":" << medical->blood << ",";
                    // Blood alone cannot tell recovering from dying: both look
                    // like a low number. The rate is the sign. A downed pair
                    // bled out while the agent waited for them to wake up,
                    // because waiting is correct for an unconscious character
                    // and fatal for a bleeding one, and this field - already
                    // modelled Python-side - read null on all 887 samples of
                    // that run. Null meant "never exported", and nothing said so.
                    json << "\"bleeding_rate\":"
                         << medical->currentBleedRate << ",";
                    KenshiAgentTelemetry::AppendKnockoutFacts(json, *medical);
                    // The bleed rate is whole-body blood loss and says nothing
                    // about a wound getting worse. See
                    // game_sources/research/wounds.
                    //
                    // Legs damaged past the KO point make a character crawl
                    // until bandaged, which is movement, not immobility.
                    json << "\"body_parts\":[";
                    bool firstPart = true;
                    for (unsigned int partIndex = 0;
                         partIndex < medical->anatomy.size();
                         ++partIndex)
                    {
                        MedicalSystem::HealthPartStatus* part =
                            medical->anatomy[partIndex];
                        if (part == NULL)
                            continue;
                        GameData* partData = part->getData();
                        if (partData == NULL)
                            continue;
                        if (!firstPart)
                            json << ",";
                        firstPart = false;
                        json << "{";
                        json << "\"name\":\"" << JsonEscape(partData->name) << "\",";
                        KenshiAgentTelemetry::AppendWoundFacts(json, *part);
                        json << "\"bleeding_rate\":"
                             << part->getExtraBleedingAmount() << ",";
                        json << "\"missing\":" << JsonBool(part->isDead());
                        json << "}";
                    }
                    json << "],";
                }
                // What it already carries, so it does not go shopping for what
                // is in its own pack.
                json << "\"inventory\":[";
                Inventory* inventory = character->getInventory();
                if (inventory != NULL)
                {
                    // Walk sections rather than the flat item list: equipped
                    // gear lives in its own slots, so a flat walk reported a
                    // character wearing trousers and holding a stick as
                    // carrying nothing. The section name *is* the answer to
                    // "what is it wearing and wielding".
                    unsigned int emitted = 0;
                    lektor<InventorySection*>::iterator sectionIt =
                        inventory->sectionsInSearchOrder.begin();
                    for (; sectionIt != inventory->sectionsInSearchOrder.end() &&
                           emitted < MAX_INVENTORY_ITEMS;
                         ++sectionIt)
                    {
                        InventorySection* section = *sectionIt;
                        if (section == NULL)
                            continue;
                        const Ogre::vector<InventorySection::SectionItem>::type& items =
                            section->getItems();
                        for (size_t i = 0;
                             i < items.size() && emitted < MAX_INVENTORY_ITEMS;
                             ++i)
                        {
                            Item* carried = items[i].item;
                            if (carried == NULL || !carried->isValid())
                                continue;
                            if (emitted > 0)
                                json << ",";
                            ++emitted;
                            json << "{";
                            AppendItemFacts(json, carried);
                            json << "\"illegal_here\":"
                                 << JsonBool(IsIllegalWhere(character, carried))
                                 << ",";
                            json << "\"section\":\"" << JsonEscape(section->name)
                                 << "\",";
                            json << "\"equipped\":"
                                 << JsonBool(section->isAnEquippedItemSection) << "}";
                        }
                    }
                }
                json << "],";
                json << "\"inventory_complete\":";
                if (inventory != NULL)
                {
                    json << JsonBool(
                        inventory->getAllItems().size() <=
                        MAX_INVENTORY_ITEMS);
                }
                else
                {
                    json << "null";
                }
                json << ",";
                KenshiAgentTelemetry::AppendLaw(
                    json,
                    &JsonEscape,
                    *character,
                    &BountyManager::getBountyExpirationTime);
                json << ",";
                AppendCharacterWorkState(json, character);
                json << "}";
            }
        }
        json << "],\"roster_complete\":" << JsonBool(rosterComplete) << ",";
        json << "\"nearby_entities\":[";
        // Hoisted so the completeness answer outlives the scan that produced it.
        int nearbyCharacterCount = 0;
        if (ou != NULL && selected != NULL && selected->isValid())
        {
            lektor<RootObject*> nearbyCharacters;
            const Ogre::Vector3 selectedPosition = selected->getPosition();
            ou->getCharactersWithinSphere(
                nearbyCharacters,
                selectedPosition,
                NEARBY_CHARACTER_RADIUS,
                0.0f,
                30.0f,
                MAX_NEARBY_CHARACTERS,
                0,
                selected);

            // Ask Kenshi which orders it would actually offer on each nearby
            // person, exactly as world targets are already probed. Legality is
            // the game's answer rather than ours, which is what makes
            // attacking, looting, and first aid reachable without a
            // hand-written whitelist and a new disposition fence per verb.
            // Nearest first, because the budget is smaller than the crowd.
            std::vector<std::pair<float, std::string> > probeOrder;
            for (lektor<RootObject*>::iterator it = nearbyCharacters.begin();
                 it != nearbyCharacters.end();
                 ++it)
            {
                Character* candidate = reinterpret_cast<Character*>(*it);
                if (candidate == NULL || !candidate->isValid() ||
                    candidate == selected || candidate->isPlayerCharacter())
                    continue;
                const std::string candidateId = StableEntityId(candidate);
                if (candidateId.empty())
                    continue;
                probeOrder.push_back(
                    std::pair<float, std::string>(
                        Distance(candidate->getPosition(), selectedPosition),
                        candidateId));
            }
            std::sort(probeOrder.begin(), probeOrder.end());
            std::set<std::string> probeIds;
            for (unsigned int probed = 0;
                 probed < probeOrder.size() &&
                     KenshiAgentTelemetry::IsWithinTargetProbeBudget(
                         probed,
                         MAX_PROBED_NEARBY_CHARACTERS);
                 ++probed)
            {
                probeIds.insert(probeOrder[probed].second);
            }

            bool first = true;
            for (lektor<RootObject*>::iterator it = nearbyCharacters.begin();
                 it != nearbyCharacters.end();
                 ++it)
            {
                Character* target = reinterpret_cast<Character*>(*it);
                if (target == NULL || !target->isValid() || target == selected || target->isPlayerCharacter())
                    continue;
                const std::string targetId = StableEntityId(target);
                if (targetId.empty())
                    continue;

                if (!first)
                    json << ",";
                first = false;

                const Faction* faction = target->getFaction();
                const Ogre::Vector3 targetPosition = target->getPosition();
                CharacterAnimal* animal = target->isAnimal();
                ActivePlatoon* platoon = target->getPlatoon();
                const bool traderSquad =
                    platoon != NULL && platoon->getIsTrader();
                const bool hasVendorList =
                    platoon != NULL && platoon->getHasVendorList();
                const bool isSquadLeader =
                    platoon != NULL && platoon->getSquadLeader() == target;
                const bool isShopInventoryOwner =
                    IsTrackedShopOwner(target);
                float screenX = 0.0f;
                float screenY = 0.0f;
                float cameraBearingDegrees = 0.0f;
                const bool hasCameraBearing =
                    TryGetCameraBearing(
                        player,
                        targetPosition,
                        cameraBearingDegrees);
                const bool hasScreenPosition =
                    target->isOnScreen && target->getVisible() &&
                    TryGetScreenPosition(player, targetPosition, screenX, screenY);
                json << "{";
                json << "\"id\":\"" << targetId << "\",";
                json << "\"name\":\"" << JsonEscape(target->getName()) << "\",";
                json << "\"kind\":\""
                     << (animal != NULL ? "animal" : "character")
                     << "\",";
                json << "\"is_animal\":" << JsonBool(animal != NULL) << ",";
                json << "\"trader_squad\":" << JsonBool(traderSquad) << ",";
                json << "\"has_vendor_list\":" << JsonBool(hasVendorList) << ",";
                json << "\"is_squad_leader\":" << JsonBool(isSquadLeader) << ",";
                json << "\"has_dialogue\":" << JsonBool(target->hasDialogue()) << ",";
                json << "\"shop_inventory_owner\":";
                if (g_shopTraderRegistryReady)
                    json << JsonBool(isShopInventoryOwner);
                else
                    json << "null";
                json << ",";
                if (faction != NULL)
                    json << "\"faction\":\"" << JsonEscape(const_cast<Faction*>(faction)->getName()) << "\",";
                json << "\"disposition\":\"" << GetDisposition(selected, target) << "\",";
                json << "\"distance\":" << Distance(targetPosition, selectedPosition) << ",";
                json << "\"position\":";
                AppendVector3(json, targetPosition);
                json << ",";
                if (hasCameraBearing)
                {
                    json << "\"camera_bearing_degrees\":"
                         << cameraBearingDegrees << ",";
                }
                if (hasScreenPosition)
                {
                    json << "\"screen_position\":{\"x\":" << screenX
                         << ",\"y\":" << screenY << "},";
                }
                json << "\"visible\":" << JsonBool(hasScreenPosition) << ",";
                json << "\"conscious\":"
                     << JsonBool(!target->isLiterallyUnconciousNotPretending())
                     << ",";
                json << "\"can_act\":" << JsonBool(!target->isUnconcious()) << ",";
                KenshiAgentTelemetry::AppendLaw(
                    json,
                    &JsonEscape,
                    *target,
                    &BountyManager::getBountyExpirationTime);
                json << ",\"protected_by_law\":"
                     << JsonBool(
                            KenshiAgentTelemetry::IsProtectedFrom(
                                target->getFaction(), *selected))
                     << ",";
                const bool probeThisTarget =
                    probeIds.find(targetId) != probeIds.end();
                std::vector<KenshiAgentTelemetry::AdvertisedTask> advertised;
                bool advertisedTasksProbed = false;
                if (probeThisTarget)
                {
                    advertisedTasksProbed =
                        ProbeMenuOrders(player, target, advertised);
                }
                KenshiAgentTelemetry::AppendAdvertisedTasks(
                    json,
                    advertisedTasksProbed,
                    advertised);
                json << "}";
            }
            nearbyCharacterCount = static_cast<int>(nearbyCharacters.size());
        }
        json << "],";
        // Whether that list is everything, said out loud.
        //
        // The sphere is genuinely unbounded -- a crowd can be larger than any
        // budget -- so a cap here is honest. Reporting the result as though it
        // were the whole world is not: an agent cannot tell "nobody else is
        // near" from "we stopped counting", and those call for opposite
        // decisions. The bounded lists that already do this
        // (`open_inventories_complete`) are the pattern; these were the ones
        // that stayed quiet.
        json << "\"nearby_entities_complete\":"
             << JsonListedInFull(
                    lookedAround,
                    nearbyCharacterCount < MAX_NEARBY_CHARACTERS)
             << ",";
        // `selection_orderable_tasks` was published here and has been removed.
        //
        // It existed to split the order question in half -- "may this selection
        // issue this order at all" versus "does this order apply to that
        // target" -- because a wrong combined answer was unattributable. It did
        // its job in one live snapshot: `isOrderValidForSelection` returned true
        // for all 291 vocabulary entries, so the selection half discriminates
        // nothing and no call now consults it. Keeping the field meant
        // serializing 291 entries every 500ms to re-answer a settled question.
        // The finding survives in interaction_proof_status.json and beside
        // `ProbeMenuOrders`, which is where a finding belongs.
        json << "\"prospect_survey\":";
        AppendProspectSurvey(json);
        json << ",";
        bool discoveredObjectsComplete = true;
        json << "\"discovered_objects\":[";
        if (lookedAround)
        {
            AppendDiscoveredObjects(
                json,
                player,
                ou,
                selected,
                selected->getPosition(),
                discoveredObjectsComplete);
        }
        json << "],\"discovered_objects_complete\":"
             << JsonListedInFull(lookedAround, discoveredObjectsComplete) << ",";
        bool worldTargetsComplete = true;
        json << "\"world_targets\":[";
        bool firstWorldTarget = true;
        if (player != NULL &&
            selected != NULL &&
            selected->isValid() &&
            characters != NULL)
        {
            const Ogre::Vector3 selectedPosition = selected->getPosition();
            for (unsigned int index = 0; index < characters->size(); ++index)
            {
                Character* target = (*characters)[index];
                if (target == NULL ||
                    !target->isValid() ||
                    !target->isPlayerCharacter())
                {
                    continue;
                }
                std::vector<KenshiAgentTelemetry::AdvertisedTask> advertised;
                const bool menuAsked =
                    ProbeMenuOrders(player, target, advertised);
                // Kenshi could not be asked about them, as while a menu is up.
                if (!menuAsked)
                    worldTargetsComplete = false;
                if (!menuAsked || advertised.empty())
                {
                    continue;
                }
                const std::string targetId = StableEntityId(target);
                if (targetId.empty())
                    continue;
                const bool hasFirstAid =
                    HasAdvertisedTask(advertised, FIRST_AID_ORDER);
                std::string defaultTask = "first_aid";
                if (!hasFirstAid)
                {
                    defaultTask = advertised[0].name;
                    for (size_t chIdx = 0; chIdx < defaultTask.size(); ++chIdx)
                    {
                        defaultTask[chIdx] = static_cast<char>(
                            std::tolower(
                                static_cast<unsigned char>(
                                    defaultTask[chIdx])));
                    }
                }
                if (!firstWorldTarget)
                    json << ",";
                firstWorldTarget = false;
                const Ogre::Vector3 targetPosition = target->getPosition();
                json << "{";
                json << "\"id\":\"" << targetId << "\",";
                json << "\"name\":\""
                     << JsonEscape(target->getName()) << "\",";
                json << "\"kind\":\"squad_character\",";
                json << "\"position\":";
                AppendVector3(json, targetPosition);
                json << ",\"distance\":"
                     << Distance(targetPosition, selectedPosition) << ",";
                if (hasFirstAid)
                    json << "\"context_actions\":[\"first_aid\"],";
                else
                    json << "\"context_actions\":[],";
                json << "\"default_task\":\""
                     << JsonEscape(defaultTask) << "\",";
                KenshiAgentTelemetry::AppendAdvertisedTasks(
                    json,
                    true,
                    advertised);
                json << "}";
            }
        }
        if (ou != NULL && selected != NULL && selected->isValid())
        {
            lektor<RootObject*> nearBuildings;
            lektor<RootObject*> outerBuildings;
            const Ogre::Vector3 selectedPosition = selected->getPosition();
            ou->getObjectsWithinSphere(
                nearBuildings,
                selectedPosition,
                NEAR_WORLD_CONTEXT_TARGET_RADIUS,
                BUILDING,
                MAX_NEAR_WORLD_CONTEXT_BUILDINGS,
                selected);
            ou->getObjectsWithinSphere(
                outerBuildings,
                selectedPosition,
                WORLD_CONTEXT_TARGET_RADIUS,
                BUILDING,
                MAX_SCANNED_BUILDINGS,
                selected);
            std::vector<NaturalResourceTargetSnapshot> candidates;
            std::map<std::string, RootObject*> candidateObjects;
            AppendNaturalResourceCandidates(
                player,
                nearBuildings,
                selectedPosition,
                candidates,
                candidateObjects);
            AppendNaturalResourceCandidates(
                player,
                outerBuildings,
                selectedPosition,
                candidates,
                candidateObjects);
            // The wide search covers the near one, so only its limit matters.
            worldTargetsComplete = worldTargetsComplete &&
                !IsWorldTargetScanAtCapacity(
                    static_cast<unsigned int>(outerBuildings.size()),
                    static_cast<unsigned int>(
                        MAX_SCANNED_BUILDINGS)) &&
                candidateObjects.size() <= MAX_WORLD_CONTEXT_TARGETS;
            std::vector<NaturalResourceTargetSnapshot> targets =
                SelectNearestNaturalResourceTargets(
                    candidates,
                    MAX_WORLD_CONTEXT_TARGETS);
            unsigned int probedTargets = 0;
            for (std::vector<NaturalResourceTargetSnapshot>::iterator it =
                     targets.begin();
                 it != targets.end();
                 ++it)
            {
                if (!KenshiAgentTelemetry::IsWithinTargetProbeBudget(
                        probedTargets,
                        MAX_PROBED_WORLD_TARGETS))
                {
                    break;
                }
                const std::map<std::string, RootObject*>::const_iterator found =
                    candidateObjects.find(it->id);
                if (found == candidateObjects.end())
                    continue;
                ++probedTargets;
                it->advertisedTasksProbed = ProbeMenuOrders(
                    player,
                    found->second,
                    it->advertisedTasks);
            }
            for (std::vector<NaturalResourceTargetSnapshot>::const_iterator it =
                     targets.begin();
                 it != targets.end();
                 ++it)
            {
                if (!firstWorldTarget)
                    json << ",";
                firstWorldTarget = false;
                json << SerializeNaturalResourceTarget(*it);
            }
        }
        json << "],\"world_targets_complete\":"
             << JsonListedInFull(lookedAround, worldTargetsComplete) << ",";
        bool placesComplete = true;
        json << "\"places\":[";
        AppendPlaces(json, selected, characters, placesComplete);
        json << "],\"places_complete\":"
             << JsonListedInFull(lookedAround, placesComplete) << ",";
        bool knownMapDestinationsTruncated = false;
        json << "\"known_map_destinations\":[";
        if (selected != NULL && selected->isValid())
        {
            std::vector<KenshiAgentTelemetry::NativeMovementPosition>
                selectedPositions;
            if (characters != NULL)
            {
                for (unsigned int index = 0;
                     index < characters->size();
                     ++index)
                {
                    Character* member = (*characters)[index];
                    if (member == NULL || !member->isValid() ||
                        !IsSelected(player, member->getHandle()))
                    {
                        continue;
                    }
                    const Ogre::Vector3 memberPosition =
                        member->getPosition();
                    KenshiAgentTelemetry::NativeMovementPosition position;
                    position.x = memberPosition.x;
                    position.z = memberPosition.z;
                    selectedPositions.push_back(position);
                }
            }
            if (selectedPositions.empty())
            {
                const Ogre::Vector3 selectedPosition =
                    selected->getPosition();
                KenshiAgentTelemetry::NativeMovementPosition position;
                position.x = selectedPosition.x;
                position.z = selectedPosition.z;
                selectedPositions.push_back(position);
            }
            std::vector<KnownMapDestinationSnapshot> destinations;
            CollectKnownMapDestinations(
                selectedPositions,
                destinations);
            knownMapDestinationsTruncated =
                destinations.size() > MAX_KNOWN_MAP_DESTINATIONS;
            const size_t emitCount =
                destinations.size() < MAX_KNOWN_MAP_DESTINATIONS
                    ? destinations.size()
                    : MAX_KNOWN_MAP_DESTINATIONS;
            for (size_t index = 0; index < emitCount; ++index)
            {
                if (index > 0)
                    json << ",";
                const KnownMapDestinationSnapshot& destination =
                    destinations[index];
                json << "{";
                json << "\"id\":\""
                     << JsonEscape(destination.id) << "\",";
                json << "\"name\":\""
                     << JsonEscape(destination.name) << "\",";
                json << "\"has_gates\":"
                     << JsonBool(destination.hasGates) << ",";
                json << "\"distance\":"
                     << destination.distance;
                json << "}";
            }
        }
        json << "],\"known_map_destinations_complete\":"
             << JsonListedInFull(
                    lookedAround && shou != NULL && shou->townList != NULL,
                    !knownMapDestinationsTruncated)
             << ",";
        json << "\"warnings\":["
             << "\"Partial telemetry only: getting-eaten state, "
             << "distant world state, and click-target occlusion "
             << "are not exported or validated. "
             << "The food_items scalar is not authoritative over the named inventory list. "
             << "A visible nearby entity is rendered inside the current viewport, but "
             << "geometry can still occlude it or intercept a click.\"";
        if (g_shopTraderRegistryOverflow)
        {
            json << ",\"The live ShopTrader registry exceeded its bounded capacity; "
                 << "shop_inventory_owner is incomplete.\"";
        }
        json
             << "]";
        json << "}";
        return json.str();
    }

    std::string BuildTitleSnapshot()
    {
        std::ostringstream json;
        json.imbue(std::locale::classic());
        json << std::setprecision(7);

        json << "{";
        json << "\"protocol_version\":\"" << PROTOCOL_VERSION << "\",";
        json << "\"sequence\":" << ++g_sequence << ",";
        json << "\"captured_at\":\"" << UtcNowIso8601() << "\",";
        json << "\"source\":\"kenshilib-plugin-title\",";
        // Published here too, because a command sent to the menu has to be
        // fenced against the same session as one sent in game. Omitting it
        // meant `continue_game` could not be addressed at all: the request
        // needs an identity to carry and telemetry offered none.
        json << "\"identity_session_id\":\""
             << IdentitySessionId() << "\",";
        json << "\"capabilities\":[\"ui.visible_controls\","
                "\"control.continue_game\",\"control.load_game\","
                "\"control.new_game\"],";
        json << "\"game\":{\"loaded\":false},";
        json << "\"ui\":{";
        json << "\"active_screen\":\"title\",";
        json << "\"visible_controls\":";
        bool visibleControlsComplete = false;
        const bool visibleControlsAvailable =
            AppendVisibleUIControls(
                json,
                false,
                visibleControlsComplete,
                NULL);
        json << ",\"visible_controls_complete\":";
        if (visibleControlsAvailable)
            json << JsonBool(visibleControlsComplete);
        else
            json << "null";
        json << ",\"context_inventory_target_id\":null";
        json << "},";
        // The real block, not a placeholder. The menu accepts commands now,
        // so reporting `available: false` with no command records here would
        // hide both the capability and every verdict it produces -- a command
        // could be pressed and nothing would say whether it was.
        json << "\"controller_commands\":{";
        json << "\"available\":true,";
        json << "\"commands\":[";
        AppendNativeCommandRecords(json);
        json << "],";
        json << "\"last_command_sequence\":" << g_nativeCommandSequence;
        if (!g_lastNativeCommand.empty())
        {
            json << ",\"last_command\":\""
                 << JsonEscape(g_lastNativeCommand) << "\"";
        }
        if (!g_lastNativeCommandResult.empty())
        {
            json << ",\"last_result\":\""
                 << JsonEscape(g_lastNativeCommandResult) << "\"";
        }
        json << "},";
        json << "\"active_platoon_id\":null,";
        json << "\"primary_character_id\":null,";
        json << "\"selected_character_ids\":[],";
        json << "\"selected_character_ids_complete\":false,";
        json << "\"platoons\":[],";
        json << "\"platoons_complete\":false,";
        json << "\"roster\":[],";
        json << "\"roster_complete\":false,";
        json << "\"active_shop_trader_count\":null,";
        json << "\"nearby_entities\":[],";
        json << "\"prospect_survey\":null,";
        json << "\"discovered_objects\":[],";
        json << "\"world_targets\":[],";
        json << "\"warnings\":[";
        json << "\"Title-screen snapshot: loaded-game, entity, command, and "
             << "world capabilities are intentionally unavailable.\"";
        json << "]";
        json << "}";
        return json.str();
    }

    void WriteStatus(const char* state, const char* message)
    {
        std::ostringstream json;
        json << "{\"state\":\"" << JsonEscape(state)
             << "\",\"message\":\"" << JsonEscape(message)
             << "\",\"captured_at\":\"" << UtcNowIso8601() << "\"}";
        std::string error;
        KenshiAgentTelemetry::AtomicWriteUtf8(
            g_outputDirectory,
            L"plugin_status.json",
            json.str(),
            error);
    }

    void Sample(PlayerInterface* player, bool titleOnly)
    {
        if (g_sampling)
            return;
        SamplingGuard samplingGuard(g_sampling);
        try
        {
            std::string error;
            const std::string snapshot =
                titleOnly ? BuildTitleSnapshot() : BuildSnapshot(player);
            if (!KenshiAgentTelemetry::AtomicWriteUtf8(
                    g_outputDirectory,
                    L"telemetry.latest.json",
                    snapshot,
                    error))
            {
                ErrorLog(std::string("KenshiAgentTelemetry write failed: ") + error);
            }
        }
        catch (const std::exception& exception)
        {
            ErrorLog(
                std::string("KenshiAgentTelemetry sample failed: ") +
                exception.what());
        }
        catch (...)
        {
            ErrorLog("KenshiAgentTelemetry sample failed: unknown exception.");
        }
    }

    // Whether the request file has been replaced since the last look.
    //
    // The transport used to be "write the file, then press ctrl+shift+f10", so
    // dispatching a native command required sending keystrokes to the game.
    // That one keystroke was the last reason the agent needed the desktop at
    // all: every operation that moved a pointer has been retired, and without
    // this the input subsystem exists solely to tap a hotkey at itself.
    //
    // Watching the file is the same handshake with the middleman removed. The
    // update hook already runs every frame on the game thread, which is exactly
    // where a request has to be read anyway.
    KenshiAgentTelemetry::RequestFileWatch::Stamp NativeCommandRequestStamp()
    {
        if (g_outputDirectory.empty())
            return 0;
        std::wstring path = g_outputDirectory;
        if (!path.empty() && path[path.size() - 1] != L'\\')
            path += L'\\';
        path += NATIVE_COMMAND_REQUEST_FILE_W;

        WIN32_FILE_ATTRIBUTE_DATA attributes;
        if (!GetFileAttributesExW(
                path.c_str(),
                GetFileExInfoStandard,
                &attributes))
        {
            return 0;
        }
        const FILETIME& written = attributes.ftLastWriteTime;
        return (static_cast<KenshiAgentTelemetry::RequestFileWatch::Stamp>(
                    written.dwHighDateTime) << 32) |
            written.dwLowDateTime;
    }

    bool NativeCommandRequestChanged()
    {
        return g_requestFileWatch.Changed(NativeCommandRequestStamp());
    }

    void PlayerInterfaceUpdateHook(PlayerInterface* player)
    {
        g_originalPlayerInterfaceUpdate(player);
        // Engine-native follow is reasserted because vanilla camera panning
        // clears it. Keeping the camera center on the command owner also keeps
        // terrain and interactable streaming aligned with native movement.
        MaintainCameraFollowForActiveCommand(player);
        MonitorPartiesSentToTalk();
        MonitorActiveNativeCommand(player);
        if (NativeCommandRequestChanged())
            ProcessNativeCommandRequest(player);

        const DWORD now = GetTickCount();
        if (ou != NULL &&
            ou->initialized &&
            player != NULL &&
            now - g_lastSnapshotTick >=
                KenshiAgentTelemetry::TELEMETRY_SNAPSHOT_INTERVAL_MS)
        {
            g_lastSnapshotTick = now;
            CompletePendingTitleTransitionAcknowledgement();
            Sample(player, false);
            // The snapshot just published the title-transition acknowledgement
            // beside the new session. Later resets must not carry it again.
            g_titleTransitionAcknowledgementPending = false;
        }
    }

    // One menu press, from the main menu, with no world yet.
    //
    // The in-game path processes commands from `PlayerInterface::update`, which
    // does not run here -- which is why `controller_commands.available` read false on
    // the title screen and every launch had to be clicked.
    void ProcessTitleScreenCommandRequest(TitleScreen* titleScreen)
    {
        std::string payload;
        std::string readError;
        if (!KenshiAgentTelemetry::ReadUtf8Bounded(
                g_outputDirectory,
                NATIVE_COMMAND_REQUEST_FILE_W,
                MAX_NATIVE_COMMAND_BYTES,
                payload,
                readError))
        {
            return;
        }
        NativeCommandRequest request;
        std::string rejection;
        if (!ParseNativeCommandRequest(payload, request, rejection))
            return;
        if (!KenshiAgentTelemetry::NativeCommandDrivesTitleScreen(request.command))
            return;
        if (FindNativeAcknowledgement(request.commandId) >= 0)
            return;
        if (request.controlMode != "native_assisted")
        {
            RejectNativeCommand(request, "wrong_control_mode");
            return;
        }
        if (request.identitySessionId != IdentitySessionId())
        {
            RejectNativeCommand(request, "identity_session_mismatch");
            return;
        }
        if (titleScreen == NULL)
        {
            RejectNativeCommand(request, "title_screen_absent");
            return;
        }
        TitleScreenActionFunction press = NULL;
        SaveManager* saves = NULL;
        if (request.command == "continue_game")
        {
            press = TitleScreenReach::ResolveContinue();
            if (press == NULL)
            {
                RejectNativeCommand(request, "title_screen_action_unavailable");
                return;
            }
        }
        else
        {
            saves = SaveManager::getSingleton();
            if (saves == NULL)
            {
                RejectNativeCommand(request, "save_manager_unavailable");
                return;
            }
        }
        // Accepted means Kenshi received the transition request. The next
        // loaded-world telemetry is the proof that it completed; GameWorld
        // reset intentionally starts a new identity session. This exact record
        // is carried into the first loaded-world frame, then retired.
        AddNativeAcknowledgement(
            request, "accepted", "title_screen_action_issued", true, false);
        g_titleTransitionAcknowledgementPending = true;
        g_lastNativeCommand = request.command;
        g_lastNativeCommandResult = "title_screen_action_issued";
        if (press != NULL)
        {
            // The handler takes the widget that raised the event. There is no
            // synthetic widget here, so NULL is the exact honest argument.
            press(titleScreen, NULL);
        }
        else if (request.command == "load_game")
            saves->load(request.saveName);
        else
            saves->newGame(request.gameStartId);
    }

    void TitleScreenUpdateHook(TitleScreen* titleScreen)
    {
        g_originalTitleScreenUpdate(titleScreen);
        if (NativeCommandRequestChanged())
            ProcessTitleScreenCommandRequest(titleScreen);
        const DWORD now = GetTickCount();
        if ((ou == NULL || !ou->initialized) &&
            now - g_lastSnapshotTick >=
                KenshiAgentTelemetry::TELEMETRY_SNAPSHOT_INTERVAL_MS)
        {
            g_lastSnapshotTick = now;
            Sample(NULL, true);
        }
    }
}

__declspec(dllexport) void startPlugin()
{
    g_processGeneration = CreateProcessGeneration();
    ResetSessionState();
    g_outputDirectory = KenshiAgentTelemetry::ResolveTelemetryDirectory();
    // Before anything is published: a request can only be meant for this
    // session if it is written after this session has said it exists.
    g_requestFileWatch.Arm(NativeCommandRequestStamp());
    WriteStatus(
        "starting",
        "Installing Kenshi title/player/context telemetry and ShopTrader lifecycle hooks.");

    const KenshiLib::HookStatus contextMenuStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&ContextMenu::showContextMenu),
        ContextMenuShowHook,
        &g_originalContextMenuShow);
    if (contextMenuStatus != KenshiLib::SUCCESS)
    {
        ErrorLog(
            "KenshiAgentTelemetry: could not hook ContextMenu::showContextMenu.");
        WriteStatus("error", "Could not hook ContextMenu::showContextMenu.");
        return;
    }

    // Not fatal. Without this hook a menu probe would draw a real menu over the
    // player's screen twice a second, so `ProbeMenuOrders` refuses to run at
    // all and every target reports `advertised_tasks_probed` false -- "not
    // asked", which the binding and the affordance already fail closed on.
    // Losing the orders is the correct trade against taking over the display.
    const KenshiLib::HookStatus contextMenuGUIStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&ContextMenuGUI::show),
        ContextMenuGUIShowHook,
        &g_originalContextMenuGUIShow);
    g_contextMenuProbeInstalled = contextMenuGUIStatus == KenshiLib::SUCCESS;
    if (!g_contextMenuProbeInstalled)
    {
        ErrorLog(
            "KenshiAgentTelemetry: could not hook ContextMenuGUI::show; "
            "silent order probing is unavailable this session.");
    }

    // Not fatal. Without these two an order nobody can carry out ends as
    // `movement_stalled` ten seconds later, with no word on why.
    const KenshiLib::HookStatus checkOrderStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&Character::checkPlayerOrderForProblems),
        CheckOrderHook,
        &g_originalCheckOrder);
    const KenshiLib::HookStatus characterSayStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&Character::_NV_say_WithARepeatLimiter),
        CharacterSayHook,
        &g_originalCharacterSay);
    if (checkOrderStatus != KenshiLib::SUCCESS ||
        characterSayStatus != KenshiLib::SUCCESS)
    {
        ErrorLog(
            "KenshiAgentTelemetry: could not listen to Kenshi's order check; "
            "orders people refuse are not explained this session.");
    }

    const KenshiLib::HookStatus updateStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&PlayerInterface::update),
        PlayerInterfaceUpdateHook,
        &g_originalPlayerInterfaceUpdate);

    if (updateStatus != KenshiLib::SUCCESS)
    {
        ErrorLog("KenshiAgentTelemetry: could not hook PlayerInterface::update.");
        WriteStatus("error", "Could not hook PlayerInterface::update.");
        return;
    }

    const KenshiLib::HookStatus titleStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&TitleScreen::_NV_update),
        TitleScreenUpdateHook,
        &g_originalTitleScreenUpdate);
    if (titleStatus != KenshiLib::SUCCESS)
    {
        ErrorLog("KenshiAgentTelemetry: could not hook TitleScreen::update.");
        WriteStatus("error", "Could not hook TitleScreen::update.");
        return;
    }

    const KenshiLib::HookStatus constructorStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&ShopTrader::_CONSTRUCTOR),
        ShopTraderConstructorHook,
        &g_originalShopTraderConstructor);
    const KenshiLib::HookStatus destructorStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&ShopTrader::_DESTRUCTOR),
        ShopTraderDestructorHook,
        &g_originalShopTraderDestructor);
    const KenshiLib::HookStatus worldResetStatus = KenshiLib::AddHook(
        KenshiLib::GetRealAddress(&GameWorld::resetGame),
        GameWorldResetHook,
        &g_originalGameWorldReset);
    g_shopTraderRegistryReady =
        constructorStatus == KenshiLib::SUCCESS &&
        destructorStatus == KenshiLib::SUCCESS &&
        worldResetStatus == KenshiLib::SUCCESS;
    if (!g_shopTraderRegistryReady)
    {
        ErrorLog(
            "KenshiAgentTelemetry: ShopTrader lifecycle hooks unavailable; "
            "exact session-scoped shop-owner telemetry disabled.");
    }

    DebugLog(
        "KenshiAgentTelemetry: Kenshi title/player/context telemetry hooks installed.");
    WriteStatus(
        "ready",
        g_shopTraderRegistryReady
            ? "Kenshi title/player/context telemetry and session-scoped ShopTrader lifecycle hooks installed."
            : "Kenshi title/player/context telemetry installed; exact session-scoped ShopTrader registry unavailable.");
}
