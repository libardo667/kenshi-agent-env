#pragma once

#include <string>
#include <vector>

namespace KenshiAgentTelemetry
{
    // Somebody who would not take an order, and what they said about it.
    struct NativeOrderRefusal
    {
        std::string characterId;
        std::string characterName;
        // Kenshi's own words in the player's language. Empty when it gave none.
        std::string line;
    };

    // Collects who refuses while the mod gives one order.
    //
    // Kenshi's right-click menu lists splinting for somebody without a splint
    // kit. It then checks each person when the order is given, floats "I don't
    // have a splint kit." over whoever cannot, and leaves them at what they were
    // doing. The mod called that `issued`, watched for ten seconds, and reported
    // `movement_stalled`.
    //
    // Kenshi checks the same person twice for one order, so each is kept once.
    class NativeOrderRefusals
    {
    public:
        NativeOrderRefusals() : listening(false), checking(false) {}

        void Begin()
        {
            refusals.clear();
            listening = true;
            checking = false;
        }

        // An answer keeps its own copy, so nothing here outlives the order.
        void End()
        {
            refusals.clear();
            listening = false;
            checking = false;
        }

        bool Listening() const { return listening; }

        void CheckStarted()
        {
            checking = listening;
            line.clear();
        }

        // Only what is said during the check is about the order.
        void Said(const std::string& words)
        {
            if (checking)
                line = words;
        }

        void CheckFinished(
            const std::string& characterId,
            const std::string& characterName,
            bool refused)
        {
            const bool heard = checking;
            checking = false;
            if (!heard || !refused || Refused(characterId))
                return;
            NativeOrderRefusal refusal;
            refusal.characterId = characterId;
            refusal.characterName = characterName;
            refusal.line = line;
            refusals.push_back(refusal);
        }

        bool Refused(const std::string& characterId) const
        {
            return Refused(refusals, characterId);
        }

        static bool Refused(
            const std::vector<NativeOrderRefusal>& refusals,
            const std::string& characterId)
        {
            for (size_t index = 0; index < refusals.size(); ++index)
            {
                if (refusals[index].characterId == characterId)
                    return true;
            }
            return false;
        }

        bool EveryoneRefused(const std::vector<std::string>& characterIds) const
        {
            for (size_t index = 0; index < characterIds.size(); ++index)
            {
                if (!Refused(characterIds[index]))
                    return false;
            }
            return !characterIds.empty();
        }

        const std::vector<NativeOrderRefusal>& All() const { return refusals; }

    private:
        bool listening;
        bool checking;
        std::string line;
        std::vector<NativeOrderRefusal> refusals;
    };
}
