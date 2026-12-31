    // Has one person walk to another, through the door first if need be.
    void WalkToPerson(Character* member, Character* target)
    {
        const std::vector<hand> one(1, member->getHandle());
        SelectionOrderedToPerson order;
        order.player = NULL;
        order.selectedHandles = &one;
        order.task = MOVE_CUS_ORDERED;
        order.target = target;
        member->addOrder(
            target->isIndoors().getBuilding(),
            MOVE_CUS_ORDERED,
            target,
            false,
            true,
            target->getPosition());
        if (!order.IsInside(0))
            order.WalkInThenOrder(0);
    }

    // Whoever is walking on the active command.
    struct PartyOnAWalk
    {
        const std::vector<hand>* selectedHandles;
        // The building they walk into, if any.
        Building* building;
        // The person they walk to, if any.
        Character* person;

        Character* Member(unsigned int index) const
        {
            return (*selectedHandles)[index].getCharacter();
        }

        // Nobody is called away from a fight, a conversation or another order,
        // or while they are still getting to their feet.
        bool IsFreeToWalk(unsigned int index) const
        {
            Character* member = Member(index);
            return !member->isUnconcious() &&
                   !member->isInCombatMode(true, true) &&
                   !HoldsPlayerOrder(member) &&
                   !IsGettingUp(member) &&
                   !IsExactDialogueTargetOpen((*selectedHandles)[index]);
        }

        void SendOn(unsigned int index)
        {
            Character* member = Member(index);
            if (person != NULL)
            {
                WalkToPerson(member, person);
                return;
            }
            Ogre::Vector3 destination = member->getPosition();
            destination.x = g_activeNativeCommand.destinationX;
            destination.y = g_activeNativeCommand.destinationY;
            destination.z = g_activeNativeCommand.destinationZ;
            member->addOrder(
                building, MOVE_CUS_ORDERED, NULL, false, true, destination);
        }
    };

    void SendOnWhoStoppedShortOf(
        const std::vector<hand>& selectedHandles,
        const std::vector<KenshiAgentTelemetry::NativeMovementPosition>&
            positions,
        const std::vector<bool>& gotThere,
        Building* building,
        Character* person)
    {
        PartyOnAWalk party;
        party.selectedHandles = &selectedHandles;
        party.building = building;
        party.person = person;
        KenshiAgentTelemetry::SendOnWhoStoppedShort(
            party, g_activeNativeCommand.sentOnFrom, positions, gotThere);
    }

    // Where everybody on a walk is, and whether they are in the same building,
    // or both outdoors, as where they are going. False once somebody is gone.
    bool TryGetWalkPositions(
        const std::vector<hand>& selectedHandles,
        const hand* destinationIndoors,
        std::vector<KenshiAgentTelemetry::NativeMovementPosition>& positions)
    {
        positions.clear();
        for (unsigned int index = 0; index < selectedHandles.size(); ++index)
        {
            Character* member = selectedHandles[index].getCharacter();
            if (member == NULL || !member->isValid())
                return false;
            const Ogre::Vector3 memberPosition = member->getPosition();
            KenshiAgentTelemetry::NativeMovementPosition position;
            position.x = memberPosition.x;
            position.z = memberPosition.z;
            position.walking = IsStillWalking(member);
            if (destinationIndoors != NULL)
            {
                position.sameSideOfWall = SameHandleIdentity(
                    member->isIndoors(), *destinationIndoors);
            }
            positions.push_back(position);
        }
        return true;
    }

    struct PartySentToTalk
    {
        const KenshiAgentTelemetry::SentToTalk<hand>* sent;
        Character* target;

        unsigned int Size() const
        {
            return static_cast<unsigned int>(sent->people.size());
        }

        Character* Member(unsigned int index) const
        {
            Character* member = sent->people[index].getCharacter();
            return member != NULL && member->isValid() ? member : NULL;
        }

        // The order may wait behind the one to walk in through the door.
        bool WantsToTalk(unsigned int index) const
        {
            Character* member = Member(index);
            AI* ai = member != NULL ? member->getAI() : NULL;
            AITaskSytem* tasks = ai != NULL ? ai->getTaskSystem() : NULL;
            return tasks != NULL &&
                   (IsExactOrder(
                        tasks->orders.getFirstTask(),
                        PLAYER_TALK_TO,
                        sent->target) ||
                    IsExactOrder(
                        tasks->orders.getSecondTask(),
                        PLAYER_TALK_TO,
                        sent->target));
        }

        bool IsTalkOpen() const
        {
            return IsExactDialogueTargetOpen(sent->target);
        }

        bool IsTalking(unsigned int index) const
        {
            return IsExactDialogueTargetOpen(sent->people[index]);
        }

        void ComeAlong(unsigned int index)
        {
            WalkToPerson(Member(index), target);
        }
    };

    void MonitorPartiesSentToTalk()
    {
        for (size_t index = g_sentToTalk.size(); index-- > 0;)
        {
            PartySentToTalk party;
            party.sent = &g_sentToTalk[index];
            party.target = party.sent->target.getCharacter();
            if (party.target == NULL ||
                !party.target->isValid() ||
                KenshiAgentTelemetry::LetOnePersonTalk(party))
            {
                g_sentToTalk.erase(g_sentToTalk.begin() + index);
            }
        }
    }

    void MonitorActiveNativeCommand(PlayerInterface* player)
    {
        if (!g_activeNativeCommand.active)
            return;

        if (g_activeNativeCommand.isCharacterEditorConfirmationPending)
        {
            const bool editorOpen =
                gui != NULL && gui->isCharacterEditorMode();
            if (!editorOpen)
            {
                FinishActiveNativeCommand(
                    "completed", "character_editor_confirmed");
                return;
            }
            if (GetTickCount() -
                    g_activeNativeCommand.characterEditorConfirmationStartedTick >=
                10000)
            {
                FinishActiveNativeCommand(
                    "cancelled", "character_editor_confirmation_timeout");
            }
            return;
        }

        if (g_activeNativeCommand.isDialogueOptionPending)
        {
            if (gui == NULL ||
                gui->dialogue == NULL ||
                !gui->dialogue->isVisible() ||
                gui->dialogue->dialogue == NULL)
            {
                FinishActiveNativeCommand("completed", "dialogue_closed");
                return;
            }
            std::string currentTargetId;
            if (!TryGetDialogueTargetId(currentTargetId))
            {
                FinishActiveNativeCommand(
                    "cancelled", "dialogue_target_unavailable");
                return;
            }
            if (currentTargetId != g_activeNativeCommand.targetId)
            {
                FinishActiveNativeCommand(
                    "completed", "dialogue_target_changed");
                return;
            }
            std::vector<std::string> currentOptions;
            if (!TryGetDialogueOptions(currentOptions))
            {
                FinishActiveNativeCommand(
                    "cancelled", "dialogue_options_unavailable");
                return;
            }
            if (currentOptions != g_activeNativeCommand.dialogueOptionsBefore)
            {
                FinishActiveNativeCommand(
                    "completed", "dialogue_options_changed");
                return;
            }
            if (GetTickCount() -
                    g_activeNativeCommand.dialogueOptionStartedTick >=
                10000)
            {
                FinishActiveNativeCommand(
                    "cancelled", "dialogue_option_timeout");
            }
            return;
        }

        if (g_activeNativeCommand.isProspectingSurveyPending)
        {
            ProspectingWindow* prospecting = ProspectingWindow::getSingleton();
            if (prospecting == NULL || prospecting->window == NULL)
            {
                FinishActiveNativeCommand(
                    "cancelled", "prospecting_window_unavailable");
                return;
            }
            const DWORD now = GetTickCount();
            const bool rendered = prospecting->window->getVisible();
            if (!g_activeNativeCommand.prospectingResultObserved)
            {
                if (!rendered)
                {
                    if (now - g_activeNativeCommand.prospectingStartedTick >= 30000)
                    {
                        FinishActiveNativeCommand(
                            "cancelled", "prospecting_results_timeout");
                    }
                    return;
                }
                if (!CaptureVisibleProspectSurvey(prospecting))
                {
                    FinishActiveNativeCommand(
                        "cancelled", "prospecting_results_unavailable");
                    return;
                }
                g_activeNativeCommand.prospectingResultObserved = true;
                prospecting->hide();
                prospecting->window->setVisible(false);
                g_activeNativeCommand.prospectingHiddenSinceTick = now;
                return;
            }
            if (rendered)
            {
                prospecting->hide();
                prospecting->window->setVisible(false);
                g_activeNativeCommand.prospectingHiddenSinceTick = now;
                return;
            }
            if (now - g_activeNativeCommand.prospectingHiddenSinceTick < 250)
                return;
            // The real results were visible and read, then the concrete widget
            // remained hidden across later game updates.
            FinishActiveNativeCommand(
                "completed", "resource_survey_published");
            return;
        }

        if (g_activeNativeCommand.isTradeWindowPending)
        {
            // The pair is observed, not counted. "Two windows are open" was the
            // old terminal, and it reported `trade_window_open` for a pairing a
            // transfer then could not find on either side -- a count cannot say
            // *whose* windows those are.
            //
            // The terminal is now the state the next command actually needs:
            // both requested owners resolvable by the same advertised id the
            // agent will send back. Completion evidence and the agent's own view
            // of the world come from one function, so a window that this reports
            // as open is a window `transfer_item` can act on.
            InventoryGUI* firstWindow =
                gui != NULL
                    ? FindOpenInventoryWindow(
                          gui, g_activeNativeCommand.targetId)
                    : NULL;
            InventoryGUI* secondWindow =
                gui != NULL
                    ? FindOpenInventoryWindow(
                          gui, g_activeNativeCommand.destinationId)
                    : NULL;
            if (firstWindow == NULL || secondWindow == NULL)
            {
                // Kenshi may never open the pair, and says nothing when it
                // does not.
                if (GetTickCount() -
                        g_activeNativeCommand.tradeWindowStartedTick >=
                    10000)
                {
                    FinishActiveNativeCommand(
                        "cancelled", "trade_window_timeout");
                }
                return;
            }

            // Open is not the same as reachable, and `showTradeWindow` does not
            // care: it draws whichever two hands it is given, from any distance.
            // Measured twice by Levi -- a trade screen against a shopkeeper on
            // the far side of The Hub, refusing every transfer in it, because
            // the window has no proximity opinion and the refusal only arrives
            // once an item is moved.
            //
            // So the engine is asked the moment there is something to ask it
            // about. `isWithinRangeToTrade` is the same predicate the transfer
            // consults, and a pairing that fails it is closed rather than left
            // standing: a trade window that cannot trade is a worse state to
            // hand back than no window at all.
            Character* selected =
                player != NULL ? player->selectedCharacter.getCharacter() : NULL;
            bool rangeKnown = false;
            const bool reachable =
                InventoryWindowIsWithinTradeRange(
                    secondWindow, selected, false, rangeKnown);
            if (rangeKnown && !reachable)
            {
                gui->closeTradeWindow();
                FinishActiveNativeCommand("cancelled", "out_of_trade_range");
                return;
            }
            FinishActiveNativeCommand("completed", "trade_window_open");
            return;
        }

        // PLAYER_TALK_TO can open a nearby conversation while the world stays
        // paused. That exact target is success, not a pause stall. Check the
        // native terminal before the generic movement-pause watchdog so a
        // dialogue modal (which removes the pause control) can never turn a
        // completed talk order into `world_paused`.
        if (!g_activeNativeCommand.isWalk &&
            (!g_activeNativeCommand.isContextAction ||
             g_activeNativeCommand.expectedTask == PLAYER_TALK_TO) &&
            IsExactDialogueTargetOpen(g_activeNativeCommand.targetHandle))
        {
            FinishActiveNativeCommand(
                "completed",
                "exact_dialogue_target_open");
            return;
        }

        std::string selectedId;
        hand selectedHandle;
        std::vector<hand> selectedHandles;
        const char* selectionReason =
            g_activeNativeCommand.selectedCharacterIds.size() > 1
                ? ResolveExactSelectionBasis(
                    player,
                    g_activeNativeCommand.selectedCharacterIds,
                    selectedId,
                    selectedHandle,
                    selectedHandles)
                : (TryGetExactSelection(player, selectedId, selectedHandle)
                       ? SELECTION_BASIS_OK
                       : "selection_singleton_unresolved");
        if (selectionReason != SELECTION_BASIS_OK)
        {
            FinishActiveNativeCommand("cancelled", selectionReason);
            return;
        }
        if (selectedId != g_activeNativeCommand.selectedCharacterId)
        {
            // Resolvable, but for someone else: the order outlived the party it
            // was authored for. Distinct from being unable to resolve at all.
            FinishActiveNativeCommand("cancelled", "selection_primary_changed");
            return;
        }
        if (selectedHandles.empty())
            selectedHandles.push_back(selectedHandle);
        // Whoever refused is still at something else, and says nothing about how
        // the order is going.
        KeepOnlyWhoTookOrder(selectedHandles);
        if (g_activeNativeCommand.isContextAction && !selectedHandles.empty())
            selectedHandle = selectedHandles[0];
        Character* walker = selectedHandle.getCharacter();
        bool resourceTaskActive = false;
        if (g_activeNativeCommand.isContextAction)
        {
            // Dispatched on the recorded target kind, not on a task value.
            // Asking `expectedTask == FIRST_AID_ORDER` made a task stand in for
            // a target kind, so a character order silently inherited the
            // building branch below and was cancelled for having no building.
            if (g_activeNativeCommand.targetKind ==
                NATIVE_TARGET_NEARBY_CHARACTER)
            {
                // An order at a person. The target is looked up in the same
                // nearby sphere it was issued from, because that is the
                // population the order names -- squad membership is not
                // required and is exactly the wrong fence: the people orders
                // are for are hostiles, the unconscious, and the dead.
                Character* target =
                    g_activeNativeCommand.targetHandle.getCharacter();
                bool exactIdentityFound = false;
                Character* current = FindExactNearbyCharacter(
                    player,
                    g_activeNativeCommand.targetId,
                    exactIdentityFound);
                if (target == NULL ||
                    !target->isValid() ||
                    current == NULL ||
                    !SameHandleIdentity(
                        target->getHandle(),
                        current->getHandle()))
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                // Goal adoption is the terminal proof, the same one first aid
                // and mining already rely on. Kenshi holding the exact ordered
                // task against the exact ordered person is the only evidence
                // that the order took; nothing else here can say so.
                if (AnySelectedHasExactContextGoal(
                        selectedHandles,
                        g_activeNativeCommand.expectedTask,
                        current->getHandle()) ||
                    AnySelectedWalkingInForOrder(
                        selectedHandles,
                        g_activeNativeCommand.expectedTask,
                        current->getHandle()))
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "context_task_started");
                    return;
                }
            }
            else if (g_activeNativeCommand.targetKind ==
                     NATIVE_TARGET_SQUAD_CHARACTER)
            {
                Character* target =
                    g_activeNativeCommand.targetHandle.getCharacter();
                bool exactIdentityFound = false;
                Character* current = FindExactSquadMember(
                    player,
                    g_activeNativeCommand.targetId,
                    exactIdentityFound);
                if (target == NULL ||
                    !target->isValid() ||
                    current == NULL ||
                    !SameHandleIdentity(
                        target->getHandle(),
                        current->getHandle()))
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                if (AnySelectedHasExactContextGoal(
                        selectedHandles,
                        g_activeNativeCommand.expectedTask,
                        current->getHandle()) ||
                    AnySelectedWalkingInForOrder(
                        selectedHandles,
                        g_activeNativeCommand.expectedTask,
                        current->getHandle()))
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "context_task_started");
                    return;
                }
            }
            else if (g_activeNativeCommand.targetKind ==
                     NATIVE_TARGET_WORLD_OBJECT)
            {
                RootObject* target =
                    g_activeNativeCommand.targetHandle.getRootObject();
                const bool instantGroundConsumptionOrder =
                    g_activeNativeCommand.expectedTask == PICKUP ||
                    g_activeNativeCommand.expectedTask == EAT_FOOD_ON_GROUND;
                if (target == NULL || !target->isValid())
                {
                    if (instantGroundConsumptionOrder &&
                        !(ou != NULL && ou->isPaused()))
                    {
                        FinishActiveNativeCommand(
                            "completed",
                            "context_task_started");
                        return;
                    }
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                if (StableEntityId(target->getHandle()) !=
                    g_activeNativeCommand.targetId)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                const bool allowQueuedOrder = !(ou != NULL && ou->isPaused());
                if (AnySelectedHasAdoptedObjectOrder(
                        selectedHandles,
                        g_activeNativeCommand.expectedTask,
                        target->getHandle(),
                        allowQueuedOrder))
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "context_task_started");
                    return;
                }
            }
            else if (g_activeNativeCommand.targetKind != NATIVE_TARGET_BUILDING)
            {
                // No fall-through default. Being the last branch is how the
                // building case acquired a character order in the first place,
                // and a target kind nobody has written monitoring for must say
                // so rather than be resolved as whatever happens to be last.
                FinishActiveNativeCommand(
                    "cancelled",
                    "target_kind_unmonitored");
                return;
            }
            else
            {
                Building* contextTarget =
                    g_activeNativeCommand.targetHandle.getBuilding();
                if (contextTarget == NULL ||
                    !contextTarget->isValid() ||
                    StableEntityId(contextTarget->getHandle()) !=
                        g_activeNativeCommand.targetId)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                if (!InspectNaturalResource(contextTarget)
                        .structurallyRecognized ||
                    contextTarget->getDefaultTask() !=
                        g_activeNativeCommand.expectedTask)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_role_invalid");
                    return;
                }
                if (g_activeNativeCommand.isResourceProduction)
                {
                    int outputQuantity = 0;
                    const bool outputKnown =
                        TryGetInventorySectionQuantity(
                            contextTarget,
                            "out",
                            outputQuantity);
                    resourceTaskActive = HasSelectedResourceOperator(
                        contextTarget,
                        g_activeNativeCommand.selectedCharacterIds);
                    const KenshiAgentTelemetry::ResourceProductionState state =
                        KenshiAgentTelemetry::EvaluateResourceProduction(
                            outputKnown,
                            outputQuantity,
                            static_cast<int>(
                                g_activeNativeCommand.minimumOutputQuantity),
                            resourceTaskActive,
                            g_activeNativeCommand.resourceTaskObserved);
                    if (state == KenshiAgentTelemetry::
                            RESOURCE_PRODUCTION_OUTPUT_UNKNOWN)
                    {
                        FinishActiveNativeCommand(
                            "cancelled",
                            "resource_output_unknown");
                        return;
                    }
                    if (state == KenshiAgentTelemetry::
                            RESOURCE_PRODUCTION_OUTPUT_READY)
                    {
                        bool selectedOrdersActive = false;
                        bool resourceReleaseUnavailable = false;
                        std::vector<Character*> resourceRecipients;
                        for (std::vector<hand>::const_iterator it =
                                 selectedHandles.begin();
                             it != selectedHandles.end();
                             ++it)
                        {
                            Character* recipient = it->getCharacter();
                            AI* resourceAI =
                                recipient != NULL ? recipient->getAI() : NULL;
                            AITaskSytem* resourceTasks =
                                resourceAI != NULL
                                    ? resourceAI->getTaskSystem()
                                    : NULL;
                            CharMovement* resourceMovement =
                                recipient != NULL
                                    ? recipient->getMovement()
                                    : NULL;
                            if (recipient == NULL || resourceTasks == NULL ||
                                resourceMovement == NULL)
                            {
                                resourceReleaseUnavailable = true;
                                continue;
                            }
                            resourceRecipients.push_back(recipient);
                            if (resourceTasks->hasPlayerOrders())
                                selectedOrdersActive = true;
                        }
                        if (g_activeNativeCommand.
                                resourceTaskIssuedByCommand &&
                            resourceReleaseUnavailable)
                        {
                            FinishActiveNativeCommand(
                                "cancelled",
                                "resource_task_release_unavailable");
                            return;
                        }
                        const bool releaseStillActive =
                            resourceTaskActive || selectedOrdersActive;
                        const bool releaseConfirmed =
                            g_activeNativeCommand.resourceTaskReleaseRequested &&
                            KenshiAgentTelemetry::
                                ObserveResourceTaskReleaseConfirmation(
                                    g_activeNativeCommand.
                                        resourceTaskReleaseWindow,
                                    releaseStillActive,
                                    GetTickCount());
                        const KenshiAgentTelemetry::ResourceTaskReleaseState
                            releaseState = KenshiAgentTelemetry::
                                EvaluateResourceTaskRelease(
                                    g_activeNativeCommand.
                                        resourceTaskIssuedByCommand,
                                    g_activeNativeCommand.
                                        resourceTaskReleaseRequested,
                                    releaseConfirmed);
                        if (releaseState == KenshiAgentTelemetry::
                                RESOURCE_TASK_RELEASE_REQUESTED)
                        {
                            // newPlayerTaskSelectedCharacters(..., false)
                            // replaced every recipient's prior ordinary order
                            // queue, so this command owns those queues. Release
                            // all recipients, not merely the primary; selection
                            // is a dispatch basis and the accepted-operator set
                            // may contain any subset of it.
                            for (std::vector<Character*>::const_iterator it =
                                     resourceRecipients.begin();
                                 it != resourceRecipients.end();
                                 ++it)
                            {
                                Character* recipient = *it;
                                AI* resourceAI = recipient->getAI();
                                AITaskSytem* resourceTasks =
                                    resourceAI->getTaskSystem();
                                CharMovement* resourceMovement =
                                    recipient->getMovement();
                                recipient->removeJob(
                                    g_activeNativeCommand.expectedTask);
                                resourceTasks->clearOrders();
                                resourceMovement->halt();
                            }
                            g_activeNativeCommand.
                                resourceTaskReleaseRequested = true;
                            KenshiAgentTelemetry::
                                ResetResourceTaskReleaseConfirmationWindow(
                                    g_activeNativeCommand.
                                        resourceTaskReleaseWindow);
                            return;
                        }
                        if (releaseState == KenshiAgentTelemetry::
                                RESOURCE_TASK_RELEASE_WAITING)
                        {
                            return;
                        }
                        FinishActiveNativeCommand(
                            "completed",
                            releaseState == KenshiAgentTelemetry::
                                    RESOURCE_TASK_RELEASE_CONFIRMED
                                ? "resource_output_ready_task_released"
                                : "resource_output_ready");
                        return;
                    }
                    if (state == KenshiAgentTelemetry::
                            RESOURCE_PRODUCTION_TASK_ENDED)
                    {
                        const std::string idleReason =
                            ReachedMachineIdleReason(
                                contextTarget,
                                g_activeNativeCommand.expectedTask,
                                selectedHandles,
                                g_activeNativeCommand.selectedCharacterIds);
                        FinishActiveNativeCommand(
                            "cancelled",
                            idleReason.empty()
                                ? "resource_task_ended_without_output"
                                : idleReason.c_str());
                        return;
                    }
                    if (resourceTaskActive)
                        g_activeNativeCommand.resourceTaskObserved = true;
                }
                else if (HasSelectedResourceOperator(
                             contextTarget,
                             g_activeNativeCommand.selectedCharacterIds))
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "resource_operator_accepted");
                    return;
                }
            }
        }

        const bool worldPaused = ou != NULL && ou->isPaused();
        if (worldPaused)
        {
            // Paused gaps are controller/human thinking time, not evidence
            // that Kenshi's pathfinder has failed to advance.
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
        }
        if (KenshiAgentTelemetry::ObserveNativeMovementPause(
                g_activeNativeCommand.pauseWindow,
                worldPaused,
                GetTickCount()))
        {
            FinishActiveNativeCommand("cancelled", "world_paused");
            return;
        }
        if (worldPaused)
            return;

        if (g_activeNativeCommand.isContextAction)
        {
            if (
                g_activeNativeCommand.isResourceProduction &&
                resourceTaskActive)
            {
                KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                    g_activeNativeCommand.stallWindow);
                return;
            }
            if (walker == NULL || !walker->isValid())
            {
                FinishActiveNativeCommand("cancelled", "selection_mismatch");
                return;
            }
            const Ogre::Vector3 here = walker->getPosition();
            if (KenshiAgentTelemetry::ObserveNativeMovementStall(
                    g_activeNativeCommand.stallWindow,
                    false,
                    here.x,
                    here.z,
                    GetTickCount()))
            {
                // Say which of the two silences this was. A character that holds
                // no order and no goal is not stuck: Kenshi took the order and
                // let it go, and reporting that as `movement_stalled` sends the
                // agent to look at pathing for a problem that was never there.
                // A machine that cannot be worked is a third: whoever reached a
                // full ore deposit, or one with no place left, is standing
                // exactly where they were sent.
                const std::string idleReason = ReachedMachineIdleReason(
                    g_activeNativeCommand.targetHandle.getBuilding(),
                    g_activeNativeCommand.expectedTask,
                    selectedHandles,
                    g_activeNativeCommand.selectedCharacterIds);
                FinishActiveNativeCommand(
                    "cancelled",
                    !idleReason.empty()
                        ? idleReason.c_str()
                        : AllSelectedHoldNoOrderAtAll(selectedHandles)
                            ? "order_not_retained"
                            : "movement_stalled");
            }
            return;
        }

        if (g_activeNativeCommand.isWalk)
        {
            if (walker == NULL || !walker->isValid())
            {
                FinishActiveNativeCommand("cancelled", "selection_mismatch");
                return;
            }
            TownBase* mapTown = NULL;
            if (g_activeNativeCommand.isMapTravel)
            {
                mapTown =
                    g_activeNativeCommand.targetHandle.getTown();
                if (mapTown == NULL ||
                    !mapTown->isValid() ||
                    StableEntityId(mapTown->getHandle()) !=
                        g_activeNativeCommand.targetId)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                if (!IsKnownMapDestination(mapTown))
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_role_invalid");
                    return;
                }
            }
            float destinationX = g_activeNativeCommand.destinationX;
            float destinationZ = g_activeNativeCommand.destinationZ;
            if (!g_activeNativeCommand.hasFixedDestination)
            {
                // Walking to somebody who is walking themselves: aim at where
                // they are now, not where they were when the order was given.
                bool exactSquadIdentityFound = false;
                Character* follow = g_activeNativeCommand.isSquadRegroup
                    ? FindExactSquadMember(
                        player,
                        g_activeNativeCommand.targetId,
                        exactSquadIdentityFound)
                    : g_activeNativeCommand.targetHandle.getCharacter();
                if (follow == NULL ||
                    !follow->isValid() ||
                    StableEntityId(follow) != g_activeNativeCommand.targetId)
                {
                    FinishActiveNativeCommand("cancelled", "target_lifetime_changed");
                    return;
                }
                if (g_activeNativeCommand.isSquadRegroup)
                    g_activeNativeCommand.targetHandle = follow->getHandle();
                const Ogre::Vector3 followPosition = follow->getPosition();
                destinationX = followPosition.x;
                destinationZ = followPosition.z;
            }
            const Ogre::Vector3 here = walker->getPosition();
            if (mapTown != NULL)
            {
                bool currentTownIdentityMatches = true;
                bool insideTownWalls = true;
                std::vector<KenshiAgentTelemetry::NativeMovementPosition>
                    positions;
                for (unsigned int index = 0;
                     index < selectedHandles.size();
                     ++index)
                {
                    Character* member =
                        selectedHandles[index].getCharacter();
                    if (member == NULL || !member->isValid())
                    {
                        FinishActiveNativeCommand(
                            "cancelled",
                            "selection_mismatch");
                        return;
                    }
                    TownBase* currentTown =
                        member->getCurrentTownLocation();
                    currentTownIdentityMatches =
                        currentTownIdentityMatches &&
                        currentTown != NULL &&
                        currentTown->isValid() &&
                        StableEntityId(currentTown->getHandle()) ==
                            g_activeNativeCommand.targetId;
                    insideTownWalls =
                        insideTownWalls &&
                        member->amInsideTownWalls() != 0;
                    const Ogre::Vector3 memberPosition =
                        member->getPosition();
                    KenshiAgentTelemetry::NativeMovementPosition position;
                    position.x = memberPosition.x;
                    position.z = memberPosition.z;
                    position.walking = IsStillWalking(member);
                    positions.push_back(position);
                }
                float stallX = here.x;
                float stallZ = here.z;
                const bool currentLegReached = KenshiAgentTelemetry::
                    ObserveNativeGroupArrival(
                        g_activeNativeCommand.stallWindow,
                        positions,
                        destinationX,
                        destinationZ,
                        KenshiAgentTelemetry::WALK_DESTINATION_TOLERANCE,
                        GetTickCount(),
                        stallX,
                        stallZ);
                const KenshiAgentTelemetry::NativeMapTravelDecision decision =
                    KenshiAgentTelemetry::EvaluateNativeMapTravel(
                        currentTownIdentityMatches,
                        mapTown->hasGates(),
                        insideTownWalls,
                        currentLegReached,
                        g_activeNativeCommand.mapInteriorOrderIssued);
                if (decision == KenshiAgentTelemetry::MAP_TRAVEL_COMPLETE)
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "map_destination_reached");
                    return;
                }
                if (decision ==
                    KenshiAgentTelemetry::MAP_TRAVEL_ISSUE_INTERIOR_ORDER)
                {
                    const Ogre::Vector3 interior =
                        mapTown->getPosition();
                    player->newPlayerTaskSelectedCharacters(
                        MOVE_CUS_ORDERED,
                        hand(),
                        NULL,
                        interior,
                        false);
                    g_activeNativeCommand.mapInteriorOrderIssued = true;
                    g_activeNativeCommand.originX = here.x;
                    g_activeNativeCommand.originZ = here.z;
                    g_activeNativeCommand.destinationX = interior.x;
                    g_activeNativeCommand.destinationY = interior.y;
                    g_activeNativeCommand.destinationZ = interior.z;
                    g_activeNativeCommand.sentOnFrom.clear();
                    g_lastNativeCommandResult =
                        "map_destination_entry_issued";
                    KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                        g_activeNativeCommand.stallWindow);
                    return;
                }
                if (decision ==
                    KenshiAgentTelemetry::MAP_TRAVEL_CANCEL_UNCONFIRMED)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "map_destination_entry_unconfirmed");
                    return;
                }
                SendOnWhoStoppedShortOf(
                    selectedHandles,
                    positions,
                    KenshiAgentTelemetry::WhoGotThere(
                        positions,
                        destinationX,
                        destinationZ,
                        KenshiAgentTelemetry::WALK_DESTINATION_TOLERANCE),
                    NULL,
                    NULL);
                if (KenshiAgentTelemetry::ObserveNativeMovementStall(
                        g_activeNativeCommand.stallWindow,
                        false,
                        stallX,
                        stallZ,
                        GetTickCount()))
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "movement_stalled");
                }
                return;
            }
            if (g_activeNativeCommand.isPlaceVisit)
            {
                Building* place =
                    g_activeNativeCommand.targetHandle.getBuilding();
                if (place == NULL ||
                    !place->isValid() ||
                    StableEntityId(place->getHandle()) !=
                        g_activeNativeCommand.targetId)
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "target_lifetime_changed");
                    return;
                }
                std::vector<KenshiAgentTelemetry::NativeMovementPosition>
                    positions;
                const hand insidePlace = place->getHandle();
                if (!TryGetWalkPositions(
                        selectedHandles, &insidePlace, positions))
                {
                    FinishActiveNativeCommand(
                        "cancelled",
                        "selection_mismatch");
                    return;
                }
                // Shops lock up at night and open by day, and somebody may still
                // be on the way when they do.
                const bool openToWalkIn = IsPlaceOpenToWalkIn(place, walker);
                if (openToWalkIn && !g_activeNativeCommand.placeOpenToWalkIn)
                {
                    // They were only sent as far as the door.
                    const Ogre::Vector3 inside =
                        OrderSelectedToPlace(player, place, walker, true);
                    g_activeNativeCommand.destinationX = inside.x;
                    g_activeNativeCommand.destinationY = inside.y;
                    g_activeNativeCommand.destinationZ = inside.z;
                    g_activeNativeCommand.sentOnFrom.clear();
                    KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                        g_activeNativeCommand.stallWindow);
                }
                else if (!openToWalkIn &&
                         g_activeNativeCommand.placeOpenToWalkIn)
                {
                    // Nobody is sent back out: either side of the door will do.
                    Ogre::Vector3 doorstep = here;
                    if (FindNearestDoorPoint(
                            place, walker, here, false, doorstep, true))
                    {
                        g_activeNativeCommand.destinationX = doorstep.x;
                        g_activeNativeCommand.destinationY = doorstep.y;
                        g_activeNativeCommand.destinationZ = doorstep.z;
                        g_activeNativeCommand.sentOnFrom.clear();
                    }
                }
                g_activeNativeCommand.placeOpenToWalkIn = openToWalkIn;
                destinationX = g_activeNativeCommand.destinationX;
                destinationZ = g_activeNativeCommand.destinationZ;
                std::vector<KenshiAgentTelemetry::NativeMovementPosition>
                    atDoor = positions;
                // Either side of a locked door is at the door.
                for (unsigned int index = 0; index < atDoor.size(); ++index)
                    atDoor[index].sameSideOfWall = true;
                float stallX = here.x;
                float stallZ = here.z;
                const bool gathered = KenshiAgentTelemetry::
                    ObserveNativeGroupArrival(
                        g_activeNativeCommand.stallWindow,
                        atDoor,
                        destinationX,
                        destinationZ,
                        KenshiAgentTelemetry::WALK_TO_PERSON_REACH,
                        GetTickCount(),
                        stallX,
                        stallZ);
                const KenshiAgentTelemetry::NativePlaceVisit visit =
                    KenshiAgentTelemetry::EvaluateNativePlaceVisit(
                        g_activeNativeCommand.placeOpenToWalkIn,
                        positions,
                        gathered);
                if (visit != KenshiAgentTelemetry::PLACE_VISIT_CONTINUE)
                {
                    FinishActiveNativeCommand(
                        "completed",
                        visit == KenshiAgentTelemetry::PLACE_VISIT_ENTERED
                            ? "place_entered"
                            : "place_door_reached");
                    return;
                }
                std::vector<bool> gotThere = KenshiAgentTelemetry::WhoGotThere(
                    atDoor,
                    destinationX,
                    destinationZ,
                    KenshiAgentTelemetry::WALK_TO_PERSON_REACH);
                // Nobody is there before they are inside, however near the door.
                for (unsigned int index = 0;
                     openToWalkIn && index < positions.size();
                     ++index)
                {
                    gotThere[index] = positions[index].sameSideOfWall;
                }
                SendOnWhoStoppedShortOf(
                    selectedHandles,
                    positions,
                    gotThere,
                    openToWalkIn ? place : NULL,
                    NULL);
                if (KenshiAgentTelemetry::ObserveNativeMovementStall(
                        g_activeNativeCommand.stallWindow,
                        false,
                        stallX,
                        stallZ,
                        GetTickCount()))
                {
                    FinishActiveNativeCommand(
                        "cancelled", "movement_stalled");
                }
                return;
            }
            bool buildingExitIndoors = false;
            if (g_activeNativeCommand.isBuildingExit)
            {
                const hand& currentBuilding = walker->isIndoors();
                Building* resolvedBuilding = currentBuilding.getBuilding();
                buildingExitIndoors =
                    KenshiAgentTelemetry::HasResolvedIndoorBuilding(
                        currentBuilding.isValid(),
                        resolvedBuilding != NULL,
                        resolvedBuilding != NULL &&
                            resolvedBuilding->isValid());
                if (KenshiAgentTelemetry::ObserveNativeOutdoorConfirmation(
                        g_activeNativeCommand.outdoorWindow,
                        buildingExitIndoors,
                        GetTickCount()))
                {
                    FinishActiveNativeCommand(
                        "completed",
                        "left_current_building");
                    return;
                }
            }
            bool arrived = false;
            float stallX = here.x;
            float stallZ = here.z;
            Character* const person = g_activeNativeCommand.hasFixedDestination
                ? NULL
                : g_activeNativeCommand.targetHandle.getCharacter();
            hand personIndoors;
            if (person != NULL)
                personIndoors = person->isIndoors();
            std::vector<KenshiAgentTelemetry::NativeMovementPosition> positions;
            if (!TryGetWalkPositions(
                    selectedHandles,
                    person != NULL ? &personIndoors : NULL,
                    positions))
            {
                FinishActiveNativeCommand("cancelled", "selection_mismatch");
                return;
            }
            std::vector<bool> gotThere(positions.size(), false);
            if (g_activeNativeCommand.isBuildingExit)
            {
                for (unsigned int index = 0; index < positions.size(); ++index)
                {
                    gotThere[index] = selectedHandles[index].getCharacter()->
                        isIndoors().getBuilding() == NULL;
                }
                arrived =
                    KenshiAgentTelemetry::HasReachedResolvedExitDestination(
                        g_activeNativeCommand.originX,
                        g_activeNativeCommand.originZ,
                        destinationX,
                        destinationZ,
                        here.x,
                        here.z);
            }
            else if (g_activeNativeCommand.hasFixedDestination)
            {
                for (unsigned int index = 0; index < positions.size(); ++index)
                {
                    gotThere[index] = KenshiAgentTelemetry::
                        HasReachedFixedDirectionDestination(
                            g_activeNativeCommand.originX,
                            g_activeNativeCommand.originZ,
                            destinationX,
                            destinationZ,
                            positions[index].x,
                            positions[index].z);
                }
                arrived =
                    KenshiAgentTelemetry::HasReachedFixedDirectionDestination(
                        g_activeNativeCommand.originX,
                        g_activeNativeCommand.originZ,
                        destinationX,
                        destinationZ,
                        here.x,
                        here.z);
            }
            else
            {
                for (unsigned int index = 0; index < positions.size(); ++index)
                {
                    positions[index].walking = positions[index].walking ||
                        HoldsPlayerOrder(selectedHandles[index].getCharacter());
                }
                gotThere = KenshiAgentTelemetry::WhoGotThere(
                    positions,
                    destinationX,
                    destinationZ,
                    KenshiAgentTelemetry::WALK_TO_PERSON_REACH);
                arrived = KenshiAgentTelemetry::
                    ObserveNativeGroupArrival(
                        g_activeNativeCommand.stallWindow,
                        positions,
                        destinationX,
                        destinationZ,
                        KenshiAgentTelemetry::WALK_TO_PERSON_REACH,
                        GetTickCount(),
                        stallX,
                        stallZ);
            }
            if (arrived)
            {
                FinishActiveNativeCommand(
                    "completed",
                    g_activeNativeCommand.isBuildingExit
                        ? "outside_door_destination_reached"
                        : (g_activeNativeCommand.isSquadRegroup
                            ? "squad_member_reached"
                            : "walk_destination_reached"));
                return;
            }
            SendOnWhoStoppedShortOf(
                selectedHandles,
                positions,
                gotThere,
                NULL,
                person);
            if (KenshiAgentTelemetry::ObserveNativeMovementStall(
                    g_activeNativeCommand.stallWindow,
                    false,
                    stallX,
                    stallZ,
                    GetTickCount()))
            {
                FinishActiveNativeCommand("cancelled", "movement_stalled");
            }
            return;
        }

        Character* target = g_activeNativeCommand.targetHandle.getCharacter();
        if (target == NULL ||
            !target->isValid() ||
            StableEntityId(target) != g_activeNativeCommand.targetId)
        {
            FinishActiveNativeCommand(
                "cancelled",
                "target_lifetime_changed");
            return;
        }
        Character* selected = selectedHandle.getCharacter();
        if (!IsValidDialogueTarget(selected, target))
        {
            FinishActiveNativeCommand(
                "cancelled",
                "target_role_invalid");
            return;
        }

        if (IsExactDialogueTargetOpen(g_activeNativeCommand.targetHandle))
        {
            FinishActiveNativeCommand(
                "completed",
                "exact_dialogue_target_open");
            return;
        }

        // Whoever Kenshi sends over to talk need not be the one selected first,
        // so nobody is stuck while any of them is still on the way.
        if (AnySelectedWalkingToOrder(selectedHandles))
        {
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            return;
        }
        const Ogre::Vector3 standing = selected->getPosition();
        if (KenshiAgentTelemetry::ObserveNativeMovementStall(
                g_activeNativeCommand.stallWindow,
                false,
                standing.x,
                standing.z,
                GetTickCount()))
        {
            FinishActiveNativeCommand("cancelled", "movement_stalled");
        }
    }

