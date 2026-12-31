#ifndef KENSHI_AGENT_GAMEPLAY_CAPABILITIES_GENERATED_H
#define KENSHI_AGENT_GAMEPLAY_CAPABILITIES_GENERATED_H

#include <ostream>

namespace KenshiAgentTelemetry
{
    inline void AppendGameplayCapabilities(
        std::ostream& json,
        bool includeConditional)
    {
        static const char* const always[] =
        {
            "game.pause",
            "game.speed",
            "game.money",
            "game.time",
            "game.location",
            "game.location.identity",
            "camera.position",
            "roster.basic",
            "roster.hunger",
            "roster.health",
            "roster.inventory",
            "roster.indoors",
            "roster.current_goal",
            "roster.work_channels",
            "law.standing",
            "law.ownership",
            "platoons.membership",
            "platoons.active",
            "selection.complete",
            "primary.character",
            "ui.inventory",
            "ui.dialogue",
            "ui.dialogue.target",
            "ui.dialogue.options",
            "ui.prospecting",
            "ui.tooltip",
            "ui.visible_controls",
            "ui.context_inventory_target",
            "ui.context_menu.orders",
            "nearby.characters",
            "nearby.roles",
            "nearby.orderable_tasks",
            "control.approach_vendor",
            "control.move_to_character",
            "control.select_squad_member",
            "control.add_squad_member_to_selection",
            "control.remove_squad_member_from_selection",
            "control.select_platoon",
            "control.assign_character_to_platoon",
            "control.split_character_to_new_platoon",
            "control.clear_character_jobs",
            "control.regroup_with_squad_member",
            "control.move_in_direction",
            "control.travel_to_map_destination",
            "control.exit_current_building",
            "control.go_to_place",
            "control.one_person_talks",
            "world.known_map_destinations",
            "world.places",
            "world.context_targets",
            "world.resource_operators",
            "world.context_target_screen_positions",
            "control.perform_context_action",
            "control.survey_local_resources",
            "control.produce_resource_output",
            "control.open_trade_window",
            "control.close_active_interface",
            "control.confirm_character_editor",
            "control.select_dialogue_option",
            "control.transfer_item",
            "control.shift_into_body",
            "control.perform_character_order",
            "control.perform_object_order",
            "identity.stable_handles",
        };
        static const char* const conditional[] =
        {
            "nearby.shop_owners",
        };
        json << "[";
        bool first = true;
        unsigned int index = 0;
        for (index = 0; index < sizeof(always) / sizeof(always[0]); ++index)
        {
            if (!first)
                json << ",";
            first = false;
            json << "\"" << always[index] << "\"";
        }
        if (includeConditional)
        {
            for (index = 0;
                 index < sizeof(conditional) / sizeof(conditional[0]);
                 ++index)
            {
                if (!first)
                    json << ",";
                first = false;
                json << "\"" << conditional[index] << "\"";
            }
        }
        json << "]";
    }
}

#endif
