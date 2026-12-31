#pragma once

#include <vector>

namespace KenshiAgentTelemetry
{
    struct NativeMovementPosition
    {
        NativeMovementPosition()
            : x(0.0f), z(0.0f), walking(true), sameSideOfWall(true) {}

        float x;
        float z;
        // Whether Kenshi still has them walking. Unknown counts as walking.
        bool walking;
        // Whether they are in the same building as the person they were sent
        // to, or both are outdoors.
        bool sameSideOfWall;
    };

    struct NativeTrailingCameraPose
    {
        float w;
        float x;
        float y;
        float z;
        float facingX;
        float facingY;
        float facingZ;
        float zoom;
    };

    bool TryComputeTrailingCameraPose(
        float originX,
        float originZ,
        float destinationX,
        float destinationZ,
        float motionX,
        float motionZ,
        float currentZoom,
        NativeTrailingCameraPose& pose);

    const float WALK_DESTINATION_TOLERANCE = 12.0f;
    // A person cannot always be stood next to. Kenshi walks somebody up to the
    // near side of a shop counter and ends the order there: 19 units from the
    // Hub's barman, measured on 2026-12-29.
    const float WALK_TO_PERSON_REACH = 24.0f;
    const float NATIVE_MOVEMENT_PROGRESS_DISTANCE = 1.0f;
    const float NATIVE_EXIT_DESTINATION_TOLERANCE = 3.0f;
    const unsigned long NATIVE_MOVEMENT_STALL_LIMIT_MS = 10000UL;
    const unsigned long NATIVE_OUTDOOR_CONFIRMATION_MS = 500UL;
    const unsigned long NATIVE_GROUP_SETTLE_MS = 2000UL;

    struct NativeMovementStallWindow
    {
        bool observing;
        unsigned long lastProgressAtMs;
        float lastProgressX;
        float lastProgressZ;
        // Since when a group has stood still around its destination.
        bool gathered;
        unsigned long gatheredAtMs;
    };

    struct NativeOutdoorConfirmationWindow
    {
        bool observingOutside;
        unsigned long startedAtMs;
    };

    void ResetNativeMovementStallWindow(NativeMovementStallWindow& window);

    // A continuous unpaused interval with less than one world unit of progress
    // is a terminal pathing stall. Paused stop-motion gaps reset the interval
    // rather than counting human/controller thinking time as a movement fault.
    bool ObserveNativeMovementStall(
        NativeMovementStallWindow& window,
        bool worldPaused,
        float currentX,
        float currentZ,
        unsigned long nowMs);

    void ResetNativeOutdoorConfirmationWindow(
        NativeOutdoorConfirmationWindow& window);

    // A hand can remain valid after its building no longer resolves. Indoor
    // membership and exit authority must use this same fail-closed predicate.
    bool HasResolvedIndoorBuilding(
        bool handleValid,
        bool buildingExists,
        bool buildingValid);

    // Building handles can change while traversing nested interior/door
    // objects. Completion requires remaining outside every building for one
    // telemetry interval, not merely observing a different valid handle.
    bool ObserveNativeOutdoorConfirmation(
        NativeOutdoorConfirmationWindow& window,
        bool indoors,
        unsigned long nowMs);

    // Kenshi can retain an indoor building handle after the character has
    // visibly crossed an open doorway. The native-resolved outside point is a
    // second authoritative terminal: it must be reached tightly, and the
    // character must have made real progress from the indoor origin.
    bool HasReachedResolvedExitDestination(
        float originX,
        float originZ,
        float destinationX,
        float destinationZ,
        float currentX,
        float currentZ);

    // A bare directional destination is reached either inside the ordinary
    // walk tolerance or after the character crosses the destination plane
    // along the requested vector. The latter recognizes a legitimate navmesh
    // detour/overshoot without treating sideways or short blocked movement as
    // completion.
    bool HasReachedFixedDirectionDestination(
        float originX,
        float originZ,
        float destinationX,
        float destinationZ,
        float currentX,
        float currentZ);

    // A group walk owns every selected member. It reaches one shared
    // destination when every member is inside the ordinary walk radius; the
    // farthest member also owns stall progress so the leader cannot mask a
    // stuck party. Unlike single-character directional completion, a member
    // far beyond the destination plane is not an arrival.
    bool HasGroupReachedDestination(
        const std::vector<NativeMovementPosition>& positions,
        float destinationX,
        float destinationZ,
        float& farthestX,
        float& farthestZ);

    // People sent to one point stand beside each other, not on it. Measured in
    // The Hub on 2026-12-29: three of them stopped 2, 7 and 14 units from where
    // they were sent, and the last was called stalled. So a group has also
    // arrived once somebody is there and everybody has stood still, within the
    // space the group needs, for a moment. Standing still alone is not enough:
    // so do people who have not set off yet, or are held up for a step.
    //
    // `reach` is how near the first of them has to get. More than the ordinary
    // walk radius is room for a counter, never for a wall.
    bool ObserveNativeGroupArrival(
        NativeMovementStallWindow& window,
        const std::vector<NativeMovementPosition>& positions,
        float destinationX,
        float destinationZ,
        float reach,
        unsigned long nowMs,
        float& farthestX,
        float& farthestZ);

    // Who of a group has got there. Nobody has until one of them is within
    // `reach`; from then on whoever is within the space the group needs has too.
    std::vector<bool> WhoGotThere(
        const std::vector<NativeMovementPosition>& positions,
        float destinationX,
        float destinationZ,
        float reach);

    // Where each of a party has been sent on from, during one walk.
    typedef std::vector<std::vector<NativeMovementPosition> >
        NativeWalkOnRecord;

    // Whether to send somebody on who stopped short, and notes where they
    // stopped if so. Never twice from one place: whoever comes to a stop there
    // again has met something that walking on does not get past.
    bool TakeWalkOnFrom(
        NativeWalkOnRecord& record,
        unsigned int member,
        const NativeMovementPosition& position);

    // Sends on whoever Kenshi let stop before they got there. It sometimes
    // drops an order to walk partway: on 2026-12-31 three people on their way
    // to a shop all stood still halfway with no order left, seconds after they
    // set off, though the same walk worked seven times out of seven by hand. A
    // player would click again.
    template <class PartyT>
    void SendOnWhoStoppedShort(
        PartyT& party,
        NativeWalkOnRecord& record,
        const std::vector<NativeMovementPosition>& positions,
        const std::vector<bool>& gotThere)
    {
        for (unsigned int index = 0; index < positions.size(); ++index)
        {
            if (!positions[index].walking &&
                !gotThere[index] &&
                party.IsFreeToWalk(index) &&
                TakeWalkOnFrom(record, index, positions[index]))
            {
                party.SendOn(index);
            }
        }
    }

    // Gives a party an order about somebody, and has whoever is not in that
    // person's building yet walk in through its door first. Both steps go into
    // Kenshi's own queue of orders for that one person, so nobody already
    // inside is called back, and nobody waits for anybody else.
    template <class PartyT>
    void OrderPartyThroughDoor(PartyT& party)
    {
        party.OrderEveryone();
        for (unsigned int index = 0; index < party.Size(); ++index)
        {
            if (!party.IsInside(index) && party.TookOrder(index))
                party.WalkInThenOrder(index);
        }
    }

    // Has one of a party talk, and the others only come along. Kenshi gives
    // everybody selected the order to talk, and they take turns: on 2026-12-31
    // the third of three opened a new conversation with a barman and so shut the
    // trade window that the second had just got from him.
    //
    // Called on every frame after the order. True once there is nothing left to
    // look after.
    template <class PartyT>
    bool LetOnePersonTalk(PartyT& party)
    {
        bool anybodyWaits = false;
        bool anybodyTalks = false;
        for (unsigned int index = 0; index < party.Size(); ++index)
        {
            anybodyWaits = anybodyWaits || party.WantsToTalk(index);
            anybodyTalks = anybodyTalks || party.IsTalking(index);
        }
        if (!anybodyWaits)
            return true;
        // Somebody who was not sent along with them may be talking instead.
        if (!party.IsTalkOpen() || !anybodyTalks)
            return false;
        for (unsigned int index = 0; index < party.Size(); ++index)
        {
            if (party.WantsToTalk(index) && !party.IsTalking(index))
                party.ComeAlong(index);
        }
        return true;
    }

    // People who were sent to talk to somebody together.
    template <class HandleT>
    struct SentToTalk
    {
        std::vector<HandleT> people;
        HandleT target;
    };

    // Several parties can be on their way at once. Whoever takes an order of
    // their own leaves the one they were in; the rest of it stays together.
    // Whoever refuses goes on with what they were doing, so they stay in theirs.
    template <class HandleT, class SameT, class RefusedT>
    void RememberOrderToPerson(
        std::vector<SentToTalk<HandleT> >& parties,
        const std::vector<HandleT>& ordered,
        const HandleT& target,
        bool isTalk,
        SameT isSame,
        RefusedT hasRefused)
    {
        std::vector<HandleT> people;
        for (size_t person = 0; person < ordered.size(); ++person)
        {
            if (!hasRefused(ordered[person]))
                people.push_back(ordered[person]);
        }
        for (size_t party = parties.size(); party-- > 0;)
        {
            std::vector<HandleT>& sent = parties[party].people;
            for (size_t index = sent.size(); index-- > 0;)
            {
                for (size_t person = 0; person < people.size(); ++person)
                {
                    if (isSame(sent[index], people[person]))
                    {
                        sent.erase(sent.begin() + index);
                        break;
                    }
                }
            }
            if (sent.empty())
                parties.erase(parties.begin() + party);
        }
        if (isTalk && people.size() > 1)
        {
            SentToTalk<HandleT> together;
            together.people = people;
            together.target = target;
            parties.push_back(together);
        }
    }

    // An order is only already being carried out once everybody it is for is at
    // it. While somebody is not, it still has to be given.
    template <class PartyT>
    bool IsEverybodyAtIt(const PartyT& party)
    {
        for (unsigned int index = 0; index < party.Size(); ++index)
        {
            if (!party.IsAtIt(index))
                return false;
        }
        return party.Size() > 0;
    }

    enum NativePlaceVisit
    {
        PLACE_VISIT_CONTINUE,
        PLACE_VISIT_ENTERED,
        PLACE_VISIT_AT_DOOR
    };

    // Going to a building ends once everybody is inside. Only when nobody can
    // walk in does it end outside, with everybody gathered at the door.
    // `sameSideOfWall` says who is inside.
    NativePlaceVisit EvaluateNativePlaceVisit(
        bool openToWalkIn,
        const std::vector<NativeMovementPosition>& positions,
        bool gatheredAtDestination);

    enum NativeMapTravelDecision
    {
        MAP_TRAVEL_CONTINUE,
        MAP_TRAVEL_ISSUE_INTERIOR_ORDER,
        MAP_TRAVEL_COMPLETE,
        MAP_TRAVEL_CANCEL_UNCONFIRMED
    };

    // Present-tense "already reached" remains conservative at issue time: a
    // gated town additionally requires an inside-walls observation. Ungated
    // travel may also use this predicate as its immediate terminal.
    bool IsNativeMapDestinationPresentlyReached(
        bool currentTownIdentityMatches,
        bool destinationHasGates,
        bool insideTownWalls);

    // Map markers resolve to direction-dependent gate waypoints. A gated town
    // must finish the controller-owned interior leg. Once that exact leg
    // reaches its native-resolved endpoint, exact town identity proves arrival;
    // some valid town geometry never exposes an inside-walls state.
    NativeMapTravelDecision EvaluateNativeMapTravel(
        bool currentTownIdentityMatches,
        bool destinationHasGates,
        bool insideTownWalls,
        bool currentLegReached,
        bool interiorLegIssued);

    // Camera ownership follows native command ownership. Reassert follow only
    // while one command is active and the current exact selection still owns
    // that command; any ambiguity or selection drift fails closed.
    bool ShouldMaintainCameraFollow(
        bool commandActive,
        bool exactSelectionResolved,
        bool selectionIdentityMatches);
}
