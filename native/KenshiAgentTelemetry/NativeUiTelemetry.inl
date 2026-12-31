    // Whether this person is one of the two in the conversation on screen. They
    // may have moved to another squad since the handle was kept.
    bool IsExactDialogueTargetOpen(const hand& targetHandle)
    {
        if (gui == NULL ||
            gui->dialogue == NULL ||
            !gui->dialogue->isVisible() ||
            gui->dialogue->dialogue == NULL)
        {
            return false;
        }
        Dialogue* dialogue = gui->dialogue->dialogue;
        Character* dialogueOwner = dialogue->getCharacter();
        if (dialogueOwner != NULL &&
            dialogueOwner->isValid() &&
            SameCharacterIdentity(dialogueOwner->getHandle(), targetHandle))
        {
            return true;
        }
        const hand conversationTarget = dialogue->getConversationTarget();
        return conversationTarget.isValid() &&
               SameCharacterIdentity(conversationTarget, targetHandle);
    }

    bool TryGetDialogueTargetId(std::string& targetId)
    {
        targetId.clear();
        if (gui == NULL ||
            gui->dialogue == NULL ||
            !gui->dialogue->isVisible() ||
            gui->dialogue->dialogue == NULL)
        {
            return false;
        }

        Dialogue* dialogue = gui->dialogue->dialogue;
        Character* dialogueOwner = dialogue->getCharacter();
        targetId = StableEntityId(dialogueOwner);
        if (!targetId.empty())
            return true;

        const hand conversationTarget = dialogue->getConversationTarget();
        targetId = StableEntityId(conversationTarget.getCharacter());
        return !targetId.empty();
    }

    bool TryGetDialogueOptions(std::vector<std::string>& options)
    {
        options.clear();
        if (gui == NULL ||
            gui->dialogue == NULL ||
            !gui->dialogue->isVisible())
        {
            return false;
        }

        const Ogre::FastArray<MyGUI::EditBox*>& replyTexts =
            gui->dialogue->replyTexts;
        for (size_t index = 0; index < replyTexts.size(); ++index)
        {
            MyGUI::EditBox* reply = replyTexts[index];
            options.push_back(
                reply != NULL
                    ? reply->getCaption().asUTF8()
                    : std::string());
        }
        return true;
    }

    void AppendDialogueOptions(std::ostringstream& json)
    {
        std::vector<std::string> options;
        if (!TryGetDialogueOptions(options))
        {
            json << "null";
            return;
        }

        json << "[";
        for (size_t index = 0; index < options.size(); ++index)
        {
            if (index > 0)
                json << ",";
            json << "\"" << JsonEscape(options[index]) << "\"";
        }
        json << "]";
    }

    // There was an attempt here to read Kenshi's item tooltip through
    // `InventoryGUI::toolTip`, a static the linker cannot bind, at its
    // recorded module offset. It crashed the game on every save load: the
    // pointer dangles across "Reset game" while the GUI is rebuilt, and a 2 Hz
    // snapshot lands in that window reliably.
    //
    // It is gone because it was never needed. A hovered tooltip is already
    // rendered as ordinary MyGUI widgets, so the widget walk below exports its
    // text without touching raw memory - the Katana's "Value c.5,165" and
    // "Sell value c.1,291" rows arrive as EditBox captions. Better still, the
    // cells carry `item_base_value` themselves, so a price costs no hover at
    // all. Reaching for a memory read to fetch what the safe instrument
    // already reported bought nothing but the crash.
    //
    // Reporting only a bool would fold "nothing to look at", "the address held
    // nothing", "reading it faulted" and "there is a tooltip and it is hidden"
    // into one indistinguishable false - which is precisely how a tooltip
    // sensor went a thousand observations without anyone being able to tell it
    // was aimed at the wrong object. Each outcome gets its own name.
    enum ToolTipProbe
    {
        TOOLTIP_PROBE_NOT_LOOKED,
        TOOLTIP_PROBE_ABSENT,
        TOOLTIP_PROBE_FAULT,
        TOOLTIP_PROBE_HIDDEN,
        TOOLTIP_PROBE_VISIBLE
    };

    const char* ToolTipProbeName(int probe)
    {
        switch (probe)
        {
        case TOOLTIP_PROBE_ABSENT: return "absent";
        case TOOLTIP_PROBE_FAULT: return "fault";
        case TOOLTIP_PROBE_HIDDEN: return "hidden";
        case TOOLTIP_PROBE_VISIBLE: return "visible";
        default: return "not_looked";
        }
    }

    // Kept free of C++ objects on purpose - SEH cannot coexist with unwinding
    // in one frame.
    int ProbeToolTipVisible(ToolTip* tooltip)
    {
        if (tooltip == NULL)
            return TOOLTIP_PROBE_ABSENT;
        __try
        {
            return tooltip->getVisible()
                ? TOOLTIP_PROBE_VISIBLE
                : TOOLTIP_PROBE_HIDDEN;
        }
        __except (EXCEPTION_EXECUTE_HANDLER)
        {
            return TOOLTIP_PROBE_FAULT;
        }
    }

    std::string CurrentToolTipText(ToolTip* tooltip)
    {
        std::ostringstream text;
        if (tooltip == NULL)
            return text.str();

        bool first = true;
        for (Ogre::vector<ToolTip::ToolTipLine*>::type::const_iterator it =
                 tooltip->lines.begin();
             it != tooltip->lines.end();
             ++it)
        {
            ToolTip::ToolTipLine* line = *it;
            if (line == NULL)
                continue;
            const std::string left =
                line->leftBox != NULL
                    ? line->leftBox->getCaption().asUTF8()
                    : std::string();
            const std::string right =
                line->rightBox != NULL
                    ? line->rightBox->getCaption().asUTF8()
                    : std::string();
            if (left.empty() && right.empty())
                continue;
            if (!first)
                text << "\n";
            first = false;
            text << left;
            if (!left.empty() && !right.empty())
                text << " ";
            text << right;
        }
        return text.str();
    }

    // MyGUI encodes colour inline as #RRGGBB, and "##" escapes a literal '#'.
    // Left in place the tags become part of the caption, so a label arrives as
    // "#FFFFFFSell value" and no comparison against it can match.
    std::string StripColourTags(const std::string& value)
    {
        std::string out;
        out.reserve(value.size());
        for (size_t i = 0; i < value.size(); ++i)
        {
            if (value[i] != '#')
            {
                out.push_back(value[i]);
                continue;
            }
            if (i + 1 < value.size() && value[i + 1] == '#')
            {
                out.push_back('#');
                ++i;
                continue;
            }
            bool hexTag = (i + 6) < value.size();
            for (size_t j = 1; hexTag && j <= 6; ++j)
            {
                if (!isxdigit(static_cast<unsigned char>(value[i + j])))
                    hexTag = false;
            }
            if (hexTag)
                i += 6;
            else
                out.push_back('#');
        }
        return out;
    }

    // The game already splits a tooltip row into a label and a value -
    // ToolTipLine holds them in two separate EditBoxes - and flattening them
    // into one string discards that, leaving every consumer to re-derive the
    // structure with a regex over prose. An item shows "Sell value" / "c.62"
    // and "Value" / "c.248" as distinct rows; shipped as pairs, reading a
    // price is a lookup rather than a parse.
    void AppendToolTipLines(std::ostringstream& json, ToolTip* tooltip)
    {
        json << "[";
        if (tooltip == NULL)
        {
            json << "]";
            return;
        }

        bool first = true;
        for (Ogre::vector<ToolTip::ToolTipLine*>::type::const_iterator it =
                 tooltip->lines.begin();
             it != tooltip->lines.end();
             ++it)
        {
            ToolTip::ToolTipLine* line = *it;
            if (line == NULL)
                continue;
            const std::string left =
                line->leftBox != NULL
                    ? StripColourTags(line->leftBox->getCaption().asUTF8())
                    : std::string();
            const std::string right =
                line->rightBox != NULL
                    ? StripColourTags(line->rightBox->getCaption().asUTF8())
                    : std::string();
            if (left.empty() && right.empty())
                continue;
            if (!first)
                json << ",";
            first = false;
            json << "{\"label\":\"" << JsonEscape(left) << "\",";
            json << "\"value\":\"" << JsonEscape(right) << "\"}";
        }
        json << "]";
    }

    bool AppendToolTipSourceBounds(
        std::ostringstream& json,
        ToolTip* tooltip)
    {
        if (tooltip == NULL || tooltip->caller == NULL)
            return false;
        const MyGUI::IntCoord bounds =
            tooltip->caller->getAbsoluteCoord();
        const MyGUI::IntSize view =
            MyGUI::RenderManager::getInstance().getViewSize();
        if (view.width <= 0 ||
            view.height <= 0 ||
            bounds.width <= 0 ||
            bounds.height <= 0)
        {
            return false;
        }

        const double minX =
            static_cast<double>(bounds.left) / static_cast<double>(view.width);
        const double maxX =
            static_cast<double>(bounds.left + bounds.width) /
            static_cast<double>(view.width);
        const double minY =
            static_cast<double>(bounds.top) / static_cast<double>(view.height);
        const double maxY =
            static_cast<double>(bounds.top + bounds.height) /
            static_cast<double>(view.height);
        if (minX < 0.0 || minY < 0.0 || maxX > 1.0 || maxY > 1.0)
            return false;

        json << "{";
        json << "\"min_x\":" << minX << ",";
        json << "\"max_x\":" << maxX << ",";
        json << "\"min_y\":" << minY << ",";
        json << "\"max_y\":" << maxY;
        json << "}";
        return true;
    }

    // Which widgets a pass is allowed to emit. The export is capped, and a
    // saturated cap spent on static HUD text hides the very affordances a
    // caller needs, so buttons are collected before labels rather than
    // whichever the widget tree happens to reach first.
    enum UIControlPass
    {
        UI_PASS_BUTTONS_ONLY,
        UI_PASS_ITEMS_ONLY,
        UI_PASS_TEXT_ONLY
    };

    // Inventory and shop cells are ImageBox icons rather than TextBox widgets,
    // so a text-only walk could never see the item grid at all - it looked
    // empty rather than crowded out. They carry no caption, so a caller
    // identifies one by its ordinal within this deterministic walk and then
    // confirms what it actually is from the tooltip after hovering it.
    unsigned int g_itemCellOrdinal = 0;

    std::string ExtractWidgetInstancePrefix(const std::string& widgetName)
    {
        const size_t sep = widgetName.find('_');
        if (sep == std::string::npos || sep == 0)
            return std::string();
        return widgetName.substr(0, sep + 1);
    }

    std::string TryReadChildTextCaption(
        MyGUI::Widget* container,
        const std::string& prefix,
        const char* suffix)
    {
        if (container == NULL || prefix.empty() || suffix == NULL)
            return std::string();
        MyGUI::Widget* child = container->findWidget(prefix + suffix);
        if (child == NULL)
            return std::string();
        MyGUI::TextBox* textBox = child->castType<MyGUI::TextBox>(false);
        if (textBox == NULL)
            return std::string();
        return StripColourTags(textBox->getCaption().asUTF8());
    }

    // Which MyGUI window or floating panel a control belongs to. Without this,
    // several windows' controls arrive as one flat list and identical labels -
    // every window has a close or cancel button - are indistinguishable. Many
    // Kenshi modal panels (`Kenshi_CharacterSelectionWindow.layout` for Pay
    // Bounty / Recruit / Buy Slave, `Kenshi_LoadGamePanel.layout`, etc.) use a
    // `MyGUI::Widget` root with a sibling `CaptionTextBox` or `lbTitle` rather
    // than a `MyGUI::Window`.
    std::string OwningWindowCaption(MyGUI::Widget* widget)
    {
        MyGUI::Widget* current = widget;
        unsigned int depth = 0;
        while (current != NULL && depth < MAX_UI_WIDGET_DEPTH)
        {
            MyGUI::Window* window = current->castType<MyGUI::Window>(false);
            if (window != NULL)
            {
                const std::string caption =
                    StripColourTags(window->getCaption().asUTF8());
                if (!caption.empty())
                    return caption;
            }
            const std::string prefix =
                ExtractWidgetInstancePrefix(current->getName());
            if (!prefix.empty())
            {
                const std::string captionBox =
                    TryReadChildTextCaption(current, prefix, "CaptionTextBox");
                if (!captionBox.empty())
                    return captionBox;
                const std::string titleBox =
                    TryReadChildTextCaption(current, prefix, "lbTitle");
                if (!titleBox.empty())
                    return titleBox;
                const std::string chooseBox =
                    TryReadChildTextCaption(current, prefix, "lbChooseBeginning");
                if (!chooseBox.empty())
                    return chooseBox;
                if (current->findWidget(prefix + "MessageText") != NULL &&
                    current->findWidget(prefix + "ButtonA") != NULL)
                {
                    return std::string("Message Box");
                }
                if (current->findWidget(prefix + "MainMenuPopupPanel") != NULL)
                {
                    return std::string("Pause Menu");
                }
            }
            current = current->getParent();
            ++depth;
        }
        return std::string();
    }

    // Which repeating sub-layout row a control belongs to (e.g. a character row
    // in `Kenshi_CharacterSelectionBox.layout` where `CheckBox` sits beside
    // `NameTextBox` and `PriceTextBox`).
    std::string OwningControlSection(MyGUI::Widget* widget)
    {
        MyGUI::Widget* current = widget;
        unsigned int depth = 0;
        while (current != NULL && depth < MAX_UI_WIDGET_DEPTH)
        {
            const std::string prefix =
                ExtractWidgetInstancePrefix(current->getName());
            if (!prefix.empty())
            {
                const std::string rowName =
                    TryReadChildTextCaption(current, prefix, "NameTextBox");
                if (!rowName.empty())
                {
                    const std::string price =
                        TryReadChildTextCaption(current, prefix, "PriceTextBox");
                    return price.empty()
                        ? rowName
                        : (rowName + " (" + price + ")");
                }
                const std::string itemName =
                    TryReadChildTextCaption(current, prefix, "ItemName");
                if (!itemName.empty())
                {
                    const std::string itemVal =
                        TryReadChildTextCaption(current, prefix, "ItemValue");
                    return itemVal.empty()
                        ? itemName
                        : (itemName + " (" + itemVal + ")");
                }
                const std::string orderText =
                    TryReadChildTextCaption(current, prefix, "OrderText");
                if (!orderText.empty())
                    return orderText;
                const std::string valText =
                    TryReadChildTextCaption(current, prefix, "ValueText");
                if (!valText.empty())
                    return valText;
                const std::string squadName =
                    TryReadChildTextCaption(current, prefix, "SquadNameText");
                if (!squadName.empty())
                    return squadName;
                const std::string factionName =
                    TryReadChildTextCaption(current, prefix, "FactionName");
                if (!factionName.empty())
                    return factionName;
            }
            current = current->getParent();
            ++depth;
        }
        return std::string();
    }

    MyGUI::Button* FindFloatingDialogDismissButton(MyGUI::Widget* root)
    {
        if (root == NULL || !root->getVisible() || !root->getInheritedVisible())
            return NULL;
        const std::string prefix = ExtractWidgetInstancePrefix(root->getName());
        if (prefix.empty())
            return NULL;

        const char* candidateSuffixes[] = {
            "CancelButton",
            "ButtonCancel",
            "ResumeButton"
        };
        for (size_t i = 0; i < 3; ++i)
        {
            MyGUI::Widget* candidate =
                root->findWidget(prefix + candidateSuffixes[i]);
            if (candidate != NULL &&
                candidate->getVisible() &&
                candidate->getInheritedVisible())
            {
                MyGUI::Button* button =
                    candidate->castType<MyGUI::Button>(false);
                if (button != NULL)
                    return button;
            }
        }

        MyGUI::Widget* optionsTab = root->findWidget(prefix + "OptionsTab");
        if (optionsTab != NULL &&
            optionsTab->getVisible() &&
            optionsTab->getInheritedVisible())
        {
            MyGUI::Widget* closeCandidate =
                root->findWidget(prefix + "CloseButton");
            if (closeCandidate != NULL &&
                closeCandidate->getVisible() &&
                closeCandidate->getInheritedVisible())
            {
                return closeCandidate->castType<MyGUI::Button>(false);
            }
        }
        return NULL;
    }

    bool HasOpenFloatingDialogWindow()
    {
        MyGUI::Gui* myGui = MyGUI::Gui::getInstancePtr();
        if (myGui == NULL)
            return false;
        MyGUI::EnumeratorWidgetPtr roots = myGui->getEnumerator();
        while (roots.next())
        {
            if (FindFloatingDialogDismissButton(roots.current()) != NULL)
                return true;
        }
        return false;
    }

    void CloseFloatingDialogWindows()
    {
        MyGUI::Gui* myGui = MyGUI::Gui::getInstancePtr();
        if (myGui == NULL)
            return;
        std::vector<MyGUI::Button*> buttonsToClick;
        MyGUI::EnumeratorWidgetPtr roots = myGui->getEnumerator();
        while (roots.next())
        {
            MyGUI::Button* button =
                FindFloatingDialogDismissButton(roots.current());
            if (button != NULL &&
                button->getEnabled() &&
                button->getInheritedEnabled())
            {
                buttonsToClick.push_back(button);
            }
        }
        for (size_t i = 0; i < buttonsToClick.size(); ++i)
        {
            buttonsToClick[i]->eventMouseButtonClick(buttonsToClick[i]);
        }
    }

    MyGUI::Widget* FindVisibleUIControlByName(const std::string& exactWidgetName)
    {
        if (exactWidgetName.empty())
            return NULL;
        MyGUI::Gui* myGui = MyGUI::Gui::getInstancePtr();
        if (myGui == NULL)
            return NULL;
        MyGUI::EnumeratorWidgetPtr roots = myGui->getEnumerator();
        while (roots.next())
        {
            MyGUI::Widget* root = roots.current();
            if (root == NULL ||
                !root->getVisible() ||
                !root->getInheritedVisible())
            {
                continue;
            }
            if (root->getName() == exactWidgetName)
                return root;
            MyGUI::Widget* found = root->findWidget(exactWidgetName);
            if (found != NULL &&
                found->getVisible() &&
                found->getInheritedVisible())
            {
                return found;
            }
        }
        return NULL;
    }

    // One item, described well enough to decide about without touching it.
    // Name alone still forces "is this food? can I afford it?" through a hover
    // and a tooltip parse, which is a model round-trip per cell.
    //
    // `getValueSingle(isPlayer)` answers two different questions, and the old
    // export shipped one of them under the neutral name `item_value`. With
    // isPlayer=true it is what the trader pays the player - the "sell value
    // c.62" line of the in-game tooltip - and never what the player is
    // charged; the same item shows "value c.248" beside it. A plan that read
    // the neutral name as an asking price declared 300 for Bread and was
    // billed 549. Both sides ship under names that say which is which, so
    // nothing downstream has to remember which meaning it holds.
    void AppendItemFacts(std::ostringstream& json, Item* item)
    {
        json << "\"item_name\":\"" << JsonEscape(item->getName()) << "\",";
        json << "\"item_sell_value\":" << item->getValueSingle(true) << ",";
        json << "\"item_base_value\":" << item->getValueSingle(false) << ",";
        json << "\"item_quantity\":" << item->quantity << ",";
        json << "\"item_type\":" << static_cast<int>(item->getItemType()) << ",";
        KenshiAgentTelemetry::AppendTheft(
            json, &JsonEscape, KenshiAgentTelemetry::Theft(*item));
    }

    // Whether the law of the town somebody stands in bans this item.
    bool IsIllegalWhere(Character* person, Item* item)
    {
        TownBase* town = person->getCurrentTownLocation();
        Faction* law = town != NULL ? town->getFaction() : NULL;
        GameData* kind = item->getGameData();
        return law != NULL && kind != NULL &&
            law->tradeCulture.isItemIllegal(kind);
    }

    // `Character::smugglingTradeCheck` without the shouting.
    bool RefusesAsIllegal(Character* keeper, Item* item)
    {
        ActivePlatoon* household = keeper->getPlatoon();
        return IsIllegalWhere(keeper, item) &&
            (household == NULL || household->me == NULL ||
             !household->me->_iBuyIllegalGoods);
    }

    // The title screen's own menu handlers.
    //
    // `./dev launch` reaches the main menu by clicking its pixels, which is the
    // last thing in this project that synthesizes a mouse. The handlers are
    // right here: `continueGame` and `loadGame` are the same functions the
    // buttons call, private on `TitleScreen` and reachable the way every other
    // protected member here is. They return void, so the return-convention trap
    // that cost four crashes on `RClickAutoTrade` cannot apply.
    //
    // `newGame` is deliberately absent: KenshiLib marks it `no_addr`, so there
    // is no symbol to call and pretending otherwise would be inventing one.
    typedef void (*TitleScreenActionFunction)(TitleScreen*, MyGUI::Widget*);

    struct TitleScreenReach : public TitleScreen
    {
        static TitleScreenActionFunction ResolveContinue()
        {
            return reinterpret_cast<TitleScreenActionFunction>(
                KenshiLib::GetRealAddress(&TitleScreenReach::continueGame));
        }

        static TitleScreenActionFunction ResolveLoad()
        {
            return reinterpret_cast<TitleScreenActionFunction>(
                KenshiLib::GetRealAddress(&TitleScreenReach::loadGame));
        }

    private:
        ~TitleScreenReach();
    };

    typedef bool (*WithinRangeToTradeFunction)(
        InventoryGUI*,
        RootObject*,
        bool);

    // Kenshi's range predicate is protected. A derived class may name the
    // member without constructing an `InventoryGUI`, which lets telemetry ask
    // the same reach question before a transfer is attempted.
    struct InventoryTradeRangeReach : public InventoryGUI
    {
        static WithinRangeToTradeFunction ResolveRange()
        {
            return reinterpret_cast<WithinRangeToTradeFunction>(
                KenshiLib::GetRealAddress(
                    &InventoryTradeRangeReach::isWithinRangeToTrade));
        }

    private:
        ~InventoryTradeRangeReach();
    };

    // Whether Kenshi considers these two close enough to trade, asked rather
    // than assumed.
    //
    // `RClickAutoTrade` already answers `OUT_OF_RANGE`, but only once an item is
    // being moved -- so the agent could open a trade window with a shopkeeper
    // across town, see two healthy inventories, and learn about the distance
    // only by failing. `isWithinRangeToTrade` is the same predicate the engine
    // consults, available before anything is attempted, which makes the reach
    // of an open window a fact the agent can read instead of a rule invented
    // above the game.
    //
    // Kenshi lets a customer reach further than a thief.
    bool InventoryWindowIsWithinTradeRange(
        InventoryGUI* window,
        Character* other,
        bool stealing,
        bool& known)
    {
        known = false;
        if (window == NULL || other == NULL || !other->isValid())
            return false;
        WithinRangeToTradeFunction withinRange =
            InventoryTradeRangeReach::ResolveRange();
        if (withinRange == NULL)
            return false;
        known = true;
        return withinRange(window, static_cast<RootObject*>(other), stealing);
    }

    typedef bool (*TradingForMoneyFunction)(InventoryGUI*, InventoryGUI*);

    // Protected like the range predicate, and reached the same way.
    struct InventoryMoneyTradeReach : public InventoryGUI
    {
        static TradingForMoneyFunction ResolveTradingForMoney()
        {
            return reinterpret_cast<TradingForMoneyFunction>(
                KenshiLib::GetRealAddress(
                    &InventoryMoneyTradeReach::isTradingForMoney));
        }

    private:
        ~InventoryMoneyTradeReach();
    };

    // Whether the squad buys from and sells to whoever this window belongs to.
    // The same rule charges for a transfer, so what an offer says it costs and
    // what it costs cannot differ.
    bool InventoryWindowAsksPayment(
        ForgottenGUI* gui,
        const hand& owner,
        InventoryGUI* window)
    {
        Character* keeper =
            KenshiAgentTelemetry::PersonBehind<Character>(owner, *window);
        if (keeper == NULL)
            return false;
        for (ogre_unordered_map<hand, InventoryGUI*>::type::const_iterator it =
                 gui->inventoryWindowsOpen.begin();
             it != gui->inventoryWindowsOpen.end();
             ++it)
        {
            InventoryGUI* other = it->second;
            if (other == NULL || other == window || !other->isVisible() ||
                other->getInventory() == NULL)
                continue;
            if (KenshiAgentTelemetry::IsBoughtAndSold(
                    window,
                    keeper,
                    other,
                    KenshiAgentTelemetry::PersonBehind<Character>(
                        it->first, *other),
                    InventoryMoneyTradeReach::ResolveTradingForMoney()))
                return true;
        }
        return false;
    }

    // Whether goods that leave this window are taken from somebody. The
    // telemetry and the transfer both ask here.
    bool InventoryWindowIsTakenFrom(InventoryGUI& window, bool paid)
    {
        RootObject* owner = window.getCallbackObject();
        GameData* kind =
            owner != NULL && owner->getHandle().getBuilding() != NULL
                ? owner->getGameData()
                : NULL;
        bool isCampingGear = false;
        if (kind != NULL)
        {
            // Read in place: Kenshi's own lookup adds what it does not find.
            const std::string category("building category");
            isCampingGear =
                kind->sdata.find(category) != kind->sdata.end() &&
                kind->sdata.find(category)->second == "CAMPING";
        }
        return KenshiAgentTelemetry::IsTaking<Character>(
            window, paid, isCampingGear);
    }

    // An inventory that goods could go into, and who would be judged for it.
    struct GoodsReceiver
    {
        std::string id;
        InventoryGUI* window;
        // Whose money is spent, and whom `TradeLaw` asks about: a backpack's
        // window names its wearer in the first, and a crate's its keeper.
        Character* payer;
        Character* judged;
    };

    void FindGoodsReceivers(
        ForgottenGUI* gui,
        Character* selected,
        std::vector<GoodsReceiver>& receivers)
    {
        bool squadIsThere = false;
        for (ogre_unordered_map<hand, InventoryGUI*>::type::const_iterator it =
                 gui->inventoryWindowsOpen.begin();
             it != gui->inventoryWindowsOpen.end();
             ++it)
        {
            InventoryGUI* window = it->second;
            if (window == NULL || !window->isVisible() ||
                window->getInventory() == NULL)
                continue;
            GoodsReceiver receiver;
            receiver.id = OpenInventoryOwnerId(it->first);
            receiver.window = window;
            receiver.payer = KenshiAgentTelemetry::PersonBehind<Character>(
                it->first, *window);
            receiver.judged = window->getCallbackCharacter();
            receivers.push_back(receiver);
            squadIsThere = squadIsThere ||
                (receiver.payer != NULL && receiver.payer->isPlayerCharacter());
        }
        // Looking into a crate alone, whoever looks is who would take from it.
        if (!squadIsThere && selected != NULL && selected->isValid())
        {
            GoodsReceiver receiver;
            receiver.id = StableEntityId(selected);
            receiver.window = NULL;
            receiver.payer = selected;
            receiver.judged = selected;
            receivers.push_back(receiver);
        }
    }

    // Whom goods can go to from one window as theft, and as a sale. The same
    // questions as a transfer between the two asks, so what an offer says it
    // risks and what it risks cannot differ.
    void SortReceivers(
        InventoryGUI* source,
        Character* giver,
        const std::vector<GoodsReceiver>& receivers,
        std::vector<const GoodsReceiver*>& takers,
        std::vector<const GoodsReceiver*>& buyers)
    {
        const TradingForMoneyFunction tradingForMoney =
            InventoryMoneyTradeReach::ResolveTradingForMoney();
        for (std::size_t index = 0; index < receivers.size(); ++index)
        {
            const GoodsReceiver& receiver = receivers[index];
            if (receiver.window == source)
                continue;
            const bool paid = receiver.window != NULL &&
                KenshiAgentTelemetry::IsBoughtAndSold(
                    source, giver, receiver.window, receiver.payer,
                    tradingForMoney);
            if (InventoryWindowIsTakenFrom(*source, paid))
                takers.push_back(&receiver);
            else if (receiver.window != NULL && receiver.judged != NULL &&
                     source->getCallbackCharacter() != NULL &&
                     KenshiAgentTelemetry::IsBoughtAndSold(
                         receiver.window, receiver.payer, source, giver,
                         tradingForMoney))
                buyers.push_back(&receiver);
        }
    }

    // An open inventory window, found the way it was advertised: by walking the
    // engine's own map and comparing ids.
    //
    // The obvious implementation -- rebuild a `hand` from the id and call
    // `getInventoryWindow` -- is wrong, and was. A `hand` is not a pointer; it
    // carries `container` and `containerSerial` beside `index` and `serial`, so
    // two handles to one character compare unequal once the character's
    // container changes. `Character::getHandle()` returns a handle built from
    // where the character is *now*, while the map still holds the key it was
    // opened under. Measured live: telemetry advertised Barman and Fish as open
    // inventories on the same frames that three `transfer_item` calls were
    // refused `inventory_not_open`, because the rebuilt handles missed keys
    // sitting in the map.
    //
    // This is the same defect that broke selection when unconscious characters
    // changed platoon: identity reconstructed from an id is not identity. So
    // nothing is reconstructed here. If an engine handle is ever needed for one
    // of these windows, take `it->first` -- the key the engine itself stored --
    // rather than building a new one.
    InventoryGUI* FindOpenInventoryWindow(
        ForgottenGUI* gui,
        const std::string& ownerId,
        hand* matchedOwner = NULL)
    {
        if (gui == NULL || ownerId.empty())
            return NULL;
        for (ogre_unordered_map<hand, InventoryGUI*>::type::const_iterator it =
                 gui->inventoryWindowsOpen.begin();
             it != gui->inventoryWindowsOpen.end();
             ++it)
        {
            InventoryGUI* window = it->second;
            if (window == NULL || !window->isVisible())
                continue;
            if (window->getInventory() == NULL)
                continue;
            if (OpenInventoryOwnerId(it->first) != ownerId)
                continue;
            if (matchedOwner != NULL)
                *matchedOwner = it->first;
            return window;
        }
        return NULL;
    }

    // Every inventory Kenshi currently has open, whatever owns it.
    //
    // `context_inventory_target_id` reads `ForgottenGUI::inventoryWindowBuilding`
    // -- one of four typed slots beside Character, Trader and NPC -- so a looted
    // body's window had no exported owner at all. Measured live, the agent
    // ordered `loot_target`, Kenshi opened the window, and the agent stood there
    // waiting for a completion no field reported, because nothing told it an
    // inventory was open or what was in it.
    //
    // `inventoryWindowsOpen` is the map the engine actually keeps: owner handle
    // to window, with no opinion about what kind of thing the owner is. Reading
    // that instead means a body, a crate, a shop and a squadmate arrive through
    // one path, and the transfer built on it does not need to know which it is
    // looking at.
    //
    // Positions are exported because the inventory model resolves an item by
    // section and x/y. The slot names the item to `InventorySection::getItemAt`;
    // a cell label scraped off a MyGUI widget does not.
    void AppendOpenInventories(
        std::ostringstream& json,
        ForgottenGUI* gui,
        Character* selected)
    {
        json << "\"open_inventories\":[";
        bool complete = true;
        if (gui != NULL)
        {
            unsigned int windowCount = 0;
            bool firstWindow = true;
            std::vector<GoodsReceiver> receivers;
            FindGoodsReceivers(gui, selected, receivers);
            for (ogre_unordered_map<hand, InventoryGUI*>::type::const_iterator
                     it = gui->inventoryWindowsOpen.begin();
                 it != gui->inventoryWindowsOpen.end();
                 ++it)
            {
                InventoryGUI* window = it->second;
                if (window == NULL || !window->isVisible())
                    continue;
                if (windowCount >= MAX_OPEN_INVENTORIES)
                {
                    complete = false;
                    break;
                }
                Inventory* inventory = window->getInventory();
                if (inventory == NULL)
                    continue;
                ++windowCount;
                if (!firstWindow)
                    json << ",";
                firstWindow = false;

                const hand owner = it->first;
                Character* ownerCharacter = owner.getCharacter();
                Building* ownerBuilding = owner.getBuilding();
                Item* ownerItem = owner.getItem();
                const char* ownerKind =
                    ownerCharacter != NULL
                        ? "character"
                        : (ownerBuilding != NULL
                               ? "building"
                               : (ownerItem != NULL ? "item" : "unknown"));
                // The id a transfer will later be asked to resolve, derived by
                // the one function that resolves it.
                const std::string ownerId = OpenInventoryOwnerId(owner);
                std::string ownerName;
                if (ownerCharacter != NULL && ownerCharacter->isValid())
                {
                    ownerName = ownerCharacter->getName();
                }
                else
                {
                    RootObject* ownerObject = owner.getRootObject();
                    if (ownerObject != NULL && ownerObject->isValid())
                        ownerName = ownerObject->getName();
                }

                json << "{\"owner_id\":\"" << JsonEscape(ownerId) << "\",";
                json << "\"owner_name\":\"" << JsonEscape(ownerName) << "\",";
                json << "\"owner_kind\":\"" << ownerKind << "\",";
                // Whether this side is the player's own is the fact that
                // decides which direction a transfer even means, and it is the
                // engine's answer rather than a guess from faction or squad. A
                // backpack's window answers with whoever carries it.
                Character* const person =
                    KenshiAgentTelemetry::PersonBehind<Character>(
                        owner, *window);
                json << "\"player_owned\":"
                     << JsonBool(person != NULL && person->isPlayerCharacter())
                     << ",";
                json << "\"money\":" << inventory->getMoney() << ",";
                json << "\"total_weight\":" << inventory->getTotalWeight() << ",";
                const bool asksPayment =
                    InventoryWindowAsksPayment(gui, owner, window);
                std::vector<const GoodsReceiver*> takers;
                std::vector<const GoodsReceiver*> buyers;
                SortReceivers(window, person, receivers, takers, buyers);
                // Kenshi's own reach test between this window and the selected
                // character. Null when the engine could not be asked, which is
                // silence rather than a denial.
                bool rangeKnown = false;
                const bool withinRange =
                    InventoryWindowIsWithinTradeRange(
                        window, selected, false, rangeKnown);
                json << "\"within_trade_range\":"
                     << (rangeKnown ? JsonBool(withinRange) : "null") << ",";
                json << "\"asks_payment\":" << JsonBool(asksPayment) << ",";
                // Where goods from here would go as theft, and whether whoever
                // receives them stands close enough for that.
                json << "\"taken_into\":[";
                for (std::size_t index = 0; index < takers.size(); ++index)
                {
                    bool reachKnown = false;
                    const bool withinReach =
                        InventoryWindowIsWithinTradeRange(
                            window, takers[index]->judged, true, reachKnown);
                    json << (index == 0 ? "" : ",") << "{\"id\":\""
                         << JsonEscape(takers[index]->id)
                         << "\",\"within_reach\":"
                         << (reachKnown ? JsonBool(withinReach) : "null") << "}";
                }
                json << "],";
                // The exact model sections and items exposed by this window.
                json << "\"sections\":[";
                bool firstSection = true;
                unsigned int sectionCount = 0;
                for (unsigned int sectionIndex = 0;
                     sectionIndex < inventory->sectionsInSearchOrder.size();
                     ++sectionIndex)
                {
                    InventorySection* section =
                        inventory->sectionsInSearchOrder[sectionIndex];
                    if (section == NULL)
                        continue;
                    if (sectionCount >= MAX_INVENTORY_SECTIONS)
                    {
                        complete = false;
                        break;
                    }
                    ++sectionCount;
                    if (!firstSection)
                        json << ",";
                    firstSection = false;
                    json << "{\"name\":\"" << JsonEscape(section->name) << "\",";
                    // Worn or wielded, rather than carried. Kenshi's transfer
                    // takes a different path for an equipped item, and calling
                    // it on one crashed the game -- both characters' only items
                    // sat in `hip` and `legs`, which are equipment slots.
                    json << "\"equipped\":"
                         << JsonBool(section->isAnEquippedItemSection) << ",";
                    json << "\"width\":" << section->width << ",";
                    json << "\"height\":" << section->height << ",";
                    json << "\"items\":[";
                    const Ogre::vector<InventorySection::SectionItem>::type&
                        items = section->getItems();
                    bool firstItem = true;
                    for (unsigned int itemIndex = 0;
                         itemIndex < items.size();
                         ++itemIndex)
                    {
                        Item* item = items[itemIndex].item;
                        if (item == NULL || !item->isValid())
                            continue;
                        if (itemIndex >= MAX_INVENTORY_ITEMS_PER_SECTION)
                        {
                            complete = false;
                            break;
                        }
                        if (!firstItem)
                            json << ",";
                        firstItem = false;
                        json << "{";
                        AppendItemFacts(json, item);
                        json << "\"taking\":[";
                        for (std::size_t index = 0; index < takers.size();
                             ++index)
                        {
                            json << (index == 0 ? "" : ",");
                            KenshiAgentTelemetry::AppendTaking(
                                json, JsonEscape(takers[index]->id),
                                takers[index]->judged, *window, item);
                        }
                        json << "],\"selling\":[";
                        for (std::size_t index = 0; index < buyers.size();
                             ++index)
                        {
                            Character* buyer = buyers[index]->judged;
                            json << (index == 0 ? "" : ",");
                            KenshiAgentTelemetry::AppendSelling(
                                json, JsonEscape(buyers[index]->id), *buyer,
                                *window->getCallbackCharacter(), item,
                                RefusesAsIllegal(buyer, item));
                        }
                        json << "],\"x\":" << items[itemIndex].x << ",";
                        json << "\"y\":" << items[itemIndex].y << ",";
                        json << "\"w\":" << items[itemIndex].w << ",";
                        json << "\"h\":" << items[itemIndex].h;
                        json << "}";
                    }
                    json << "]}";
                }
                json << "]}";
            }
        }
        json << "],";
        // A bounded window is not an empty one. Every consumer of this has to
        // be able to tell "nothing is here" from "we stopped counting".
        json << "\"open_inventories_complete\":" << JsonBool(complete) << ",";
    }

    // Kenshi's own word for how a transfer went.
    //
    // Reported verbatim rather than collapsed into success or failure. The
    // engine already distinguishes "no room" from "cannot afford" from "that is
    // mine" from "a thief was spotted", and every one of those is a different
    // thing for a planner to do next. Inventing a coarser vocabulary on top of
    // a finer one is how `selection_mismatch` came to mean six conditions.
    const char* TradeResultName(InventoryGUI::TradeResult::Enum value)
    {
        switch (value)
        {
        case InventoryGUI::TradeResult::OK: return "ok";
        case InventoryGUI::TradeResult::OUT_OF_RANGE: return "out_of_range";
        case InventoryGUI::TradeResult::NO_ROOM: return "no_room";
        case InventoryGUI::TradeResult::CANT_AFFORD: return "cant_afford";
        case InventoryGUI::TradeResult::CANT_AFFORD_SHOPKEPPER:
            return "shopkeeper_cant_afford";
        case InventoryGUI::TradeResult::CANT_WEAR_ITEM: return "cant_wear_item";
        case InventoryGUI::TradeResult::INCOMPATIBLE_ITEM:
            return "incompatible_item";
        case InventoryGUI::TradeResult::LOCKED: return "locked";
        case InventoryGUI::TradeResult::THIEF_DETECTED: return "thief_detected";
        case InventoryGUI::TradeResult::SELLING_STOLEN_ITEM_DETECTED:
            return "selling_stolen_item_detected";
        case InventoryGUI::TradeResult::ERROR_ITEM_POSITION:
            return "bad_item_position";
        case InventoryGUI::TradeResult::ERROR_INVALID: return "invalid";
        case InventoryGUI::TradeResult::ERROR_THATS_MINE: return "thats_mine";
        case InventoryGUI::TradeResult::ERROR_TARGET_CONSCIOUS:
            return "target_conscious";
        case InventoryGUI::TradeResult::SMUGGLING_ONLY: return "smuggling_only";
        case InventoryGUI::TradeResult::ILLEGAL_GOODS: return "illegal_goods";
        case InventoryGUI::TradeResult::UNIFORMS: return "uniforms";
        case InventoryGUI::TradeResult::CONTAINER_NOT_EMPTY:
            return "container_not_empty";
        default: return "unknown_trade_result";
        }
    }

    // Kenshi's own name for "put these two inventories side by side".
    //
    // `showInventory(hand, ...)` opens one window: a character's personal gear,
    // which is the view a player gets for stealing. Measured live against the
    // Barman it reported his `armour` and `legs` sections -- his worn kit, not
    // shop stock -- and only ever one window, so a transfer had nothing to move
    // between.
    //
    // `showTradeWindow` takes *two* hands and a type, and the type enum is the
    // engine saying that trading and looting are one mechanism with a flag:
    // TW_MONEY_TRADING, TW_LOOTING, TW_AUTO. Every attempt here to decide from
    // the outside whether looting and buying were the same problem was
    // re-deriving a distinction Kenshi had already made and named.
    const char* TradeWindowTypeName(TradeWindowType type)
    {
        switch (type)
        {
        case TW_MONEY_TRADING: return "money_trading";
        case TW_LOOTING: return "looting";
        case TW_AUTO: return "auto";
        case TW_OFF:
        default: return "off";
        }
    }

    bool ResolveTradeWindowType(const std::string& name, TradeWindowType& type)
    {
        if (name == "money_trading") { type = TW_MONEY_TRADING; return true; }
        if (name == "looting") { type = TW_LOOTING; return true; }
        if (name == "auto") { type = TW_AUTO; return true; }
        return false;
    }


    void AppendSelectedInventoryFit(
        std::ostringstream& json,
        Item* item,
        Character* selected)
    {
        json << "\"selected_inventory_accepts_item\":";
        GameData* itemData = item->getGameData();
        if (selected != NULL && selected->isValid() && itemData != NULL)
            json << JsonBool(selected->hasRoomForItem(itemData));
        else
            json << "null";
        json << ",";
    }

    // Inventory and shop cells, named. Walking the MyGUI tree can only report
    // that *a* cell exists at some bounds, which left the agent hovering cells
    // one at a time to discover what each held - a model call per cell, while a
    // human simply sees the bread. The icons themselves know their Item, so
    // walk the inventory structure instead and say what is actually there.
    void AppendNamedItemCells(
        std::ostringstream& json,
        bool& first,
        unsigned int& appended,
        bool& complete,
        Character* selected)
    {
        if (gui == NULL)
            return;
        const MyGUI::IntSize view =
            MyGUI::RenderManager::getInstancePtr() != NULL
                ? MyGUI::RenderManager::getInstancePtr()->getViewSize()
                : MyGUI::IntSize(0, 0);
        if (view.width <= 0 || view.height <= 0)
            return;

        ogre_unordered_map<hand, InventoryGUI*>::type::const_iterator windowIt =
            gui->inventoryWindowsOpen.begin();
        for (; windowIt != gui->inventoryWindowsOpen.end(); ++windowIt)
        {
            InventoryGUI* inventory = windowIt->second;
            if (inventory == NULL || appended >= MAX_VISIBLE_UI_CONTROLS)
                continue;

            std::map<std::string, InventorySectionGUI*, std::less<std::string>,
                     Ogre::STLAllocator<std::pair<std::string const, InventorySectionGUI*>,
                                        Ogre::GeneralAllocPolicy> >::const_iterator sectionIt =
                inventory->inventorySections.begin();
            for (; sectionIt != inventory->inventorySections.end(); ++sectionIt)
            {
                InventorySectionGUI* section = sectionIt->second;
                if (section == NULL)
                    continue;
                for (size_t i = 0;
                     i < section->itemsIcons.size() && appended < MAX_VISIBLE_UI_CONTROLS;
                     ++i)
                {
                    InventoryIcon* icon = section->itemsIcons[i];
                    if (icon == NULL || icon->item == NULL || icon->image == NULL)
                        continue;
                    if (!icon->image->getInheritedVisible())
                        continue;
                    const std::string name = icon->item->getName();
                    if (name.empty())
                        continue;
                    const MyGUI::IntCoord bounds = icon->image->getAbsoluteCoord();
                    if (bounds.width <= 0 || bounds.height <= 0 ||
                        bounds.left < 0 || bounds.top < 0 ||
                        bounds.left + bounds.width > view.width ||
                        bounds.top + bounds.height > view.height)
                    {
                        continue;
                    }
                    if (!first)
                        json << ",";
                    first = false;
                    ++appended;
                    json << "{";
                    json << "\"label\":\"" << JsonEscape(name) << "\",";
                    json << "\"role\":\"item\",";
                    AppendItemFacts(json, icon->item);
                    AppendSelectedInventoryFit(json, icon->item, selected);
                    json << "\"window\":\""
                         << JsonEscape(OwningWindowCaption(icon->image)) << "\",";
                    json << "\"section\":\"" << JsonEscape(sectionIt->first) << "\",";
                    json << "\"bounds\":{";
                    json << "\"min_x\":"
                         << static_cast<double>(bounds.left) / static_cast<double>(view.width)
                         << ",";
                    json << "\"max_x\":"
                         << static_cast<double>(bounds.left + bounds.width) /
                                static_cast<double>(view.width)
                         << ",";
                    json << "\"min_y\":"
                         << static_cast<double>(bounds.top) / static_cast<double>(view.height)
                         << ",";
                    json << "\"max_y\":"
                         << static_cast<double>(bounds.top + bounds.height) /
                                static_cast<double>(view.height);
                    json << "}}";
                }
            }
        }
        if (appended >= MAX_VISIBLE_UI_CONTROLS)
            complete = false;
    }

    bool IsItemCellIcon(MyGUI::Widget* widget)
    {
        MyGUI::ImageBox* image = widget->castType<MyGUI::ImageBox>(false);
        if (image == NULL)
            return false;
        // Item icons sit inside the inventory layout and are big enough to
        // click; this filters out decorative chrome and 1px spacers.
        const MyGUI::IntCoord bounds = widget->getAbsoluteCoord();
        if (bounds.width < 8 || bounds.height < 8)
            return false;
        return widget->getParent() != NULL;
    }

    void AppendVisibleUIControlTree(
        std::ostringstream& json,
        MyGUI::Widget* widget,
        const MyGUI::IntSize& view,
        unsigned int depth,
        unsigned int& visited,
        unsigned int& appended,
        bool& first,
        UIControlPass pass,
        bool& complete)
    {
        if (widget == NULL ||
            depth > MAX_UI_WIDGET_DEPTH ||
            visited >= MAX_VISITED_UI_WIDGETS ||
            appended >= MAX_VISIBLE_UI_CONTROLS)
        {
            if (widget != NULL)
                complete = false;
            return;
        }
        ++visited;

        if (!widget->getVisible() || !widget->getInheritedVisible())
            return;

        const bool isEnabled =
            widget->getEnabled() && widget->getInheritedEnabled();
        MyGUI::TextBox* textBox = widget->castType<MyGUI::TextBox>(false);
        MyGUI::Button* button = widget->castType<MyGUI::Button>(false);
        const bool isButton =
            widget->castType<MyGUI::Button>(false) != NULL;

        std::string label;
        const char* role = NULL;
        if (pass == UI_PASS_ITEMS_ONLY)
        {
            if (isEnabled && textBox == NULL && IsItemCellIcon(widget))
            {
                std::ostringstream ordinal;
                ordinal << "item_" << g_itemCellOrdinal++;
                label = ordinal.str();
                role = "item";
            }
        }
        else if (pass == UI_PASS_BUTTONS_ONLY && isButton)
        {
            // A caption-less button - a window's close box, a checkbox, an icon
            // button - was previously invisible, because only TextBox-derived
            // widgets were emitted. Fall back to the widget's own name so it
            // can still be named and acted on. Disabled buttons in open windows
            // (such as ConfirmButton before a row checkbox is ticked) are
            // emitted with `"enabled":false` so the model sees both the control
            // and why it is not yet actionable.
            label = textBox != NULL
                ? StripColourTags(textBox->getCaption().asUTF8())
                : std::string();
            if (label.empty())
                label = widget->getName();
            role = "button";
        }
        else if (pass == UI_PASS_TEXT_ONLY && textBox != NULL && !isButton)
        {
            label = StripColourTags(textBox->getCaption().asUTF8());
            role = "text";
        }

        if (role != NULL)
        {
            const MyGUI::IntCoord bounds = widget->getAbsoluteCoord();
            if (!label.empty() &&
                bounds.width > 0 &&
                bounds.height > 0 &&
                bounds.left >= 0 &&
                bounds.top >= 0 &&
                bounds.left + bounds.width <= view.width &&
                bounds.top + bounds.height <= view.height)
            {
                const std::string section = OwningControlSection(widget);
                if (!first)
                    json << ",";
                first = false;
                ++appended;
                json << "{";
                json << "\"label\":\"" << JsonEscape(label) << "\",";
                json << "\"role\":\"" << role << "\",";
                // `label` carries whatever a human reads, which is a
                // caption for most widgets and the widget's own name for a
                // caption-less button. One field answering both "what does
                // this say" and "which control is this" cannot be joined
                // against Kenshi's own layout files, so the identity is
                // emitted separately and always.
                //
                // MyGUI prefixes every widget it instantiates from a layout
                // with a per-loadLayout instance id, so the prefix names the
                // open window instance and the suffix names the widget
                // inside its layout. That is the only window identity this
                // protocol has ever had; captions collide and are absent on
                // most controls.
                json << "\"widget_name\":\""
                     << JsonEscape(widget->getName()) << "\",";
                json << "\"widget_type\":\""
                     << JsonEscape(widget->getTypeName()) << "\",";
                json << "\"window\":\""
                     << JsonEscape(OwningWindowCaption(widget)) << "\",";
                if (!section.empty())
                {
                    json << "\"section\":\""
                         << JsonEscape(section) << "\",";
                }
                json << "\"enabled\":" << JsonBool(isEnabled) << ",";
                if (button != NULL)
                {
                    json << "\"selected\":"
                         << JsonBool(button->getStateSelected()) << ",";
                }
                json << "\"bounds\":{";
                json << "\"min_x\":"
                     << static_cast<double>(bounds.left) /
                            static_cast<double>(view.width)
                     << ",";
                json << "\"max_x\":"
                     << static_cast<double>(bounds.left + bounds.width) /
                            static_cast<double>(view.width)
                     << ",";
                json << "\"min_y\":"
                     << static_cast<double>(bounds.top) /
                            static_cast<double>(view.height)
                     << ",";
                json << "\"max_y\":"
                     << static_cast<double>(bounds.top + bounds.height) /
                            static_cast<double>(view.height);
                json << "}}";
            }
        }

        for (size_t index = 0;
             index < widget->getChildCount() &&
             visited < MAX_VISITED_UI_WIDGETS &&
             appended < MAX_VISIBLE_UI_CONTROLS;
             ++index)
        {
            AppendVisibleUIControlTree(
                json,
                widget->getChildAt(index),
                view,
                depth + 1,
                visited,
                appended,
                first,
                pass,
                complete);
        }
    }

    bool AppendVisibleUIControls(
        std::ostringstream& json,
        bool includeItemCells,
        bool& complete,
        Character* selected)
    {
        complete = true;
        MyGUI::Gui* myGui = MyGUI::Gui::getInstancePtr();
        MyGUI::RenderManager* renderManager =
            MyGUI::RenderManager::getInstancePtr();
        if (myGui == NULL || renderManager == NULL)
        {
            json << "null";
            complete = false;
            return false;
        }
        const MyGUI::IntSize view = renderManager->getViewSize();
        if (view.width <= 0 || view.height <= 0)
        {
            json << "null";
            complete = false;
            return false;
        }

        json << "[";
        bool first = true;
        unsigned int appended = 0;
        g_itemCellOrdinal = 0;
        // Item cells are emitted only while an inventory or trade window is
        // open. Everywhere else the world is full of decorative images, and
        // exporting them would spend the cap on things nothing can act on.
        const UIControlPass passes[3] = {
            UI_PASS_BUTTONS_ONLY,
            UI_PASS_ITEMS_ONLY,
            UI_PASS_TEXT_ONLY};
        // Always walk every pass; only the item pass is conditional. Sizing the
        // loop by a count instead of skipping by role previously dropped the
        // text pass entirely whenever no inventory was open, which silently
        // removed dialogue options from the export.
        for (unsigned int index = 0; index < 3; ++index)
        {
            if (passes[index] == UI_PASS_ITEMS_ONLY)
            {
                // Named cells come from the inventory structure, not the widget
                // tree, so this pass does not walk widgets at all.
                if (includeItemCells)
                    AppendNamedItemCells(
                        json,
                        first,
                        appended,
                        complete,
                        selected);
                continue;
            }
            // Each pass re-walks the tree with its own visit budget so a wide
            // text-heavy HUD cannot exhaust the walk before buttons are seen.
            unsigned int visited = 0;
            MyGUI::EnumeratorWidgetPtr roots = myGui->getEnumerator();
            while (roots.next() &&
                   visited < MAX_VISITED_UI_WIDGETS &&
                   appended < MAX_VISIBLE_UI_CONTROLS)
            {
                AppendVisibleUIControlTree(
                    json,
                    roots.current(),
                    view,
                    0,
                    visited,
                    appended,
                    first,
                    passes[index],
                    complete);
            }
            if (visited >= MAX_VISITED_UI_WIDGETS ||
                appended >= MAX_VISIBLE_UI_CONTROLS)
            {
                complete = false;
            }
        }
        json << "]";
        return true;
    }

