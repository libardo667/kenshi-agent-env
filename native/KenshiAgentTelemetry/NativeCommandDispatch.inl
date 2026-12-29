    void ProcessNativeCommandRequest(PlayerInterface* player)
    {
        ++g_nativeCommandSequence;
        // Only a default until the request is parsed; it is overwritten with
        // what was actually asked for, or every move would report as an
        // approach now that more than one command exists.
        g_lastNativeCommand = "approach_confirmed_vendor";
        g_lastNativeCommandTarget.clear();
        g_lastNativeCommandTargetId.clear();

        std::string payload;
        std::string error;
        if (!KenshiAgentTelemetry::ReadUtf8Bounded(
                g_outputDirectory,
                NATIVE_COMMAND_REQUEST_FILE_W,
                MAX_NATIVE_COMMAND_BYTES,
                payload,
                error))
        {
            g_lastNativeCommandResult = "malformed_request";
            ErrorLog(
                std::string("KenshiAgentTelemetry request read failed: ") +
                error);
            return;
        }

        NativeCommandRequest request;
        std::string rejectionReason;
        if (!ParseNativeCommandRequest(payload, request, rejectionReason))
        {
            g_lastNativeCommandResult = rejectionReason;
            const bool isDirection =
                request.command == "move_in_direction";
            const bool isBuildingExit =
                request.command == "exit_current_building" ||
                request.command == "survey_local_resources";
            const bool hasCommandIdentity =
                isDirection
                    ? (request.targetId.empty() &&
                       request.bearingDegrees >= 0.0 &&
                       request.bearingDegrees < 360.0 &&
                       request.distanceUnits > 0.0 &&
                       request.distanceUnits <= 2000.0)
                    : (isBuildingExit
                        ? (request.targetId.empty() &&
                           request.bearingDegrees == 0.0 &&
                           request.distanceUnits == 0.0)
                        : (!request.targetId.empty() &&
                       request.bearingDegrees == 0.0 &&
                       request.distanceUnits == 0.0));
            if (IsValidCommandId(request.commandId) &&
                KenshiAgentTelemetry::IsKnownNativeCommand(request.command) &&
                hasCommandIdentity &&
                !request.selectedCharacterIds.empty() &&
                FindNativeAcknowledgement(request.commandId) < 0)
            {
                RejectNativeCommand(request, "malformed_request");
            }
            ErrorLog(
                "KenshiAgentTelemetry rejected malformed native command request.");
            return;
        }

        if (FindNativeAcknowledgement(request.commandId) >= 0)
        {
            // Keep the original bounded acknowledgement unchanged so a
            // duplicate command_id can never look like a new acceptance.
            g_lastNativeCommandResult = "duplicate_command_id";
            return;
        }
        // Time control is game-wide and completes synchronously without taking
        // ownership of `g_activeNativeCommand`. It must remain available while
        // a pathing or productive-work command is active; otherwise advancing
        // that command requires the keyboard even though `GameWorld` already
        // exposes the exact native clock operations.
        if (g_activeNativeCommand.active &&
            !KenshiAgentTelemetry::NativeCommandControlsTime(request.command))
        {
            RejectNativeCommand(request, "command_already_active");
            return;
        }
        const bool isApproach = request.command == "approach_confirmed_vendor";
        const bool isMove = request.command == "move_to_character";
        const bool isSquadSelection =
            request.command == "select_squad_member";
        const bool isAddSquadSelection =
            request.command == "add_squad_member_to_selection";
        const bool isRemoveSquadSelection =
            request.command == "remove_squad_member_from_selection";
        const bool isSelectPlatoon =
            request.command == "select_platoon";
        const bool isAssignPlatoon =
            request.command == "assign_character_to_platoon";
        const bool isSplitPlatoon =
            request.command == "split_character_to_new_platoon";
        const bool isClearCharacterJobs =
            request.command == "clear_character_jobs";
        const bool isSquadRegroup =
            request.command == "regroup_with_squad_member";
        const bool isDirection = request.command == "move_in_direction";
        const bool isMapTravel =
            request.command == "travel_to_map_destination";
        const bool isBuildingExit =
            request.command == "exit_current_building";
        const bool isContextAction =
            request.command == "perform_context_action";
        const bool isCharacterOrder =
            request.command == "perform_character_order";
        const bool isObjectOrder =
            request.command == "perform_object_order";
        const bool isResourceProduction =
            request.command == "produce_resource_output";
        const bool isTransfer = request.command == "transfer_item";
        const bool isTradeWindow = request.command == "open_trade_window";
        const bool isResourceSurvey =
            request.command == "survey_local_resources";
        const bool isBodyShiftProbe =
            request.command == "shift_body_platoon";
        const bool isBodyShift =
            request.command == "shift_into_body";
        // Time control. Kenshi owns the clock through `GameWorld`, so pausing
        // and setting speed stopped being keystrokes.
        const bool isCloseActiveInterface =
            request.command == "close_active_interface";
        const bool isConfirmCharacterEditor =
            request.command == "confirm_character_editor";
        const bool isActivateUIControl =
            request.command == "activate_ui_control";
        const bool isDialogueOption =
            request.command == "select_dialogue_option";
        const bool isPause = request.command == "pause";
        const bool isSetSpeed = request.command == "set_speed";
        if (isCloseActiveInterface || isConfirmCharacterEditor || isActivateUIControl || isDialogueOption || isPause || isSetSpeed || isBodyShift || isBodyShiftProbe || isApproach || isMove || isSquadSelection || isAddSquadSelection || isRemoveSquadSelection || isSelectPlatoon || isAssignPlatoon || isSplitPlatoon || isClearCharacterJobs || isSquadRegroup ||
            isDirection || isMapTravel || isBuildingExit || isContextAction ||
            isCharacterOrder || isObjectOrder ||
            isResourceProduction || isResourceSurvey ||
            isTransfer || isTradeWindow)
            g_lastNativeCommand = request.command;
        if (!isApproach &&
            !isMove &&
            !isSquadSelection &&
            !isAddSquadSelection &&
            !isRemoveSquadSelection &&
            !isSelectPlatoon &&
            !isAssignPlatoon &&
            !isSplitPlatoon &&
            !isClearCharacterJobs &&
            !isSquadRegroup &&
            !isDirection &&
            !isMapTravel &&
            !isBuildingExit &&
            !isContextAction &&
            !isCharacterOrder &&
            !isObjectOrder &&
            !isResourceProduction &&
            !isResourceSurvey &&
            !isTransfer &&
            !isTradeWindow &&
            !isBodyShiftProbe &&
            !isBodyShift &&
            !isPause &&
            !isSetSpeed &&
            !isCloseActiveInterface &&
            !isConfirmCharacterEditor &&
            !isActivateUIControl &&
            !isDialogueOption)
        {
            // The telemetry acknowledgement schema is intentionally limited
            // to reviewed commands. Do not publish an unparseable ack.
            g_lastNativeCommandResult = "unsupported_command";
            return;
        }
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
        // Python has already re-proved authority against the request basis,
        // but the atomic file + hotkey + UI-hook transport can span telemetry
        // publications. Admit only that small measured window, then revalidate
        // every command-specific identity and authority fact below.
        if (!KenshiAgentTelemetry::
                IsNativeCommandRevisionWithinTransportWindow(
                    request.basedOnTelemetrySequence,
                    g_sequence))
        {
            if (request.basedOnTelemetrySequence > g_sequence)
            {
                // Do not serialize an acknowledgement whose claimed request
                // basis is in the future; that would poison strict telemetry.
                g_lastNativeCommandResult = "future_revision";
                return;
            }
            RejectNativeCommand(request, "stale_revision");
            return;
        }

        if (isDialogueOption)
        {
            if (gui == NULL ||
                gui->dialogue == NULL ||
                !gui->dialogue->isVisible() ||
                gui->dialogue->dialogue == NULL)
            {
                RejectNativeCommand(request, "dialogue_not_open");
                return;
            }
            std::string currentTargetId;
            if (!TryGetDialogueTargetId(currentTargetId) ||
                currentTargetId != request.targetId)
            {
                RejectNativeCommand(request, "dialogue_target_changed");
                return;
            }
            std::vector<std::string> currentOptions;
            if (!TryGetDialogueOptions(currentOptions))
            {
                RejectNativeCommand(request, "dialogue_options_unavailable");
                return;
            }
            const size_t optionIndex =
                static_cast<size_t>(request.dialogueOptionIndex);
            if (optionIndex >= currentOptions.size() ||
                currentOptions[optionIndex] != request.dialogueOptionText)
            {
                RejectNativeCommand(request, "dialogue_option_changed");
                return;
            }

            Dialogue* dialogue = gui->dialogue->dialogue;
            dialogue->replyClicked(request.dialogueOptionIndex);
            AddNativeAcknowledgement(
                request,
                "accepted",
                "dialogue_option_selected",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.destinationId.clear();
            g_activeNativeCommand.selectedCharacterId.clear();
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = hand();
            g_activeNativeCommand.selectedHandle = hand();
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.isSquadRegroup = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.isDialogueOptionPending = true;
            g_activeNativeCommand.dialogueOptionText =
                request.dialogueOptionText;
            g_activeNativeCommand.dialogueOptionsBefore = currentOptions;
            g_activeNativeCommand.dialogueOptionStartedTick = GetTickCount();
            g_activeNativeCommand.isProspectingSurveyPending = false;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            g_lastNativeCommandResult = "dialogue_option_selected";
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isConfirmCharacterEditor)
        {
            if (gui == NULL || !gui->isCharacterEditorMode())
            {
                RejectNativeCommand(request, "character_editor_not_open");
                return;
            }
            CharacterEditWindow* editor = gui->characterEditor;
            if (editor == NULL)
            {
                RejectNativeCommand(request, "character_editor_unavailable");
                return;
            }
            MyGUI::Button* confirmButton = NULL;
            const std::string exactName = editor->mPrefix + "ConfirmButton";
            for (MyGUI::VectorWidgetPtr::iterator root =
                     editor->mListWindowRoot.begin();
                 root != editor->mListWindowRoot.end();
                 ++root)
            {
                MyGUI::Widget* candidate = (*root)->findWidget(exactName);
                if (candidate != NULL)
                {
                    confirmButton = candidate->castType<MyGUI::Button>(false);
                    break;
                }
            }
            if (confirmButton == NULL)
            {
                RejectNativeCommand(request, "character_editor_confirm_unavailable");
                return;
            }
            if (!confirmButton->getInheritedVisible() ||
                !confirmButton->getInheritedEnabled())
            {
                RejectNativeCommand(request, "character_editor_confirm_disabled");
                return;
            }

            // Invoke the exact handler Kenshi attached to ConfirmButton. This
            // is native semantic GUI dispatch: no OS pointer, cursor, key, or
            // coordinate is synthesized.
            confirmButton->eventMouseButtonClick(confirmButton);
            AddNativeAcknowledgement(
                request,
                "accepted",
                "character_editor_confirmation_requested",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId.clear();
            g_activeNativeCommand.destinationId.clear();
            g_activeNativeCommand.selectedCharacterId.clear();
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = hand();
            g_activeNativeCommand.selectedHandle = hand();
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.isSquadRegroup = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.isDialogueOptionPending = false;
            g_activeNativeCommand.isCharacterEditorConfirmationPending = true;
            g_activeNativeCommand.characterEditorConfirmationStartedTick =
                GetTickCount();
            g_activeNativeCommand.isProspectingSurveyPending = false;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            g_lastNativeCommandResult =
                "character_editor_confirmation_requested";
            g_lastNativeCommandTargetId.clear();
            return;
        }

        if (isCloseActiveInterface)
        {
            if (gui == NULL)
            {
                RejectNativeCommand(request, "gui_unavailable");
                return;
            }
            ProspectingWindow* prospecting = ProspectingWindow::getSingleton();
            if (prospecting != NULL && prospecting->getVisible())
                prospecting->hide();
            if (prospecting != NULL && prospecting->window != NULL)
                prospecting->window->setVisible(false);
            if (gui->hasModalMessage())
                gui->hideMessageBox(false);
            if (gui->dialogue != NULL && gui->dialogue->getVisible())
                gui->dialogue->hide(gui->dialogue->dialogue);
            gui->closeTradeWindow();
            gui->closeAllInventories();
            gui->closeAllCharacterStatsWindows();
            ManagementScreen* management = ManagementScreen::getSingleton();
            if (management != NULL && management->getVisible())
                management->setVisible(false, -1);
            gui->closeAllWindows();
            CloseFloatingDialogWindows();

            const bool prospectingVisible =
                prospecting != NULL &&
                prospecting->window != NULL &&
                prospecting->window->getVisible();
            const bool dialogueVisible =
                gui->dialogue != NULL && gui->dialogue->getVisible();
            const bool managementVisible =
                management != NULL && management->getVisible();
            if (prospectingVisible ||
                gui->hasModalMessage() ||
                HasOpenFloatingDialogWindow() ||
                dialogueVisible ||
                gui->getNumOpenInventoryWindows() != 0 ||
                gui->isStatsWindowOpen() ||
                managementVisible)
            {
                RejectNativeCommand(request, "interface_close_incomplete");
                return;
            }
            AddNativeAcknowledgement(
                request, "completed", "active_interface_closed", true, true);
            g_lastNativeCommand = request.command;
            g_lastNativeCommandResult = "active_interface_closed";
            return;
        }

        if (isActivateUIControl)
        {
            if (gui == NULL)
            {
                RejectNativeCommand(request, "gui_unavailable");
                return;
            }
            MyGUI::Widget* widget =
                FindVisibleUIControlByName(request.targetId);
            if (widget == NULL)
            {
                RejectNativeCommand(request, "ui_control_not_visible");
                return;
            }
            MyGUI::Button* button = widget->castType<MyGUI::Button>(false);
            if (button == NULL)
            {
                RejectNativeCommand(request, "ui_control_not_actionable");
                return;
            }
            if (!button->getEnabled() || !button->getInheritedEnabled())
            {
                RejectNativeCommand(request, "ui_control_disabled");
                return;
            }
            button->eventMouseButtonClick(button);
            AddNativeAcknowledgement(
                request, "completed", "ui_control_activated", true, true);
            g_lastNativeCommand = request.command;
            g_lastNativeCommandResult = "ui_control_activated";
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isPause || isSetSpeed)
        {
            // The clock, from the engine that owns it.
            //
            // These were the last two operations reaching Kenshi through a
            // keystroke, and the keystroke was not a neutral delivery detail:
            // the speed keys select a rate without resuming, so setting gear 2
            // on a paused world needed two presses in a fixed order, and that
            // ordering lived in the controller as a rule about Kenshi rather
            // than as something Kenshi said. `setGameSpeed` takes the
            // multiplier and `userPause` takes the state, so the composite
            // disappears.
            //
            // Completed on the spot rather than monitored: `isPaused` and
            // `getFrameSpeedMultiplier` are the same fields telemetry already
            // publishes, so the terminal is read back here from the engine
            // instead of being inferred from the request having been sent.
            if (ou == NULL)
            {
                RejectNativeCommand(request, "game_world_unavailable");
                return;
            }
            if (isSetSpeed)
            {
                ou->setGameSpeed(
                    static_cast<float>(request.speedMultiplier), false);
                // A speed is a *running* state. Kenshi keeps the rate while
                // paused, so selecting one without resuming would report a
                // gear the world is not moving at.
                ou->userPause(false);
            }
            else
            {
                ou->userPause(request.pauseRequested);
            }
            const bool pausedNow = ou->isPaused();
            const bool reachedPause =
                isPause && pausedNow == request.pauseRequested;
            const bool reachedSpeed = isSetSpeed && !pausedNow;
            if (!reachedPause && !reachedSpeed)
            {
                AddNativeAcknowledgement(
                    request, "cancelled", "time_control_refused", false, true);
                g_lastNativeCommandResult = "time_control_refused";
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                isPause ? (pausedNow ? "world_paused" : "world_running")
                        : "world_speed_set",
                true,
                true);
            g_lastNativeCommandResult =
                isPause ? (pausedNow ? "world_paused" : "world_running")
                        : "world_speed_set";
            g_lastNativeCommandTargetId.clear();
            return;
        }

        if (isBodyShift)
        {
            // Become another body. Control in Kenshi follows *selection*, not
            // roster membership - proven live: a character released from the
            // active platoon kept taking orders while absent from the squad
            // menu. So entering a body is two things: belong to the player
            // faction, and be the selected primary.
            //
            // `recruit` is the engine's own join path and is used in preference
            // to rewriting the (faction, platoon) coordinate by hand, because
            // it owns whatever bookkeeping that transition needs. The manual
            // rewrite is what the diagnostic probe does, and it is deliberately
            // not what this does.
            Faction* playerFaction = player->getFaction();
            if (playerFaction == NULL)
            {
                RejectNativeCommand(request, "shift_player_faction_unavailable");
                return;
            }

            bool exactIdentityFound = false;
            Character* target = FindExactNearbyCharacter(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL)
            {
                // Shifting between bodies already held is legitimate and does
                // not go through the nearby sphere.
                target = FindExactSquadMember(
                    player,
                    request.targetId,
                    exactIdentityFound);
            }
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "shift_target_absent");
                return;
            }
            if (target->isDestroyed())
            {
                RejectNativeCommand(request, "shift_target_dead");
                return;
            }
            if (target->isUnconcious())
            {
                RejectNativeCommand(request, "shift_target_unconscious");
                return;
            }

            Character* observer = player->selectedCharacter.getCharacter();
            if (observer != NULL &&
                observer->isValid() &&
                observer->isEnemy(target, false))
            {
                // Refuse rather than press-gang an enemy: a hostile body is the
                // case most likely to have consequences nobody has measured.
                RejectNativeCommand(request, "shift_target_hostile");
                return;
            }

            const char* joinReason = "shift_body_already_held";
            if (target->getFaction() != playerFaction)
            {
                if (player->recruit(target, false))
                    joinReason = "shift_body_recruited";
                else if (player->recruit(target, true))
                    joinReason = "shift_body_recruited_forced";
                else
                {
                    RejectNativeCommand(request, "shift_recruit_refused");
                    return;
                }
            }

            // The body gets its own squad rather than joining the one already
            // held. Inhabiting a body is not gaining a follower: the bodies
            // left behind stay their own unit, and the squad menu shows who is
            // currently being worn instead of a growing retinue of former
            // hosts.
            ActivePlatoon* ownSquad = player->createSquad();
            if (ownSquad == NULL)
            {
                RejectNativeCommand(request, "shift_squad_unavailable");
                return;
            }
            // Moving containers changes the handle, so the selection has to be
            // carried across it - the engine's own repair, not a tolerated
            // mismatch.
            const hand beforeSquadMove = target->getHandle();
            target->setFaction(playerFaction, ownSquad);
            player->updatePlayerSelection(beforeSquadMove, target->getHandle());
            if (ownSquad->me != NULL)
                player->setCurrentPlatoon(ownSquad->me);

            // Exclusive selection, primary, and camera follow in one call:
            // modifier=false replaces the selection rather than adding to it,
            // which is what "I am now this character" means, and track=true
            // moves the view to the body being entered.
            player->_selectPlayerCharacter(target, false, true);
            if (!player->isObjectSelected(target))
            {
                RejectNativeCommand(request, "shift_selection_refused");
                return;
            }

            AddNativeAcknowledgement(request, "completed", joinReason, true, true);
            g_lastNativeCommandResult = joinReason;
            return;
        }

        if (isBodyShiftProbe)
        {
            // Diagnostic probe for game_sources/research/body_shift/. Kenshi moves
            // a dead player character out of the active roster by rewriting its
            // (faction, platoon) coordinate - same faction, the dead squad - so
            // the corpse stays inspectable while leaving the squad. This asks
            // whether that same rewrite works on someone still using their body.
            //
            // Deliberately the smallest possible question: one player character,
            // both platoons inside the player faction, so nothing about faction
            // relations moves and the platoon coordinate is the only variable.
            // Issuing it twice for the same character is a round trip.
            //
            // The released handle is remembered rather than searched for,
            // because getAllPlayerCharacters() is the active roster - a
            // released body leaves it, which is the whole point and also why it
            // cannot be found again by the usual lookup.
            Faction* playerFaction = player->getFaction();
            RootObjectContainer* activeSquad =
                player->getCurrentActivePlatoon();
            ActivePlatoon* deadSquad = player->getDeadSquad();
            if (playerFaction == NULL || activeSquad == NULL || deadSquad == NULL)
            {
                RejectNativeCommand(request, "shift_platoons_unavailable");
                return;
            }

            Character* released = g_shiftProbeReleased.getCharacter();
            if (released != NULL &&
                released->isValid() &&
                StableEntityId(released) == request.targetId)
            {
                // Moving containers gives the body a new handle, so tell the
                // engine to carry the selection across rather than leaving a
                // selection entry pointing at the old address.
                const hand beforeSeize = released->getHandle();
                released->setFaction(
                    playerFaction,
                    static_cast<ActivePlatoon*>(activeSquad));
                player->updatePlayerSelection(beforeSeize, released->getHandle());
                // Then make it selected outright. Control follows selection, so
                // this is the step that actually hands the body over.
                if (!player->isObjectSelected(released))
                    player->objectSelected(released, true);
                g_shiftProbeReleased = hand();
                AddNativeAcknowledgement(
                    request,
                    "completed",
                    "shift_seized_into_active_squad",
                    true,
                    true);
                g_lastNativeCommandResult = "shift_seized_into_active_squad";
                return;
            }

            bool exactIdentityFound = false;
            Character* subject = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (subject == NULL || !subject->isValid())
            {
                RejectNativeCommand(request, "shift_subject_absent");
                return;
            }
            g_shiftProbeReleased = subject->getHandle();
            // Releasing is the same coordinate rewrite, and the selection has to
            // be carried across it the same way. `updatePlayerSelection` is the
            // engine's own repair for a handle that moved; three workarounds
            // were written here first - a tolerant identity compare,
            // `RootObject::unselect()`, and `unselectAll()` with a hand-rebuilt
            // selection - before this was found one grep away in
            // PlayerInterface.h.
            const hand beforeRelease = subject->getHandle();
            subject->setFaction(playerFaction, deadSquad);
            player->updatePlayerSelection(beforeRelease, subject->getHandle());
            AddNativeAcknowledgement(
                request,
                "completed",
                "shift_released_from_active_squad",
                true,
                true);
            g_lastNativeCommandResult = "shift_released_from_active_squad";
            return;
        }

        std::string selectedId;
        hand selectedHandle;
        std::vector<hand> selectedHandles;
        const char* submitSelectionReason = ResolveExactSelectionBasis(
            player,
            request.selectedCharacterIds,
            selectedId,
            selectedHandle,
            selectedHandles);
        if (submitSelectionReason != SELECTION_BASIS_OK)
        {
            RejectNativeCommand(request, submitSelectionReason);
            return;
        }

        if (isSquadSelection)
        {
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL)
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (request.selectedCharacterIds.size() != 1 ||
                selectedId != request.targetId)
            {
                player->_selectPlayerCharacter(target, false, false);
                std::string resultingId;
                hand resultingHandle;
                if (!TryGetExactSelection(player, resultingId, resultingHandle) ||
                    resultingId != request.targetId)
                {
                    Character* original = selectedHandle.getCharacter();
                    if (original != NULL && original->isValid())
                        player->_selectPlayerCharacter(original, false, false);
                    RejectNativeCommand(request, "selection_not_changed");
                    return;
                }
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "exact_squad_member_selected",
                true,
                true);
            g_lastNativeCommandResult = "exact_squad_member_selected";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isAddSquadSelection)
        {
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (target->isDestroyed())
            {
                RejectNativeCommand(request, "target_dead");
                return;
            }
            if (IsSelected(player, target->getHandle()))
            {
                RejectNativeCommand(request, "target_already_selected");
                return;
            }
            std::vector<std::string> expectedIds =
                request.selectedCharacterIds;
            expectedIds.push_back(request.targetId);
            player->_selectPlayerCharacter(target, true, false);
            std::string resultingPrimary;
            hand resultingHandle;
            std::vector<hand> resultingHandles;
            if (ResolveExactSelectionBasis(
                    player,
                    expectedIds,
                    resultingPrimary,
                    resultingHandle,
                    resultingHandles) != SELECTION_BASIS_OK)
            {
                Character* primary = selectedHandle.getCharacter();
                if (primary != NULL && primary->isValid())
                {
                    player->_selectPlayerCharacter(primary, false, false);
                    for (unsigned int idx = 0;
                         idx < selectedHandles.size();
                         ++idx)
                    {
                        Character* member = selectedHandles[idx].getCharacter();
                        if (member != NULL &&
                            member->isValid() &&
                            member != primary)
                        {
                            player->_selectPlayerCharacter(member, true, false);
                        }
                    }
                }
                RejectNativeCommand(request, "selection_not_changed");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "squad_member_added_to_selection",
                true,
                true);
            g_lastNativeCommandResult = "squad_member_added_to_selection";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isRemoveSquadSelection)
        {
            if (selectedHandles.size() < 2)
            {
                RejectNativeCommand(
                    request,
                    "selection_cannot_become_empty");
                return;
            }
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (!IsSelected(player, target->getHandle()))
            {
                RejectNativeCommand(request, "target_not_selected");
                return;
            }
            std::vector<std::string> expectedIds;
            for (unsigned int idx = 0;
                 idx < request.selectedCharacterIds.size();
                 ++idx)
            {
                if (request.selectedCharacterIds[idx] != request.targetId)
                {
                    expectedIds.push_back(
                        request.selectedCharacterIds[idx]);
                }
            }
            std::vector<Character*> remainingCharacters;
            Character* currentPrimary = selectedHandle.getCharacter();
            if (currentPrimary != NULL &&
                currentPrimary->isValid() &&
                currentPrimary != target &&
                selectedId != request.targetId)
            {
                remainingCharacters.push_back(currentPrimary);
            }
            for (unsigned int idx = 0; idx < selectedHandles.size(); ++idx)
            {
                Character* member = selectedHandles[idx].getCharacter();
                if (member != NULL &&
                    member->isValid() &&
                    member != target &&
                    member != currentPrimary)
                {
                    remainingCharacters.push_back(member);
                }
            }
            if (remainingCharacters.empty())
            {
                RejectNativeCommand(
                    request,
                    "selection_cannot_become_empty");
                return;
            }
            player->unselectPlayerCharacter(target);
            std::string resultingPrimary;
            hand resultingHandle;
            std::vector<hand> resultingHandles;
            if (ResolveExactSelectionBasis(
                    player,
                    expectedIds,
                    resultingPrimary,
                    resultingHandle,
                    resultingHandles) != SELECTION_BASIS_OK)
            {
                player->_selectPlayerCharacter(
                    remainingCharacters[0],
                    false,
                    false);
                for (unsigned int idx = 1;
                     idx < remainingCharacters.size();
                     ++idx)
                {
                    player->_selectPlayerCharacter(
                        remainingCharacters[idx],
                        true,
                        false);
                }
                if (ResolveExactSelectionBasis(
                        player,
                        expectedIds,
                        resultingPrimary,
                        resultingHandle,
                        resultingHandles) != SELECTION_BASIS_OK)
                {
                    RejectNativeCommand(request, "selection_not_changed");
                    return;
                }
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "squad_member_removed_from_selection",
                true,
                true);
            g_lastNativeCommandResult =
                "squad_member_removed_from_selection";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isSelectPlatoon)
        {
            ActivePlatoon* destPlatoon =
                FindExactPlayerPlatoon(player, request.targetId);
            if (destPlatoon == NULL)
            {
                RejectNativeCommand(request, "platoon_not_found");
                return;
            }
            std::vector<Character*> members;
            std::vector<std::string> expectedIds;
            CollectLivingPlayerCharactersInPlatoon(
                player,
                destPlatoon,
                members,
                expectedIds);
            if (members.empty())
            {
                RejectNativeCommand(
                    request,
                    "platoon_has_no_living_members");
                return;
            }
            if (destPlatoon->me != NULL)
                player->setCurrentPlatoon(destPlatoon->me);
            player->_selectPlayerCharacter(members[0], false, false);
            for (unsigned int idx = 1; idx < members.size(); ++idx)
                player->_selectPlayerCharacter(members[idx], true, false);
            RootObjectContainer* current = player->getCurrentActivePlatoon();
            ActivePlatoon* activePlatoon =
                (current != NULL &&
                 current->getType() == DataObjectContainer::TYPE_PLATOON)
                    ? static_cast<ActivePlatoon*>(current)
                    : NULL;
            std::string resultingPrimary;
            hand resultingHandle;
            std::vector<hand> resultingHandles;
            if (StablePlatoonId(activePlatoon) != request.targetId ||
                ResolveExactSelectionBasis(
                    player,
                    expectedIds,
                    resultingPrimary,
                    resultingHandle,
                    resultingHandles) != SELECTION_BASIS_OK)
            {
                RejectNativeCommand(
                    request,
                    "platoon_selection_not_changed");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "platoon_selected",
                true,
                true);
            g_lastNativeCommandResult = "platoon_selected";
            g_lastNativeCommandTarget = destPlatoon->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isAssignPlatoon)
        {
            Faction* playerFaction = player->getFaction();
            if (playerFaction == NULL)
            {
                RejectNativeCommand(
                    request,
                    "player_faction_unavailable");
                return;
            }
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (target->isDestroyed())
            {
                RejectNativeCommand(request, "target_dead");
                return;
            }
            ActivePlatoon* destPlatoon =
                FindExactPlayerPlatoon(player, request.destinationId);
            if (destPlatoon == NULL)
            {
                RejectNativeCommand(
                    request,
                    "destination_platoon_not_found");
                return;
            }
            ActivePlatoon* oldPlatoon = target->getPlatoon();
            if (oldPlatoon == destPlatoon)
            {
                RejectNativeCommand(
                    request,
                    "character_already_in_platoon");
                return;
            }
            const hand beforeMove = target->getHandle();
            const bool wasPrimarySelected =
                SameCharacterIdentity(beforeMove, player->selectedCharacter);
            const bool wasInSelection = IsSelected(player, beforeMove);
            target->setFaction(playerFaction, destPlatoon);
            RepairSelectionAfterPlatoonMove(
                player,
                target,
                beforeMove,
                wasPrimarySelected,
                wasInSelection);
            const unsigned int remainingInOld =
                CountPlayerCharactersInPlatoon(player, oldPlatoon);
            if (destPlatoon->me != NULL &&
                (player->getCurrentActivePlatoon() == oldPlatoon ||
                 remainingInOld == 0))
            {
                player->setCurrentPlatoon(destPlatoon->me);
            }
            std::string verifyPrimary;
            hand verifyHandle;
            std::vector<hand> verifyHandles;
            if (target->getPlatoon() != destPlatoon ||
                StablePlatoonId(target->getPlatoon()) !=
                    request.destinationId ||
                ResolveExactSelectionBasis(
                    player,
                    request.selectedCharacterIds,
                    verifyPrimary,
                    verifyHandle,
                    verifyHandles) != SELECTION_BASIS_OK)
            {
                RejectNativeCommand(
                    request,
                    "platoon_assignment_not_applied");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "character_assigned_to_platoon",
                true,
                true);
            g_lastNativeCommandResult = "character_assigned_to_platoon";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isSplitPlatoon)
        {
            Faction* playerFaction = player->getFaction();
            if (playerFaction == NULL)
            {
                RejectNativeCommand(
                    request,
                    "player_faction_unavailable");
                return;
            }
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (target->isDestroyed())
            {
                RejectNativeCommand(request, "target_dead");
                return;
            }
            ActivePlatoon* oldPlatoon = target->getPlatoon();
            if (CountPlayerCharactersInPlatoon(player, oldPlatoon) < 2)
            {
                RejectNativeCommand(
                    request,
                    "character_already_in_solo_platoon");
                return;
            }
            ActivePlatoon* newSquad = player->createSquad();
            if (newSquad == NULL)
            {
                RejectNativeCommand(
                    request,
                    "platoon_creation_unavailable");
                return;
            }
            const std::string oldPlatoonId = StablePlatoonId(oldPlatoon);
            const hand beforeMove = target->getHandle();
            const bool wasPrimarySelected =
                SameCharacterIdentity(beforeMove, player->selectedCharacter);
            const bool wasInSelection = IsSelected(player, beforeMove);
            target->setFaction(playerFaction, newSquad);
            RepairSelectionAfterPlatoonMove(
                player,
                target,
                beforeMove,
                wasPrimarySelected,
                wasInSelection);
            if (newSquad->me != NULL)
                player->setCurrentPlatoon(newSquad->me);
            std::string verifyPrimary;
            hand verifyHandle;
            std::vector<hand> verifyHandles;
            const std::string newPlatoonId =
                StablePlatoonId(target->getPlatoon());
            if (target->getPlatoon() != newSquad ||
                newPlatoonId.empty() ||
                newPlatoonId == oldPlatoonId ||
                ResolveExactSelectionBasis(
                    player,
                    request.selectedCharacterIds,
                    verifyPrimary,
                    verifyHandle,
                    verifyHandles) != SELECTION_BASIS_OK)
            {
                RejectNativeCommand(
                    request,
                    "platoon_split_not_applied");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "character_split_to_new_platoon",
                true,
                true);
            g_lastNativeCommandResult = "character_split_to_new_platoon";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isClearCharacterJobs)
        {
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (target->isDestroyed())
            {
                RejectNativeCommand(request, "target_dead");
                return;
            }
            AI* targetAI = target->getAI();
            AITaskSytem* tasks =
                targetAI != NULL ? targetAI->getTaskSystem() : NULL;
            if (tasks == NULL)
            {
                RejectNativeCommand(request, "task_system_unavailable");
                return;
            }
            const bool hadSlaveObedience =
                tasks->hasPermajob(_SLAVE_OBEDIENCE);
            const unsigned int clearableJobs =
                static_cast<unsigned int>(tasks->jobs.size());
            const unsigned int clearablePermajobs =
                hadSlaveObedience
                    ? 0U
                    : static_cast<unsigned int>(tasks->permajobs.size());
            if (clearableJobs == 0U && clearablePermajobs == 0U)
            {
                RejectNativeCommand(request, "character_has_no_clearable_jobs");
                return;
            }
            if (clearableJobs > 0U)
                tasks->clearJobs();
            if (clearablePermajobs > 0U)
                tasks->clearPermajobs();
            if (tasks->getCurrentGoal().key() != _SLAVE_OBEDIENCE)
                tasks->setNeedGOAP();
            if (tasks->jobs.size() != 0U ||
                (!hadSlaveObedience && tasks->permajobs.size() != 0U) ||
                (hadSlaveObedience && !tasks->hasPermajob(_SLAVE_OBEDIENCE)))
            {
                RejectNativeCommand(request, "character_jobs_not_cleared");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "completed",
                "character_jobs_cleared",
                true,
                true);
            g_lastNativeCommandResult = "character_jobs_cleared";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isResourceSurvey)
        {
            // A survey reads Kenshi's resource field where the character
            // stands. It issues no order and changes no world state, so it
            // completes as soon as the reading exists - there is nothing to
            // monitor and nothing that could later be cancelled.
            //
            // It is a command rather than ambient telemetry so the knowledge
            // stays earned: the agent learns what it surveyed, where it
            // surveyed, not what exists everywhere.
            Character* surveyor = selectedHandle.getCharacter();
            if (surveyor == NULL || !surveyor->isValid())
            {
                RejectNativeCommand(request, "selection_not_available");
                return;
            }
            if (!BeginProspectSurvey(surveyor, request.commandId))
            {
                RejectNativeCommand(request, "resource_field_unavailable");
                return;
            }
            AddNativeAcknowledgement(
                request,
                "accepted",
                "resource_survey_captured",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId.clear();
            g_activeNativeCommand.destinationId.clear();
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.isSquadRegroup = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.isProspectingSurveyPending = true;
            g_activeNativeCommand.prospectingResultObserved = false;
            g_activeNativeCommand.prospectingPlaybackOwned =
                ou != NULL && ou->isPaused();
            g_activeNativeCommand.prospectingStartedTick = GetTickCount();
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
            if (g_activeNativeCommand.prospectingPlaybackOwned)
            {
                // The normal prospect action is a timed world operation, not
                // an instant GUI read. Advance it natively at 1x, then let the
                // terminal path above restore the previously paused state.
                ou->setGameSpeed(1.0f, false);
                ou->userPause(false);
            }
            g_lastNativeCommandResult = "resource_survey_captured";
            return;
        }

        if (isCharacterOrder)
        {
            TaskType orderedTask = NULL_TASK;
            if (!ResolveAdvertisedTaskName(request.contextAction, orderedTask))
            {
                RejectNativeCommand(request, "context_action_unavailable");
                return;
            }
            for (std::vector<hand>::const_iterator it = selectedHandles.begin();
                 it != selectedHandles.end();
                 ++it)
            {
                Character* member = it->getCharacter();
                if (member == NULL ||
                    !member->isValid() ||
                    member->isDestroyed() ||
                    member->isUnconcious())
                {
                    RejectNativeCommand(
                        request,
                        "selection_member_incapacitated");
                    return;
                }
            }
            bool exactIdentityFound = false;
            bool isSquadTarget = false;
            // Deliberately the nearby-character finder, not the dialogue-target
            // one: an order is not a conversation. Hostiles, the unconscious,
            // and the dead are all legitimately orderable-at, and which of them
            // afford which order is the next check's business, not this one's.
            Character* target = FindExactNearbyCharacter(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL)
            {
                bool squadIdentityFound = false;
                Character* squadTarget = FindExactSquadMember(
                    player,
                    request.targetId,
                    squadIdentityFound);
                if (squadTarget != NULL)
                {
                    bool targetInSelection = false;
                    for (std::vector<hand>::const_iterator it =
                             selectedHandles.begin();
                         it != selectedHandles.end();
                         ++it)
                    {
                        if (SameCharacterIdentity(
                                squadTarget->getHandle(),
                                *it))
                        {
                            targetInSelection = true;
                            break;
                        }
                    }
                    if (targetInSelection)
                    {
                        RejectNativeCommand(request, "target_role_invalid");
                        return;
                    }
                    target = squadTarget;
                    isSquadTarget = true;
                }
                else if (squadIdentityFound)
                {
                    exactIdentityFound = true;
                }
            }
            if (target == NULL)
            {
                RejectNativeCommand(
                    request,
                    exactIdentityFound
                        ? "target_role_invalid"
                        : "target_lifetime_changed");
                return;
            }
            // Kenshi's context menu is the authority on whether this order
            // applies to this target, and it is asked again here rather than
            // trusting the offer. Publication and dispatch deliberately consult
            // the same game-owned answer.
            std::vector<KenshiAgentTelemetry::AdvertisedTask> dispatchTasks;
            const bool menuAsked =
                ProbeMenuOrders(player, target, dispatchTasks);
            const bool stillAdvertised =
                HasAdvertisedTask(dispatchTasks, orderedTask);
            if (!stillAdvertised)
            {
                // A probe that could not run is not a denial. Saying so keeps
                // "Kenshi withdrew this order" apart from "nobody could ask",
                // which are different bugs with the same symptom.
                RejectNativeCommand(
                    request,
                    menuAsked
                        ? "context_action_unavailable"
                        : "order_probe_unavailable");
                return;
            }
            const hand& targetHandle = target->getHandle();
            const bool exactTaskAlreadyActive =
                AnySelectedHasExactContextGoal(
                    selectedHandles,
                    orderedTask,
                    targetHandle);
            if (!exactTaskAlreadyActive)
            {
                player->newPlayerTaskSelectedCharacters(
                    orderedTask,
                    targetHandle,
                    target->isIndoors().getBuilding(),
                    target->getPosition(),
                    false);
            }
            AddNativeAcknowledgement(
                request,
                "accepted",
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = targetHandle;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = true;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.targetKind =
                isSquadTarget
                    ? NATIVE_TARGET_SQUAD_CHARACTER
                    : NATIVE_TARGET_NEARBY_CHARACTER;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.minimumOutputQuantity = 1;
            g_activeNativeCommand.expectedTask = orderedTask;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = 0.0f;
            g_activeNativeCommand.originZ = 0.0f;
            if (ou != NULL && ou->isPaused())
            {
                // Context goals such as PLAYER_TALK_TO need world time before
                // HasExactContextGoal can observe adoption. This command owns
                // that resume directly; making the Python monitor race a
                // speed key against the next native update leaked desktop
                // input into an otherwise native operation.
                ou->setGameSpeed(1.0f, false);
                ou->userPause(false);
            }
            g_lastNativeCommandResult =
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isObjectOrder)
        {
            TaskType orderedTask = NULL_TASK;
            if (!ResolveAdvertisedTaskName(request.contextAction, orderedTask))
            {
                RejectNativeCommand(request, "context_action_unavailable");
                return;
            }
            for (std::vector<hand>::const_iterator it = selectedHandles.begin();
                 it != selectedHandles.end();
                 ++it)
            {
                Character* member = it->getCharacter();
                if (member == NULL ||
                    !member->isValid() ||
                    member->isDestroyed() ||
                    member->isUnconcious())
                {
                    RejectNativeCommand(
                        request,
                        "selection_member_incapacitated");
                    return;
                }
            }
            RootObject* target = FindExactDiscoveredObject(
                player,
                request.targetId);
            if (target == NULL || !target->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            std::vector<KenshiAgentTelemetry::AdvertisedTask> dispatchTasks;
            const bool menuAsked =
                ProbeMenuOrders(player, target, dispatchTasks);
            const bool stillAdvertised =
                HasAdvertisedTask(dispatchTasks, orderedTask);
            if (!stillAdvertised)
            {
                RejectNativeCommand(
                    request,
                    menuAsked
                        ? "context_action_unavailable"
                        : "order_probe_unavailable");
                return;
            }
            const hand& targetHandle = target->getHandle();
            const bool exactTaskAlreadyActive =
                AnySelectedHasAdoptedObjectOrder(
                    selectedHandles,
                    orderedTask,
                    targetHandle,
                    false);
            if (!exactTaskAlreadyActive)
            {
                player->newPlayerTaskSelectedCharacters(
                    orderedTask,
                    targetHandle,
                    target->isIndoors().getBuilding(),
                    target->getPosition(),
                    false);
            }
            AddNativeAcknowledgement(
                request,
                "accepted",
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.destinationId.clear();
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = targetHandle;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.isSquadRegroup = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = true;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.isDialogueOptionPending = false;
            g_activeNativeCommand.isCharacterEditorConfirmationPending = false;
            g_activeNativeCommand.isProspectingSurveyPending = false;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_WORLD_OBJECT;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.minimumOutputQuantity = 1;
            g_activeNativeCommand.expectedTask = orderedTask;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = 0.0f;
            g_activeNativeCommand.originZ = 0.0f;
            if (ou != NULL && ou->isPaused())
            {
                ou->setGameSpeed(1.0f, false);
                ou->userPause(false);
            }
            g_lastNativeCommandResult =
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isContextAction && request.contextAction == "first_aid")
        {
            bool exactIdentityFound = false;
            Character* target = FindExactSquadMember(
                player,
                request.targetId,
                exactIdentityFound);
            if (target == NULL)
            {
                RejectNativeCommand(
                    request,
                    exactIdentityFound
                        ? "target_role_invalid"
                        : "target_lifetime_changed");
                return;
            }
            std::vector<KenshiAgentTelemetry::AdvertisedTask> advertised;
            const bool menuAsked =
                ProbeMenuOrders(player, target, advertised);
            if (!HasAdvertisedTask(advertised, FIRST_AID_ORDER))
            {
                RejectNativeCommand(
                    request,
                    menuAsked
                        ? "context_action_unavailable"
                        : "order_probe_unavailable");
                return;
            }
            Character* selected = selectedHandle.getCharacter();
            const hand& targetHandle = target->getHandle();
            const bool exactTaskAlreadyActive =
                HasExactContextGoal(
                    selected,
                    FIRST_AID_ORDER,
                    targetHandle);
            if (!exactTaskAlreadyActive)
            {
                player->newPlayerTaskSelectedCharacters(
                    FIRST_AID_ORDER,
                    targetHandle,
                    target->isIndoors().getBuilding(),
                    target->getPosition(),
                    false);
            }
            AddNativeAcknowledgement(
                request,
                "accepted",
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.selectedCharacterId =
                selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = targetHandle;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = true;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_SQUAD_CHARACTER;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.minimumOutputQuantity = 1;
            g_activeNativeCommand.expectedTask = FIRST_AID_ORDER;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = 0.0f;
            g_activeNativeCommand.originZ = 0.0f;
            if (ou != NULL && ou->isPaused())
            {
                ou->setGameSpeed(1.0f, false);
                ou->userPause(false);
            }
            g_lastNativeCommandResult =
                exactTaskAlreadyActive
                    ? "adopted_existing_task"
                    : "issued";
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isTradeWindow)
        {
            // Both sides at once, which is the state a transfer needs and the
            // one `showInventory` cannot produce.
            if (gui == NULL || gui->inDialogue() || gui->hasModalMessage())
            {
                RejectNativeCommand(request, "conflicting_modal_open");
                return;
            }
            TradeWindowType windowType = TW_AUTO;
            if (!ResolveTradeWindowType(request.contextAction, windowType))
            {
                RejectNativeCommand(request, "unsupported_trade_window_type");
                return;
            }
            hand firstHandle;
            hand secondHandle;
            if (!FindExactOwnerHandle(player, request.targetId, firstHandle) ||
                !FindExactOwnerHandle(
                    player, request.destinationId, secondHandle))
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            if (request.targetId == request.destinationId)
            {
                RejectNativeCommand(request, "trade_parties_not_distinct");
                return;
            }
            if (request.targetId != selectedId)
            {
                RejectNativeCommand(request, "trade_actor_not_primary");
                return;
            }
            RootObject* firstOwner = firstHandle.getRootObject();
            RootObject* secondOwner = secondHandle.getRootObject();
            if (firstOwner == NULL || secondOwner == NULL ||
                !firstOwner->isValid() || !secondOwner->isValid())
            {
                RejectNativeCommand(request, "target_lifetime_changed");
                return;
            }
            const Ogre::Vector3 firstPosition = firstOwner->getPosition();
            const Ogre::Vector3 secondPosition = secondOwner->getPosition();
            if (!KenshiAgentTelemetry::IsTradePairWithinAuthoringDistance(
                    secondPosition.x - firstPosition.x,
                    secondPosition.y - firstPosition.y,
                    secondPosition.z - firstPosition.z))
            {
                // `showTradeWindow` itself has no proximity opinion. Refuse
                // before asking it to draw a remote screen; after a local open,
                // `isWithinRangeToTrade` remains the exact engine terminal.
                RejectNativeCommand(request, "out_of_trade_range");
                return;
            }
            // Asked for, not opened here. `showTradeWindow` records the pair
            // and the GUI opens both windows on a later update, so checking the
            // count one instruction later reported `trade_window_not_opened`
            // about a pairing that did in fact appear -- telemetry showed both
            // windows moments after the refusal.
            gui->showTradeWindow(firstHandle, secondHandle, windowType);
            AddNativeAcknowledgement(
                request, "accepted", "trade_window_requested", true, false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.destinationId = request.destinationId;
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds = request.selectedCharacterIds;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.isTradeWindowPending = true;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            g_lastNativeCommandResult = "trade_window_requested";
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isTransfer)
        {
            // One item, one slot, between two open inventories -- whatever owns
            // them. This is the whole of looting, buying, selling, giving and
            // harvesting: five operations in this project each simulated it
            // with a mouse, and `harvest_resource` spent twelve pointer actions
            // doing so.
            //
            // The inventory model moves it. Capacity comes from the destination
            // inventory; shop affordability and payment follow the deliberately
            // simplified rule below. This path does not claim the richer trade
            // and theft adjudication carried by Kenshi's mouse handler.
            if (gui == NULL || gui->inDialogue() || gui->hasModalMessage())
            {
                RejectNativeCommand(request, "conflicting_modal_open");
                return;
            }
            // Resolved out of the window map by advertised id, never by a
            // rebuilt handle. Both sides have to be open, which is why opening
            // one no longer refuses because another already is -- and each side
            // is named separately, because "one of the two was missing" sent me
            // looking at range and window lifetime for a run that had both
            // windows sitting open the whole time.
            hand sourceOwnerHandle;
            InventoryGUI* source =
                FindOpenInventoryWindow(
                    gui,
                    request.targetId,
                    &sourceOwnerHandle);
            if (source == NULL)
            {
                RejectNativeCommand(request, "source_inventory_not_open");
                return;
            }
            hand destinationOwnerHandle;
            InventoryGUI* destination =
                FindOpenInventoryWindow(
                    gui,
                    request.destinationId,
                    &destinationOwnerHandle);
            if (destination == NULL)
            {
                RejectNativeCommand(request, "destination_inventory_not_open");
                return;
            }
            if (source == destination)
            {
                RejectNativeCommand(request, "same_inventory");
                return;
            }
            // Both non-NULL by construction: `FindOpenInventoryWindow` skips
            // windows without an inventory, so a window it returns has one.
            Inventory* sourceInventory = source->getInventory();
            Inventory* destinationInventory = destination->getInventory();
            InventorySection* section =
                sourceInventory->getSection(request.sectionName);
            if (section == NULL)
            {
                RejectNativeCommand(request, "section_absent");
                return;
            }
            // Equipped sections are transferable, and refusing them made
            // looting nearly useless: a body's whole estate is what it is
            // wearing. Measured live -- an unconscious character offered a
            // Katana and a pair of ragged Halfpants, both worn, and nothing
            // else at all.
            //
            // The refusal was inherited from a misdiagnosis. It was added
            // because `RClickAutoTrade` crashed on an equipped item, and that
            // crash turned out to be the return-convention mismatch that
            // crashed it on *every* item regardless of section. Nothing calls
            // that function now; transfers go through the inventory model,
            // which unequips as part of removing.
            Item* item = section->getItemAt(request.slotX, request.slotY);
            if (item == NULL || !item->isValid())
            {
                RejectNativeCommand(request, "slot_empty");
                return;
            }
            // Conservation, measured across the call rather than inferred from
            // its verdict. An engine that answers OK has said the transfer was
            // permitted, not that an item moved, and those are separable -- the
            // operation this replaces already knew that a click receipt is
            // never enough.
            // Counted before anything moves, for the price and the proof.
            GameData* const pricedGameData = item->getGameData();
            const int destinationHeldBefore =
                pricedGameData != NULL
                    ? destinationInventory->getNumItems(pricedGameData)
                    : 0;
            const unsigned int destinationBefore =
                static_cast<unsigned int>(
                    destinationInventory->getAllItems().size());

            // Moved through the inventory, not through the mouse handler.
            //
            // `InventoryGUI::RClickAutoTrade` crashed Kenshi on every call --
            // three live runs, faulting inside itself reading -1. It crashed on
            // an equipped item, on a shopkeeper's stock, and finally on a plain
            // give of one carried item between two player characters standing
            // together, with no money and no shop involved. State was never the
            // variable; the call was. It is a protected member of the *GUI*
            // class, reached normally from `sectionMouseButtonPressed`, and it
            // consults the window's live mouse state (`hasMouse`,
            // `getSlotWithMouse`, `getMouseItem`). Invoked out of band with the
            // pointer nowhere near the window, that state reads as -1.
            //
            // `Inventory` is the authority on items; `InventoryGUI` renders
            // them and handles clicks on them. So the move happens on the
            // model: `removeItemDontDestroy_returnsItem` off the source and
            // `addItem` onto the destination, both public, both virtual, both
            // dispatched through Kenshi's own vtable.
            //
            // A model-level move carries none of Kenshi's adjudication, so
            // running one against a shopkeeper's stock would take the goods
            // rather than buy them. `getNPCTrader` is Kenshi's own answer to
            // "is a shop trade open", and it routes those to the adjudicator
            // below instead.
            // Money moves with the item, priced from the values Kenshi puts on
            // it, because the engine's own adjudicator turned out not to be
            // safely callable.
            //
            // `RClickAutoTrade` is what Kenshi uses, and it carries price,
            // markup, faction standing and theft rules with it. Its declared
            // signature does not match the shipped binary: the prologue takes
            // (this, ptr, ptr, int, int, ptr) while the header says
            // (const std::string&, int, int, InventoryGUI*, bool, bool).
            // Handing it a slot index where it wanted a pointer made it read
            // 15 as a `std::string` -- the fault address was 0x27, exactly
            // 0x0F + 0x18, the offset of the string's length field. Calling it
            // correctly means inferring the rest of a parameter list from
            // disassembly, at a crash per wrong guess.
            //
            // So the price is computed here instead, from `getValueSingle`,
            // which is the same pair of numbers the item shows in its own
            // tooltip and that telemetry already exports: base value to buy,
            // sell value to sell. Whoever receives the item pays. That is a
            // simpler economics than Kenshi's -- no haggling, no stolen-goods
            // penalty -- and it is ours to keep honest, which is stated plainly
            // rather than left to be discovered.
            Character* npcTrader = InventoryGUI::getNPCTrader();
            const bool activeNpcTrader =
                npcTrader != NULL &&
                npcTrader->isValid() &&
                !npcTrader->isUnconcious() &&
                !npcTrader->isDead();
            Character* sourceOwner = source->getCallbackCharacter();
            Character* destinationOwner = destination->getCallbackCharacter();
            const bool sourceIsPlayer =
                sourceOwner != NULL &&
                sourceOwner->isValid() &&
                sourceOwner->isPlayerCharacter();
            const bool destinationIsPlayer =
                destinationOwner != NULL &&
                destinationOwner->isValid() &&
                destinationOwner->isPlayerCharacter();
            const hand& counterpartyHandle =
                sourceIsPlayer ? destinationOwnerHandle : sourceOwnerHandle;
            Character* counterpartyCharacter =
                counterpartyHandle.getCharacter();
            if (counterpartyCharacter == NULL)
            {
                counterpartyCharacter =
                    sourceIsPlayer ? destinationOwner : sourceOwner;
            }
            Building* counterpartyBuilding = counterpartyHandle.getBuilding();
            const bool counterpartyIsNaturalResource =
                counterpartyBuilding != NULL &&
                InspectNaturalResource(counterpartyBuilding)
                    .structurallyRecognized;
            const bool counterpartyMatchesTrader =
                !counterpartyIsNaturalResource &&
                (counterpartyCharacter == NULL ||
                 counterpartyCharacter == npcTrader);
            const bool shopTradeOpen =
                activeNpcTrader &&
                (sourceIsPlayer != destinationIsPlayer) &&
                counterpartyMatchesTrader;
            // How many, chosen by the agent rather than implied by the stack.
            // Zero means the whole stack, which is what this always silently
            // did -- one buy took every Dried Fish the Barman had, and nothing
            // in the request said so.
            const int available = item->quantity > 0 ? item->quantity : 1;
            const int requested =
                request.quantity > 0 ? request.quantity : available;
            const int transferQuantity =
                requested < available ? requested : available;
            int price = 0;
            int unitCost = 0;
            Inventory* payer = NULL;
            Inventory* payee = NULL;
            if (shopTradeOpen)
            {
                // Buying is the player receiving; selling is the player giving.
                // Kenshi asks more to buy than it pays to sell, and those are
                // two different numbers on the same item.
                const int unitPrice =
                    item->getValueSingle(!destinationIsPlayer);
                unitCost = unitPrice;
                payer = destinationInventory;
                payee = sourceInventory;
                // Affordability is checked against the most this can cost; the
                // charge itself is levied on the count that actually moved.
                price = unitPrice * transferQuantity;
                if (price > 0 && payer->getMoney() < price)
                {
                    RejectNativeCommand(request, "cant_afford");
                    return;
                }
            }
            const int movedQuantity = transferQuantity;
            if (!destinationInventory->hasRoomForItem(item->getGameData()))
            {
                RejectNativeCommand(request, "no_room");
                return;
            }
            Item* removed =
                sourceInventory->removeItemDontDestroy_returnsItem(
                    item, movedQuantity, false);
            if (removed == NULL)
            {
                RejectNativeCommand(request, "source_would_not_release_item");
                return;
            }
            // `tryAddItem` rather than `addItem`: the four-argument form takes
            // `dropOnFail` and `destroyOnFail`, and neither is an acceptable
            // outcome for a refused transfer -- one puts the item on the floor
            // and the other deletes it.
            if (!destinationInventory->tryAddItem(removed, movedQuantity))
            {
                // Put it back rather than leaving it nowhere. An item removed
                // from one inventory and refused by the other is destroyed by
                // silence.
                sourceInventory->tryAddItem(removed, movedQuantity);

                // Then check, because "refused" was a lie. Measured live: two
                // `destination_refused_item` rejections left two Building
                // Material and one Iron Plates sitting in the buyer's pack with
                // no money charged, because `tryAddItem` can place part of a
                // stack, still answer false, and leave the rollback unable to
                // reclaim what it already placed. Reporting a rejection while
                // goods moved is a silent transfer of someone else's property.
                //
                // What is true is whatever the destination now holds. If it
                // gained anything the move partly happened, so it is charged
                // for and reported as partial rather than denied.
                const int strandedGain =
                    pricedGameData != NULL
                        ? destinationInventory->getNumItems(pricedGameData) -
                              destinationHeldBefore
                        : 0;
                if (strandedGain <= 0)
                {
                    RejectNativeCommand(request, "destination_refused_item");
                    return;
                }
                if (shopTradeOpen && unitCost > 0 && payer != NULL && payee != NULL)
                {
                    const int strandedCharge = unitCost * strandedGain;
                    payer->takeMoney(strandedCharge);
                    payee->takeMoney(-strandedCharge);
                }
                AddNativeAcknowledgement(
                    request, "completed", "item_partly_transferred", true, true);
                g_lastNativeCommandResult = "item_partly_transferred";
                g_lastNativeCommandTargetId = request.targetId;
                return;
            }
            const unsigned int destinationAfter =
                static_cast<unsigned int>(
                    destinationInventory->getAllItems().size());
            const int destinationHeldAfter =
                pricedGameData != NULL
                    ? destinationInventory->getNumItems(pricedGameData)
                    : 0;
            const bool destinationGained =
                destinationAfter > destinationBefore ||
                destinationHeldAfter > destinationHeldBefore;
            const bool sourceSlotReleased =
                section->getItemAt(request.slotX, request.slotY) != item;

            g_lastNativeCommandTargetId = request.targetId;
            if (!destinationGained && !sourceSlotReleased)
            {
                // Both sides say nothing happened. Reported as its own
                // condition rather than as success, because a transfer that
                // silently does nothing is the failure the conservation check
                // exists to catch.
                AddNativeAcknowledgement(
                    request, "cancelled", "moved_without_moving", false, true);
                g_lastNativeCommandResult = "moved_without_moving";
                return;
            }
            if (shopTradeOpen && unitCost > 0 && payer != NULL && payee != NULL)
            {
                // Priced on what the destination actually gained, counted by
                // the engine on both sides of the move.
                //
                // Measured twice live: a stack the shop displayed as 2 moved 3
                // items, and the charge was 2. The source cannot be trusted for
                // this -- a shopkeeper's inventory is a `ShopTraderInventory`,
                // an aggregated view over several backing inventories, so its
                // displayed stack under-reports what a removal will yield.
                // Counting the source's loss reproduces the same lie. The
                // destination is a plain `Inventory`, and `getNumItems` on it
                // is the engine's own answer to how many arrived.
                const int actuallyMoved =
                    pricedGameData != NULL
                        ? destinationInventory->getNumItems(pricedGameData) -
                              destinationHeldBefore
                        : 0;
                const int charge =
                    actuallyMoved > 0 ? unitCost * actuallyMoved : 0;
                if (charge > 0)
                {
                    payer->takeMoney(charge);
                    payee->takeMoney(-charge);
                }
            }
            AddNativeAcknowledgement(
                request, "completed", "item_transferred", true, true);
            g_lastNativeCommandResult = "item_transferred";
            return;
        }


        if (isContextAction || isResourceProduction)
        {
            if (isContextAction && request.contextAction != "operate")
            {
                RejectNativeCommand(request, "unsupported_context_action");
                return;
            }
            Building* target = FindExactNaturalResource(
                player,
                request.targetId);
            if (target == NULL)
            {
                RejectNativeCommand(
                    request,
                    "target_lifetime_changed");
                return;
            }
            const NaturalResourceAssessment resource =
                InspectNaturalResource(target);
            if (!resource.structurallyRecognized)
            {
                RejectNativeCommand(request, "target_role_invalid");
                return;
            }
            const hand& targetHandle = target->getHandle();
            g_lastNativeCommandTarget = target->getName();
            g_lastNativeCommandTargetId = request.targetId;

            const bool acceptedOperatorAlreadyActive =
                HasSelectedResourceOperator(
                    target,
                    request.selectedCharacterIds);
            if (isResourceProduction)
            {
                int outputQuantity = 0;
                if (!TryGetInventorySectionQuantity(
                        target,
                        "out",
                        outputQuantity))
                {
                    RejectNativeCommand(
                        request,
                        "resource_output_unknown");
                    return;
                }
                if (outputQuantity >=
                    static_cast<int>(request.minimumOutputQuantity))
                {
                    AddNativeAcknowledgement(
                        request,
                        "completed",
                        "resource_output_ready",
                        true,
                        true);
                    g_lastNativeCommandResult =
                        "resource_output_ready";
                    return;
                }
            }
            Building* destinationIndoors =
                target->isIndoors().getBuilding();
            if (!acceptedOperatorAlreadyActive)
            {
                player->newPlayerTaskSelectedCharacters(
                    OPERATE_MACHINERY,
                    targetHandle,
                    destinationIndoors,
                    target->getPosition(),
                    false);
            }
            AddNativeAcknowledgement(
                request,
                "accepted",
                acceptedOperatorAlreadyActive
                    ? "adopted_existing_operator"
                    : "issued",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            // The whole authorized party, not just its primary. Submit accepts a
            // multi-character basis, but this path recorded only the primary and
            // left the id list cleared, so the monitor read size 0, took the
            // singleton branch, and cancelled every order the moment a second
            // character was selected - reported as `selection_mismatch` with no
            // way to tell that from a genuinely changed selection. Every other
            // submit path already carried the list; this one is where a
            // two-character party's mining order died.
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = targetHandle;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = false;
            g_activeNativeCommand.hasFixedDestination = false;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = true;
            g_activeNativeCommand.isTradeWindowPending = false;
            g_activeNativeCommand.targetKind = NATIVE_TARGET_BUILDING;
            g_activeNativeCommand.isResourceProduction =
                isResourceProduction;
            g_activeNativeCommand.resourceTaskObserved =
                acceptedOperatorAlreadyActive;
            g_activeNativeCommand.resourceTaskIssuedByCommand =
                isResourceProduction && !acceptedOperatorAlreadyActive;
            g_activeNativeCommand.resourceTaskReleaseRequested = false;
            KenshiAgentTelemetry::ResetResourceTaskReleaseConfirmationWindow(
                g_activeNativeCommand.resourceTaskReleaseWindow);
            g_activeNativeCommand.minimumOutputQuantity =
                request.minimumOutputQuantity;
            g_activeNativeCommand.expectedTask = OPERATE_MACHINERY;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = 0.0f;
            g_activeNativeCommand.originZ = 0.0f;
            g_lastNativeCommandResult =
                acceptedOperatorAlreadyActive
                    ? "adopted_existing_operator"
                    : "issued";
            return;
        }

        if (isMapTravel)
        {
            bool exactIdentityFound = false;
            TownBase* target = FindExactKnownMapDestination(
                request.targetId,
                exactIdentityFound);
            if (target == NULL)
            {
                RejectNativeCommand(
                    request,
                    exactIdentityFound
                        ? "target_role_invalid"
                        : "target_lifetime_changed");
                return;
            }
            Character* walker = selectedHandle.getCharacter();
            if (walker == NULL || !walker->isValid())
            {
                RejectNativeCommand(request, "selection_mismatch");
                return;
            }
            bool allSelectedPresentlyReached = true;
            for (unsigned int index = 0;
                 index < selectedHandles.size();
                 ++index)
            {
                Character* member = selectedHandles[index].getCharacter();
                if (member == NULL || !member->isValid())
                {
                    RejectNativeCommand(request, "selection_mismatch");
                    return;
                }
                TownBase* currentTown = member->getCurrentTownLocation();
                const bool currentTownIdentityMatches =
                    currentTown != NULL &&
                    currentTown->isValid() &&
                    StableEntityId(currentTown->getHandle()) ==
                        request.targetId;
                if (!KenshiAgentTelemetry::
                        IsNativeMapDestinationPresentlyReached(
                            currentTownIdentityMatches,
                            target->hasGates(),
                            member->amInsideTownWalls() != 0))
                {
                    allSelectedPresentlyReached = false;
                }
            }
            if (allSelectedPresentlyReached)
            {
                RejectNativeCommand(
                    request,
                    "target_already_reached");
                return;
            }

            const Ogre::Vector3 origin = walker->getPosition();
            const Ogre::Vector3 waypoint =
                target->getPositionForWaypoint(origin);
            Ogre::Vector3 destination = origin;
            destination.x = waypoint.x;
            destination.y = waypoint.y;
            destination.z = waypoint.z;
            player->newPlayerTaskSelectedCharacters(
                MOVE_CUS_ORDERED,
                hand(),
                NULL,
                destination,
                false);
            AddNativeAcknowledgement(
                request,
                "accepted",
                "issued",
                true,
                false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.selectedCharacterId =
                selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = target->getHandle();
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = true;
            g_activeNativeCommand.hasFixedDestination = true;
            g_activeNativeCommand.isMapTravel = true;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.minimumOutputQuantity = 1;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = origin.x;
            g_activeNativeCommand.originZ = origin.z;
            g_activeNativeCommand.destinationX = destination.x;
            g_activeNativeCommand.destinationZ = destination.z;
            g_lastNativeCommandResult = "issued";
            g_lastNativeCommandTarget = target->getKnownName();
            g_lastNativeCommandTargetId = request.targetId;
            return;
        }

        if (isDirection)
        {
            if (!(request.distanceUnits > 0.0) || request.distanceUnits > 2000.0)
            {
                RejectNativeCommand(request, "distance_out_of_range");
                return;
            }
            Character* walker = player->selectedCharacter.getCharacter();
            if (walker == NULL || !walker->isValid())
            {
                RejectNativeCommand(request, "selection_mismatch");
                return;
            }
            // Kenshi's world is x/z with y up, and bearing is measured
            // clockwise from +z so that 0 is "north" in the way the map reads.
            const double radians = request.bearingDegrees * 3.14159265358979323846 / 180.0;
            // Copied and offset rather than constructed: Ogre's three-float
            // Vector3 constructor is dllimport and is not in the libraries this
            // plug-in links against.
            const Ogre::Vector3 origin = walker->getPosition();
            Ogre::Vector3 destination = origin;
            destination.x += static_cast<float>(sin(radians) * request.distanceUnits);
            destination.z += static_cast<float>(cos(radians) * request.distanceUnits);
            // No target handle and no destination building: this is a walk to a
            // bare point, the same order a player gives by right-clicking the
            // ground, and it is available wherever the character is standing.
            player->newPlayerTaskSelectedCharacters(
                MOVE_CUS_ORDERED,
                hand(),
                NULL,
                destination,
                false);
            AddNativeAcknowledgement(request, "accepted", "issued", true, false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId = request.targetId;
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = true;
            g_activeNativeCommand.hasFixedDestination = true;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = false;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = origin.x;
            g_activeNativeCommand.originZ = origin.z;
            g_activeNativeCommand.destinationX = destination.x;
            g_activeNativeCommand.destinationZ = destination.z;
            g_lastNativeCommandResult = "issued";
            g_lastNativeCommandTarget.clear();
            g_lastNativeCommandTargetId.clear();
            return;
        }

        if (isBuildingExit)
        {
            Character* walker = player->selectedCharacter.getCharacter();
            if (walker == NULL || !walker->isValid())
            {
                RejectNativeCommand(request, "selection_mismatch");
                return;
            }
            const hand& buildingHandle = walker->isIndoors();
            Building* building = buildingHandle.getBuilding();
            if (!KenshiAgentTelemetry::HasResolvedIndoorBuilding(
                    buildingHandle.isValid(),
                    building != NULL,
                    building != NULL && building->isValid()))
            {
                RejectNativeCommand(request, "not_indoors");
                return;
            }

            const Ogre::Vector3 origin = walker->getPosition();
            Ogre::Vector3 destination = origin;
            bool foundDoor = false;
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
                    door->isDisabled() ||
                    door->isLocked())
                {
                    continue;
                }
                const Ogre::Vector3 candidate =
                    door->getDoorPosOutside_extraFarOut(1.0f);
                const float dx = candidate.x - origin.x;
                const float dz = candidate.z - origin.z;
                const float distanceSquared = dx * dx + dz * dz;
                if (!foundDoor || distanceSquared < bestDistanceSquared)
                {
                    foundDoor = true;
                    bestDistanceSquared = distanceSquared;
                    // Component copies avoid Ogre's imported Vector3
                    // assignment operator, which the KenshiLib import library
                    // does not provide to this plug-in.
                    destination.x = candidate.x;
                    destination.y = candidate.y;
                    destination.z = candidate.z;
                }
            }
            if (!foundDoor)
            {
                RejectNativeCommand(request, "no_usable_exit");
                return;
            }

            player->newPlayerTaskSelectedCharacters(
                MOVE_CUS_ORDERED,
                hand(),
                NULL,
                destination,
                false);
            AddNativeAcknowledgement(request, "accepted", "issued", true, false);
            g_activeNativeCommand.active = true;
            g_activeNativeCommand.commandId = request.commandId;
            g_activeNativeCommand.targetId.clear();
            g_activeNativeCommand.destinationId.clear();
            g_activeNativeCommand.selectedCharacterId = selectedId;
            g_activeNativeCommand.selectedCharacterIds =
                request.selectedCharacterIds;
            g_activeNativeCommand.targetHandle = hand();
            g_activeNativeCommand.selectedHandle = selectedHandle;
            g_activeNativeCommand.isWalk = true;
            g_activeNativeCommand.hasFixedDestination = true;
            g_activeNativeCommand.isMapTravel = false;
            g_activeNativeCommand.mapInteriorOrderIssued = false;
            g_activeNativeCommand.isBuildingExit = true;
            g_activeNativeCommand.isContextAction = false;
            g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
            g_activeNativeCommand.isResourceProduction = false;
            g_activeNativeCommand.resourceTaskObserved = false;
            g_activeNativeCommand.expectedTask = NULL_TASK;
            KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
                g_activeNativeCommand.pauseWindow);
            KenshiAgentTelemetry::ResetNativeMovementStallWindow(
                g_activeNativeCommand.stallWindow);
            KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
                g_activeNativeCommand.outdoorWindow);
            g_activeNativeCommand.originX = origin.x;
            g_activeNativeCommand.originZ = origin.z;
            g_activeNativeCommand.destinationX = destination.x;
            g_activeNativeCommand.destinationZ = destination.z;
            g_lastNativeCommandResult = "issued";
            g_lastNativeCommandTarget.clear();
            g_lastNativeCommandTargetId.clear();
            return;
        }

        bool exactIdentityFound = false;
        // Moving somewhere does not require the destination be talkable; only
        // that it is exactly the character the caller named, still present.
        Character* target = isSquadRegroup
            ? FindExactSquadMember(player, request.targetId, exactIdentityFound)
            : (isMove
                ? FindExactNearbyCharacter(
                    player,
                    request.targetId,
                    exactIdentityFound)
                : FindExactDialogueTarget(
                    player,
                    request.targetId,
                    exactIdentityFound));
        if (target == NULL)
        {
            RejectNativeCommand(
                request,
                exactIdentityFound
                    ? "target_role_invalid"
                    : "target_lifetime_changed");
            return;
        }
        if (isSquadRegroup && StableEntityId(target) == selectedId)
        {
            RejectNativeCommand(request, "target_role_invalid");
            return;
        }

        const hand& targetHandle = target->getHandle();
        Building* destinationIndoors = target->isIndoors().getBuilding();
        // The same order a player issues by right-clicking: walk there, and
        // enter the destination's building if it is inside one. Unlike
        // PLAYER_TALK_TO it opens no conversation on arrival, which is what
        // makes it usable for going somewhere rather than talking to someone.
        player->newPlayerTaskSelectedCharacters(
            (isMove || isSquadRegroup) ? MOVE_CUS_ORDERED : PLAYER_TALK_TO,
            targetHandle,
            destinationIndoors,
            target->getPosition(),
            false);

        AddNativeAcknowledgement(
            request,
            "accepted",
            "issued",
            true,
            false);
        g_activeNativeCommand.active = true;
        g_activeNativeCommand.commandId = request.commandId;
        g_activeNativeCommand.targetId = request.targetId;
        g_activeNativeCommand.selectedCharacterId =
            selectedId;
        g_activeNativeCommand.selectedCharacterIds =
            request.selectedCharacterIds;
        g_activeNativeCommand.targetHandle = targetHandle;
        g_activeNativeCommand.selectedHandle = selectedHandle;
        g_activeNativeCommand.isWalk = isMove || isSquadRegroup;
        g_activeNativeCommand.hasFixedDestination = false;
        g_activeNativeCommand.isMapTravel = false;
        g_activeNativeCommand.isSquadRegroup = isSquadRegroup;
        g_activeNativeCommand.mapInteriorOrderIssued = false;
        g_activeNativeCommand.isBuildingExit = false;
        g_activeNativeCommand.isContextAction = false;
        g_activeNativeCommand.isTradeWindowPending = false;
        g_activeNativeCommand.targetKind = NATIVE_TARGET_NONE;
        g_activeNativeCommand.isResourceProduction = false;
        g_activeNativeCommand.resourceTaskObserved = false;
        g_activeNativeCommand.expectedTask = NULL_TASK;
        KenshiAgentTelemetry::ResetNativeMovementPauseWindow(
            g_activeNativeCommand.pauseWindow);
        KenshiAgentTelemetry::ResetNativeMovementStallWindow(
            g_activeNativeCommand.stallWindow);
        KenshiAgentTelemetry::ResetNativeOutdoorConfirmationWindow(
            g_activeNativeCommand.outdoorWindow);
        g_activeNativeCommand.originX = 0.0f;
        g_activeNativeCommand.originZ = 0.0f;
        g_lastNativeCommandResult = "issued";
        g_lastNativeCommandTarget = target->getName();
        g_lastNativeCommandTargetId = request.targetId;
    }

    void RegisterShopTrader(ShopTrader* object, Character* owner)
    {
        if (object == NULL || owner == NULL)
            return;

        for (unsigned int index = 0; index < g_trackedShopTraderCount; ++index)
        {
            if (g_trackedShopTraders[index].object == object)
            {
                g_trackedShopTraders[index].owner = owner;
                return;
            }
        }

        if (g_trackedShopTraderCount >= MAX_TRACKED_SHOP_TRADERS)
        {
            g_shopTraderRegistryOverflow = true;
            return;
        }

        g_trackedShopTraders[g_trackedShopTraderCount].object = object;
        g_trackedShopTraders[g_trackedShopTraderCount].owner = owner;
        ++g_trackedShopTraderCount;
    }

    void UnregisterShopTrader(ShopTrader* object)
    {
        for (unsigned int index = 0; index < g_trackedShopTraderCount; ++index)
        {
            if (g_trackedShopTraders[index].object == object)
            {
                --g_trackedShopTraderCount;
                g_trackedShopTraders[index] =
                    g_trackedShopTraders[g_trackedShopTraderCount];
                return;
            }
        }
    }

    bool IsTrackedShopOwner(Character* candidate)
    {
        if (!g_shopTraderRegistryReady || candidate == NULL)
            return false;
        for (unsigned int index = 0; index < g_trackedShopTraderCount; ++index)
        {
            if (g_trackedShopTraders[index].owner == candidate)
                return true;
        }
        return false;
    }

    ShopTrader* ShopTraderConstructorHook(
        ShopTrader* self,
        Character* trader)
    {
        ShopTrader* result = g_originalShopTraderConstructor(self, trader);
        RegisterShopTrader(result, trader);
        return result;
    }

    void ShopTraderDestructorHook(ShopTrader* self)
    {
        UnregisterShopTrader(self);
        g_originalShopTraderDestructor(self);
    }

    void GameWorldResetHook(GameWorld* world)
    {
        // Kenshi can retain the same GameWorld and plugin DLL across New Game or
        // Load Game. Clear pointers and command acknowledgements from the
        // outgoing session before the original reset constructs the next one.
        ResetSessionState();
        g_originalGameWorldReset(world);
    }

