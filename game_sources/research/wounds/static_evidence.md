# Static evidence

Read from the installed Steam 1.0.65 executable on 2026-12-30. `MedicalSystem`
sits `0x310` below the RVAs KenshiLib declares: all 26 declared functions checked
start on a function boundary at that one shift, and at no other.

`M` is `age * _maxHealth * HPMult - wearDamage`, the maximum Kenshi uses for a
part in every rule here.

`HealthPartStatus::update` (declared `0x64EE40`):

- Open damage is `M - flesh - bandaging`. Its share of `M` is scaled from 20% to
  90%, clamped to 0..1, and multiplies the deterioration rate. At or below 20%
  a wound does not deteriorate. The rate is a quarter while `flesh + bandaging`
  is above zero. It goes on until `flesh` reaches `-3M`, so an untreated vital
  wound can kill.
- A vital part always deteriorates at the full rate. A part that is not vital
  does not when its race is robotic or it is a robotic limb.
- `bandaging` is moved into `flesh` over time. That is the only natural healing
  for a part without `selfHealing`. A part with it raises its own `bandaging`
  while its owner is conscious, and skips deterioration.
- `fleshStun` falls to zero over time.
- A vital part (`fatal`) whose `flesh - fleshStun` is below `-M` returns false,
  which is death.

`MedicalSystem::getCollapseStage` (declared `0x643CD0`), for parts that are not
limbs:

- Below `pointOfNoReturn` (a negative number interpolated by toughness),
  `flesh - fleshStun + juryRigging` is a knockout, and a vital part sets `sub50KO`.
- While `sub50KO` is set, anything below zero is still a knockout.

`MedicalSystem::reassessCollapseMode` (declared `0x648BA0`) also sets
`unconcious` while `knockoutTimer` is above zero, when `isHungerKO` is true, and
for blood: somebody already out stays out below zero, and somebody awake goes out
below zero, or below -25 once `bloodlossTrauma` is set. `isHungerKO` always holds
below 0.1 hunger and comes back at random intervals below a threshold near 1.0.
It draws the next interval when called, so the mod must not call it. When it holds
and `knockoutTimer` is under 1, the timer is restarted.

`MedicalSystem::medicalUpdate` (declared `0x651880`) subtracts the frame time from
`knockoutTimer`, so it counts game seconds. It also kills when blood is below
minus the maximum or hunger is below zero. When `Character::inSomething`, read
at the declared `0x2F8`, is `IN_BED`, it passes a deterioration rate of zero.

`Character::isUnconcious` (declared `0x5C9690`) is wider than its name. It says yes
when the `MedicalSystem` flag `unconcious` or `dead` is set, and also for somebody
who is a ragdoll (`isRagdoll`), who is being carried (`_isBeingCarried`), or whose
`getProneState` is 3 or higher. `Character::isLiterallyUnconciousNotPretending`
(declared `0x5C9670`) reads those two flags alone. For the squad and for
everybody nearby, the mod exports the opposite of the second as `conscious` and of the
first as `can_act`. In run
`20261231-refusals-01`, whose mod still used the first for `conscious`, an awake
person seemed to lose consciousness each time somebody lifted them.
