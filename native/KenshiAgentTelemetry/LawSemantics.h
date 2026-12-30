#pragma once

#include <cstddef>
#include <ostream>
#include <string>

namespace KenshiAgentTelemetry
{
    // Whose things are whose, and what Kenshi's law makes of taking them. The
    // rules are read from the installed game; see
    // game_sources/research/crime_and_ownership.

    typedef std::string (*TextEscape)(const std::string&);

    enum Crime
    {
        NO_CRIME = 0,
        STEALING = 3,
        LOOTING = 10,
        LAST_CRIME = 16
    };

    // Values of Kenshi's own enums that these rules turn on.
    const int NO_OWNER_TYPE = 11;
    const int OUTLAW_FACTION_TYPE = 8;
    const int IN_A_CELL = 2;
    const int NEVER_ENSLAVED = 0;

    // Kenshi writes "never" as a very large number of hours.
    const double ENDLESS_HOURS = 99999.0;

    // Kenshi's CrimeEnum, in its order.
    inline const char* CrimeName(int crime)
    {
        static const char* const NAMES[LAST_CRIME + 1] =
        {
            "none", "enslaving", "lockpicking", "stealing", "murder",
            "assault", "assault_vip", "slave_freeing", "smuggling",
            "terrorism", "looting", "trespassing", "escaping_prison",
            "fencing", "farm_eating", "kidnapping", "uniform_theft"
        };
        return crime >= NO_CRIME && crime <= LAST_CRIME
            ? NAMES[crime]
            : "unknown";
    }

    inline const char* TrueOrFalse(bool value)
    {
        return value ? "true" : "false";
    }

    inline void AppendText(
        std::ostream& json,
        TextEscape escape,
        const std::string& text)
    {
        json << "\"" << escape(text) << "\"";
    }

    // The name of a person, thing or faction, or null when there is none.
    template <class NamedT>
    void AppendNameOrNull(std::ostream& json, TextEscape escape, NamedT* named)
    {
        if (named == NULL)
            json << "null";
        else
            AppendText(json, escape, named->getName());
    }

    // Hours still to go of a span that began at `began`, or null when it does
    // not end.
    template <class TimeT>
    void AppendHoursLeft(std::ostream& json, double lasts, const TimeT& began)
    {
        if (lasts > ENDLESS_HOURS)
        {
            json << "null";
            return;
        }
        const double left = lasts - began.getHoursPassed();
        json << (left > 0.0 ? left : 0.0);
    }

    // Nature and abandoned things belong to factions that are not real ones.
    template <class FactionT>
    bool IsSomebody(FactionT* faction)
    {
        return faction != NULL && !faction->notARealFaction;
    }

    // Whether the law protects this owner from this person.
    // `BountyManager::setCrime` asks the same before it records a crime: no law
    // protects outlaws, and nobody wrongs their own side, or the side whose
    // uniform they pass in.
    template <class CharacterT, class FactionT>
    bool IsProtectedFrom(FactionT* owner, CharacterT& doer)
    {
        if (!IsSomebody(owner) ||
            static_cast<int>(owner->fundamentalNPCType) ==
                OUTLAW_FACTION_TYPE ||
            owner == doer.getFaction() || doer.isLawEnforcement())
        {
            return false;
        }
        return static_cast<int>(doer.isSlave()) != NEVER_ENSLAVED ||
            owner != doer.getStateBroadcast()->getApparentFaction();
    }

    // `setCrime` records nothing while the doer sits in a cell. That passes, so
    // it is no reason to tell a prisoner that nobody there is protected: seen
    // live, a squad jailed by the Shek Kingdom read that it had no law.
    template <class CharacterT, class FactionT>
    bool IsCrimeNow(FactionT* owner, CharacterT& doer)
    {
        return static_cast<int>(doer.inSomething) != IN_A_CELL &&
            IsProtectedFrom(owner, doer);
    }

    // Whose a thing is, as somebody looking at it would need to know.
    struct Ownership
    {
        Ownership() : somebodys(false), players(false), isProtected(false) {}

        template <class CharacterT, class FactionT>
        Ownership(FactionT* owner, CharacterT& onlooker)
            : somebodys(IsSomebody(owner)), players(false), isProtected(false)
        {
            if (!somebodys)
                return;
            faction = owner->getName();
            players = owner->isPlayer != NULL;
            isProtected = IsProtectedFrom(owner, onlooker);
        }

        bool somebodys;
        std::string faction;
        bool players;
        bool isProtected;
    };

    // Writes `"owner":{...}`, or `"owner":null` for what is nobody's.
    inline void AppendOwner(
        std::ostream& json,
        TextEscape escape,
        const Ownership& owner)
    {
        json << "\"owner\":";
        if (!owner.somebodys)
        {
            json << "null";
            return;
        }
        json << "{\"faction\":";
        AppendText(json, escape, owner.faction);
        json << ",\"player_owned\":" << TrueOrFalse(owner.players)
             << ",\"protected_by_law\":" << TrueOrFalse(owner.isProtected)
             << "}";
    }

    // Whether an item counts as stolen where it is now, and from whom. Kenshi
    // forgives goods taken from outlaws, and goods back among their owners.
    struct Theft
    {
        template <class ItemT>
        explicit Theft(ItemT& item) : stolen(item.isStolen(true))
        {
            if (!stolen || item.getProperOwner().getRootObjectBase() == NULL)
                return;
            victim = item.getProperOwner().getRootObjectBase()->getName();
            if (item.getProperOwner().getRootObjectBase()->getFaction() != NULL)
            {
                faction = item.getProperOwner()
                    .getRootObjectBase()->getFaction()->getName();
            }
        }

        bool operator==(const Theft& other) const
        {
            return stolen == other.stolen && victim == other.victim &&
                faction == other.faction;
        }

        bool stolen;
        std::string victim;
        std::string faction;
    };

    // Writes `"stolen":...,"stolen_from":...,"stolen_from_faction":...,`. The
    // names are empty when the owner is gone, though the item stays stolen.
    inline void AppendTheft(
        std::ostream& json,
        TextEscape escape,
        const Theft& theft)
    {
        json << "\"stolen\":" << TrueOrFalse(theft.stolen)
             << ",\"stolen_from\":";
        AppendText(json, escape, theft.victim);
        json << ",\"stolen_from_faction\":";
        AppendText(json, escape, theft.faction);
        json << ",";
    }

    // Whether goods leaving this window are taken rather than given or sold.
    //
    // `InventoryGUI::isStealing` decides the same, but answers no for a shop's
    // own crate while a trade with its keeper is open beside it: the
    // customer's window keeps the mark of that trade. So payment is asked
    // about separately, as it is for the price.
    template <class CharacterT, class WindowT>
    bool IsTaking(WindowT& source, bool paid, bool isCampingGear)
    {
        if (paid || isCampingGear || source.getCallbackObject() == NULL)
            return false;
        // Whatever an animal without a backpack carries is anybody's.
        CharacterT* holder = source.getCallbackCharacter();
        if (holder != NULL && holder->isAnimal() != NULL &&
            holder->hasABackpackOn() == NULL)
        {
            return false;
        }
        return IsSomebody(source.getCallbackObject()->getFaction()) &&
            source.getCallbackObject()->getFaction()->isPlayer == NULL;
    }

    // Who is wronged when goods are taken from this window: the person
    // themselves, or for a crate whoever leads the household it stands in.
    // Nobody, for a crate that nobody lives by.
    template <class CharacterT, class WindowT>
    CharacterT* WhoIsRobbed(WindowT& source)
    {
        CharacterT* victim = source.getCallbackCharacter();
        return victim == NULL || victim->isPlayerCharacter() ? NULL : victim;
    }

    template <class CharacterT, class WindowT, class ItemT>
    Crime CrimeOfTaking(
        CharacterT& taker,
        CharacterT& victim,
        WindowT& source,
        ItemT* item)
    {
        if (!victim.isUnconcious())
            return STEALING;
        return taker.isItOkForMeToLoot(source.getCallbackObject(), item)
            ? NO_CRIME
            : LOOTING;
    }

    // Kenshi's own chances, held to 0 to 1: it reckons some above certainty.
    // Anything that is not a number counts as no chance.
    inline float Chance(float reckoned)
    {
        return reckoned > 0.0f ? (reckoned > 1.0f ? 1.0f : reckoned) : 0.0f;
    }

    // What it would be to take this item into that inventory, and the chance
    // that nobody notices. Kenshi judges whoever receives the goods, so the
    // same item can be a crime for one of the squad and a safe bet for another.
    // Nobody is judged for a container that nobody lives by.
    //
    // Reading the chance rolls nothing; that happens when the item is taken.
    template <class CharacterT, class WindowT, class ItemT>
    void AppendTaking(
        std::ostream& json,
        const std::string& intoId,
        CharacterT* receiver,
        WindowT& source,
        ItemT* item)
    {
        Crime crime = NO_CRIME;
        float unnoticed = 1.0f;
        CharacterT* victim = WhoIsRobbed<CharacterT>(source);
        if (victim != NULL && receiver != NULL)
        {
            if (IsCrimeNow(victim->getFaction(), *receiver))
                crime = CrimeOfTaking(*receiver, *victim, source, item);
            CharacterT* whoNotices = NULL;
            unnoticed = receiver->getStealingSuccessChance(
                source.getCallbackObject(), item, &whoNotices);
        }
        json << "{\"into_id\":\"" << intoId << "\",\"crime\":";
        if (crime == NO_CRIME)
            json << "null";
        else
            json << "\"" << CrimeName(crime) << "\"";
        json << ",\"unnoticed_chance\":" << Chance(unnoticed) << "}";
    }

    // What selling this item to this keeper risks. For one who deals in stolen
    // goods the chance itself is 1.
    template <class CharacterT, class ItemT>
    void AppendSelling(
        std::ostream& json,
        const std::string& intoId,
        CharacterT& keeper,
        CharacterT& seller,
        ItemT* item,
        bool refusedAsIllegal)
    {
        json << "{\"into_id\":\"" << intoId << "\",\"unnoticed_chance\":"
             << Chance(keeper.getFencingSuccessChance(item, &seller))
             << ",\"refused_as_illegal\":" << TrueOrFalse(refusedAsIllegal)
             << "}";
    }

    // Kenshi's own checks on goods that change hands between two windows, in
    // the order `InventoryGUI::RClickAutoTrade` makes them.
    //
    // That function cannot be called safely, so goods are moved through the
    // inventory model, and the model asks nobody anything. Without this,
    // anything could be taken from anybody and nobody would ever notice.
    template <class CharacterT, class WindowT, class HandT, class CrimeT>
    class TradeLaw
    {
    public:
        typedef HandT Owner;

        TradeLaw(
            WindowT& source,
            WindowT& destination,
            bool buying,
            bool selling,
            bool taking)
            : m_source(source), m_destination(destination),
              m_buying(buying), m_selling(selling), m_taking(taking)
        {
        }

        // Why this item stays where it is, or NULL when it goes ahead. Being
        // noticed is already settled by then: the crime is on record and the
        // owner has spoken up.
        template <class ItemT>
        const char* Stops(ItemT* item)
        {
            // What a keeper wears is not for sale.
            if (m_buying && item->isEquipped)
                return "thats_mine";
            CharacterT* receiver = m_destination.getCallbackCharacter();
            if (receiver == NULL)
                return NULL;
            if (m_taking)
                return IsNoticedTaking(*receiver, item) ? "thief_detected" : NULL;
            CharacterT* giver = m_source.getCallbackCharacter();
            if (!m_selling || giver == NULL)
                return NULL;
            if (receiver->stolenGoodsDetectionCheck(item, giver))
                return "selling_stolen_item_detected";
            return receiver->smugglingTradeCheck(item, giver).toInt() == 0
                ? "illegal_goods"
                : NULL;
        }

        // Taken goods remember whom they were taken from, unless they already
        // remember somebody. They forget it once they are handed back to that
        // person or their side.
        template <class ItemT>
        void ChangeOwner(ItemT* item)
        {
            if (m_taking)
            {
                item->notifyTheftFrom(m_source.getInventory()->getOwner());
                return;
            }
            const HandT owner = item->getProperOwner();
            if (m_buying || m_selling ||
                static_cast<int>(owner.type) == NO_OWNER_TYPE)
            {
                return;
            }
            const HandT receiver =
                ItemT::findProperOwner(m_destination.getInventory()->getOwner());
            if (owner == receiver ||
                (owner.getRootObjectBase() != NULL &&
                 receiver.getRootObjectBase() != NULL &&
                 owner.getRootObjectBase()->getFaction() ==
                     receiver.getRootObjectBase()->getFaction()))
            {
                item->setProperOwner(HandT());
            }
        }

    private:
        TradeLaw& operator=(const TradeLaw&);

        template <class ItemT>
        bool IsNoticedTaking(CharacterT& taker, ItemT* item)
        {
            CharacterT* victim = WhoIsRobbed<CharacterT>(m_source);
            if (victim == NULL)
                return false;
            const Crime crime = CrimeOfTaking(taker, *victim, m_source, item);
            if (crime != NO_CRIME)
            {
                taker.crimes.setCrime(
                    static_cast<CrimeT>(crime),
                    victim->getFaction(),
                    victim->getHandle());
            }
            return taker.ImStealingDoYouNotice(
                m_source.getCallbackObject(), item);
        }

        WindowT& m_source;
        WindowT& m_destination;
        const bool m_buying;
        const bool m_selling;
        const bool m_taking;
    };

    // Kenshi closes every inventory after these.
    inline bool EndsTheTrade(const std::string& result)
    {
        return result == "thief_detected" ||
            result == "selling_stolen_item_detected" ||
            result == "illegal_goods";
    }

    inline void AppendCrimes(std::ostream& json, unsigned int crimes)
    {
        json << "[";
        bool first = true;
        for (int crime = NO_CRIME + 1; crime <= LAST_CRIME; ++crime)
        {
            if ((crimes & (1u << crime)) == 0)
                continue;
            json << (first ? "\"" : ",\"") << CrimeName(crime) << "\"";
            first = false;
        }
        json << "]";
    }

    // What somebody is wanted for, by whom, and for how much longer.
    //
    // The map is walked in place. Kenshi's own `getPercievedBounty` can add an
    // entry to it, and looking must not change anything.
    template <class BountiesT>
    void AppendBounties(
        std::ostream& json,
        TextEscape escape,
        const BountiesT& bounties,
        float (*hoursUntilForgiven)(int))
    {
        json << "[";
        bool first = true;
        for (typename BountiesT::const_iterator it = bounties.begin();
             it != bounties.end();
             ++it)
        {
            if (it->first == NULL || it->second.amount <= 0)
                continue;
            if (!first)
                json << ",";
            first = false;
            json << "{\"faction\":";
            AppendNameOrNull(json, escape, it->first);
            json << ",\"amount\":" << it->second.amount << ",\"crimes\":";
            AppendCrimes(json, it->second.crimes);
            json << ",\"hours_left\":";
            AppendHoursLeft(
                json,
                hoursUntilForgiven(it->second.amount),
                it->second.bountyAssignmentStartedTime);
            json << ",\"claimed_before\":"
                 << TrueOrFalse(it->second.bountyHasBeenClaimedOnce) << "}";
        }
        json << "]";
    }

    // Writes `"law":{...}`: how one person stands with everybody's law.
    template <class CharacterT>
    void AppendLaw(
        std::ostream& json,
        TextEscape escape,
        CharacterT& person,
        float (*hoursUntilForgiven)(int))
    {
        json << "\"law\":{\"bounties\":";
        AppendBounties(
            json, escape, person.crimes.bounties, hoursUntilForgiven);

        // A crime lasts a few seconds after the deed. Whoever notices in that
        // time can put a bounty on it.
        json << ",\"crime\":";
        if (static_cast<int>(person.crimes.committingCrime) == NO_CRIME)
            json << "null";
        else
        {
            json << "{\"what\":\""
                 << CrimeName(static_cast<int>(person.crimes.committingCrime))
                 << "\",\"against_faction\":";
            AppendNameOrNull(json, escape, person.crimes.crimeAgainstFaction);
            json << ",\"against\":";
            AppendNameOrNull(
                json, escape, person.crimes.crimeAgainst.getRootObjectBase());
            json << ",\"seconds_left\":" << person.crimes.crimeExpiry << "}";
        }

        // Cages hold slaves and captives too, for whom no sentence runs.
        json << ",\"jail\":";
        if (static_cast<int>(person.inSomething) != IN_A_CELL)
            json << "null";
        else
        {
            const bool free = person.isPrisonerFreeToGo();
            json << "{\"faction\":";
            if (person.inWhat.getRootObjectBase() == NULL)
                json << "null";
            else
                AppendNameOrNull(
                    json,
                    escape,
                    person.inWhat.getRootObjectBase()->getFaction());
            json << ",\"hours_left\":";
            // Without a sentence there are no hours to count, also for somebody
            // whom Kenshi would let go.
            if (person.crimes.prisonSentenceBeganTime.isUnset())
                json << "null";
            else if (free)
                json << 0;
            else
                AppendHoursLeft(
                    json,
                    person.crimes.prisonSentenceToServe,
                    person.crimes.prisonSentenceBeganTime);
            json << ",\"free_to_go\":" << TrueOrFalse(free) << "}";
        }

        static const char* const SLAVE_STATES[] =
            { "none", "slave", "escaping", "former" };
        const int slavery = static_cast<int>(person.isSlave());
        json << ",\"slavery\":";
        if (slavery <= NEVER_ENSLAVED || slavery > 3)
            json << "null";
        else
        {
            json << "{\"state\":\"" << SLAVE_STATES[slavery]
                 << "\",\"faction\":";
            AppendNameOrNull(
                json, escape, person.getStateBroadcast()->isSlaveOf);
            json << ",\"owner\":";
            AppendNameOrNull(
                json, escape, person.slaveOwner.getRootObjectBase());
            json << "}";
        }
        json << ",\"escaped_prisoner\":"
             << TrueOrFalse(person.getStateBroadcast()->isEscapedPrisoner)
             << "}";
    }
}
