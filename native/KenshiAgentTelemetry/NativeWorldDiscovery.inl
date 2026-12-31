    void AppendVector3(std::ostringstream& json, const Ogre::Vector3& vector)
    {
        json << "{\"x\":" << vector.x
             << ",\"y\":" << vector.y
             << ",\"z\":" << vector.z << "}";
    }

    bool TryGetScreenPosition(
        PlayerInterface* player,
        const Ogre::Vector3& position,
        float& x,
        float& y)
    {
        CameraClass* cameraClass = player != NULL ? player->getCamera() : NULL;
        Ogre::Camera* camera = cameraClass != NULL ? cameraClass->camera : NULL;
        if (camera == NULL)
            return false;

        UtilityT utility;
        utility.cachedViewMatrix = camera->getViewMatrix();
        if (!utility.worldToScreenRel(position, x, y))
            return false;
        return x >= 0.0f && x <= 1.0f && y >= 0.0f && y <= 1.0f;
    }

    bool TryGetCameraBearing(
        PlayerInterface* player,
        const Ogre::Vector3& position,
        float& bearingDegrees)
    {
        CameraClass* cameraClass = player != NULL ? player->getCamera() : NULL;
        Ogre::Camera* camera = cameraClass != NULL ? cameraClass->camera : NULL;
        if (camera == NULL)
            return false;

        const Ogre::Matrix4& viewMatrix = camera->getViewMatrix();
        const float* view = reinterpret_cast<const float*>(&viewMatrix);
        const float cameraX =
            view[0] * position.x +
            view[1] * position.y +
            view[2] * position.z +
            view[3];
        const float cameraZ =
            view[8] * position.x +
            view[9] * position.y +
            view[10] * position.z +
            view[11];
        const float radians =
            static_cast<float>(std::atan2(cameraX, -cameraZ));
        bearingDegrees =
            radians * static_cast<float>(180.0 / 3.14159265358979323846);
        return true;
    }

    const char* GetDisposition(Character* observer, Character* target)
    {
        if (observer == NULL || target == NULL)
            return "unknown";
        if (observer->isEnemy(target, false))
            return "hostile";
        if (observer->isAlly(target, false))
            return "friendly";
        return "neutral";
    }

    float Distance(const Ogre::Vector3& a, const Ogre::Vector3& b)
    {
        const float dx = a.x - b.x;
        const float dy = a.y - b.y;
        const float dz = a.z - b.z;
        return static_cast<float>(std::sqrt(dx * dx + dy * dy + dz * dz));
    }

    // The authorization fact for an approach order is "this is a valid current
    // dialogue target", not "this is a vendor". Kenshi's PLAYER_TALK_TO order
    // works on any non-hostile character with dialogue, so requiring a vendor
    // list and squad leadership excluded ordinary people for no safety reason.
    // Vendor status remains a separate, narrower question (IsConfirmedVendor)
    // for callers that genuinely mean commerce.
    bool IsValidDialogueTarget(Character* selected, Character* target)
    {
        if (selected == NULL ||
            target == NULL ||
            !target->isValid() ||
            target == selected ||
            target->isPlayerCharacter() ||
            target->isAnimal() != NULL ||
            target->isUnconcious() ||
            selected->isEnemy(target, false))
        {
            return false;
        }

        return target->hasDialogue();
    }

    bool IsConfirmedVendor(Character* selected, Character* target)
    {
        if (!IsValidDialogueTarget(selected, target))
            return false;

        ActivePlatoon* platoon = target->getPlatoon();
        return platoon != NULL &&
               platoon->getHasVendorList() &&
               platoon->getSquadLeader() == target;
    }

    bool TryGetExactSelection(
        PlayerInterface* player,
        std::string& selectedId,
        hand& selectedHandle)
    {
        selectedId.clear();
        if (player == NULL || player->selectedCharacters.size() != 1)
            return false;
        ogre_unordered_set<hand>::type::const_iterator it =
            player->selectedCharacters.begin();
        Character* selected = it->getCharacter();
        if (selected == NULL ||
            !selected->isValid() ||
            !selected->isPlayerCharacter() ||
            !SameCharacterIdentity(*it, player->selectedCharacter))
        {
            return false;
        }
        selectedId = StableEntityId(selected);
        if (selectedId.empty())
            return false;
        selectedHandle = *it;
        return true;
    }

    // Why an exact selection basis could not be resolved, in the plug-in's own
    // words. This was one token - "selection_mismatch" - for six unrelated
    // conditions, so a live cancellation said only that something about the
    // selection was wrong and never which thing.
    //
    // The one that matters most is `selection_size_differs`. Telemetry exports
    // `selected_character_ids` by *filtering* player->selectedCharacters: an
    // entry with no stable id, or that is not a player character, or that is
    // absent from the current squad, is skipped. This check compares against
    // the raw, unfiltered set. Python can only ever authorize what it was
    // shown, so a hidden member makes the two authorities disagree about what
    // "the selection" is, permanently and with nothing changing.
    //
    // Refusing is still correct - newPlayerTaskSelectedCharacters delivers to
    // the raw set, so a hidden member would receive an order nobody authorized.
    // What was wrong was being unable to say so. `selected_character_ids_withheld`
    // now carries the hidden entries, and this names the exact condition.
    const char* const SELECTION_BASIS_OK = NULL;

    const char* ResolveExactSelectionBasis(
        PlayerInterface* player,
        const std::vector<std::string>& expectedIds,
        std::string& primaryId,
        hand& primaryHandle,
        std::vector<hand>& selectedHandles)
    {
        primaryId.clear();
        selectedHandles.clear();
        if (player == NULL)
            return "selection_player_absent";
        if (expectedIds.empty())
            return "selection_none_authorized";
        if (player->selectedCharacters.size() != expectedIds.size())
            return "selection_size_differs";

        std::set<std::string> expected(
            expectedIds.begin(),
            expectedIds.end());
        if (expected.size() != expectedIds.size())
            return "selection_authorized_duplicate";

        std::set<std::string> observed;
        for (ogre_unordered_set<hand>::type::const_iterator it =
                 player->selectedCharacters.begin();
             it != player->selectedCharacters.end();
             ++it)
        {
            Character* selected = it->getCharacter();
            if (selected == NULL || !selected->isValid())
                return "selection_member_invalid";
            if (!selected->isPlayerCharacter())
                return "selection_member_not_player_character";
            const std::string id = StableEntityId(selected);
            if (id.empty())
                return "selection_member_unidentified";
            if (expected.find(id) == expected.end())
                return "selection_member_unauthorized";
            if (!observed.insert(id).second)
                return "selection_member_duplicate";
            selectedHandles.push_back(*it);
            if (SameCharacterIdentity(*it, player->selectedCharacter))
            {
                primaryId = id;
                primaryHandle = *it;
            }
        }
        if (observed != expected)
            return "selection_incomplete";
        if (primaryId.empty())
            return "selection_primary_absent";
        return SELECTION_BASIS_OK;
    }

    bool TryGetExactSelectionBasis(
        PlayerInterface* player,
        const std::vector<std::string>& expectedIds,
        std::string& primaryId,
        hand& primaryHandle,
        std::vector<hand>& selectedHandles)
    {
        return ResolveExactSelectionBasis(
                   player,
                   expectedIds,
                   primaryId,
                   primaryHandle,
                   selectedHandles) == SELECTION_BASIS_OK;
    }

    bool IsKnownMapDestination(TownBase* town)
    {
        return town != NULL &&
               town->isValid() &&
               town->isTown() != NULL &&
               town->isDiscovered() &&
               !town->isDead();
    }

    struct KnownMapDestinationSnapshot
    {
        std::string id;
        std::string name;
        float distance;
        bool hasGates;
    };

    bool KnownMapDestinationNearestFirst(
        const KnownMapDestinationSnapshot& left,
        const KnownMapDestinationSnapshot& right)
    {
        if (left.distance != right.distance)
            return left.distance < right.distance;
        return left.id < right.id;
    }

    void CollectKnownMapDestinations(
        const std::vector<KenshiAgentTelemetry::NativeMovementPosition>&
            selectedPositions,
        std::vector<KnownMapDestinationSnapshot>& destinations)
    {
        destinations.clear();
        if (selectedPositions.empty() ||
            shou == NULL ||
            shou->townList == NULL)
            return;

        lektor<RootObject*>& towns = shou->townList->getAllTowns();
        for (lektor<RootObject*>::iterator it = towns.begin();
             it != towns.end();
             ++it)
        {
            RootObject* root = *it;
            if (root == NULL)
                continue;
            const hand& handle = root->getHandle();
            TownBase* town = handle.getTown();
            if (!IsKnownMapDestination(town))
                continue;
            const std::string id = StableEntityId(handle);
            const std::string name = town->getKnownName();
            if (id.empty() || name.empty())
                continue;
            KnownMapDestinationSnapshot snapshot;
            snapshot.id = id;
            snapshot.name = name;
            const Ogre::Vector3 townPosition = town->getPosition();
            float farthestX = selectedPositions[0].x;
            float farthestZ = selectedPositions[0].z;
            KenshiAgentTelemetry::HasGroupReachedDestination(
                selectedPositions,
                townPosition.x,
                townPosition.z,
                farthestX,
                farthestZ);
            const float dx = farthestX - townPosition.x;
            const float dz = farthestZ - townPosition.z;
            snapshot.distance = std::sqrt(dx * dx + dz * dz);
            snapshot.hasGates = town->hasGates();
            destinations.push_back(snapshot);
        }
        std::sort(
            destinations.begin(),
            destinations.end(),
            KnownMapDestinationNearestFirst);
    }

    TownBase* FindExactKnownMapDestination(
        const std::string& targetId,
        bool& exactIdentityFound)
    {
        exactIdentityFound = false;
        if (targetId.empty() ||
            shou == NULL ||
            shou->townList == NULL)
        {
            return NULL;
        }

        lektor<RootObject*>& towns = shou->townList->getAllTowns();
        for (lektor<RootObject*>::iterator it = towns.begin();
             it != towns.end();
             ++it)
        {
            RootObject* root = *it;
            if (root == NULL)
                continue;
            const hand& handle = root->getHandle();
            if (StableEntityId(handle) != targetId)
                continue;
            exactIdentityFound = true;
            TownBase* town = handle.getTown();
            return IsKnownMapDestination(town) ? town : NULL;
        }
        return NULL;
    }

    bool TryResolveActiveCameraDestination(
        float& destinationX,
        float& destinationZ)
    {
        if (g_activeNativeCommand.hasFixedDestination)
        {
            destinationX = g_activeNativeCommand.destinationX;
            destinationZ = g_activeNativeCommand.destinationZ;
            return true;
        }
        if (g_activeNativeCommand.isContextAction)
        {
            if (g_activeNativeCommand.targetKind ==
                    NATIVE_TARGET_NEARBY_CHARACTER ||
                g_activeNativeCommand.targetKind ==
                    NATIVE_TARGET_SQUAD_CHARACTER)
            {
                Character* target =
                    g_activeNativeCommand.targetHandle.getCharacter();
                if (target == NULL || !target->isValid())
                    return false;
                const Ogre::Vector3 position = target->getPosition();
                destinationX = position.x;
                destinationZ = position.z;
                return true;
            }
            if (g_activeNativeCommand.targetKind ==
                NATIVE_TARGET_WORLD_OBJECT)
            {
                RootObject* target =
                    g_activeNativeCommand.targetHandle.getRootObject();
                if (target == NULL || !target->isValid())
                    return false;
                const Ogre::Vector3 position = target->getPosition();
                destinationX = position.x;
                destinationZ = position.z;
                return true;
            }
            Building* target =
                g_activeNativeCommand.targetHandle.getBuilding();
            if (target == NULL || !target->isValid())
                return false;
            const Ogre::Vector3 position = target->getPosition();
            destinationX = position.x;
            destinationZ = position.z;
            return true;
        }
        Character* target =
            g_activeNativeCommand.targetHandle.getCharacter();
        if (target == NULL || !target->isValid())
            return false;
        const Ogre::Vector3 position = target->getPosition();
        destinationX = position.x;
        destinationZ = position.z;
        return true;
    }

    void MaintainCameraFollowForActiveCommand(PlayerInterface* player)
    {
        std::string selectedId;
        hand selectedHandle;
        std::vector<hand> selectedHandles;
        const bool exactSelectionResolved =
            g_activeNativeCommand.selectedCharacterIds.size() > 1
                ? TryGetExactSelectionBasis(
                    player,
                    g_activeNativeCommand.selectedCharacterIds,
                    selectedId,
                    selectedHandle,
                    selectedHandles)
                : TryGetExactSelection(player, selectedId, selectedHandle);
        const bool selectionIdentityMatches =
            exactSelectionResolved &&
            selectedId == g_activeNativeCommand.selectedCharacterId &&
            SameHandleIdentity(
                selectedHandle,
                g_activeNativeCommand.selectedHandle);
        if (!KenshiAgentTelemetry::ShouldMaintainCameraFollow(
                g_activeNativeCommand.active,
                exactSelectionResolved,
                selectionIdentityMatches))
        {
            return;
        }

        CameraClass* camera = player->getCamera();
        if (camera == NULL)
            return;
        camera->followObject(selectedHandle);

        Character* selected = selectedHandle.getCharacter();
        float destinationX = 0.0f;
        float destinationZ = 0.0f;
        if (selected == NULL ||
            !selected->isValid() ||
            !TryResolveActiveCameraDestination(
                destinationX,
                destinationZ))
        {
            return;
        }
        const Ogre::Vector3 origin = selected->getPosition();
        Ogre::Vector3 motion = Ogre::Vector3::ZERO;
        CharMovement* movement = selected->getMovement();
        if (movement != NULL)
            motion = movement->getCurrentMotion();
        const Ogre::Vector3 cameraPosition = camera->getCameraPos();
        const Ogre::Vector3 cameraCenter = camera->getCenter();
        KenshiAgentTelemetry::NativeTrailingCameraPose pose;
        if (!KenshiAgentTelemetry::TryComputeTrailingCameraPose(
                origin.x,
                origin.z,
                destinationX,
                destinationZ,
                motion.x,
                motion.z,
                Distance(cameraPosition, cameraCenter),
                pose))
        {
            return;
        }
        const Ogre::Quaternion orientation(
            pose.w,
            pose.x,
            pose.y,
            pose.z);
        camera->manuallySetOrientationAndZoom(
            orientation,
            pose.zoom);
    }

    Character* FindExactDialogueTarget(
        PlayerInterface* player,
        const std::string& targetId,
        bool& exactIdentityFound)
    {
        exactIdentityFound = false;
        Character* selected =
            player != NULL ? player->selectedCharacter.getCharacter() : NULL;
        if (ou == NULL ||
            selected == NULL ||
            !selected->isValid() ||
            targetId.empty())
        {
            return NULL;
        }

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

        for (lektor<RootObject*>::iterator it = nearbyCharacters.begin();
             it != nearbyCharacters.end();
             ++it)
        {
            Character* candidate = reinterpret_cast<Character*>(*it);
            if (candidate == NULL || !candidate->isValid())
                continue;
            if (StableEntityId(candidate) != targetId)
                continue;
            exactIdentityFound = true;
            return IsValidDialogueTarget(selected, candidate) ? candidate : NULL;
        }
        return NULL;
    }

    Character* FindExactSquadMember(
        PlayerInterface* player,
        const std::string& targetId,
        bool& exactIdentityFound)
    {
        exactIdentityFound = false;
        if (player == NULL || targetId.empty())
            return NULL;
        const lektor<Character*>& characters =
            player->getAllPlayerCharacters();
        for (unsigned int index = 0; index < characters.size(); ++index)
        {
            Character* candidate = characters[index];
            if (candidate == NULL ||
                !candidate->isValid() ||
                !candidate->isPlayerCharacter())
            {
                continue;
            }
            if (StableEntityId(candidate) != targetId)
                continue;
            exactIdentityFound = true;
            return candidate;
        }
        return NULL;
    }

    ActivePlatoon* FindExactPlayerPlatoon(
        PlayerInterface* player,
        const std::string& platoonId)
    {
        if (player == NULL || platoonId.empty())
            return NULL;
        RootObjectContainer* current = player->getCurrentActivePlatoon();
        if (current != NULL &&
            current->getType() == DataObjectContainer::TYPE_PLATOON)
        {
            ActivePlatoon* active = static_cast<ActivePlatoon*>(current);
            if (StablePlatoonId(active) == platoonId)
                return active;
        }
        const lektor<Character*>& characters =
            player->getAllPlayerCharacters();
        for (unsigned int index = 0; index < characters.size(); ++index)
        {
            Character* candidate = characters[index];
            if (candidate == NULL ||
                !candidate->isValid() ||
                !candidate->isPlayerCharacter())
            {
                continue;
            }
            ActivePlatoon* platoon = candidate->getPlatoon();
            if (platoon != NULL && StablePlatoonId(platoon) == platoonId)
                return platoon;
        }
        return NULL;
    }

    unsigned int CountPlayerCharactersInPlatoon(
        PlayerInterface* player,
        const ActivePlatoon* platoon)
    {
        if (player == NULL || platoon == NULL)
            return 0;
        unsigned int count = 0;
        const lektor<Character*>& characters =
            player->getAllPlayerCharacters();
        for (unsigned int index = 0; index < characters.size(); ++index)
        {
            Character* candidate = characters[index];
            if (candidate == NULL ||
                !candidate->isValid() ||
                !candidate->isPlayerCharacter())
            {
                continue;
            }
            if (candidate->getPlatoon() == platoon)
                ++count;
        }
        return count;
    }

    void CollectLivingPlayerCharactersInPlatoon(
        PlayerInterface* player,
        const ActivePlatoon* platoon,
        std::vector<Character*>& members,
        std::vector<std::string>& memberIds)
    {
        members.clear();
        memberIds.clear();
        if (player == NULL || platoon == NULL)
            return;
        const lektor<Character*>& characters =
            player->getAllPlayerCharacters();
        for (unsigned int index = 0; index < characters.size(); ++index)
        {
            Character* candidate = characters[index];
            if (candidate == NULL ||
                !candidate->isValid() ||
                !candidate->isPlayerCharacter() ||
                candidate->isDestroyed() ||
                candidate->getPlatoon() != platoon)
            {
                continue;
            }
            const std::string id = StableEntityId(candidate);
            if (id.empty())
                continue;
            members.push_back(candidate);
            memberIds.push_back(id);
        }
    }

    void RepairSelectionAfterPlatoonMove(
        PlayerInterface* player,
        Character* target,
        const hand& beforeMove,
        bool wasPrimarySelected,
        bool wasInSelection)
    {
        if (player == NULL || target == NULL)
            return;
        player->updatePlayerSelection(beforeMove, target->getHandle());
        if (wasInSelection && !IsSelected(player, target->getHandle()))
            player->_selectPlayerCharacter(target, true, false);
        if (wasPrimarySelected &&
            !SameCharacterIdentity(
                target->getHandle(),
                player->selectedCharacter))
        {
            player->selectedCharacter = target->getHandle();
        }
    }

    // Same exact-identity lookup as the dialogue target, without requiring the
    // character be talkable. Movement was only ever ordered toward someone the
    // agent could hold a conversation with, so inside a building containing two
    // people that was the entire reachable world: it sold what it could, asked
    // both for work, noticed it was repeating itself, and had no action that
    // could take it anywhere else.
    Character* FindExactNearbyCharacter(
        PlayerInterface* player,
        const std::string& targetId,
        bool& exactIdentityFound)
    {
        exactIdentityFound = false;
        Character* selected =
            player != NULL ? player->selectedCharacter.getCharacter() : NULL;
        if (ou == NULL ||
            selected == NULL ||
            !selected->isValid() ||
            targetId.empty())
        {
            return NULL;
        }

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

        for (lektor<RootObject*>::iterator it = nearbyCharacters.begin();
             it != nearbyCharacters.end();
             ++it)
        {
            Character* candidate = reinterpret_cast<Character*>(*it);
            if (candidate == NULL || !candidate->isValid())
                continue;
            if (StableEntityId(candidate) != targetId)
                continue;
            exactIdentityFound = true;
            return candidate;
        }
        return NULL;
    }

    NaturalResourceAssessment InspectNaturalResource(Building* candidate)
    {
        const bool candidateValid =
            candidate != NULL && candidate->isValid();
        const bool isMine =
            candidateValid &&
            candidate->getSpecialFunction() == BF_MINE;
        const bool isNaturalMine =
            candidateValid &&
            candidate->getSpecialFunction() == BF_MINE_NATURAL;
        const bool defaultTaskOperatesMachinery =
            (isMine || isNaturalMine) &&
            candidate->getDefaultTask() == OPERATE_MACHINERY;
        return AssessNaturalResource(
            candidateValid,
            isMine,
            isNaturalMine,
            defaultTaskOperatesMachinery);
    }

    // Resolve one order name from the same source-derived vocabulary used to
    // label Kenshi's context-menu values. The wire names an order the way the
    // telemetry advertised it: the
    // vocabulary name, lowercased. Resolving here keeps raw task numbers off
    // the wire, so a command stays readable in a run bundle a year from now.
    bool ResolveAdvertisedTaskName(const std::string& name, TaskType& resolved)
    {
        if (name.empty())
            return false;
        unsigned int vocabularyCount = 0;
        const KenshiAgentTelemetry::TaskTypeVocabularyEntry* vocabulary =
            KenshiAgentTelemetry::TaskTypeVocabulary(vocabularyCount);
        for (unsigned int index = 0; index < vocabularyCount; ++index)
        {
            std::string candidate = vocabulary[index].name;
            for (size_t offset = 0; offset < candidate.size(); ++offset)
            {
                candidate[offset] = static_cast<char>(
                    std::tolower(
                        static_cast<unsigned char>(candidate[offset])));
            }
            if (candidate == name)
            {
                resolved = static_cast<TaskType>(vocabulary[index].value);
                return true;
            }
        }
        return false;
    }

    // The name Kenshi's own vocabulary gives a task value, or empty.
    //
    // The context menu answers in raw ints. A value with no vocabulary entry is
    // reported by number rather than dropped: an order this build has never
    // heard of is exactly the discovery the probe exists to make.
    std::string TaskTypeVocabularyName(int value)
    {
        unsigned int vocabularyCount = 0;
        const KenshiAgentTelemetry::TaskTypeVocabularyEntry* vocabulary =
            KenshiAgentTelemetry::TaskTypeVocabulary(vocabularyCount);
        for (unsigned int index = 0; index < vocabularyCount; ++index)
        {
            if (vocabulary[index].value == value)
                return vocabulary[index].name;
        }
        std::ostringstream unknown;
        unknown << "UNKNOWN_TASK_" << value;
        return unknown.str();
    }

    // Restores the probe flag however the probe leaves.
    struct ContextMenuProbeGuard
    {
        ContextMenuProbeGuard() { g_contextMenuProbeActive = true; }
        ~ContextMenuProbeGuard() { g_contextMenuProbeActive = false; }
    };

    // Ask Kenshi which orders apply to a target, by having it build the menu it
    // would build for a right-click and then not drawing it.
    //
    // This replaced three failed attempts at a side-effect-free predicate, and
    // the reason all three failed is that none of them was asking this
    // question:
    //
    //   `isOrderValidForSelection` returned true for all 291 vocabulary
    //   entries measured live, so it discriminates nothing.
    //
    //   `getPlayerTaskProbability` is an odds-getter. Against a cannibal it
    //   returned exactly KIDNAP_ORDER and STEALTH_KNOCKOUT -- the two orders
    //   Kenshi renders a success percentage beside -- while the game's own menu
    //   on that same cannibal offered ATTACK_ENEMIES and FOCUSED_MELEE_ATTACK
    //   and neither of those. It reports false for any order with no odds to
    //   display, so it hides attacking and looting alike.
    //
    //   `Character::checkPlayerOrderForProblems` is not a query at all. Called
    //   speculatively it made Kenshi float "I don't have a medkit" over a
    //   character -- the game's response to an *attempted* first aid order. It
    //   crashed world load twice, and answered "no problem" for 285 of 291.
    //
    // The menu is not a fourth proxy. It is the definition: what it lists is
    // what a player sees, so an agent offered those orders is offered the human
    // move set rather than one this plug-in invented.
    //
    // Two guards keep the probe from being felt. It refuses to run while a menu
    // is already open, because building one would replace what the player is
    // looking at; and it calls through `g_originalContextMenuShow` rather than
    // our own hook, so the record of which target the *player* opened a menu on
    // is never overwritten by a probe.
    bool ProbeMenuOrders(
        PlayerInterface* player,
        RootObject* target,
        std::vector<KenshiAgentTelemetry::AdvertisedTask>& advertised)
    {
        if (!g_contextMenuProbeInstalled ||
            g_originalContextMenuShow == NULL ||
            player == NULL ||
            target == NULL ||
            !target->isValid())
        {
            return false;
        }
        ContextMenu& menu = player->contextMenu;
        if (menu.isVisible() || g_contextMenuProbeActive)
            return false;

        {
            ContextMenuProbeGuard guard;
            g_originalContextMenuShow(&menu, true, target);
            for (unsigned int index = 0; index < menu.orders.size(); ++index)
            {
                const int value = menu.orders[index];
                KenshiAgentTelemetry::MergeAdvertisedTask(
                    advertised,
                    KenshiAgentTelemetry::AdvertisedTask(
                        value,
                        TaskTypeVocabularyName(value),
                        KenshiAgentTelemetry::AdvertisedTaskSource::MENU));
            }
            g_originalContextMenuShow(&menu, false, target);
        }
        return true;
    }

    bool HasAdvertisedTask(
        const std::vector<KenshiAgentTelemetry::AdvertisedTask>& advertised,
        TaskType expected)
    {
        for (unsigned int index = 0; index < advertised.size(); ++index)
        {
            if (advertised[index].value == static_cast<int>(expected))
                return true;
        }
        return false;
    }

    // One completed prospecting survey, held until the next replaces it.
    //
    // Read from Kenshi's own Prospecting window rather than from the terrain
    // field underneath it. An earlier attempt sampled ZoneManager::getResource
    // directly and crashed: it needs an AreaBiomeGroup that nothing reachable
    // provides. It was also the wrong target - the window is what a player
    // sees, so reading it is faithful by construction instead of by
    // reimplementation.
    //
    // Captions are reported verbatim. The window builds each line from a
    // resource name and a value, but exposes only the button, so the exact
    // split is unproven; inventing a parse would be asserting a format nobody
    // has confirmed. The agent gets what the window says.
    std::string StripColourTags(const std::string& value);

    struct ProspectReading
    {
        std::string label;
        std::string value;
    };

    // Kenshi_ProspectingWindowResourceLine.layout, shipped in the game's own
    // data/gui/layout directory, defines each line exactly:
    //
    //   Root (PanelEmpty)
    //     CheckboxButton (Button)  - the resource name
    //     ValueText      (TextBox) - the reading
    //
    // So the reading is found by name rather than by collecting every caption
    // and guessing which one it is. MyGUI prefixes layout-loaded widget names,
    // so match the declared suffix rather than the bare name.
    const char* PROSPECT_VALUE_WIDGET_SUFFIX = "ValueText";

    bool WidgetNameEndsWith(MyGUI::Widget* widget, const char* suffix)
    {
        if (widget == NULL)
            return false;
        const std::string name = widget->getName();
        const std::string wanted(suffix);
        return name.size() >= wanted.size() &&
               name.compare(
                   name.size() - wanted.size(),
                   wanted.size(),
                   wanted) == 0;
    }

    std::string FindProspectLineValue(MyGUI::Widget* panel)
    {
        if (panel == NULL)
            return std::string();
        for (size_t index = 0; index < panel->getChildCount(); ++index)
        {
            MyGUI::Widget* child = panel->getChildAt(index);
            if (!WidgetNameEndsWith(child, PROSPECT_VALUE_WIDGET_SUFFIX))
                continue;
            MyGUI::TextBox* textBox = child->castType<MyGUI::TextBox>(false);
            if (textBox == NULL)
                continue;
            return StripColourTags(textBox->getCaption().asUTF8());
        }
        return std::string();
    }

    struct ProspectSurveyRecord
    {
        bool valid;
        bool windowVisible;
        std::string commandId;
        double centerX;
        double centerZ;
        double skill;
        std::string surveyedName;
        std::vector<ProspectReading> readings;

        ProspectSurveyRecord()
            : valid(false), windowVisible(false),
              centerX(0.0), centerZ(0.0), skill(0.0)
        {
        }
    };

    ProspectSurveyRecord g_prospectSurvey;

    bool BeginProspectSurvey(Character* surveyor, const std::string& commandId)
    {
        if (surveyor == NULL || !surveyor->isValid())
            return false;
        ProspectingWindow* window = ProspectingWindow::getSingleton();
        if (window == NULL)
            return false;

        CharStats* stats = surveyor->getStats();
        const float skill = stats != NULL ? stats->science : 0.0f;
        const Ogre::Vector3 position = surveyor->getPosition();

        g_prospectSurvey = ProspectSurveyRecord();
        g_prospectSurvey.commandId = commandId;
        g_prospectSurvey.centerX = position.x;
        g_prospectSurvey.centerZ = position.z;
        g_prospectSurvey.skill = skill;
        g_prospectSurvey.surveyedName = surveyor->getName();

        // The same call the game's own prospecting button ends in. It starts a
        // timed progress lifecycle; it does not mean the result rows exist
        // yet. The monitor waits for the concrete result window instead of
        // calling `_show` early and leaving Kenshi's scheduled show behind.
        window->showT(position, skill, surveyor->getName());
        return true;
    }

    bool CaptureVisibleProspectSurvey(ProspectingWindow* window)
    {
        if (window == NULL ||
            window->window == NULL ||
            !window->window->getVisible())
        {
            return false;
        }
        g_prospectSurvey.readings.clear();
        const unsigned int lineCount =
            static_cast<unsigned int>(window->lines.size());
        for (unsigned int index = 0; index < lineCount; ++index)
        {
            ProspectingWindow::ResourceLinePanel* line = window->lines[index];
            if (line == NULL || line->button == NULL)
                continue;
            ProspectReading reading;
            reading.label = StripColourTags(line->button->getCaption().asUTF8());
            if (reading.label.empty())
                continue;
            // ResourceLinePanel::getWidget is declared but not exported, so
            // reach the line's Root panel through the button's parent instead -
            // MyGUI's own symbol, and the same widget either way.
            reading.value = FindProspectLineValue(line->button->getParent());
            g_prospectSurvey.readings.push_back(reading);
        }
        // Historical fact: the concrete result widget was visible when these
        // rows were read. Current obstruction is exported independently as
        // ui.prospecting_window_open.
        g_prospectSurvey.windowVisible = true;
        g_prospectSurvey.valid = true;
        return true;
    }

    void AppendProspectSurvey(std::ostringstream& json)
    {
        if (!g_prospectSurvey.valid)
        {
            json << "null";
            return;
        }
        json << "{";
        json << "\"command_id\":\"" << g_prospectSurvey.commandId << "\",";
        json << "\"center\":{\"x\":" << g_prospectSurvey.centerX
             << ",\"z\":" << g_prospectSurvey.centerZ << "},";
        json << "\"skill\":" << g_prospectSurvey.skill << ",";
        json << "\"surveyed_name\":\""
             << JsonEscape(g_prospectSurvey.surveyedName) << "\",";
        json << "\"window_visible\":"
             << JsonBool(g_prospectSurvey.windowVisible) << ",";
        json << "\"readings\":[";
        for (unsigned int index = 0;
             index < g_prospectSurvey.readings.size();
             ++index)
        {
            if (index > 0)
                json << ",";
            json << "{\"label\":\""
                 << JsonEscape(g_prospectSurvey.readings[index].label)
                 << "\",\"value\":\""
                 << JsonEscape(g_prospectSurvey.readings[index].value)
                 << "\"}";
        }
        json << "]}";
    }

    // Kenshi's own name for a task value, from the generated vocabulary.
    // A bare integer would make every consumer keep its own copy of the enum.
    const char* TaskTypeName(int value)
    {
        unsigned int count = 0;
        const KenshiAgentTelemetry::TaskTypeVocabularyEntry* vocabulary =
            KenshiAgentTelemetry::TaskTypeVocabulary(count);
        for (unsigned int index = 0; index < count; ++index)
        {
            if (vocabulary[index].value == value)
                return vocabulary[index].name;
        }
        return "UNKNOWN";
    }

    // Four channels Kenshi keeps apart, exported apart.
    //
    // An ordinary order, a Job, a permajob, and the AI's current goal are
    // different things with different lifetimes, and the controller previously
    // read none of them. That blindness had teeth: an `operate` order was
    // accepted and retained by Kenshi while the controller reported it failed
    // and retried it eight times, and a character with a retained mining Job
    // walked out of a trade conversation because the Job pulled him back to the
    // node. Neither was visible in telemetry.
    //
    // Nothing here infers one channel from another. A mining animation is not
    // evidence of a Job, and an entry in the Jobs list is not evidence of an
    // ordinary order. Each is reported from its own accessor or not at all.
    const unsigned int MAX_EXPORTED_TASK_ENTRIES = 8;

    struct TaskExportEntry
    {
        Tasker* task;
        int position;

        TaskExportEntry(Tasker* taskValue, int positionValue)
            : task(taskValue), position(positionValue)
        {
        }
    };

    void AppendTaskEntry(
        std::ostringstream& json,
        Tasker* task,
        int position)
    {
        json << "{";
        if (task == NULL)
        {
            json << "\"task_value\":null,\"task_name\":null,";
            json << "\"subject_id\":null,\"description\":null,";
            json << "\"position\":";
            if (position >= 0)
                json << position;
            else
                json << "null";
            json << "}";
            return;
        }
        const int value = static_cast<int>(task->key());
        json << "\"task_value\":" << value << ",";
        json << "\"task_name\":\"" << TaskTypeName(value) << "\",";
        const std::string subjectId = OpenInventoryOwnerId(task->subject);
        json << "\"subject_id\":";
        if (!subjectId.empty())
            json << "\"" << JsonEscape(subjectId) << "\"";
        else
            json << "null";
        json << ",";
        json << "\"description\":\""
             << JsonEscape(task->getDescription()) << "\",";
        json << "\"position\":";
        if (position >= 0)
            json << position;
        else
            json << "null";
        json << "}";
    }

    // Serialize one bounded channel with a single non-contradictory statement
    // about completeness. `knownTotal` is exact or null; the sample length is
    // never substituted for an unknown queue total.
    void AppendTaskCollection(
        std::ostringstream& json,
        const char* key,
        const std::vector<TaskExportEntry>& tasks,
        bool wholeListKnown,
        bool totalKnown,
        unsigned int knownTotal)
    {
        const unsigned int sampled = static_cast<unsigned int>(tasks.size());
        const unsigned int retained =
            sampled < MAX_EXPORTED_TASK_ENTRIES
                ? sampled
                : MAX_EXPORTED_TASK_ENTRIES;
        const bool complete =
            wholeListKnown && totalKnown && retained == knownTotal;
        json << "\"" << key << "\":{\"items\":[";
        for (unsigned int index = 0; index < retained; ++index)
        {
            if (index > 0)
                json << ",";
            AppendTaskEntry(json, tasks[index].task, tasks[index].position);
        }
        json << "],";
        json << "\"completeness\":\""
             << (complete ? "complete" : "truncated") << "\",";
        json << "\"known_total\":";
        if (totalKnown)
            json << knownTotal;
        else
            json << "null";
        json << "}";
    }

    void AppendCharacterWorkState(std::ostringstream& json, Character* character)
    {
        AI* ai = character != NULL ? character->getAI() : NULL;
        AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
        if (tasks == NULL)
        {
            // No task system reachable. Absent, not empty - an empty order list
            // and an unreadable one are different facts.
            json << "\"work\":null";
            return;
        }

        json << "\"work\":{";

        // Ordinary orders: the queue a player fills by right-clicking.
        //
        // Read through the game's own accessors rather than by walking
        // ActionDeque::list. That member is a std::deque in a decompiled
        // header, and iterating it means trusting that this plug-in's idea of
        // std::deque's internal layout matches the one Kenshi was built with.
        // getFirstTask/getSecondTask/getLastTask are exported functions and
        // cost nothing but completeness, which the collection reports
        // honestly. Any queue whose exact total cannot be established is
        // marked truncated rather than guessed at.
        std::vector<TaskExportEntry> orders;
        Tasker* firstOrder = tasks->orders.getFirstTask();
        if (firstOrder != NULL)
            orders.push_back(TaskExportEntry(firstOrder, 0));
        Tasker* secondOrder = tasks->orders.getSecondTask();
        if (secondOrder != NULL && secondOrder != firstOrder)
            orders.push_back(TaskExportEntry(secondOrder, 1));
        Tasker* lastOrder = tasks->orders.getLastTask();
        if (lastOrder != NULL && lastOrder != firstOrder && lastOrder != secondOrder)
            orders.push_back(TaskExportEntry(lastOrder, -1));
        json << "\"has_player_orders\":"
             << JsonBool(tasks->hasPlayerOrders()) << ",";
        // The accessors reach the head and the tail, never the middle, and
        // ActionDeque exports no size(). A queue of two or more is therefore
        // reported as "at least these, proven" - never as a total, which is
        // the misreport that makes a bounded list look like a short one.
        const bool ordersFullyKnown =
            tasks->orders.isEmpty() || tasks->orders.isOnlyOne();
        AppendTaskCollection(
            json,
            "ordinary_orders",
            orders,
            ordersFullyKnown,
            ordersFullyKnown,
            static_cast<unsigned int>(orders.size()));
        json << ",";

        // Jobs: the repeating assignments the Jobs panel lists, with their own
        // enabled switch. A character can hold Jobs while they are switched off.
        std::vector<TaskExportEntry> jobs;
        for (unsigned int index = 0; index < tasks->jobs.size(); ++index)
            jobs.push_back(TaskExportEntry(tasks->jobs[index], index));
        json << "\"jobs_enabled\":" << JsonBool(tasks->isJobsEnabled()) << ",";
        AppendTaskCollection(
            json,
            "jobs",
            jobs,
            true,
            true,
            static_cast<unsigned int>(jobs.size()));
        json << ",";

        // Permajobs: a separate list with its own slot API and its own clear.
        std::vector<TaskExportEntry> permajobs;
        for (unsigned int index = 0; index < tasks->permajobs.size(); ++index)
            permajobs.push_back(TaskExportEntry(tasks->permajobs[index], index));
        AppendTaskCollection(
            json,
            "permanent_jobs",
            permajobs,
            true,
            true,
            static_cast<unsigned int>(permajobs.size()));
        json << ",";

        // Current activity: what the AI settled on doing, which is neither an
        // order nor a Job and must not be read as either.
        const TaskMatch& goal = tasks->getCurrentGoal();
        const int goalValue = static_cast<int>(goal.key());
        json << "\"current_activity\":";
        if (goalValue == static_cast<int>(NULL_TASK))
        {
            json << "null";
        }
        else
        {
            const std::string subjectId = OpenInventoryOwnerId(goal.subject);
            json << "{";
            json << "\"task_value\":" << goalValue << ",";
            json << "\"task_name\":\"" << TaskTypeName(goalValue) << "\",";
            json << "\"subject_id\":";
            if (!subjectId.empty())
                json << "\"" << JsonEscape(subjectId) << "\"";
            else
                json << "null";
            json << ",\"description\":null,\"position\":null";
            json << "}";
        }

        json << "}";
    }

    const char* MachineFunctionName(BuildingFunction function)
    {
        switch (function)
        {
        case BF_ANY: return "any";
        case BF_MINE: return "mine";
        case BF_MINE_NATURAL: return "natural_mine";
        case BF_RESOURCE_STORAGE: return "resource_storage";
        case BF_RESEARCH: return "research";
        case BF_REFINERY: return "refinery";
        case BF_GENERATOR: return "generator";
        case BF_BED: return "bed";
        case BF_TRAINING: return "training";
        case BF_CAGE: return "cage";
        case BF_SHOP: return "shop";
        case BF_CRAFTING: return "crafting";
        case BF_CORPSE_DISPOSAL: return "corpse_disposal";
        case BF_TURRET: return "turret";
        case BF_GENERAL_STORAGE: return "general_storage";
        case BF_ITEM_FURNACE: return "item_furnace";
        case BF_LIGHT: return "light";
        case BF_TABLE: return "table";
        case BF_CHAIR: return "chair";
        case BF_BATTERY: return "battery";
        case BF_THRONE: return "throne";
        case BF_SKELETON_BED: return "skeleton_bed";
        case BF_RAIN_COLLECTOR: return "rain_collector";
        case BF_STEERING: return "steering";
        case BF_ENGINE: return "engine";
        case BF_LIQUID_TANK: return "liquid_tank";
        default: return "other";
        }
    }

    // Copy what Kenshi's own panel says about one machine.
    //
    // `getUseableStuff` and `getProductionBuilding` are the engine's typed
    // views of a building and answer NULL for anything else, so nothing here
    // casts a building to a class it might not be.
    void PopulateMachine(
        Building* building,
        KenshiAgentTelemetry::MachineSnapshot& machine)
    {
        machine = KenshiAgentTelemetry::MachineSnapshot();
        if (building == NULL || !building->isValid())
            return;
        UseableStuff* useable = building->getUseableStuff();
        if (useable == NULL)
            return;
        machine.present = true;
        machine.function = MachineFunctionName(building->getSpecialFunction());
        machine.needsOperating = useable->needsOperating;
        machine.needsWorkNow = !useable->dontNeedWorkRightNow();
        machine.operatorCapacity = (std::max)(0, useable->numOperatorsMax);
        machine.currentOperatorsComplete = true;
        typedef std::set<hand, std::less<hand>,
            Ogre::STLAllocator<hand, Ogre::GeneralAllocPolicy > > OperatorSet;
        for (OperatorSet::const_iterator it =
                 useable->currentOperators.begin();
             it != useable->currentOperators.end();
             ++it)
        {
            const std::string operatorId = StableEntityId(it->getCharacter());
            if (operatorId.empty())
                machine.currentOperatorsComplete = false;
            else
                machine.currentOperatorIds.push_back(operatorId);
        }
        machine.powerWanted = useable->howMuchPowerDoYouWantMax();
        machine.powerOn = useable->isPowerOn();
        machine.hasPower =
            machine.powerWanted > 0.0 && useable->hasPower();

        ProductionBuilding* production = building->getProductionBuilding();
        if (production == NULL)
            return;
        machine.produces = true;
        switch (production->productionState)
        {
        case ProductionBuilding::PRODUCTION_STARVED:
            machine.productionState =
                KenshiAgentTelemetry::MACHINE_PRODUCTION_STARVED;
            break;
        case ProductionBuilding::PRODUCTION_FULL:
            machine.productionState =
                KenshiAgentTelemetry::MACHINE_PRODUCTION_FULL;
            break;
        case ProductionBuilding::PRODUCTION_NORMAL:
            machine.productionState =
                KenshiAgentTelemetry::MACHINE_PRODUCTION_NORMAL;
            break;
        case ProductionBuilding::PRODUCTION_IMPOSSIBLE:
            machine.productionState =
                KenshiAgentTelemetry::MACHINE_PRODUCTION_IMPOSSIBLE;
            break;
        default:
            break;
        }
        GameData* outputData = production->getProductionItemData();
        if (outputData != NULL)
            machine.outputItem = outputData->name;
        // A generator, or a bench with nothing queued, has no stock to read.
        if (production->productionItem != NULL)
        {
            machine.outputQuantity =
                production->getCurrentProductionQuantity();
            StorageBuilding::ConsumptionItem* output =
                production->productionItem;
            if (output->maxCapacity > 0)
                machine.outputCapacity = output->maxCapacity;
            // The two questions Kenshi itself asks before and after work.
            // `isProductionFull` only repeats the answer recorded last time.
            if (output->inventorySection != NULL && output->item != NULL)
            {
                machine.outputFull =
                    output->isFull() ||
                    !output->inventorySection->hasRoomForItem(output->item, 1);
            }
            machine.outputEmpty = production->isProductionEmpty();
        }
        // What Kenshi asks on every update to decide a starved machine may run
        // again. Unlike the recorded state it is right in a paused game too.
        machine.inputsEmpty = production->isAnyInputsEmpty();
        const int inputCount = production->getNumConsumtionItems();
        for (int index = 0; index < inputCount; ++index)
        {
            StorageBuilding::ConsumptionItem* consumed =
                production->getConsumtionItems(index);
            if (consumed == NULL)
                continue;
            KenshiAgentTelemetry::MachineSnapshot::Input input;
            if (consumed->item != NULL)
                input.item = consumed->item->name;
            input.amount = consumed->amount;
            input.capacity = consumed->maxCapacity;
            machine.inputs.push_back(input);
        }
    }

    // Which object categories were examined last snapshot, so the next one
    // continues rather than restarting and starving the tail of the list.
    unsigned int g_discoveryCategoryCursor = 0;

    // The object's own declared type, not the type we happened to query with.
    //
    // getObjectsWithinSphere does not honour its itemType argument for most
    // values: measured live, one object came back under 22 different category
    // labels depending only on which query found it. Labelling from the query
    // parameter produced confident fiction. getDataType() is the object
    // answering for itself.
    const char* ObjectCategoryName(RootObject* object)
    {
        if (object == NULL)
            return "UNKNOWN";
        const int declared = static_cast<int>(object->getDataType());
        unsigned int count = 0;
        const KenshiAgentTelemetry::ItemTypeVocabularyEntry* categories =
            KenshiAgentTelemetry::ItemTypeVocabulary(count);
        for (unsigned int index = 0; index < count; ++index)
        {
            if (categories[index].value == declared)
                return categories[index].name;
        }
        return "UNKNOWN";
    }

    // Kenshi keeps an item's owner on the item; everything else belongs to its
    // own faction.
    KenshiAgentTelemetry::Ownership OwnerOf(
        RootObject* object,
        Character* onlooker)
    {
        if (onlooker == NULL)
            return KenshiAgentTelemetry::Ownership();
        RootObjectBase* holder = object;
        Item* item = object->getHandle().getItem();
        if (item != NULL)
            holder = item->getProperOwner().getRootObjectBase();
        return KenshiAgentTelemetry::Ownership(
            holder != NULL ? holder->getFaction() : NULL, *onlooker);
    }

    bool DoorIsShutTo(DoorStuff* door, Character* visitor);

    // Whether this is a door that somebody has to pick or break to get through,
    // or null for anything that is no door.
    const char* LockedDoorJson(RootObject* object, Character* visitor)
    {
        Building* building = object->getHandle().getBuilding();
        DoorStuff* door = building != NULL ? building->getDoor() : NULL;
        if (door == NULL || !door->isValid())
            return "null";
        return JsonBool(DoorIsShutTo(door, visitor));
    }

    struct DiscoveredObjectCandidate
    {
        RootObject* object;
        std::string id;
        float distance;
    };

    bool CompareDiscoveredObjectCandidatesByDistance(
        const DiscoveredObjectCandidate& left,
        const DiscoveredObjectCandidate& right)
    {
        if (left.distance != right.distance)
            return left.distance < right.distance;
        return left.id < right.id;
    }

    // Ask Kenshi, for every object category it declares and every object near
    // the selection, what the selection may order that object to do.
    //
    // Anchor spatial categories are always queried in the near band every
    // snapshot and candidates are sorted nearest-first before probing, so
    // nearby beds, chests, locked doors, cages, benches, campfires, and ground
    // items remain stable across snapshots instead of flickering out during
    // full-vocabulary category rotation.
    void AppendDiscoveredObjects(
        std::ostringstream& json,
        PlayerInterface* player,
        GameWorld* ou,
        Character* selected,
        const Ogre::Vector3& selectedPosition,
        bool& complete)
    {
        unsigned int categoryCount = 0;
        const KenshiAgentTelemetry::ItemTypeVocabularyEntry* categories =
            KenshiAgentTelemetry::ItemTypeVocabulary(categoryCount);
        // The kinds take turns, so one snapshot has not looked for all of them.
        complete = categoryCount > 0 &&
            categoryCount <= DISCOVERY_CATEGORIES_PER_SNAPSHOT;
        if (categoryCount == 0)
            return;

        static const int ANCHOR_SPATIAL_CATEGORIES[] =
        {
            0,   // BUILDING
            2,   // WEAPON
            3,   // ARMOUR
            4,   // ITEM
            29,  // BUILDING_PART
            46,  // CONTAINER
            86,  // NEST_ITEM
            107, // CROSSBOW
            111  // LIMB_REPLACEMENT
        };
        const unsigned int anchorCount =
            static_cast<unsigned int>(
                sizeof(ANCHOR_SPATIAL_CATEGORIES) /
                sizeof(ANCHOR_SPATIAL_CATEGORIES[0]));

        std::set<std::string> seenIds;
        std::vector<DiscoveredObjectCandidate> candidates;

        for (unsigned int anchorIndex = 0;
             anchorIndex < anchorCount;
             ++anchorIndex)
        {
            lektor<RootObject*> nearFound;
            ou->getObjectsWithinSphere(
                nearFound,
                selectedPosition,
                NEAR_WORLD_CONTEXT_TARGET_RADIUS,
                static_cast<itemType>(ANCHOR_SPATIAL_CATEGORIES[anchorIndex]),
                MAX_NEAR_WORLD_CONTEXT_BUILDINGS,
                selected);
            if (static_cast<int>(nearFound.size()) >=
                MAX_NEAR_WORLD_CONTEXT_BUILDINGS)
            {
                complete = false;
            }
            for (lektor<RootObject*>::iterator it = nearFound.begin();
                 it != nearFound.end();
                 ++it)
            {
                RootObject* object = *it;
                if (object == NULL || object == selected || !object->isValid())
                    continue;
                const std::string objectId = StableEntityId(object->getHandle());
                if (objectId.empty() || seenIds.count(objectId) != 0)
                    continue;
                seenIds.insert(objectId);
                DiscoveredObjectCandidate entry;
                entry.object = object;
                entry.id = objectId;
                entry.distance =
                    Distance(object->getPosition(), selectedPosition);
                candidates.push_back(entry);
            }
        }

        for (unsigned int step = 0;
             step < DISCOVERY_CATEGORIES_PER_SNAPSHOT && step < categoryCount;
             ++step)
        {
            const unsigned int categoryIndex =
                (g_discoveryCategoryCursor + step) % categoryCount;
            const KenshiAgentTelemetry::ItemTypeVocabularyEntry& category =
                categories[categoryIndex];

            lektor<RootObject*> found;
            ou->getObjectsWithinSphere(
                found,
                selectedPosition,
                WORLD_CONTEXT_TARGET_RADIUS,
                static_cast<itemType>(category.value),
                MAX_DISCOVERED_PER_CATEGORY,
                selected);
            if (static_cast<int>(found.size()) >= MAX_DISCOVERED_PER_CATEGORY)
                complete = false;

            for (lektor<RootObject*>::iterator it = found.begin();
                 it != found.end();
                 ++it)
            {
                RootObject* object = *it;
                if (object == NULL || object == selected || !object->isValid())
                    continue;
                const std::string objectId = StableEntityId(object->getHandle());
                if (objectId.empty() || seenIds.count(objectId) != 0)
                    continue;
                seenIds.insert(objectId);
                DiscoveredObjectCandidate entry;
                entry.object = object;
                entry.id = objectId;
                entry.distance =
                    Distance(object->getPosition(), selectedPosition);
                candidates.push_back(entry);
            }
        }

        std::sort(
            candidates.begin(),
            candidates.end(),
            CompareDiscoveredObjectCandidatesByDistance);

        unsigned int probes = 0;
        unsigned int emittedCount = 0;
        bool first = true;
        std::set<std::string> emitted;
        const unsigned int nonCharacterProbeCap =
            MAX_DISCOVERY_PROBES_PER_SNAPSHOT > 16
                ? MAX_DISCOVERY_PROBES_PER_SNAPSHOT - 16
                : MAX_DISCOVERY_PROBES_PER_SNAPSHOT;

        for (std::vector<DiscoveredObjectCandidate>::const_iterator it =
                 candidates.begin();
             it != candidates.end();
             ++it)
        {
            if (!KenshiAgentTelemetry::IsWithinTargetProbeBudget(
                    probes,
                    nonCharacterProbeCap) ||
                emittedCount >= MAX_EMITTED_DISCOVERED_OBJECTS)
            {
                complete = false;
                break;
            }
            RootObject* object = it->object;
            if (object == NULL || !object->isValid())
                continue;
            if (emitted.count(it->id) != 0)
                continue;
            emitted.insert(it->id);
            ++probes;
            ++emittedCount;

            std::vector<KenshiAgentTelemetry::AdvertisedTask> advertised;
            const bool advertisedTasksProbed =
                ProbeMenuOrders(player, object, advertised);

            if (!first)
                json << ",";
            first = false;
            json << "{";
            json << "\"id\":\"" << it->id << "\",";
            json << "\"name\":\"" << JsonEscape(object->getName()) << "\",";
            json << "\"category\":\"" << ObjectCategoryName(object) << "\",";
            json << "\"distance\":" << it->distance << ",";
            KenshiAgentTelemetry::AppendAdvertisedTasks(
                json,
                advertisedTasksProbed,
                advertised);
            json << ",";
            KenshiAgentTelemetry::MachineSnapshot machine;
            PopulateMachine(object->getHandle().getBuilding(), machine);
            KenshiAgentTelemetry::AppendMachine(json, machine);
            json << ",";
            KenshiAgentTelemetry::AppendOwner(
                json, &JsonEscape, OwnerOf(object, selected));
            json << ",\"locked\":" << LockedDoorJson(object, selected);
            json << "}";
        }

        // Characters live in a separate spatial index in Kenshi.
        lektor<RootObject*> nearbyCharacters;
        ou->getCharactersWithinSphere(
            nearbyCharacters,
            selectedPosition,
            NEARBY_CHARACTER_RADIUS,
            0.0f,
            30.0f,
            MAX_DISCOVERED_CHARACTERS,
            0,
            selected);
        if (static_cast<int>(nearbyCharacters.size()) >= MAX_DISCOVERED_CHARACTERS)
            complete = false;
        for (lektor<RootObject*>::iterator it = nearbyCharacters.begin();
             it != nearbyCharacters.end();
             ++it)
        {
            if (!KenshiAgentTelemetry::IsWithinTargetProbeBudget(
                    probes,
                    MAX_DISCOVERY_PROBES_PER_SNAPSHOT) ||
                emittedCount >= MAX_EMITTED_DISCOVERED_OBJECTS)
            {
                complete = false;
                break;
            }
            RootObject* object = *it;
            if (object == NULL || object == selected || !object->isValid())
                continue;
            const std::string objectId = StableEntityId(object->getHandle());
            if (objectId.empty() || emitted.count(objectId) != 0)
                continue;
            emitted.insert(objectId);
            ++probes;
            ++emittedCount;

            std::vector<KenshiAgentTelemetry::AdvertisedTask> advertised;
            const bool advertisedTasksProbed =
                ProbeMenuOrders(player, object, advertised);

            if (!first)
                json << ",";
            first = false;
            json << "{";
            json << "\"id\":\"" << objectId << "\",";
            json << "\"name\":\"" << JsonEscape(object->getName()) << "\",";
            json << "\"category\":\"" << ObjectCategoryName(object) << "\",";
            json << "\"distance\":"
                 << Distance(object->getPosition(), selectedPosition) << ",";
            KenshiAgentTelemetry::AppendAdvertisedTasks(
                json,
                advertisedTasksProbed,
                advertised);
            json << "}";
        }

        g_discoveryCategoryCursor =
            (g_discoveryCategoryCursor + DISCOVERY_CATEGORIES_PER_SNAPSHOT) %
            categoryCount;
    }

    void PopulateNaturalResourceState(
        Building* target,
        NaturalResourceTargetSnapshot& snapshot);

    void AppendNaturalResourceCandidates(
        PlayerInterface* player,
        lektor<RootObject*>& buildings,
        const Ogre::Vector3& selectedPosition,
        std::vector<NaturalResourceTargetSnapshot>& candidates,
        std::map<std::string, RootObject*>& candidateObjects)
    {
        for (lektor<RootObject*>::iterator it = buildings.begin();
             it != buildings.end();
             ++it)
        {
            Building* target = reinterpret_cast<Building*>(*it);
            const NaturalResourceAssessment resource =
                InspectNaturalResource(target);
            if (!resource.structurallyRecognized)
                continue;
            const std::string targetId =
                StableEntityId(target->getHandle());
            if (targetId.empty())
                continue;

            const Ogre::Vector3 targetPosition = target->getPosition();
            NaturalResourceTargetSnapshot snapshot;
            snapshot.id = targetId;
            snapshot.name = target->getName();
            snapshot.positionX = targetPosition.x;
            snapshot.positionY = targetPosition.y;
            snapshot.positionZ = targetPosition.z;
            snapshot.distance =
                Distance(targetPosition, selectedPosition);
            snapshot.miningResourceLevel =
                target->getMiningResourceLevel();
            PopulateNaturalResourceState(target, snapshot);
            PopulateMachine(target, snapshot.machine);
            snapshot.owner = OwnerOf(
                target, player->selectedCharacter.getCharacter());
            float screenX = 0.0f;
            float screenY = 0.0f;
            snapshot.hasScreenPosition =
                target->getVisible() &&
                TryGetScreenPosition(
                    player,
                    targetPosition,
                    screenX,
                    screenY);
            if (snapshot.hasScreenPosition)
            {
                snapshot.screenX = screenX;
                snapshot.screenY = screenY;
            }
            candidateObjects[targetId] = *it;
            candidates.push_back(snapshot);
        }
    }

    Building* FindExactNaturalResource(
        PlayerInterface* player,
        const std::string& targetId)
    {
        Character* selected =
            player != NULL ? player->selectedCharacter.getCharacter() : NULL;
        if (ou == NULL ||
            selected == NULL ||
            !selected->isValid() ||
            targetId.empty())
        {
            return NULL;
        }

        lektor<RootObject*> nearBuildings;
        ou->getObjectsWithinSphere(
            nearBuildings,
            selected->getPosition(),
            NEAR_WORLD_CONTEXT_TARGET_RADIUS,
            BUILDING,
            MAX_NEAR_WORLD_CONTEXT_BUILDINGS,
            selected);
        for (lektor<RootObject*>::iterator it = nearBuildings.begin();
             it != nearBuildings.end();
             ++it)
        {
            Building* candidate = reinterpret_cast<Building*>(*it);
            if (candidate == NULL || !candidate->isValid())
                continue;
            if (StableEntityId(candidate->getHandle()) == targetId)
                return candidate;
        }

        lektor<RootObject*> outerBuildings;
        ou->getObjectsWithinSphere(
            outerBuildings,
            selected->getPosition(),
            WORLD_CONTEXT_TARGET_RADIUS,
            BUILDING,
            MAX_SCANNED_BUILDINGS,
            selected);
        for (lektor<RootObject*>::iterator it = outerBuildings.begin();
             it != outerBuildings.end();
             ++it)
        {
            Building* candidate = reinterpret_cast<Building*>(*it);
            if (candidate == NULL || !candidate->isValid())
                continue;
            if (StableEntityId(candidate->getHandle()) != targetId)
                continue;
            return candidate;
        }
        return NULL;
    }

    // One stable id to one engine handle, without caring what kind of thing it
    // names.
    //
    // Every lookup beside this one is typed -- `FindExactNaturalResource`,
    // `FindExactSquadMember`, `FindExactNearbyCharacter` -- and each was written
    // for the one operation that needed it. That is why opening an inventory
    // could only ever open a mining crate: `open_context_inventory` resolves
    // through the natural-resource finder, so a looted body was unreachable by
    // construction rather than by policy.
    //
    // Kenshi does not have this problem. `ForgottenGUI::showInventory` takes a
    // `hand`, `inventoryWindowsOpen` is keyed by `hand`, and
    // `newPlayerTaskSelectedCharacters` takes a `hand`. The engine's own
    // vocabulary for "a thing" is the handle, so a bridge that speaks in
    // typed finders is speaking a narrower language than the game it bridges.
    //
    // Searched nearest-population first: the squad, then nearby characters,
    // then the object bands the world scan already walks.
    bool FindExactOwnerHandle(
        PlayerInterface* player,
        const std::string& targetId,
        hand& ownerHandle)
    {
        if (player == NULL || targetId.empty())
            return false;
        Character* selected = player->selectedCharacter.getCharacter();
        if (selected == NULL || !selected->isValid())
            return false;

        bool exactIdentityFound = false;
        Character* squadMember =
            FindExactSquadMember(player, targetId, exactIdentityFound);
        if (squadMember != NULL && squadMember->isValid())
        {
            ownerHandle = squadMember->getHandle();
            return true;
        }
        Character* nearby =
            FindExactNearbyCharacter(player, targetId, exactIdentityFound);
        if (nearby != NULL && nearby->isValid())
        {
            ownerHandle = nearby->getHandle();
            return true;
        }
        if (StableEntityId(selected) == targetId)
        {
            ownerHandle = selected->getHandle();
            return true;
        }
        Building* building = FindExactNaturalResource(player, targetId);
        if (building != NULL && building->isValid())
        {
            ownerHandle = building->getHandle();
            return true;
        }

        if (ou == NULL)
            return false;
        const Ogre::Vector3 selectedPosition = selected->getPosition();
        const float radii[2] =
        {
            NEAR_WORLD_CONTEXT_TARGET_RADIUS,
            WORLD_CONTEXT_TARGET_RADIUS
        };
        const int limits[2] =
        {
            MAX_NEAR_WORLD_CONTEXT_BUILDINGS,
            MAX_OUTER_WORLD_CONTEXT_BUILDINGS
        };
        unsigned int categoryCount = 0;
        const KenshiAgentTelemetry::ItemTypeVocabularyEntry* categories =
            KenshiAgentTelemetry::ItemTypeVocabulary(categoryCount);
        for (unsigned int band = 0; band < 2; ++band)
        {
            for (unsigned int index = 0; index < categoryCount; ++index)
            {
                lektor<RootObject*> found;
                ou->getObjectsWithinSphere(
                    found,
                    selectedPosition,
                    radii[band],
                    static_cast<itemType>(categories[index].value),
                    limits[band],
                    selected);
                for (lektor<RootObject*>::iterator it = found.begin();
                     it != found.end();
                     ++it)
                {
                    RootObject* candidate = *it;
                    if (candidate == NULL || !candidate->isValid())
                        continue;
                    if (StableEntityId(candidate->getHandle()) != targetId)
                        continue;
                    ownerHandle = candidate->getHandle();
                    return true;
                }
            }
        }
        return false;
    }

    RootObject* FindExactDiscoveredObject(
        PlayerInterface* player,
        const std::string& targetId)
    {
        if (player == NULL || ou == NULL || targetId.empty())
            return NULL;
        Character* selected = player->selectedCharacter.getCharacter();
        if (selected == NULL || !selected->isValid())
            return NULL;

        Building* resource = FindExactNaturalResource(player, targetId);
        if (resource != NULL && resource->isValid())
            return resource;

        const Ogre::Vector3 selectedPosition = selected->getPosition();
        const float radii[2] =
        {
            NEAR_WORLD_CONTEXT_TARGET_RADIUS,
            WORLD_CONTEXT_TARGET_RADIUS
        };
        const int limits[2] =
        {
            MAX_NEAR_WORLD_CONTEXT_BUILDINGS,
            MAX_OUTER_WORLD_CONTEXT_BUILDINGS
        };
        static const int ANCHOR_SPATIAL_CATEGORIES[] =
        {
            0,   // BUILDING
            2,   // WEAPON
            3,   // ARMOUR
            4,   // ITEM
            29,  // BUILDING_PART
            46,  // CONTAINER
            86,  // NEST_ITEM
            107, // CROSSBOW
            111  // LIMB_REPLACEMENT
        };
        const unsigned int anchorCount =
            static_cast<unsigned int>(
                sizeof(ANCHOR_SPATIAL_CATEGORIES) /
                sizeof(ANCHOR_SPATIAL_CATEGORIES[0]));

        for (unsigned int band = 0; band < 2; ++band)
        {
            for (unsigned int index = 0; index < anchorCount; ++index)
            {
                lektor<RootObject*> found;
                ou->getObjectsWithinSphere(
                    found,
                    selectedPosition,
                    radii[band],
                    static_cast<itemType>(ANCHOR_SPATIAL_CATEGORIES[index]),
                    limits[band],
                    selected);
                for (lektor<RootObject*>::iterator it = found.begin();
                     it != found.end();
                     ++it)
                {
                    RootObject* candidate = *it;
                    if (candidate == NULL ||
                        candidate == selected ||
                        !candidate->isValid() ||
                        candidate->getHandle().getCharacter() != NULL)
                    {
                        continue;
                    }
                    if (StableEntityId(candidate->getHandle()) == targetId)
                        return candidate;
                }
            }
        }

        unsigned int categoryCount = 0;
        const KenshiAgentTelemetry::ItemTypeVocabularyEntry* categories =
            KenshiAgentTelemetry::ItemTypeVocabulary(categoryCount);
        for (unsigned int band = 0; band < 2; ++band)
        {
            for (unsigned int index = 0; index < categoryCount; ++index)
            {
                lektor<RootObject*> found;
                ou->getObjectsWithinSphere(
                    found,
                    selectedPosition,
                    radii[band],
                    static_cast<itemType>(categories[index].value),
                    limits[band],
                    selected);
                for (lektor<RootObject*>::iterator it = found.begin();
                     it != found.end();
                     ++it)
                {
                    RootObject* candidate = *it;
                    if (candidate == NULL ||
                        candidate == selected ||
                        !candidate->isValid() ||
                        candidate->getHandle().getCharacter() != NULL)
                    {
                        continue;
                    }
                    if (StableEntityId(candidate->getHandle()) == targetId)
                        return candidate;
                }
            }
        }
        return NULL;
    }

    bool HasAdoptedObjectOrder(
        Character* selected,
        TaskType expectedTask,
        const hand& targetHandle,
        bool allowQueuedOrder)
    {
        if (selected == NULL || !selected->isValid())
            return false;
        AI* ai = selected->getAI();
        AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
        if (tasks == NULL)
            return false;
        const TaskMatch& goal = tasks->getCurrentGoal();
        if (SameHandleIdentity(goal.subject, targetHandle))
        {
            if (goal.key() == expectedTask)
                return true;
            if ((expectedTask == USE_BED_ORDER && goal.key() == USE_BED) ||
                (expectedTask == UNLOCK_DOOR_PLAYER_ORDER &&
                 (goal.key() == UNLOCK_DOOR ||
                  goal.key() == UNLOCK_DOOR_HERE)) ||
                (expectedTask == BASH_DOOR_PLAYER_ORDER &&
                 (goal.key() == BASH_DOOR || goal.key() == BASH_DOOR_HERE)) ||
                (expectedTask == BASH_GATE_PLAYER_ORDER &&
                 goal.key() == BASH_GATE))
            {
                return true;
            }
        }
        if (allowQueuedOrder)
        {
            Tasker* firstOrder = tasks->orders.getFirstTask();
            if (firstOrder != NULL &&
                firstOrder->key() == expectedTask &&
                SameHandleIdentity(firstOrder->subject, targetHandle))
            {
                return true;
            }
        }
        return false;
    }

    bool AnySelectedHasAdoptedObjectOrder(
        const std::vector<hand>& selectedHandles,
        TaskType expectedTask,
        const hand& targetHandle,
        bool allowQueuedOrder)
    {
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            if (HasAdoptedObjectOrder(
                    it->getCharacter(),
                    expectedTask,
                    targetHandle,
                    allowQueuedOrder))
            {
                return true;
            }
        }
        return false;
    }

    bool HasExactContextGoal(
        Character* selected,
        TaskType expectedTask,
        const hand& targetHandle)
    {
        if (selected == NULL || !selected->isValid())
            return false;
        AI* ai = selected->getAI();
        AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
        if (tasks == NULL)
            return false;
        const TaskMatch& goal = tasks->getCurrentGoal();
        return goal.key() == expectedTask &&
               SameHandleIdentity(goal.subject, targetHandle);
    }

    bool HasExactContextGoal(Character* selected)
    {
        return HasExactContextGoal(
            selected,
            g_activeNativeCommand.expectedTask,
            g_activeNativeCommand.targetHandle);
    }

    bool AnySelectedHasExactContextGoal(
        const std::vector<hand>& selectedHandles,
        TaskType expectedTask,
        const hand& targetHandle)
    {
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            if (HasExactContextGoal(
                    it->getCharacter(),
                    expectedTask,
                    targetHandle))
            {
                return true;
            }
        }
        return false;
    }

    struct SelectionAtOrder
    {
        const std::vector<hand>* selectedHandles;
        TaskType task;
        const hand* target;
        bool isObject;

        unsigned int Size() const
        {
            return static_cast<unsigned int>(selectedHandles->size());
        }

        bool IsAtIt(unsigned int index) const
        {
            Character* member = (*selectedHandles)[index].getCharacter();
            return isObject
                ? HasAdoptedObjectOrder(member, task, *target, false)
                : HasExactContextGoal(member, task, *target);
        }
    };

    bool IsSelectionAtOrder(
        const std::vector<hand>& selectedHandles,
        TaskType task,
        const hand& target,
        bool isObject)
    {
        SelectionAtOrder selection;
        selection.selectedHandles = &selectedHandles;
        selection.task = task;
        selection.target = &target;
        selection.isObject = isObject;
        return KenshiAgentTelemetry::IsEverybodyAtIt(selection);
    }

    // How the selected people stand, seen from the machine they were sent to,
    // which may be NULL.
    //
    // An order that does not take leaves the character idle, and the position
    // stall detector then reports it ten seconds later as `movement_stalled` --
    // blaming the pathfinder for an order the engine dropped. Measured across
    // five stalls in one live run, every one of them had `hasPlayerOrders`
    // false, an empty ordinary-order collection and null activity: nobody was stuck,
    // nobody was walking, there was simply no order left to carry out.
    //
    // Idle with the order still there is another matter. Kenshi leaves people
    // that way while a machine is full or has no place left, and they set out by
    // themselves once that changes. Seen live on 2026-12-31.
    KenshiAgentTelemetry::StoppedPeople SelectedStoppedPeople(
        Building* machine,
        const std::vector<hand>& selectedHandles)
    {
        const float reachedDistance = 100.0f;
        KenshiAgentTelemetry::StoppedPeople people;
        people.everybodyIdle = !selectedHandles.empty();
        people.nobodyHoldsAnOrder = !selectedHandles.empty();
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            Character* member = it->getCharacter();
            const bool valid = member != NULL && member->isValid();
            AI* ai = valid ? member->getAI() : NULL;
            AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
            if (tasks == NULL)
            {
                people.everybodyIdle = false;
                people.nobodyHoldsAnOrder = false;
                continue;
            }
            const bool idle = tasks->getCurrentGoal().key() == NULL_TASK;
            const bool holdsAnOrder = tasks->hasPlayerOrders();
            people.everybodyIdle = people.everybodyIdle && idle;
            people.nobodyHoldsAnOrder =
                people.nobodyHoldsAnOrder && !holdsAnOrder;
            people.someoneWaits =
                people.someoneWaits || (idle && holdsAnOrder);
            people.someoneArrived =
                people.someoneArrived ||
                (machine != NULL &&
                 Distance(member->getPosition(), machine->getPosition()) <=
                     reachedDistance);
        }
        return people;
    }

    // What about `machine`, which may be NULL, leaves nothing to do for people
    // ordered to work it.
    const char* SelectedMachineIdleReason(
        Building* machine,
        TaskType orderedTask,
        const std::vector<std::string>& selectedCharacterIds)
    {
        KenshiAgentTelemetry::MachineSnapshot snapshot;
        PopulateMachine(machine, snapshot);
        return KenshiAgentTelemetry::MachineIdleReason(
            orderedTask == OPERATE_MACHINERY ||
                orderedTask == OPERATE_AUTOMATIC_MACHINERY,
            snapshot,
            selectedCharacterIds);
    }

    bool IsStillWalking(Character* character)
    {
        CharMovement* movement = character->getMovement();
        return movement == NULL || movement->isCurrentlyMoving();
    }

    bool HoldsPlayerOrder(Character* character)
    {
        AI* ai = character->getAI();
        AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
        return tasks != NULL && tasks->hasPlayerOrders();
    }

    // An order clears what somebody is at, and Kenshi does not count getting up
    // as an order. GET_UP_STAY_DOWN_THOUGH is left out: somebody who stays down
    // can still crawl, and may never leave it.
    bool IsGettingUp(Character* character)
    {
        AI* ai = character->getAI();
        AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
        if (tasks == NULL)
            return false;
        const TaskType goal = tasks->getCurrentGoal().key();
        return goal == STAND_UP ||
               goal == GET_UP_STAND_UP ||
               goal == FORCE_GET_UP;
    }

    bool AnySelectedWalkingToOrder(const std::vector<hand>& selectedHandles)
    {
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            Character* member = it->getCharacter();
            if (member != NULL && member->isValid() &&
                HoldsPlayerOrder(member) && IsStillWalking(member))
            {
                return true;
            }
        }
        return false;
    }

    // A door that was broken open lets everybody through, whatever its lock
    // says: DoorStuff::isDisabled only returns that it is broken. People open
    // the locked doors of their own faction themselves.
    bool DoorIsShutTo(DoorStuff* door, Character* visitor)
    {
        if (door->isBroken() || !door->isLocked())
            return false;
        Faction* owner = door->getFaction();
        return owner == NULL || owner != visitor->getFaction();
    }

    // The point just outside or just inside the nearest door of a building that
    // the visitor can walk through.
    bool FindNearestDoorPoint(
        Building* building,
        Character* visitor,
        const Ogre::Vector3& origin,
        bool inside,
        Ogre::Vector3& point,
        bool evenLocked = false)
    {
        bool found = false;
        float bestDistanceSquared = 0.0f;
        for (lektor<Building*>::iterator doorIt = building->doors.begin();
             doorIt != building->doors.end();
             ++doorIt)
        {
            Building* doorBuilding = *doorIt;
            if (doorBuilding == NULL || !doorBuilding->isValid())
                continue;
            DoorStuff* door = doorBuilding->getDoor();
            if (door == NULL ||
                !door->isValid() ||
                (!evenLocked && DoorIsShutTo(door, visitor)))
            {
                continue;
            }
            const Ogre::Vector3 candidate = inside
                ? door->getDoorPosInside_extraFarIn(1.0f)
                : door->getDoorPosOutside_extraFarOut(1.0f);
            const float dx = candidate.x - origin.x;
            const float dz = candidate.z - origin.z;
            const float distanceSquared = dx * dx + dz * dz;
            if (!found || distanceSquared < bestDistanceSquared)
            {
                found = true;
                bestDistanceSquared = distanceSquared;
                // Component copies avoid Ogre's imported Vector3 assignment
                // operator, which the KenshiLib import library does not
                // provide to this plug-in.
                point.x = candidate.x;
                point.y = candidate.y;
                point.z = candidate.z;
            }
        }
        return found;
    }

    // Whether the visitor can walk in. Some buildings have no door at all.
    bool IsPlaceOpenToWalkIn(Building* place, Character* visitor)
    {
        const Ogre::Vector3 origin = visitor->getPosition();
        Ogre::Vector3 doorway = origin;
        return place->doors.size() == 0 ||
               FindNearestDoorPoint(place, visitor, origin, true, doorway);
    }

    // Sends whoever is selected into a building, or to its door when it is
    // locked, and says where that is.
    Ogre::Vector3 OrderSelectedToPlace(
        PlayerInterface* player,
        Building* place,
        Character* visitor,
        bool openToWalkIn)
    {
        const Ogre::Vector3 origin = visitor->getPosition();
        const Ogre::Vector3 middle = place->getPosition();
        Ogre::Vector3 destination = origin;
        destination.x = middle.x;
        destination.y = middle.y;
        destination.z = middle.z;
        FindNearestDoorPoint(
            place, visitor, origin, openToWalkIn, destination, !openToWalkIn);
        player->newPlayerTaskSelectedCharacters(
            MOVE_CUS_ORDERED,
            hand(),
            openToWalkIn ? place : NULL,
            destination,
            false);
        return destination;
    }

    // What Kenshi itself calls a building's purpose. A building without one is
    // still somewhere to go, so it is reported as null and not left out.
    const char* PlaceUseName(BuildingDesignation designation)
    {
        switch (designation)
        {
        case BD_SHOP: return "shop";
        case BD_BARRACKS: return "barracks";
        case BD_BAR: return "bar";
        case BD_HOSPITAL: return "hospital";
        case BD_ARMOURY: return "armoury";
        case BD_TREASURE: return "treasury";
        case BD_PRISON: return "prison";
        case BD_HQ: return "headquarters";
        case BD_RESIDENTIAL: return "home";
        case BD_SLAVE_STORAGE: return "slave_storage";
        case BD_RESIDENTIAL_SMALL: return "small_home";
        case BD_NONE:
        default: return NULL;
        }
    }

    struct PlaceSnapshot
    {
        Building* building;
        std::string id;
        float distance;
    };

    bool PlaceNearestFirst(const PlaceSnapshot& left, const PlaceSnapshot& right)
    {
        if (left.distance != right.distance)
            return left.distance < right.distance;
        return left.id < right.id;
    }

    // Every building around here that has an inside.
    //
    // The object scan fills up with whatever lies closest. Inside a bar that is
    // its cups and stools, and the rest of the town did not exist for the agent:
    // on 2026-12-30 it asked one barman and his guard for a first aid kit forty
    // times over, with the town's shops all around it.
    void CollectPlaces(
        RootObject* selected,
        std::vector<PlaceSnapshot>& places,
        bool& complete)
    {
        places.clear();
        complete = false;
        if (ou == NULL || selected == NULL || !selected->isValid())
            return;
        const Ogre::Vector3 origin = selected->getPosition();
        lektor<RootObject*> found;
        ou->getObjectsWithinSphere(
            found,
            origin,
            PLACE_SCAN_RADIUS,
            BUILDING,
            MAX_SCANNED_BUILDINGS,
            selected);
        complete = static_cast<int>(found.size()) < MAX_SCANNED_BUILDINGS;
        for (lektor<RootObject*>::iterator it = found.begin();
             it != found.end();
             ++it)
        {
            RootObject* object = *it;
            if (object == NULL || !object->isValid())
                continue;
            Building* building = object->getHandle().getBuilding();
            if (building == NULL ||
                building->isFurnitureOrDoor() ||
                building->isAWall() != NULL ||
                building->isDestroyed() ||
                !building->hasInterior())
            {
                continue;
            }
            PlaceSnapshot place;
            place.building = building;
            place.id = StableEntityId(building->getHandle());
            if (place.id.empty())
                continue;
            place.distance = Distance(building->getPosition(), origin);
            places.push_back(place);
        }
        std::sort(places.begin(), places.end(), PlaceNearestFirst);
    }

    Building* FindExactPlace(RootObject* selected, const std::string& placeId)
    {
        std::vector<PlaceSnapshot> places;
        bool complete = true;
        CollectPlaces(selected, places, complete);
        for (std::vector<PlaceSnapshot>::const_iterator it = places.begin();
             it != places.end();
             ++it)
        {
            if (it->id == placeId)
                return it->building;
        }
        return NULL;
    }

    void AppendPlaces(
        std::ostringstream& json,
        Character* selected,
        const lektor<Character*>* squad,
        bool& complete)
    {
        std::vector<PlaceSnapshot> places;
        CollectPlaces(selected, places, complete);
        for (size_t index = 0; index < places.size(); ++index)
        {
            Building* place = places[index].building;
            // The member is all Building::getBuildingDesignation returns. The
            // function itself cannot be linked: its return type is one of the
            // two copies that KenshiAgentTelemetry.cpp has to rename.
            const char* use = PlaceUseName(
                static_cast<BuildingDesignation>(place->designation));
            Character* keeper = place->getResidentSquadLeader();
            Faction* owner = place->getFaction();
            GameData* residents = place->residentSquadTemplate;
            if (index > 0)
                json << ",";
            json << "{";
            json << "\"id\":\"" << places[index].id << "\",";
            json << "\"name\":\"" << JsonEscape(place->getName()) << "\",";
            json << "\"use\":";
            if (use == NULL)
                json << "null,";
            else
                json << "\"" << use << "\",";
            json << "\"residents\":";
            if (residents == NULL)
                json << "null,";
            else
                json << "\"" << JsonEscape(residents->name) << "\",";
            json << "\"keeper\":";
            if (keeper == NULL || !keeper->isValid())
                json << "null,";
            else
                json << "\"" << JsonEscape(keeper->getName()) << "\",";
            json << "\"faction\":";
            if (owner == NULL)
                json << "null,";
            else
                json << "\"" << JsonEscape(owner->getName()) << "\",";
            json << "\"public\":" << JsonBool(place->isPublic()) << ",";
            json << "\"for_sale\":" << JsonBool(place->isForSale()) << ",";
            json << "\"locked\":"
                 << JsonBool(!IsPlaceOpenToWalkIn(place, selected))
                 << ",";
            json << "\"squad_inside_ids\":[";
            bool firstInside = true;
            for (unsigned int member = 0;
                 squad != NULL && member < squad->size();
                 ++member)
            {
                Character* person = (*squad)[member];
                if (person == NULL || !person->isValid() ||
                    !SameHandleIdentity(
                        person->isIndoors(), place->getHandle()))
                {
                    continue;
                }
                if (!firstInside)
                    json << ",";
                firstInside = false;
                json << "\"" << StableEntityId(person) << "\"";
            }
            json << "],";
            json << "\"distance\":" << places[index].distance;
            json << "}";
        }
    }

    // Fighters pick their own way to somebody, and a shooter may not need to go
    // in at all.
    bool IsAttackOrder(TaskType task)
    {
        return task == MELEE_ATTACK ||
               task == FOCUSED_MELEE_ATTACK ||
               task == UNPROVOKED_FOCUSED_MELEE_ATTACK ||
               task == MELEE_ATTACK_ANIMAL ||
               task == SHOOT_AT_TARGET ||
               task == RANGED_ATTACK ||
               task == RANGED_ATTACK_FOCUSED ||
               task == RANGED_ATTACK_FOCUSED_UNPROVOKED;
    }

    bool IsExactOrder(Tasker* order, TaskType task, const hand& targetHandle)
    {
        return order != NULL &&
               order->key() == task &&
               SameHandleIdentity(order->subject, targetHandle);
    }

    // Whether anybody is walking in through a door with this exact order next.
    bool AnySelectedWalkingInForOrder(
        const std::vector<hand>& selectedHandles,
        TaskType task,
        const hand& targetHandle)
    {
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            Character* member = it->getCharacter();
            AI* ai = member != NULL && member->isValid()
                ? member->getAI()
                : NULL;
            AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
            if (tasks != NULL &&
                tasks->getCurrentGoal().key() == MOVE_CUS_ORDERED &&
                IsExactOrder(
                    tasks->orders.getSecondTask(), task, targetHandle))
            {
                return true;
            }
        }
        return false;
    }

    struct SelectionOrderedToPerson
    {
        PlayerInterface* player;
        const std::vector<hand>* selectedHandles;
        TaskType task;
        Character* target;

        unsigned int Size() const
        {
            return static_cast<unsigned int>(selectedHandles->size());
        }

        void OrderEveryone()
        {
            player->newPlayerTaskSelectedCharacters(
                task,
                target->getHandle(),
                target->isIndoors().getBuilding(),
                target->getPosition(),
                false);
        }

        bool IsInside(unsigned int index) const
        {
            Building* building = target->isIndoors().getBuilding();
            Character* member = (*selectedHandles)[index].getCharacter();
            return building == NULL ||
                   !building->isValid() ||
                   member == NULL ||
                   !member->isValid() ||
                   SameHandleIdentity(
                       member->isIndoors(), target->isIndoors());
        }

        // Kenshi turns some orders into standing jobs, or into something else
        // for an animal. Only one it took as given can be put behind a door.
        bool TookOrder(unsigned int index) const
        {
            AI* ai = (*selectedHandles)[index].getCharacter()->getAI();
            AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
            return tasks != NULL &&
                   !IsAttackOrder(task) &&
                   IsExactOrder(
                       tasks->orders.getFirstTask(),
                       task,
                       target->getHandle());
        }

        void WalkInThenOrder(unsigned int index)
        {
            Character* member = (*selectedHandles)[index].getCharacter();
            Building* building = target->isIndoors().getBuilding();
            const Ogre::Vector3 origin = member->getPosition();
            Ogre::Vector3 doorway = origin;
            if (!FindNearestDoorPoint(building, member, origin, true, doorway))
                return;
            member->addOrder(
                building, MOVE_CUS_ORDERED, NULL, false, true, doorway);
            member->addOrder(
                building, task, target, false, false, target->getPosition());
        }
    };

    bool HasRefusedOrder(const hand& person)
    {
        return g_orderRefusals.Refused(StableEntityId(person.getCharacter()));
    }

    // Gives the selection an order about a person, through the door first for
    // whoever is not in that person's building.
    //
    // Kenshi's route to somebody who cannot be stood next to, such as a barman
    // behind his counter, ends wherever its search gave up. From across The Hub
    // that was outside the bar's back wall, where Kenshi dropped every further
    // order to him, talking included; from inside the bar the same orders work.
    // Measured on 2026-12-29. A player clicks the bar's floor first, too.
    void OrderSelectionToPerson(
        PlayerInterface* player,
        const std::vector<hand>& selectedHandles,
        TaskType task,
        Character* target)
    {
        SelectionOrderedToPerson selection;
        selection.player = player;
        selection.selectedHandles = &selectedHandles;
        selection.task = task;
        selection.target = target;
        KenshiAgentTelemetry::OrderPartyThroughDoor(selection);
        KenshiAgentTelemetry::RememberOrderToPerson(
            g_sentToTalk,
            selectedHandles,
            target->getHandle(),
            task == PLAYER_TALK_TO,
            SameCharacterIdentity,
            HasRefusedOrder);
    }

    // Takes out whoever refused the order being followed.
    void KeepOnlyWhoTookOrder(std::vector<hand>& selectedHandles)
    {
        const int index =
            FindNativeAcknowledgement(g_activeNativeCommand.commandId);
        if (index < 0 || g_nativeAcknowledgements[index].refusals.empty())
            return;
        std::vector<hand> took;
        for (std::vector<hand>::const_iterator it = selectedHandles.begin();
             it != selectedHandles.end();
             ++it)
        {
            if (!KenshiAgentTelemetry::NativeOrderRefusals::Refused(
                    g_nativeAcknowledgements[index].refusals,
                    StableEntityId(it->getCharacter())))
            {
                took.push_back(*it);
            }
        }
        selectedHandles.swap(took);
    }

    bool TryGetInventorySectionQuantity(
        Building* target,
        const std::string& sectionName,
        int& quantity)
    {
        quantity = 0;
        if (target == NULL || !target->isValid())
            return false;
        Inventory* inventory = target->getInventory();
        if (inventory == NULL)
            return false;
        InventorySection* section = inventory->getSection(sectionName);
        if (section == NULL)
            return false;
        const Ogre::vector<InventorySection::SectionItem>::type& items =
            section->getItems();
        for (size_t index = 0; index < items.size(); ++index)
        {
            Item* item = items[index].item;
            if (item == NULL || !item->isValid() || item->quantity <= 0)
                continue;
            quantity += item->quantity;
        }
        return true;
    }

    // Populate the engine-owned resource state that distinguishes an order
    // recipient from an accepted operator.
    //
    // `newPlayerTaskSelectedCharacters` only places work on the selected
    // characters. Kenshi accepts a character into a machine separately:
    // `UseableStuff::tryOperate` inserts its handle into `currentOperators`
    // only while that set is below `numOperatorsMax`. These fields are the
    // acceptance boundary. Selection size, task queues, current activity, and
    // animation are deliberately absent from this read.
    void PopulateNaturalResourceState(
        Building* target,
        NaturalResourceTargetSnapshot& snapshot)
    {
        snapshot.operatorCapacityKnown = false;
        snapshot.currentOperatorsComplete = false;
        snapshot.currentOperatorIds.clear();
        snapshot.outputInventoryComplete = false;
        snapshot.outputInventory.clear();
        if (target == NULL || !target->isValid())
            return;

        UseableStuff* useable = target->getUseableStuff();
        if (useable != NULL && useable->numOperatorsMax >= 0)
        {
            snapshot.operatorCapacityKnown = true;
            snapshot.operatorCapacity = useable->numOperatorsMax;
            snapshot.currentOperatorsComplete = true;
            std::set<std::string> seenOperatorIds;
            typedef std::set<hand, std::less<hand>,
                Ogre::STLAllocator<hand, Ogre::GeneralAllocPolicy > >
                OperatorSet;
            for (OperatorSet::const_iterator it =
                     useable->currentOperators.begin();
                 it != useable->currentOperators.end();
                 ++it)
            {
                Character* current = it->getCharacter();
                const std::string operatorId = StableEntityId(current);
                if (operatorId.empty() ||
                    !seenOperatorIds.insert(operatorId).second)
                {
                    snapshot.currentOperatorsComplete = false;
                    continue;
                }
                snapshot.currentOperatorIds.push_back(operatorId);
            }
            std::sort(
                snapshot.currentOperatorIds.begin(),
                snapshot.currentOperatorIds.end());
            if (snapshot.currentOperatorIds.size() >
                static_cast<unsigned int>(snapshot.operatorCapacity))
            {
                snapshot.currentOperatorsComplete = false;
            }
        }

        Inventory* inventory = target->getInventory();
        InventorySection* output =
            inventory != NULL ? inventory->getSection("out") : NULL;
        if (output == NULL)
            return;
        snapshot.outputInventoryComplete = true;
        const Ogre::vector<InventorySection::SectionItem>::type& items =
            output->getItems();
        for (size_t index = 0; index < items.size(); ++index)
        {
            if (snapshot.outputInventory.size() >= MAX_RESOURCE_OUTPUT_ITEMS)
            {
                snapshot.outputInventoryComplete = false;
                break;
            }
            Item* item = items[index].item;
            if (item == NULL || !item->isValid())
            {
                snapshot.outputInventoryComplete = false;
                continue;
            }
            NaturalResourceTargetSnapshot::OutputItem outputItem;
            outputItem.name = item->getName();
            outputItem.quantity = item->quantity;
            outputItem.itemType = static_cast<int>(item->getItemType());
            snapshot.outputInventory.push_back(outputItem);
        }
    }

    // True only when Kenshi's accepted-operator set intersects the exact
    // command recipients. A queued order or a selected character is not an
    // operator and is intentionally unable to make this true.
    bool HasSelectedResourceOperator(
        Building* target,
        const std::vector<std::string>& selectedCharacterIds)
    {
        if (target == NULL || !target->isValid() ||
            selectedCharacterIds.empty())
        {
            return false;
        }
        UseableStuff* useable = target->getUseableStuff();
        if (useable == NULL)
            return false;
        typedef std::set<hand, std::less<hand>,
            Ogre::STLAllocator<hand, Ogre::GeneralAllocPolicy > > OperatorSet;
        for (OperatorSet::const_iterator it =
                 useable->currentOperators.begin();
             it != useable->currentOperators.end();
             ++it)
        {
            const std::string operatorId = StableEntityId(it->getCharacter());
            if (!operatorId.empty() &&
                std::find(
                    selectedCharacterIds.begin(),
                    selectedCharacterIds.end(),
                    operatorId) != selectedCharacterIds.end())
            {
                return true;
            }
        }
        return false;
    }

    struct SelectionOperating
    {
        Building* target;
        const std::vector<std::string>* selectedCharacterIds;

        unsigned int Size() const
        {
            return static_cast<unsigned int>(selectedCharacterIds->size());
        }

        bool IsAtIt(unsigned int index) const
        {
            return HasSelectedResourceOperator(
                target,
                std::vector<std::string>(1, (*selectedCharacterIds)[index]));
        }
    };

    bool IsSelectionOperating(
        Building* target,
        const std::vector<std::string>& selectedCharacterIds)
    {
        SelectionOperating selection;
        selection.target = target;
        selection.selectedCharacterIds = &selectedCharacterIds;
        return KenshiAgentTelemetry::IsEverybodyAtIt(selection);
    }

