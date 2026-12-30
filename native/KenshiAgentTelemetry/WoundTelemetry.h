#pragma once

#include <ostream>
#include <string>

namespace KenshiAgentTelemetry
{
    // What decides whether a body part heals, gets worse, or puts its owner on
    // the ground. Read from the installed Steam 1.0.65 build; see
    // game_sources/research/wounds.
    //
    // `flesh` alone misled an agent for a whole run: somebody with 20 of 100
    // left passed out, because stun is counted against it, and two wounds nobody
    // had bandaged kept getting worse while it waited for them to heal.
    template <typename BodyPart>
    void AppendWoundFacts(std::ostream& json, BodyPart& part)
    {
        // Kenshi measures a part against this everywhere, never `_maxHealth`.
        const float most =
            part.age * part._maxHealth * part.HPMult - part.wearDamage;
        json << "\"current_hp\":" << part.flesh << ","
             << "\"max_hp\":" << most << ","
             << "\"stun_damage\":" << part.fleshStun << ","
             << "\"treated_hp\":" << part.bandaging << ","
             << "\"splinted_hp\":" << part.juryRigging << ","
             << "\"wear_damage\":" << part.wearDamage << ","
             << "\"vital\":" << (part.fatal ? "true" : "false") << ","
             << "\"robotic\":" << (part.isRobotic() ? "true" : "false") << ","
             // Such a part bandages itself while its owner is awake.
             << "\"self_healing\":" << (part.selfHealing ? "true" : "false")
             << ",";
    }

    // The clock counts game seconds and nobody wakes before it runs out. The
    // point is below zero and lower for tougher people.
    template <typename Medical>
    void AppendKnockoutFacts(std::ostream& json, Medical& medical)
    {
        json << "\"knockout_seconds\":" << medical.knockoutTimer << ","
             << "\"knockout_point\":" << medical.pointOfNoReturn() << ","
             // Set by a vital part past that point, and then any vital part
             // below zero is enough to stay down.
             << "\"held_down_by_wounds\":"
             << (medical.sub50KO ? "true" : "false") << ",";
    }
}
