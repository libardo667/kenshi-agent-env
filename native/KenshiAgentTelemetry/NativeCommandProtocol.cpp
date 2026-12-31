#include "NativeCommandProtocol.h"

#include <boost/property_tree/json_parser.hpp>
#include <boost/property_tree/ptree.hpp>

#include <cctype>
#include <exception>
#include <iomanip>
#include <locale>
#include <set>
#include <sstream>

namespace
{
#define ARRAY_COUNT(a) (static_cast<unsigned int>(sizeof(a) / sizeof((a)[0])))

    bool HasOnlyKeys(
        const boost::property_tree::ptree& tree,
        const char* const* allowed,
        unsigned int allowedCount)
    {
        unsigned int count = 0;
        for (boost::property_tree::ptree::const_iterator it = tree.begin();
             it != tree.end();
             ++it)
        {
            bool found = false;
            for (unsigned int index = 0; index < allowedCount; ++index)
            {
                if (it->first == allowed[index])
                {
                    found = true;
                    break;
                }
            }
            if (!found)
                return false;
            ++count;
        }
        return count == allowedCount;
    }

    bool IsLeaf(const boost::property_tree::ptree& tree)
    {
        return tree.empty() && !tree.data().empty();
    }

    std::string JsonEscape(const std::string& value)
    {
        std::ostringstream escaped;
        for (std::string::const_iterator it = value.begin();
             it != value.end();
             ++it)
        {
            const unsigned char character =
                static_cast<unsigned char>(*it);
            switch (character)
            {
            case '"':
                escaped << "\\\"";
                break;
            case '\\':
                escaped << "\\\\";
                break;
            case '\b':
                escaped << "\\b";
                break;
            case '\f':
                escaped << "\\f";
                break;
            case '\n':
                escaped << "\\n";
                break;
            case '\r':
                escaped << "\\r";
                break;
            case '\t':
                escaped << "\\t";
                break;
            default:
                if (character < 0x20)
                {
                    escaped << "\\u"
                            << std::hex
                            << std::setw(4)
                            << std::setfill('0')
                            << static_cast<unsigned int>(character)
                            << std::dec
                            << std::setfill(' ');
                }
                else
                {
                    escaped << static_cast<char>(character);
                }
                break;
            }
        }
        return escaped.str();
    }
}

namespace KenshiAgentTelemetry
{
    NativeCommandRequest::NativeCommandRequest()
        : basedOnTelemetrySequence(0),
          bearingDegrees(0.0),
          distanceUnits(0.0),
          minimumOutputQuantity(1),
          slotX(0),
          slotY(0),
          dialogueOptionIndex(-1),
          pauseRequested(false),
          speedMultiplier(0.0),
          quantity(0),
          unitPrice(0)
    {
    }

    NativeCommandAcknowledgement::NativeCommandAcknowledgement()
        : bearingDegrees(0.0),
          distanceUnits(0.0),
          minimumOutputQuantity(1),
          slotX(0),
          slotY(0),
          dialogueOptionIndex(-1),
          basedOnTelemetrySequence(0),
          acknowledgedAtTelemetrySequence(0),
          acceptedAtTelemetrySequence(0),
          terminalAtTelemetrySequence(0),
          hasAcceptedSequence(false),
          hasTerminalSequence(false)
    {
    }

    bool IsKnownNativeCommand(const std::string& command)
    {
        return NativeCommandNamesTarget(command) ||
               NativeCommandCarriesDirection(command) ||
               NativeCommandControlsTime(command) ||
               NativeCommandDrivesTitleScreen(command) ||
               NativeCommandClosesWindows(command) ||
               command == "exit_current_building" ||
               command == "survey_local_resources";
    }

    // The main menu, before any world exists. Continue uses the title handler;
    // exact save and Game Start identities go through SaveManager. This keeps
    // the whole supported launch path native even though TitleScreen::newGame
    // itself has no exported address.
    bool NativeCommandDrivesTitleScreen(const std::string& command)
    {
        return command == "continue_game" ||
               command == "load_game" ||
               command == "new_game";
    }

    // One planner-owned exit for the blocking interface families the controller
    // can cause or observe. The old trade-only recovery verb is deliberately
    // absent: every consumer moves to the general lifecycle atomically.
    bool NativeCommandClosesWindows(const std::string& command)
    {
        // Both are parameter-free global UI controls. Confirmation is kept a
        // distinct command because generic closure can discard a recruitment.
        return command == "close_active_interface" ||
               command == "confirm_character_editor";
    }

    // Pausing and setting speed are `GameWorld::userPause` and
    // `GameWorld::setGameSpeed`, not keystrokes. They name no target and carry
    // no bearing, so they are their own shape rather than a target command with
    // its target left out.
    bool NativeCommandControlsTime(const std::string& command)
    {
        return command == "pause" || command == "set_speed";
    }

    // A survey borrows the clock and has a window of its own on the way, which
    // the mod reads and closes. Dropping it halfway would leave that window to
    // open over whatever came next. It is over within thirty seconds.
    //
    // Nothing else needs the next command to wait. An order replaces the one
    // before it, exactly as a second right-click does.
    bool NativeCommandMustWaitFor(
        const std::string& trackedCommand,
        const std::string& newCommand)
    {
        return trackedCommand == "survey_local_resources" &&
               !NativeCommandControlsTime(newCommand);
    }

    bool NativeCommandCarriesDirection(const std::string& command)
    {
        return command == "move_in_direction";
    }

    // Wire-addressing shape, not operation recipient scope. Body shift names
    // the body it acts on in `target_id`; requiring a selected character would
    // make the total-loss recovery request impossible at the native edge.
    bool NativeCommandAllowsEmptySelection(const std::string& command)
    {
        return command == "shift_into_body" ||
               command == "close_active_interface" ||
               command == "confirm_character_editor" ||
               command == "activate_ui_control" ||
               command == "select_dialogue_option" ||
               NativeCommandControlsTime(command) ||
               NativeCommandDrivesTitleScreen(command);
    }

    bool NativeCommandNamesTarget(const std::string& command)
    {
        return command == "approach_confirmed_vendor" ||
               command == "move_to_character" ||
               // Diagnostic probe for the body-shift plan: moves one character
               // between the player's active platoon and the dead squad, which
               // is the same (faction, platoon) rewrite the engine performs on
               // every death. Proves whether that rewrite works on the living.
               command == "shift_body_platoon" ||
               command == "shift_into_body" ||
               command == "select_squad_member" ||
               command == "add_squad_member_to_selection" ||
               command == "remove_squad_member_from_selection" ||
               command == "select_platoon" ||
               command == "assign_character_to_platoon" ||
               command == "split_character_to_new_platoon" ||
               command == "clear_character_jobs" ||
               command == "regroup_with_squad_member" ||
               command == "travel_to_map_destination" ||
               command == "go_to_place" ||
               command == "perform_context_action" ||
               // One order, on one nearby person, named by Kenshi's own task
               // vocabulary. Deliberately not a verb per gameplay action: the
               // engine decides which orders a target affords, so attacking,
               // looting, and first aid arrive through the same command rather
               // than as three hand-written whitelists.
               command == "perform_character_order" ||
               command == "perform_object_order" ||
               command == "select_dialogue_option" ||
               command == "activate_ui_control" ||
               command == "produce_resource_output" ||
               // One inventory-model transfer between two open inventories,
               // wherever they came from. Capacity and the project's explicit
               // shop-pricing rule make looting, buying, selling, giving and
               // harvesting one command rather than five mouse paths.
               command == "transfer_item" ||
               // Both inventories at once, typed by Kenshi's own enum:
               // money_trading, looting, auto. `showInventory` opens one
               // window - a character's personal gear, the stealing view - so
               // it can never produce the state a transfer needs.
               command == "open_trade_window";
    }

    bool IsValidCommandId(const std::string& value)
    {
        if (value.size() != 36 || value.compare(0, 4, "cmd-") != 0)
            return false;
        for (size_t index = 4; index < value.size(); ++index)
        {
            const unsigned char character =
                static_cast<unsigned char>(value[index]);
            if (!std::isdigit(character) &&
                !(character >= 'a' && character <= 'f'))
            {
                return false;
            }
        }
        return true;
    }

    bool IsLowerSnakeCaseName(const std::string& value)
    {
        if (value.empty() || value.size() > 80)
            return false;
        if (value[0] < 'a' || value[0] > 'z')
            return false;
        for (size_t index = 0; index < value.size(); ++index)
        {
            const char character = value[index];
            const bool lower = character >= 'a' && character <= 'z';
            const bool digit = character >= '0' && character <= '9';
            if (!lower && !digit && character != '_')
                return false;
        }
        return true;
    }

    bool IsValidSaveName(const std::string& value)
    {
        if (value.empty() || value.size() > 80)
            return false;
        const unsigned char first = static_cast<unsigned char>(value[0]);
        if (!std::isalnum(first))
            return false;
        for (size_t index = 1; index < value.size(); ++index)
        {
            const unsigned char character =
                static_cast<unsigned char>(value[index]);
            if (!std::isalnum(character) &&
                character != ' ' &&
                character != '.' &&
                character != '_' &&
                character != '-')
            {
                return false;
            }
        }
        return true;
    }

    bool IsValidGameStartId(const std::string& value)
    {
        if (value.empty() || value.size() > 80)
            return false;
        for (size_t index = 0; index < value.size(); ++index)
        {
            const char character = value[index];
            const bool lower = character >= 'a' && character <= 'z';
            const bool digit = character >= '0' && character <= '9';
            if (!lower && !digit && (index == 0 || character != '-'))
                return false;
        }
        return true;
    }

    std::string FormatStableHandleIdentity(
        unsigned long long processGeneration,
        unsigned long long sessionGeneration,
        unsigned int type,
        unsigned int container,
        unsigned int containerSerial,
        unsigned int index,
        unsigned int serial)
    {
        std::ostringstream value;
        value << "entity-"
              << std::hex << std::setfill('0')
              << std::setw(16) << processGeneration
              << "-" << std::setw(16) << sessionGeneration
              << "-" << std::setw(8) << type
              << "-" << std::setw(8) << container
              << "-" << std::setw(8) << containerSerial
              << "-" << std::setw(8) << index
              << "-" << std::setw(8) << serial;
        return value.str();
    }

    std::string FormatStableCharacterIdentity(
        unsigned long long processGeneration,
        unsigned long long sessionGeneration,
        unsigned int type,
        unsigned int container,
        unsigned int containerSerial,
        unsigned int index,
        unsigned int serial)
    {
        // Kenshi shifts a live character between handle containers when zones
        // load or body state changes. Container generations describe residency,
        // not the person, so zero them in the candidate identity. A squad move
        // can replace index and serial too; the live-character registry below
        // preserves the first candidate while the same Character object and
        // validKey remain alive.
        (void)container;
        (void)containerSerial;
        return FormatStableHandleIdentity(
            processGeneration,
            sessionGeneration,
            type,
            0U,
            0U,
            index,
            serial);
    }

    StableCharacterIdentityRegistry::Entry::Entry()
        : validKey(0)
    {
    }

    StableCharacterIdentityRegistry::Entry::Entry(
        int key,
        const std::string& value)
        : validKey(key), id(value)
    {
    }

    std::string StableCharacterIdentityRegistry::Resolve(
        unsigned long long objectAddress,
        int validKey,
        const std::string& candidateId)
    {
        if (objectAddress == 0 || candidateId.empty())
            return candidateId;
        std::map<unsigned long long, Entry>::iterator found =
            entries_.find(objectAddress);
        if (found != entries_.end() && found->second.validKey == validKey)
            return found->second.id;
        entries_[objectAddress] = Entry(validKey, candidateId);
        return candidateId;
    }

    void StableCharacterIdentityRegistry::Clear()
    {
        entries_.clear();
    }

    bool ParseNativeCommandRequest(
        const std::string& payload,
        NativeCommandRequest& request,
        std::string& rejectionReason)
    {
        static const char* const rootKeys[] = {
            "schema_version",
            "command_id",
            "command",
            "control_mode",
            "identity_session_id",
            "based_on_revision",
            "selected_character_ids",
            "target_id",
            "context_action",
            "bearing_degrees",
            "distance_units",
            "minimum_output_quantity",
            "destination_id",
            "section_name",
            "save_name",
            "game_start_id",
            "slot_x",
            "slot_y",
            "dialogue_option_index",
            "dialogue_option_text",
            "paused",
            "speed_multiplier",
            "quantity",
            "item_name",
            "unit_price"
        };
        static const char* const revisionKeys[] = {
            "telemetry_sequence",
            "frame_sequence",
            "capability_epoch",
            "observed_at_monotonic"
        };

        request = NativeCommandRequest();
        rejectionReason.clear();
        try
        {
            std::istringstream input(payload);
            boost::property_tree::ptree root;
            boost::property_tree::read_json(input, root);

            request.commandId = root.get<std::string>("command_id", "");
            request.command = root.get<std::string>("command", "");
            request.controlMode = root.get<std::string>("control_mode", "");
            request.identitySessionId =
                root.get<std::string>("identity_session_id", "");
            request.targetId = root.get<std::string>("target_id", "");
            request.contextAction =
                root.get<std::string>("context_action", "");
            request.bearingDegrees =
                root.get<double>("bearing_degrees", 0.0);
            request.distanceUnits =
                root.get<double>("distance_units", 0.0);
            request.minimumOutputQuantity =
                root.get<unsigned int>("minimum_output_quantity", 0);
            request.destinationId =
                root.get<std::string>("destination_id", "");
            request.sectionName = root.get<std::string>("section_name", "");
            request.saveName = root.get<std::string>("save_name", "");
            request.gameStartId = root.get<std::string>("game_start_id", "");
            request.slotX = root.get<int>("slot_x", -1);
            request.slotY = root.get<int>("slot_y", -1);
            request.dialogueOptionIndex =
                root.get<int>("dialogue_option_index", -2);
            request.dialogueOptionText =
                root.get<std::string>("dialogue_option_text", "");
            request.pauseRequested = root.get<bool>("paused", false);
            request.speedMultiplier =
                root.get<double>("speed_multiplier", 0.0);
            request.quantity = root.get<int>("quantity", 0);
            request.itemName = root.get<std::string>("item_name", "");
            request.unitPrice = root.get<int>("unit_price", 0);
            request.basedOnTelemetrySequence =
                root.get<unsigned long long>(
                    "based_on_revision.telemetry_sequence",
                    0);
            const boost::property_tree::ptree& selectedIds =
                root.get_child("selected_character_ids");
            if (!HasOnlyKeys(root, rootKeys, ARRAY_COUNT(rootKeys)))
            {
                rejectionReason = "malformed_request";
                return false;
            }
            if (root.get<std::string>("schema_version") != "1.6" ||
                !IsValidCommandId(request.commandId) ||
                request.command.empty() ||
                request.command.size() > 80 ||
                request.controlMode.empty() ||
                request.controlMode.size() > 80 ||
                request.identitySessionId.empty() ||
                request.identitySessionId.size() > 200 ||
                request.targetId.size() > 200 ||
                request.contextAction.size() > 80 ||
                request.minimumOutputQuantity < 1 ||
                request.minimumOutputQuantity > 10000 ||
                request.destinationId.size() > 200 ||
                request.sectionName.size() > 80 ||
                request.saveName.size() > 80 ||
                request.gameStartId.size() > 80 ||
                request.dialogueOptionText.size() > 500 ||
                request.slotX < 0 ||
                request.slotY < 0)
            {
                rejectionReason = "malformed_request";
                return false;
            }

            const boost::property_tree::ptree& revision =
                root.get_child("based_on_revision");
            if (!HasOnlyKeys(
                    revision,
                    revisionKeys,
                    ARRAY_COUNT(revisionKeys)))
            {
                rejectionReason = "malformed_request";
                return false;
            }
            request.basedOnTelemetrySequence =
                revision.get<unsigned long long>("telemetry_sequence");
            revision.get<unsigned int>("capability_epoch");
            revision.get<double>("observed_at_monotonic");
            const boost::property_tree::ptree& frameSequence =
                revision.get_child("frame_sequence");
            if (!IsLeaf(frameSequence))
            {
                rejectionReason = "malformed_request";
                return false;
            }

            // Recipient cardinality is not decided here. The operation
            // registry owns recipient scope; this parser validates only that a
            // dispatch basis is structurally coherent. A title-screen command
            // has no loaded-world selection. Body shift names its own target,
            // while interface cleanup is game-wide; both remain truthful with
            // no selected character. Every selection-addressed command still
            // names at least one selected character.
            const bool titleScreenCommand =
                NativeCommandDrivesTitleScreen(request.command);
            const bool commandAllowsEmptySelection =
                NativeCommandAllowsEmptySelection(request.command);
            if ((selectedIds.empty() &&
                 !titleScreenCommand &&
                 !commandAllowsEmptySelection) ||
                selectedIds.size() > 64)
            {
                rejectionReason = "malformed_request";
                return false;
            }
            std::set<std::string> uniqueSelectedIds;
            for (boost::property_tree::ptree::const_iterator selected =
                     selectedIds.begin();
                 selected != selectedIds.end();
                 ++selected)
            {
                const std::string selectedId = selected->second.data();
                if (!selected->first.empty() ||
                    !IsLeaf(selected->second) ||
                    selectedId.empty() ||
                    selectedId.size() > 200 ||
                    !uniqueSelectedIds.insert(selectedId).second)
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
                request.selectedCharacterIds.push_back(selectedId);
            }
            if (request.selectedCharacterIds.size() == 1)
                request.selectedCharacterId = request.selectedCharacterIds[0];

            const bool isDirection =
                NativeCommandCarriesDirection(request.command);
            const bool isTargeted =
                NativeCommandNamesTarget(request.command);
            const bool isTimeControl =
                NativeCommandControlsTime(request.command);
            const bool isTitleScreen =
                NativeCommandDrivesTitleScreen(request.command);
            const bool isWindowClose =
                NativeCommandClosesWindows(request.command);
            const bool isBuildingExit =
                !isDirection && !isTargeted && !isTimeControl &&
                !isTitleScreen && !isWindowClose &&
                IsKnownNativeCommand(request.command);
            if (isTitleScreen)
            {
                if (!request.targetId.empty() ||
                    request.bearingDegrees != 0.0 ||
                    request.distanceUnits != 0.0 ||
                    request.quantity != 0)
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
                if ((request.command == "continue_game" &&
                     (!request.saveName.empty() ||
                      !request.gameStartId.empty())) ||
                    (request.command == "load_game" &&
                     (!IsValidSaveName(request.saveName) ||
                      !request.gameStartId.empty())) ||
                    (request.command == "new_game" &&
                     (!request.saveName.empty() ||
                      !IsValidGameStartId(request.gameStartId))))
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isWindowClose)
            {
                if (!request.targetId.empty() ||
                    request.bearingDegrees != 0.0 ||
                    request.distanceUnits != 0.0 ||
                    request.quantity != 0)
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isTimeControl)
            {
                // Kenshi takes a multiplier; the gears above it are ours. A
                // pause carries none, and a speed must name a positive one.
                const bool isPause = request.command == "pause";
                if (!request.targetId.empty() ||
                    request.bearingDegrees != 0.0 ||
                    request.distanceUnits != 0.0 ||
                    (isPause && request.speedMultiplier != 0.0) ||
                    (!isPause &&
                     !(request.speedMultiplier > 0.0 &&
                       request.speedMultiplier <= 1000.0)))
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isDirection)
            {
                if (!request.targetId.empty() ||
                    !(request.bearingDegrees >= 0.0) ||
                    !(request.bearingDegrees < 360.0) ||
                    !(request.distanceUnits > 0.0) ||
                    !(request.distanceUnits <= 2000.0))
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isBuildingExit)
            {
                if (!request.targetId.empty() ||
                    request.bearingDegrees != 0.0 ||
                    request.distanceUnits != 0.0)
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isTargeted &&
                     (request.targetId.empty() ||
                      request.bearingDegrees != 0.0 ||
                      request.distanceUnits != 0.0))
            {
                rejectionReason = "malformed_request";
                return false;
            }
            else if (!isTargeted)
            {
                rejectionReason = "malformed_request";
                return false;
            }
            // A transfer always says how many of what; nothing else has goods.
            if (request.command == "transfer_item"
                    ? request.quantity < 1 || request.itemName.empty() ||
                          request.itemName.size() > 800
                    : request.quantity != 0 || !request.itemName.empty() ||
                          request.unitPrice != 0)
            {
                rejectionReason = "malformed_request";
                return false;
            }
            if (request.command != "produce_resource_output" &&
                request.minimumOutputQuantity != 1)
            {
                rejectionReason = "malformed_request";
                return false;
            }
            if (request.command == "assign_character_to_platoon" &&
                (request.destinationId.empty() ||
                 request.destinationId == request.targetId ||
                 !request.sectionName.empty()))
            {
                rejectionReason = "malformed_request";
                return false;
            }
            const bool isContextAction =
                request.command == "perform_context_action";
            const bool isCharacterOrder =
                request.command == "perform_character_order";
            const bool isObjectOrder =
                request.command == "perform_object_order";
            // Kenshi's own TradeWindowType rides in the action field, so a
            // pairing always says which kind it is. This rule is stated here
            // and again in Python's `NATIVE_COMMANDS_NAMING_AN_ACTION`, and
            // adding the command to one and not the other is exactly how a
            // well-formed request came back `malformed_request` three runs in
            // a row.
            const bool isTradeWindow =
                request.command == "open_trade_window";
            const bool isDialogueOption =
                request.command == "select_dialogue_option";
            if (isContextAction)
            {
                if (request.contextAction != "operate" &&
                    request.contextAction != "first_aid")
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (isCharacterOrder || isObjectOrder || isTradeWindow)
            {
                // The order is named, not enumerated here: the plugin resolves
                // it against Kenshi's task vocabulary and then asks Kenshi
                // whether it applies to this target. Validating the shape is
                // this layer's job; validating the meaning is the engine's.
                if (request.contextAction.empty() ||
                    !IsLowerSnakeCaseName(request.contextAction))
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (!request.contextAction.empty())
            {
                rejectionReason = "malformed_request";
                return false;
            }
            if (isDialogueOption)
            {
                if (request.dialogueOptionIndex < 0 ||
                    request.dialogueOptionIndex > 63 ||
                    request.dialogueOptionText.empty())
                {
                    rejectionReason = "malformed_request";
                    return false;
                }
            }
            else if (request.dialogueOptionIndex != -1 ||
                     !request.dialogueOptionText.empty())
            {
                rejectionReason = "malformed_request";
                return false;
            }
            if (!isTitleScreen &&
                (!request.saveName.empty() || !request.gameStartId.empty()))
            {
                rejectionReason = "malformed_request";
                return false;
            }
        }
        catch (const std::exception&)
        {
            rejectionReason = "malformed_request";
            return false;
        }
        return true;
    }

    std::string SerializeNativeCommandAcknowledgement(
        const NativeCommandAcknowledgement& acknowledgement)
    {
        std::ostringstream json;
        json.imbue(std::locale::classic());
        json << std::setprecision(17);
        json << "{";
        json << "\"command_id\":\""
             << JsonEscape(acknowledgement.commandId) << "\",";
        json << "\"command\":\""
             << JsonEscape(acknowledgement.command) << "\",";
        json << "\"status\":\""
             << JsonEscape(acknowledgement.status) << "\",";
        json << "\"reason\":\""
             << JsonEscape(acknowledgement.reason) << "\",";
        json << "\"target_id\":\""
             << JsonEscape(acknowledgement.targetId) << "\",";
        json << "\"context_action\":\""
             << JsonEscape(acknowledgement.contextAction) << "\",";
        json << "\"bearing_degrees\":"
             << acknowledgement.bearingDegrees << ",";
        json << "\"distance_units\":"
             << acknowledgement.distanceUnits << ",";
        json << "\"minimum_output_quantity\":"
             << acknowledgement.minimumOutputQuantity << ",";
        json << "\"destination_id\":\""
             << JsonEscape(acknowledgement.destinationId) << "\",";
        json << "\"section_name\":\""
             << JsonEscape(acknowledgement.sectionName) << "\",";
        json << "\"save_name\":\""
             << JsonEscape(acknowledgement.saveName) << "\",";
        json << "\"game_start_id\":\""
             << JsonEscape(acknowledgement.gameStartId) << "\",";
        json << "\"slot_x\":" << acknowledgement.slotX << ",";
        json << "\"slot_y\":" << acknowledgement.slotY << ",";
        json << "\"dialogue_option_index\":"
             << acknowledgement.dialogueOptionIndex << ",";
        json << "\"dialogue_option_text\":\""
             << JsonEscape(acknowledgement.dialogueOptionText) << "\",";
        json << "\"selected_character_ids\":[";
        if (!acknowledgement.selectedCharacterIds.empty())
        {
            for (unsigned int index = 0;
                 index < acknowledgement.selectedCharacterIds.size();
                 ++index)
            {
                if (index > 0)
                    json << ",";
                json << "\""
                     << JsonEscape(acknowledgement.selectedCharacterIds[index])
                     << "\"";
            }
        }
        else if (!acknowledgement.selectedCharacterId.empty())
        {
            json << "\""
                 << JsonEscape(acknowledgement.selectedCharacterId)
                 << "\"";
        }
        json << "],";
        json << "\"refusals\":[";
        for (size_t index = 0;
             index < acknowledgement.refusals.size();
             ++index)
        {
            const NativeOrderRefusal& refusal = acknowledgement.refusals[index];
            if (index > 0)
                json << ",";
            json << "{\"character_id\":\""
                 << JsonEscape(refusal.characterId)
                 << "\",\"character_name\":\""
                 << JsonEscape(refusal.characterName)
                 << "\",\"line\":\"" << JsonEscape(refusal.line) << "\"}";
        }
        json << "],";
        json << "\"based_on_telemetry_sequence\":"
             << acknowledgement.basedOnTelemetrySequence << ",";
        json << "\"acknowledged_at_telemetry_sequence\":"
             << acknowledgement.acknowledgedAtTelemetrySequence;
        if (acknowledgement.hasAcceptedSequence)
        {
            json << ",\"accepted_at_telemetry_sequence\":"
                 << acknowledgement.acceptedAtTelemetrySequence;
        }
        if (acknowledgement.hasTerminalSequence)
        {
            json << ",\"terminal_at_telemetry_sequence\":"
                 << acknowledgement.terminalAtTelemetrySequence;
        }
        json << "}";
        return json.str();
    }
}
