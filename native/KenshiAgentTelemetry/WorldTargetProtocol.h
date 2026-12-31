#ifndef KENSHI_AGENT_WORLD_TARGET_PROTOCOL_H
#define KENSHI_AGENT_WORLD_TARGET_PROTOCOL_H

#include <ostream>
#include <string>
#include <vector>

#include "LawSemantics.h"

namespace KenshiAgentTelemetry
{
    // How Kenshi was asked. Provenance remains explicit so a future reader
    // cannot silently introduce another proxy for "what applies here".
    //
    //   menu - Kenshi's own context-menu builder produced this order for this
    //          target. Not a proxy for the answer, the answer: it is exactly
    //          what a player sees when they right-click.
    namespace AdvertisedTaskSource
    {
        extern const char* const MENU;
    }

    // One task Kenshi says the current selection may issue to one exact target.
    // Discovered by asking the game, never by a literal in this plug-in.
    //
    // There is deliberately no constructor that omits the source: an answer
    // whose origin has been forgotten is the failure this field exists to
    // prevent, so it must not be expressible.
    struct AdvertisedTask
    {
        AdvertisedTask();
        AdvertisedTask(
            int taskValue,
            const std::string& taskName,
            const std::string& taskSource);

        int value;
        std::string name;
        std::string source;
    };

    // Deduplicate the context menu by task value while preserving its order.
    void MergeAdvertisedTask(
        std::vector<AdvertisedTask>& tasks,
        const AdvertisedTask& task);

    // Probing every target every snapshot is unnecessary: the frontier only
    // needs each (kind, task) pair once, and the agent can only act on what is
    // near it. Nearest targets are probed; the rest report that they were not,
    // so an empty list never reads as "this target affords nothing".
    bool IsWithinTargetProbeBudget(
        unsigned int probedCount,
        unsigned int probeBudget);

    struct NaturalResourceAssessment
    {
        NaturalResourceAssessment();

        bool structurallyRecognized;
    };

    // Kenshi's own verdict on one machine, copied from
    // `ProductionBuilding::productionState`. An ore deposit, a furnace, a
    // well, a farm and a workbench all answer this the same way.
    enum MachineProductionState
    {
        MACHINE_PRODUCTION_UNKNOWN,
        MACHINE_PRODUCTION_STARVED,
        MACHINE_PRODUCTION_FULL,
        MACHINE_PRODUCTION_NORMAL,
        MACHINE_PRODUCTION_IMPOSSIBLE
    };

    const char* MachineProductionStateName(MachineProductionState state);

    // What a player reads off a machine's own panel before sending anyone.
    struct MachineSnapshot
    {
        MachineSnapshot();

        // False for anything that is not a usable machine. Nothing below
        // means anything then, and nothing is serialized.
        bool present;
        std::string function;
        bool needsOperating;
        bool needsWorkNow;
        int operatorCapacity;
        std::vector<std::string> currentOperatorIds;
        bool currentOperatorsComplete;
        double powerWanted;
        bool powerOn;
        bool hasPower;

        // False when the machine makes nothing, such as a bed or a turret.
        bool produces;
        MachineProductionState productionState;
        std::string outputItem;
        int outputQuantity;
        // Below zero when Kenshi states no capacity for it.
        int outputCapacity;
        bool outputFull;
        bool outputEmpty;
        // Kenshi's answer to whether some input it needs has run out.
        bool inputsEmpty;

        struct Input
        {
            Input();

            std::string item;
            double amount;
            int capacity;
        };

        std::vector<Input> inputs;
    };

    // Why somebody who reached this machine has nothing to do there, or an
    // empty string when the machine is not the explanation.
    //
    // Only an order to work the machine can end for one of these reasons.
    // Emptying a full deposit is the cure for `machine_output_full`, so an
    // order to do that which failed must never be answered with it.
    const char* MachineIdleReason(
        bool orderedToWorkIt,
        const MachineSnapshot& machine,
        const std::vector<std::string>& orderedCharacterIds);

    // How the people who were sent somewhere stand once nobody gets any
    // further. Kenshi keeps an order that it can give nobody anything to do for,
    // and they stand waiting, however far away they are, until it can.
    struct StoppedPeople
    {
        StoppedPeople();

        // Somebody got to where they were sent.
        bool someoneArrived;
        // Somebody holds the order and has nothing to do for it now.
        bool someoneWaits;
        // Nobody has anything to do.
        bool everybodyIdle;
        // Nobody holds an order either.
        bool nobodyHoldsAnOrder;
    };

    // Why an order ended without getting anywhere. `machineReason` is what
    // `MachineIdleReason` said. It counts only for people who got there or who
    // are waiting: somebody stuck on the way to a full machine is stuck.
    const char* StoppedOrderReason(
        const char* machineReason,
        const StoppedPeople& people);

    // Writes `"machine":{...}`, or `"machine":null` when there is none.
    void AppendMachine(std::ostream& json, const MachineSnapshot& machine);

    struct NaturalResourceTargetSnapshot
    {
        NaturalResourceTargetSnapshot();

        std::string id;
        std::string name;
        double positionX;
        double positionY;
        double positionZ;
        double distance;
        double miningResourceLevel;
        bool hasScreenPosition;
        double screenX;
        double screenY;
        bool advertisedTasksProbed;
        std::vector<AdvertisedTask> advertisedTasks;
        bool operatorCapacityKnown;
        int operatorCapacity;
        bool currentOperatorsComplete;
        std::vector<std::string> currentOperatorIds;
        bool outputInventoryComplete;

        struct OutputItem
        {
            OutputItem();

            std::string name;
            int quantity;
            int itemType;
        };

        std::vector<OutputItem> outputInventory;
        MachineSnapshot machine;
        Ownership owner;
    };

    // Serialize the discovered vocabulary for one target, including whether it
    // was probed at all.
    void AppendAdvertisedTasks(
        std::ostream& json,
        bool probed,
        const std::vector<AdvertisedTask>& tasks);

    NaturalResourceAssessment AssessNaturalResource(
        bool candidateValid,
        bool isMine,
        bool isNaturalMine,
        bool defaultTaskOperatesMachinery);

    std::vector<NaturalResourceTargetSnapshot>
        SelectNearestNaturalResourceTargets(
            const std::vector<NaturalResourceTargetSnapshot>& candidates,
            unsigned int maximumResults);

    bool IsWorldTargetScanAtCapacity(
        unsigned int resultCount,
        unsigned int maximumResults);

    std::string SerializeNaturalResourceTarget(
        const NaturalResourceTargetSnapshot& target);
}

#endif
