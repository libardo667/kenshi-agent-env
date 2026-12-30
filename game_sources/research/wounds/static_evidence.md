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
  is above zero.
- `bandaging` is moved into `flesh` over time. That is the only natural healing
  for a part without `selfHealing`.
- `fleshStun` falls to zero over time.
- A vital part (`fatal`) whose `flesh - fleshStun` is below `-M` returns false,
  which is death.

`MedicalSystem::getCollapseStage` (declared `0x643CD0`), for parts that are not
limbs:

- Below `pointOfNoReturn` (a negative number interpolated by toughness),
  `flesh - fleshStun + juryRigging` is a knockout, and a vital part sets `sub50KO`.
- While `sub50KO` is set, anything below zero is still a knockout.

`MedicalSystem::reassessCollapseMode` (declared `0x648BA0`) also sets
`unconcious` while `knockoutTimer` is above zero, while blood is below zero (below
-25 when already down from blood loss), and when `isHungerKO` is true.

`MedicalSystem::medicalUpdate` (declared `0x651880`) subtracts the frame time from
`knockoutTimer`, so it counts game seconds. When `Character::inSomething`, read
at the declared `0x2F8`, is `IN_BED`, it passes a deterioration rate of zero.
