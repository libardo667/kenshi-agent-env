    typedef void (*PlayerInterfaceUpdateFunction)(PlayerInterface*);
    typedef void (*TitleScreenUpdateFunction)(TitleScreen*);
    typedef void (*GameWorldResetFunction)(GameWorld*);
    typedef void (*ContextMenuShowFunction)(ContextMenu*, bool, RootObject*);
    typedef bool (*CheckOrderFunction)(Character*, TaskType, RootObject*);
    typedef void (*CharacterSayFunction)(Character*, const std::string&);
    typedef void (*ContextMenuGUIShowFunction)(
        ContextMenuGUI*,
        const lektor<int>&,
        const std::string&,
        bool);
    typedef ShopTrader* (*ShopTraderConstructorFunction)(ShopTrader*, Character*);
    typedef void (*ShopTraderDestructorFunction)(ShopTrader*);

    struct TrackedShopTrader
    {
        ShopTrader* object;
        Character* owner;
    };

    // What the active command's target handle actually is.
    //
    // This was inferred, not recorded: monitoring asked
    // `expectedTask == FIRST_AID_ORDER` to decide whether the target was a
    // squad character or a building, so a task value stood in for a target
    // kind. A character order is neither, and it inherited the building branch
    // -- `targetHandle.getBuilding()` on a character handle returns NULL, and
    // the order was cancelled as `target_lifetime_changed` on the very update
    // after Kenshi had accepted and obeyed it. The two characters really did
    // enter combat; the plug-in then reported the target had ceased to exist.
    //
    // Recording the kind removes the inference. A new command that names a new
    // kind of target has to say so, and monitoring dispatches on what it said.
    enum NativeCommandTargetKind
    {
        NATIVE_TARGET_NONE,
        NATIVE_TARGET_BUILDING,
        NATIVE_TARGET_SQUAD_CHARACTER,
        NATIVE_TARGET_NEARBY_CHARACTER,
        NATIVE_TARGET_WORLD_OBJECT
    };

    struct ActiveNativeCommand
    {
        bool active;
        std::string commandId;
        std::string command;
        std::string targetId;
        // The other side of a two-sided command. A trade window is only open
        // when *both* requested owners are, so the pair has to be remembered to
        // be checked.
        std::string destinationId;
        std::string selectedCharacterId;
        std::vector<std::string> selectedCharacterIds;
        hand targetHandle;
        hand selectedHandle;
        // A walk has no conversation to open, so it cannot be judged finished
        // the way an approach is. It finishes by arriving.
        bool isWalk;
        bool hasFixedDestination;
        bool isMapTravel;
        bool isSquadRegroup;
        bool mapInteriorOrderIssued;
        // A parameter-free building exit succeeds after the selected character
        // remains outside every building or tightly reaches the native-resolved
        // outside-door point. Kenshi can retain its indoor handle across a
        // visually complete doorway traversal.
        bool isBuildingExit;
        // Going into a building, or up to its door when nobody can walk in.
        bool isPlaceVisit;
        bool placeOpenToWalkIn;
        bool isContextAction;
        // A trade window is asked for, not opened on the spot: `showTradeWindow`
        // records the request and the GUI pairs the windows on a later update.
        bool isTradeWindowPending;
        DWORD tradeWindowStartedTick;
        // One exact reply from the current ordered conversation. Completion
        // belongs to a later UI update that proves the conversation advanced.
        bool isDialogueOptionPending;
        std::string dialogueOptionText;
        std::vector<std::string> dialogueOptionsBefore;
        DWORD dialogueOptionStartedTick;
        // Recruitment is not complete until the mandatory character editor's
        // exact CONFIRM event has produced a later frame outside editor mode.
        bool isCharacterEditorConfirmationPending;
        DWORD characterEditorConfirmationStartedTick;
        // `showT` begins Kenshi's timed prospecting lifecycle. The result
        // window appears only after its progress bar finishes, so capture and
        // close belong to later update frames rather than request dispatch.
        bool isProspectingSurveyPending;
        bool prospectingResultObserved;
        // Prospecting progress advances with Kenshi's world clock. When this
        // command finds a paused world it owns the temporary 1x resume and
        // must restore pause before publishing any terminal.
        bool prospectingPlaybackOwned;
        DWORD prospectingStartedTick;
        DWORD prospectingHiddenSinceTick;
        NativeCommandTargetKind targetKind;
        bool isResourceProduction;
        bool resourceTaskObserved;
        bool resourceTaskIssuedByCommand;
        bool resourceTaskReleaseRequested;
        KenshiAgentTelemetry::ResourceTaskReleaseConfirmationWindow
            resourceTaskReleaseWindow;
        unsigned int minimumOutputQuantity;
        TaskType expectedTask;
        // One uninterrupted pause may mean an abandoned movement order, but
        // short paused gaps are how the stop-motion controller safely pulses.
        KenshiAgentTelemetry::NativeMovementPauseWindow pauseWindow;
        KenshiAgentTelemetry::NativeMovementStallWindow stallWindow;
        KenshiAgentTelemetry::NativeOutdoorConfirmationWindow outdoorWindow;
        float originX;
        float originZ;
        float destinationX;
        float destinationY;
        float destinationZ;
        // Kenshi sometimes drops an order to walk partway.
        KenshiAgentTelemetry::NativeWalkOnRecord sentOnFrom;
    };

    PlayerInterfaceUpdateFunction g_originalPlayerInterfaceUpdate = NULL;
    TitleScreenUpdateFunction g_originalTitleScreenUpdate = NULL;
    GameWorldResetFunction g_originalGameWorldReset = NULL;
    ContextMenuShowFunction g_originalContextMenuShow = NULL;
    ContextMenuGUIShowFunction g_originalContextMenuGUIShow = NULL;
    // Set only for the duration of one silent probe, and only ever on the
    // thread already inside `PlayerInterface::update`.
    bool g_contextMenuProbeActive = false;
    bool g_contextMenuProbeInstalled = false;
    CheckOrderFunction g_originalCheckOrder = NULL;
    CharacterSayFunction g_originalCharacterSay = NULL;
    // Listens only while the mod gives an order, so what the player orders by
    // hand is never taken for an answer to it.
    KenshiAgentTelemetry::NativeOrderRefusals g_orderRefusals;
    ShopTraderConstructorFunction g_originalShopTraderConstructor = NULL;
    ShopTraderDestructorFunction g_originalShopTraderDestructor = NULL;
    TrackedShopTrader g_trackedShopTraders[MAX_TRACKED_SHOP_TRADERS];
    unsigned int g_trackedShopTraderCount = 0;
    bool g_shopTraderRegistryReady = false;
    bool g_shopTraderRegistryOverflow = false;
    unsigned long long g_sequence = 0;
    DWORD g_lastSnapshotTick = 0;
    bool g_sampling = false;
    unsigned long long g_processGeneration = 0;
    unsigned long long g_sessionGeneration = 0;
    KenshiAgentTelemetry::StableCharacterIdentityRegistry
        g_playerCharacterIdentityRegistry;
    unsigned long long g_nativeCommandSequence = 0;
    std::string g_lastNativeCommand;
    std::string g_lastNativeCommandResult;
    std::string g_lastNativeCommandTarget;
    std::string g_lastNativeCommandTargetId;
    NativeCommandAcknowledgement
        g_nativeAcknowledgements[MAX_NATIVE_ACKNOWLEDGEMENTS];
    unsigned int g_nativeAcknowledgementCount = 0;
    // A title transition changes identity sessions before the ordinary
    // snapshot cadence can publish its accepted record. Retain exactly that
    // one record through reset(s) until the first loaded-world frame emits it.
    bool g_titleTransitionAcknowledgementPending = false;
    ActiveNativeCommand g_activeNativeCommand;
    // Who was told to talk to somebody together, until one of them does. It
    // outlives the command, which can end as soon as Kenshi takes the order up.
    std::vector<KenshiAgentTelemetry::SentToTalk<hand> > g_sentToTalk;
    // Body-shift probe only: the last body released out of the active
    // roster, so it can be seized back without searching a roster it left.
    hand g_shiftProbeReleased;
    KenshiAgentTelemetry::RuntimeContextMenuTargetOwnership
        g_runtimeContextMenuTarget;
    std::wstring g_outputDirectory;
    // Notices a new native command request without the agent pressing a key at
    // the game.
    KenshiAgentTelemetry::RequestFileWatch g_requestFileWatch;

    class SamplingGuard
    {
    public:
        explicit SamplingGuard(bool& sampling)
            : sampling_(sampling)
        {
            sampling_ = true;
        }

        ~SamplingGuard()
        {
            sampling_ = false;
        }

    private:
        SamplingGuard(const SamplingGuard&);
        SamplingGuard& operator=(const SamplingGuard&);
        bool& sampling_;
    };

    void ResetSessionState()
    {
        NativeCommandAcknowledgement titleTransitionAcknowledgement;
        const bool preserveTitleTransitionAcknowledgement =
            g_titleTransitionAcknowledgementPending &&
            g_nativeAcknowledgementCount > 0;
        if (preserveTitleTransitionAcknowledgement)
        {
            titleTransitionAcknowledgement =
                g_nativeAcknowledgements[g_nativeAcknowledgementCount - 1];
        }
        ++g_sessionGeneration;
        if (g_sessionGeneration == 0)
            g_sessionGeneration = 1;
        g_playerCharacterIdentityRegistry.Clear();
        g_trackedShopTraderCount = 0;
        g_shopTraderRegistryOverflow = false;
        g_nativeCommandSequence = 0;
        g_lastNativeCommand.clear();
        g_lastNativeCommandResult.clear();
        g_lastNativeCommandTarget.clear();
        g_lastNativeCommandTargetId.clear();
        g_nativeAcknowledgementCount = 0;
        if (preserveTitleTransitionAcknowledgement)
        {
            g_nativeAcknowledgements[0] = titleTransitionAcknowledgement;
            g_nativeAcknowledgementCount = 1;
            g_nativeCommandSequence = 1;
            g_lastNativeCommand = titleTransitionAcknowledgement.command;
            g_lastNativeCommandResult = titleTransitionAcknowledgement.reason;
            g_lastNativeCommandTargetId =
                titleTransitionAcknowledgement.targetId;
        }
        KenshiAgentTelemetry::UpdateRuntimeContextMenuTargetOwnership(
            g_runtimeContextMenuTarget,
            false,
            false,
            "",
            "");
        g_activeNativeCommand.active = false;
        g_activeNativeCommand.commandId.clear();
        g_activeNativeCommand.command.clear();
        g_activeNativeCommand.targetId.clear();
        g_activeNativeCommand.destinationId.clear();
        g_activeNativeCommand.selectedCharacterId.clear();
        g_activeNativeCommand.selectedCharacterIds.clear();
        // Cleared with the rest, or a finished walk would leave the next
        // approach being judged by arrival instead of by dialogue.
        g_activeNativeCommand.isWalk = false;
        g_activeNativeCommand.hasFixedDestination = false;
        g_activeNativeCommand.isMapTravel = false;
        g_activeNativeCommand.isSquadRegroup = false;
        g_activeNativeCommand.mapInteriorOrderIssued = false;
        g_activeNativeCommand.isBuildingExit = false;
        g_activeNativeCommand.isPlaceVisit = false;
        g_activeNativeCommand.placeOpenToWalkIn = false;
        g_activeNativeCommand.isContextAction = false;
        g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.tradeWindowStartedTick = 0;
        g_activeNativeCommand.isDialogueOptionPending = false;
        g_activeNativeCommand.dialogueOptionText.clear();
        g_activeNativeCommand.dialogueOptionsBefore.clear();
        g_activeNativeCommand.dialogueOptionStartedTick = 0;
        g_activeNativeCommand.isCharacterEditorConfirmationPending = false;
        g_activeNativeCommand.characterEditorConfirmationStartedTick = 0;
        g_activeNativeCommand.isProspectingSurveyPending = false;
        g_activeNativeCommand.prospectingResultObserved = false;
        g_activeNativeCommand.prospectingPlaybackOwned = false;
        g_activeNativeCommand.prospectingStartedTick = 0;
        g_activeNativeCommand.prospectingHiddenSinceTick = 0;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
        g_activeNativeCommand.isResourceProduction = false;
        g_activeNativeCommand.resourceTaskObserved = false;
        g_activeNativeCommand.resourceTaskIssuedByCommand = false;
        g_activeNativeCommand.resourceTaskReleaseRequested = false;
        KenshiAgentTelemetry::ResetResourceTaskReleaseConfirmationWindow(
            g_activeNativeCommand.resourceTaskReleaseWindow);
        g_activeNativeCommand.minimumOutputQuantity = 1;
        g_activeNativeCommand.expectedTask = NULL_TASK;
        g_activeNativeCommand.originX = 0.0f;
        g_activeNativeCommand.originZ = 0.0f;
        g_activeNativeCommand.destinationX = 0.0f;
        g_activeNativeCommand.destinationY = 0.0f;
        g_activeNativeCommand.destinationZ = 0.0f;
        g_activeNativeCommand.sentOnFrom.clear();
        KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
            g_activeNativeCommand.pauseWindow);
        KenshiAgentTelemetry::ResetNativeMovementStallWindow(
            g_activeNativeCommand.stallWindow);
        KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
            g_activeNativeCommand.outdoorWindow);
    }

    std::string JsonEscape(const std::string& input)
    {
        std::ostringstream output;
        for (std::string::const_iterator it = input.begin(); it != input.end(); ++it)
        {
            const unsigned char c = static_cast<unsigned char>(*it);
            switch (c)
            {
            case '"': output << "\\\""; break;
            case '\\': output << "\\\\"; break;
            case '\b': output << "\\b"; break;
            case '\f': output << "\\f"; break;
            case '\n': output << "\\n"; break;
            case '\r': output << "\\r"; break;
            case '\t': output << "\\t"; break;
            default:
                if (c < 0x20)
                {
                    output << "\\u"
                           << std::hex << std::setw(4) << std::setfill('0')
                           << static_cast<int>(c)
                           << std::dec << std::setw(0);
                }
                else
                    output << static_cast<char>(c);
                break;
            }
        }
        return output.str();
    }

    // Whether a list holds everything there is. Null when nobody looked, so that
    // an empty list is not taken for an empty world.
    const char* JsonListedInFull(bool looked, bool complete)
    {
        return !looked ? "null" : complete ? "true" : "false";
    }

    const char* JsonBool(bool value)
    {
        return value ? "true" : "false";
    }

    unsigned long long CreateProcessGeneration()
    {
        FILETIME creationTime;
        FILETIME exitTime;
        FILETIME kernelTime;
        FILETIME userTime;
        if (!GetProcessTimes(
                GetCurrentProcess(),
                &creationTime,
                &exitTime,
                &kernelTime,
                &userTime))
        {
            GetSystemTimeAsFileTime(&creationTime);
        }

        ULARGE_INTEGER created;
        created.LowPart = creationTime.dwLowDateTime;
        created.HighPart = creationTime.dwHighDateTime;
        unsigned long long generation =
            created.QuadPart ^
            (static_cast<unsigned long long>(GetCurrentProcessId()) << 32);
        generation ^= generation >> 33;
        generation *= 0xff51afd7ed558ccdULL;
        generation ^= generation >> 33;
        return generation != 0 ? generation : 1;
    }

    std::string IdentitySessionId()
    {
        std::ostringstream value;
        value << "session-"
              << std::hex << std::setfill('0')
              << std::setw(16) << g_processGeneration
              << "-" << std::setw(16) << g_sessionGeneration;
        return value.str();
    }

    std::string StableEntityId(const hand& handle)
    {
        if (!handle.isValid())
            return "";
        return KenshiAgentTelemetry::FormatStableHandleIdentity(
            g_processGeneration,
            g_sessionGeneration,
            static_cast<unsigned int>(handle.type),
            handle.container,
            handle.containerSerial,
            handle.index,
            handle.serial);
    }

    std::string StableEntityId(Character* character)
    {
        if (character == NULL || !character->isValid())
            return "";
        const hand& handle = character->getHandle();
        const std::string candidate =
            KenshiAgentTelemetry::FormatStableCharacterIdentity(
            g_processGeneration,
            g_sessionGeneration,
            static_cast<unsigned int>(handle.type),
            handle.container,
            handle.containerSerial,
            handle.index,
            handle.serial);
        if (!character->isPlayerCharacter())
            return candidate;
        // A live management-screen drag keeps the Character object and
        // validKey but replaces the player's handle index and serial. Preserve
        // the first session-scoped identity for that engine object; a world
        // reset clears the registry before any new session can reuse a pointer.
        return g_playerCharacterIdentityRegistry.Resolve(
            reinterpret_cast<unsigned long long>(character),
            character->validKey,
            candidate);
    }

    // The one id an owner handle is advertised under across open inventories,
    // task subjects, and player roster entries.
    //
    // A `hand` pointing at a `Character` carries transient container and
    // containerSerial fields, whereas `StableEntityId(Character*)` canonicalizes
    // characters to zeroed container fields and preserves live player-character
    // IDs across platoon moves. Resolving `Character` handles here ensures
    // `TaskEntry.subject_id` and `OpenInventory.owner_id` match `roster` and
    // `nearby_entities` IDs.
    std::string OpenInventoryOwnerId(const hand& owner)
    {
        Character* ownerCharacter = owner.getCharacter();
        if (ownerCharacter != NULL && ownerCharacter->isValid())
            return StableEntityId(ownerCharacter);
        return StableEntityId(owner);
    }

    std::string StablePlatoonId(ActivePlatoon* platoon)
    {
        if (platoon == NULL || platoon->me == NULL || !platoon->me->isValid())
            return "";
        const std::string engineId = platoon->me->getPlatoonStringID();
        if (engineId.empty())
            return "";
        return "platoon-" + engineId;
    }

    struct PlayerPlatoonTopology
    {
        std::string id;
        std::string name;
        std::vector<std::string> memberIds;
        ActivePlatoon* active;

        PlayerPlatoonTopology()
            : active(NULL)
        {
        }
    };

    KenshiAgentTelemetry::RuntimeContextMenuObservation
    ObserveRuntimeContextMenu(PlayerInterface* player)
    {
        using KenshiAgentTelemetry::ResolveRuntimeContextMenu;
        std::vector<int> taskTypeValues;
        if (player == NULL)
        {
            return ResolveRuntimeContextMenu(
                false,
                g_runtimeContextMenuTarget,
                taskTypeValues,
                MAX_RUNTIME_CONTEXT_MENU_TASK_TYPES);
        }

        ContextMenu& contextMenu = player->contextMenu;
        const bool menuOpen = contextMenu.isVisible();
        if (!menuOpen)
        {
            KenshiAgentTelemetry::UpdateRuntimeContextMenuTargetOwnership(
                g_runtimeContextMenuTarget,
                false,
                false,
                "",
                "");
        }
        if (menuOpen)
        {
            for (unsigned int orderIndex = 0;
                 orderIndex < contextMenu.orders.size();
                 ++orderIndex)
            {
                taskTypeValues.push_back(contextMenu.orders[orderIndex]);
            }
        }
        return ResolveRuntimeContextMenu(
            menuOpen,
            g_runtimeContextMenuTarget,
            taskTypeValues,
            MAX_RUNTIME_CONTEXT_MENU_TASK_TYPES);
    }

    void ContextMenuShowHook(ContextMenu* menu, bool on, RootObject* target)
    {
        std::string targetId;
        std::string targetName;
        const bool targetValid = target != NULL && target->isValid();
        if (targetValid)
        {
            Character* character = target->getHandle().getCharacter();
            targetId = character != NULL && character->isValid()
                ? StableEntityId(character)
                : StableEntityId(target->getHandle());
            targetName = target->getName();
        }
        KenshiAgentTelemetry::UpdateRuntimeContextMenuTargetOwnership(
            g_runtimeContextMenuTarget,
            on,
            targetValid,
            targetId,
            targetName);
        g_originalContextMenuShow(menu, on, target);
    }

    // The one line that turns Kenshi's menu into a question instead of an act.
    //
    // `ContextMenu::showContextMenu` decides which orders apply to a target and
    // then hands them to `ContextMenuGUI::show` to draw. Kenshi already keeps
    // those two apart, so muting the second leaves the first intact: during a
    // probe the orders are computed exactly as a right-click computes them, and
    // no widget is ever built, shown, or destroyed.
    void ContextMenuGUIShowHook(
        ContextMenuGUI* gui,
        const lektor<int>& ordersList,
        const std::string& name,
        bool offset)
    {
        if (g_contextMenuProbeActive)
            return;
        g_originalContextMenuGUIShow(gui, ordersList, name, offset);
    }

    // Kenshi's own check on whether this person can carry this order out. It
    // runs while the order is given, and true means they refused it.
    bool CheckOrderHook(Character* member, TaskType task, RootObject* subject)
    {
        g_orderRefusals.CheckStarted();
        const bool refused = g_originalCheckOrder(member, task, subject);
        if (g_orderRefusals.Listening() && member != NULL)
        {
            g_orderRefusals.CheckFinished(
                StableEntityId(member), member->getName(), refused);
        }
        return refused;
    }

    // Kenshi drops a line said again too soon. This hears it before that.
    void CharacterSayHook(Character* speaker, const std::string& words)
    {
        g_orderRefusals.Said(words);
        g_originalCharacterSay(speaker, words);
    }

    struct OrderRefusalListener
    {
        OrderRefusalListener() { g_orderRefusals.Begin(); }
        ~OrderRefusalListener() { g_orderRefusals.End(); }
    };

    bool SameHandleIdentity(const hand& left, const hand& right)
    {
        return left.type == right.type &&
               left.container == right.container &&
               left.containerSerial == right.containerSerial &&
               left.index == right.index &&
               left.serial == right.serial;
    }

    // Whether two handles name the same character, tolerating a container move.
    //
    // `SameHandleIdentity` compares all five fields of a `hand`, two of which -
    // `container` and `containerSerial` - describe where the object currently
    // lives rather than who it is. A character who changes platoon keeps its
    // `type`, `index` and `serial` and gets a new container, measured live:
    //
    //   stored = 1/ 1/2795410176/2/931152320
    //   current= 1/39/2860473600/2/931152320
    //
    // Selection survives that move: the released body stayed selected and stayed
    // controllable, taking orders while absent from the squad menu. So asking
    // membership with the strict compare returns a false negative, which is what
    // made `selected_character_ids` and the per-character `selected` flag
    // contradict each other and fail the telemetry snapshot's own validator.
    //
    // Only for membership - "is this character in this set". Target identity and
    // object lifetime still use the strict compare, because there the question
    // really is whether this exact reference is still the one.
    bool SameCharacterIdentity(const hand& left, const hand& right)
    {
        if (SameHandleIdentity(left, right))
            return true;
        Character* leftCharacter = left.getCharacter();
        Character* rightCharacter = right.getCharacter();
        if (leftCharacter == NULL || rightCharacter == NULL)
            return false;
        const std::string leftId = StableEntityId(leftCharacter);
        if (leftId.empty())
            return false;
        return leftId == StableEntityId(rightCharacter);
    }

    bool IsSelected(PlayerInterface* player, const hand& handle)
    {
        // Kenshi's two answers to "is this character selected" disagree, and
        // this reconciles them onto the one that decides who receives orders.
        //
        // `isObjectSelected` looks the character up by its current handle.
        // `selected_character_ids` walks `selectedCharacters` and resolves each
        // stored entry forward. A `hand` carries its container, so a character
        // who changes platoon while selected keeps a stored entry naming the
        // old container: the walk still finds them, the lookup no longer does.
        //
        // Both squad members being knocked unconscious does exactly that --
        // measured live, stored container 1 against current container 45 for
        // both -- so every member reported `selected: false` while
        // `selected_character_ids` listed them all. The snapshot's own
        // consistency validator then rejected the whole thing, and telemetry
        // went dark at the moment the squad was down and recovery needed it
        // most.
        //
        // The set is the authority because it is what the engine delivers to:
        // `newPlayerTaskSelectedCharacters` orders every member of the raw set,
        // so being in it is what "selected" operationally means. Asking it the
        // same way the id list does is what makes the two unable to disagree.
        if (player == NULL)
            return false;
        Character* character = handle.getCharacter();
        if (character == NULL)
            return false;
        if (player->isObjectSelected(character))
            return true;
        const hand current = character->getHandle();
        for (ogre_unordered_set<hand>::type::const_iterator it =
                 player->selectedCharacters.begin();
             it != player->selectedCharacters.end();
             ++it)
        {
            if (SameCharacterIdentity(*it, current))
                return true;
        }
        return false;
    }

    int FindNativeAcknowledgement(const std::string& commandId)
    {
        for (unsigned int index = 0;
             index < g_nativeAcknowledgementCount;
             ++index)
        {
            if (g_nativeAcknowledgements[index].commandId == commandId)
                return static_cast<int>(index);
        }
        return -1;
    }

    void AppendNativeCommandRecords(std::ostringstream& json)
    {
        // The retained registry is the producer authority. Publishing only the
        // active gameplay record made an exact native clock acknowledgement
        // invisible while productive work was running, forcing the controller
        // back through a speed key. Every record already carries its own exact
        // recipient basis, command id, and lifecycle sequences, so the bounded
        // plural collection is both truthful and independently addressable.
        for (unsigned int index = 0;
             index < g_nativeAcknowledgementCount;
             ++index)
        {
            if (index > 0)
                json << ",";
            json << SerializeNativeCommandAcknowledgement(
                g_nativeAcknowledgements[index]);
        }
    }

    NativeCommandAcknowledgement& AddNativeAcknowledgement(
        const NativeCommandRequest& request,
        const char* status,
        const char* reason,
        bool accepted,
        bool terminal)
    {
        if (g_nativeAcknowledgementCount >= MAX_NATIVE_ACKNOWLEDGEMENTS)
        {
            unsigned int removeIndex = 0;
            if (g_activeNativeCommand.active &&
                g_nativeAcknowledgements[removeIndex].commandId ==
                    g_activeNativeCommand.commandId)
            {
                for (unsigned int index = 1;
                     index < g_nativeAcknowledgementCount;
                     ++index)
                {
                    if (g_nativeAcknowledgements[index].commandId !=
                        g_activeNativeCommand.commandId)
                    {
                        removeIndex = index;
                        break;
                    }
                }
            }
            for (unsigned int index = removeIndex + 1;
                 index < g_nativeAcknowledgementCount;
                 ++index)
            {
                g_nativeAcknowledgements[index - 1] =
                    g_nativeAcknowledgements[index];
            }
            --g_nativeAcknowledgementCount;
        }

        NativeCommandAcknowledgement& acknowledgement =
            g_nativeAcknowledgements[g_nativeAcknowledgementCount++];
        acknowledgement.commandId = request.commandId;
        acknowledgement.command = request.command;
        acknowledgement.status = status;
        acknowledgement.reason = reason;
        acknowledgement.targetId = request.targetId;
        acknowledgement.contextAction = request.contextAction;
        acknowledgement.bearingDegrees = request.bearingDegrees;
        acknowledgement.distanceUnits = request.distanceUnits;
        acknowledgement.minimumOutputQuantity =
            request.minimumOutputQuantity;
        // Echoed so an acknowledgement carries everything that identifies its
        // request. A transfer is named by two owners and a slot, and matching
        // on the source alone would let one transfer satisfy a wait for another
        // out of the same inventory.
        acknowledgement.destinationId = request.destinationId;
        acknowledgement.sectionName = request.sectionName;
        acknowledgement.saveName = request.saveName;
        acknowledgement.gameStartId = request.gameStartId;
        acknowledgement.slotX = request.slotX;
        acknowledgement.slotY = request.slotY;
        acknowledgement.dialogueOptionIndex = request.dialogueOptionIndex;
        acknowledgement.dialogueOptionText = request.dialogueOptionText;
        acknowledgement.selectedCharacterId =
            request.selectedCharacterId;
        acknowledgement.selectedCharacterIds =
            request.selectedCharacterIds;
        acknowledgement.refusals = g_orderRefusals.All();
        acknowledgement.basedOnTelemetrySequence =
            request.basedOnTelemetrySequence;
        acknowledgement.acknowledgedAtTelemetrySequence =
            g_sequence + 1;
        acknowledgement.hasAcceptedSequence = accepted;
        acknowledgement.acceptedAtTelemetrySequence =
            accepted ? g_sequence + 1 : 0;
        acknowledgement.hasTerminalSequence = terminal;
        acknowledgement.terminalAtTelemetrySequence =
            terminal ? g_sequence + 1 : 0;
        return acknowledgement;
    }

    void RejectNativeCommand(
        const NativeCommandRequest& request,
        const char* reason)
    {
        AddNativeAcknowledgement(
            request,
            "rejected",
            reason,
            false,
            true);
        g_lastNativeCommandResult = reason;
        g_lastNativeCommandTargetId = request.targetId;
    }

    // Turns the request down when nobody it was given to took the order. Each of
    // them is still at whatever they were doing before.
    bool RejectIfEveryoneRefused(const NativeCommandRequest& request)
    {
        if (!g_orderRefusals.EveryoneRefused(request.selectedCharacterIds))
            return false;
        RejectNativeCommand(request, "order_refused");
        return true;
    }

    void FinishActiveNativeCommand(
        const char* status,
        const char* reason)
    {
        // `showT` does not finish while the simulation is paused. A survey
        // that temporarily resumed a paused world owns that clock state all
        // the way through success, cancellation, and timeout.
        if (g_activeNativeCommand.prospectingPlaybackOwned)
        {
            if (ou != NULL && !ou->isPaused())
                ou->userPause(true);
            if (ou == NULL || !ou->isPaused())
            {
                status = "cancelled";
                reason = "prospecting_repause_failed";
            }
        }
        const int index =
            FindNativeAcknowledgement(g_activeNativeCommand.commandId);
        if (index >= 0)
        {
            NativeCommandAcknowledgement& acknowledgement =
                g_nativeAcknowledgements[index];
            acknowledgement.status = status;
            acknowledgement.reason = reason;
            acknowledgement.hasTerminalSequence = true;
            acknowledgement.terminalAtTelemetrySequence =
                g_sequence + 1;
        }
        g_lastNativeCommandResult = reason;
        g_activeNativeCommand.active = false;
        g_activeNativeCommand.commandId.clear();
        g_activeNativeCommand.command.clear();
        g_activeNativeCommand.selectedCharacterId.clear();
        g_activeNativeCommand.selectedCharacterIds.clear();
        g_activeNativeCommand.isWalk = false;
        g_activeNativeCommand.hasFixedDestination = false;
        g_activeNativeCommand.isMapTravel = false;
        g_activeNativeCommand.isSquadRegroup = false;
        g_activeNativeCommand.mapInteriorOrderIssued = false;
        g_activeNativeCommand.isBuildingExit = false;
        g_activeNativeCommand.isPlaceVisit = false;
        g_activeNativeCommand.placeOpenToWalkIn = false;
        g_activeNativeCommand.isContextAction = false;
        g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.tradeWindowStartedTick = 0;
        g_activeNativeCommand.isDialogueOptionPending = false;
        g_activeNativeCommand.dialogueOptionText.clear();
        g_activeNativeCommand.dialogueOptionsBefore.clear();
        g_activeNativeCommand.dialogueOptionStartedTick = 0;
        g_activeNativeCommand.isCharacterEditorConfirmationPending = false;
        g_activeNativeCommand.characterEditorConfirmationStartedTick = 0;
        g_activeNativeCommand.isProspectingSurveyPending = false;
        g_activeNativeCommand.prospectingResultObserved = false;
        g_activeNativeCommand.prospectingPlaybackOwned = false;
        g_activeNativeCommand.prospectingStartedTick = 0;
        g_activeNativeCommand.prospectingHiddenSinceTick = 0;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
        g_activeNativeCommand.isResourceProduction = false;
        g_activeNativeCommand.resourceTaskObserved = false;
        g_activeNativeCommand.resourceTaskIssuedByCommand = false;
        g_activeNativeCommand.resourceTaskReleaseRequested = false;
        KenshiAgentTelemetry::ResetResourceTaskReleaseConfirmationWindow(
            g_activeNativeCommand.resourceTaskReleaseWindow);
        g_activeNativeCommand.minimumOutputQuantity = 1;
        g_activeNativeCommand.expectedTask = NULL_TASK;
        g_activeNativeCommand.originX = 0.0f;
        g_activeNativeCommand.originZ = 0.0f;
        KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
            g_activeNativeCommand.pauseWindow);
        KenshiAgentTelemetry::ResetNativeMovementStallWindow(
            g_activeNativeCommand.stallWindow);
        KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
            g_activeNativeCommand.outdoorWindow);
    }

    // Every tracked command starts here, after it has been accepted. Whatever
    // was tracked before gets its own ending first: a command that is quietly
    // overwritten would read as still going for as long as it is remembered,
    // and the fields it set would leak into the next one.
    void BeginActiveNativeCommand(const NativeCommandRequest& request)
    {
        if (g_activeNativeCommand.active)
            FinishActiveNativeCommand("cancelled", "replaced_by_newer_order");
        g_activeNativeCommand.active = true;
        g_activeNativeCommand.commandId = request.commandId;
        g_activeNativeCommand.command = request.command;
    }

    void CompletePendingTitleTransitionAcknowledgement()
    {
        if (!g_titleTransitionAcknowledgementPending ||
            g_nativeAcknowledgementCount == 0)
        {
            return;
        }
        NativeCommandAcknowledgement& acknowledgement =
            g_nativeAcknowledgements[g_nativeAcknowledgementCount - 1];
        acknowledgement.status = "completed";
        acknowledgement.reason = "world_session_loaded";
        acknowledgement.hasTerminalSequence = true;
        acknowledgement.terminalAtTelemetrySequence = g_sequence + 1;
        g_lastNativeCommandResult = acknowledgement.reason;
    }

    std::string UtcNowIso8601()
    {
        SYSTEMTIME now;
        GetSystemTime(&now);
        char buffer[64];
        sprintf_s(
            buffer,
            sizeof(buffer),
            "%04u-%02u-%02uT%02u:%02u:%02u.%03uZ",
            now.wYear,
            now.wMonth,
            now.wDay,
            now.wHour,
            now.wMinute,
            now.wSecond,
            now.wMilliseconds);
        return std::string(buffer);
    }

