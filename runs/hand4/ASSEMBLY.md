# Assembly guide: hand4 (AmazingHand-style, 8x SCS0009)

3 fingers + an opposed thumb, each with 2 servos in a differential (both rods push = flex, opposite = abduct). Estimated $176.32, 237.6 g.

![open](renders/hand_open.png)

![closing](renders/hand_closed.png)

## 1. Print

PLA for fingers, knuckles, horn levers and the two palm blocks; TPU 95A for the pads. Orientation per part is in `checks.json` (dfm). Print one palm for the finger row and one for the thumb, plus the chassis plate that joins them.

## 2. Join the palms

Screw both palm blocks to the chassis plate with 8x M2x12 from below; the plate sets the thumb spacing (114 mm).

## 3. Set servo IDs

Give each servo its ID on the bus before mounting: finger k gets IDs 2k+1 ('+' servo, upper) and 2k+2 ('-' servo, lower). Centre them all (position 512).

## 4. Mount servos

Slide each servo into its pocket from the palmar face, shaft toward its horn slot; screw the palm cover plate over the pockets (cover plate is not generated yet: cut a 2 mm sheet or print a flat plate).

## 5. Horn levers

Screw a horn lever (15 mm) to each round horn, pointing toward the back of the hand when the servo is centred; press on and fix.

## 6. Knuckles

Put each knuckle between its two palm lugs and insert the M2 abduction pin from the open-hole side; it threads into the far lug.

## 7. Fingers

Slide each finger's fork over its knuckle post and insert the M2 flexion pin from -Y; it threads into the +Y cheek.

## 8. Ball links and rods

Screw a ball stud into each ear (outer face of each cheek) and each horn tip. Cut rods to 25 mm (upper servo) and 39 mm (lower servo) between ball centres and snap them on with the fingers straight.

## 9. Pads

Glue the TPU pads on the palmar face of each distal section.

## 10. Wire

Daisy-chain all servos to the bus adapter; supply at the servo voltage (5-6 V).

## 11. First motion

`python firmware/hand_host.py /dev/ttyUSB0 spread` then `grasp`. The host clamps flexion at 90 deg and abduction by flexion ({0: 20, 45: 20, 90: 20}).
