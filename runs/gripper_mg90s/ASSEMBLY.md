# Assembly guide: gripper

Two-finger gripper, 2x MG90S, fingers 40 + 30 mm, MCP spacing 84 mm. Estimated cost $45.12, mass 76.4 g.

![assembled](renders/assembly_open.png)

![exploded](renders/finger_exploded.png)

## 1. Print the parts

Print in PLA, 0.2 mm layers, 4 perimeters, 25% infill, in the orientation listed. Print one set plus one mirrored set of the finger parts.

| Part | Qty | Orientation (rotation from the STEP) | Support area | Est. grams |
|---|---|---|---|---|
| proximal | 2 | y+90 | 135.1 mm2 | 5.17 |
| distal | 2 | x180 | 102.4 mm2 | 3.99 |
| link | 2 | x+90 | 0.0 mm2 | 0.37 |
| base | 1 | as-modelled | 191.3 mm2 | 14.99 |
| pad_tpu | 2 | y+90 | 0.0 mm2 | 0.25 |

## 2. Clean the holes

Run a 2.3 mm drill by hand through every clearance hole (MCP hole in the idler plate, PIP hole in the -Y cheek, both link holes). Pre-thread each 1.7 mm hole once with an M2 screw and back it out.

## 3. Center the servos

Flash `firmware/` and send `z`, or use any servo tester at 1500 us. Every finger is assembled straight at this pulse.

## 4. Mount the servos

Push each MG90S through its servo-wall window from the finger side until the tabs sit on the wall; 2x M2x8 per servo. The output shaft must point at the finger, on the MCP axis.

## 5. Fit the horns

Trim a single-arm horn if needed and press it into the pocket on the -Y face of each proximal phalanx; fix with the two small horn screws. The pocket dimensions are estimates: check the fit on the first print.

## 6. Join distal to proximal

Slide the distal tongue into the proximal fork and insert the M2x16 PIP screw from the -Y side. It should turn freely; it threads only into the +Y cheek.

## 7. Put the finger on the servo

With the servo centered and the finger pointing straight up, press the horn onto the spline and add the horn screw.

## 8. Fit the coupling link

Screw the link to the distal knuckle ear with M2x6 (link outside). Swing the link to the idler plate and fix it with M2x5 through the plate. Fingers should curl smoothly: distal about 0.8x the proximal angle.

## 9. Close the MCP idler

Insert M2x12 through the idler plate into the proximal +Y face. Check that the finger turns freely by hand with the servo unpowered.

## 10. Fingertip pads

Print the pads in TPU 95A (a 1.5 mm skin cut to the palmar face of each distal) and glue with CA glue. The simulation assumed friction 0.9 with pads.

## 11. Wire it

Follow `wiring.png`: supply V+ and GND to the servo red and brown wires, signals to D0 and D1, common ground to the XIAO. Power the XIAO from USB only.

## 12. First motion

Send `p 5`, then `p 15`, then `c`. The firmware stops at 26 deg, where the fingertips touch. If they touch earlier, lower CLOSE_LIMIT.

## 13. Acceptance test

Lift the same objects as the simulation (cylinder_d20, cylinder_d40, cylinder_d60, sphere_d40, box_32) at 100 g and record held / dropped.

![closed](renders/assembly_closed.png)

Wiring:

![wiring](wiring.png)
