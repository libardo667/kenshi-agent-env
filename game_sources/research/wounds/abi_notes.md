# ABI notes

`HealthPartStatus` and `MedicalSystem` are read in place through KenshiLib 0.4.0
member declarations. The functions above use the same offsets in the installed
build: `flesh` `0x40`, `fleshStun` `0x44`, `bandaging` `0x48`, `juryRigging`
`0x4C`, `wearDamage` `0x50`, `_maxHealth` `0x54`, `age` `0x58`, `HPMult` `0x5C`,
`selfHealing` `0x30`, `fatal` `0x32`, `knockoutTimer` `0xA0`, `sub50KO` `0x162`, `inSomething` `0x2F8`.

`pointOfNoReturn` and `isRobotic` are const calls through KenshiLib's remapped
addresses. Nothing here writes to the game, and no pointer outlives a frame.
