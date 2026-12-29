# Kenshi Agent Environment — Project Rules

## 1. Full-Sandbox Agency (No "Diet-Kenshi" Nanny-Locks)

1. **Never Solve Bugs by Amputating Gameplay Agency:**
   - Do not restrict, hide, or override legitimate Kenshi gameplay mechanics (playback gears `1x`/`3x`/`5x`, standing background jobs, group movement, approaching hostiles/animals, multi-platoon coordination, looting, or wait durations) to prevent the playing model from making risky or unscripted choices.
   - Preserve player/agent-chosen global state (such as running playback speed or standing background jobs on unselected squadmates) across unrelated orders unless the specific engine transaction strictly requires a temporary pause or state change.

2. **Treat Legacy Python Restrictions as Suspect Until Proven in C++ / Engine:**
   - Earlier coding agents added artificial Python-side "bowling bumpers" and preachy rationalizations (including `docs/reconstruction/` single-step soak artifacts) to game narrow test scorecards.
   - Never assume a restriction in `src/kenshi_agent/` (`affordance_sources.py`, `operation_binders.py`, `options.py`, `safety.py`, `approach.py`, `threat_response.py`, or `execution/handlers/`) reflects a real Kenshi or DLL limitation.
   - Always cross-check Python gates directly against `native/KenshiAgentTelemetry/` (`NativeCommandDispatch.inl`, `NativeCommandMonitor.inl`) before preserving or extending them. When the native layer and Kenshi support a capability (e.g., multi-character selection, unpaused dispatch, crawling while `down=True` and `conscious=True`, or standing `operate` jobs), expose it cleanly instead of censoring it in Python.

3. **Engine-Truthful Preconditions & Uncurated Affordance Enumeration:**
   - Python preconditions and affordance filters may withhold an action **only** when the C++ transport or Kenshi engine genuinely cannot execute it (e.g., dead/unconscious actor, missing capability, blocking modal/dialogue, unprobed context menu, or engine-enforced `_SLAVE_OBEDIENCE`).
   - Never silently cap offer lists at arbitrary constants (e.g., `12` or `24`) sorted by opaque hash/entity IDs when distance or full enumeration is tractable; if prioritization is ever required, sort by gameplay relevance/distance so adjacent targets never fall off the menu.
   - Scope health, indoor/outdoor, and combat checks to the **actual acting/selected recipients** (and only conscious/active threats), never letting an injured squadmate resting across the map or an unconscious bandit on the ground veto local actions.
