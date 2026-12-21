# p2h run log

Prompt: 'a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under $40'


## Iteration 1

- grip force 1.96 N per side at arm 62 mm -> 0.121 N*m; chose MG90S @ 5.0 V: stall 0.183 N*m, usable 0.092 N*m (x1 servos per flexion; usable = min(50% stall, rated)) -> margin 0.75
- WARNING: no catalog servo meets the torque at this voltage
- four-bar: G=(8.0, 2.703125) D=(-9.9, -2.0) Lc=44.1 mm, distal/proximal ratio 0.83, min transmission angle 37 deg, link clears MCP pin by 8.4 mm
- GATE torque FAILED (margin 0.75). Repair: raise servo supply 5.0 -> 6.0 V (no cost)

## Iteration 2

- grip force 1.96 N per side at arm 62 mm -> 0.121 N*m; chose MG90S @ 6.0 V: stall 0.216 N*m, usable 0.108 N*m (x1 servos per flexion; usable = min(50% stall, rated)) -> margin 0.89
- WARNING: no catalog servo meets the torque at this voltage
- four-bar: G=(8.0, 2.703125) D=(-9.9, -2.0) Lc=44.1 mm, distal/proximal ratio 0.83, min transmission angle 37 deg, link clears MCP pin by 8.4 mm
- GATE torque FAILED (margin 0.89). Repair: add TPU 95A fingertip pads (friction 0.5 -> 0.9, ~$0.30 of filament)

## Iteration 3

- grip force 1.09 N per side at arm 62 mm -> 0.067 N*m; chose MG90S @ 6.0 V: stall 0.216 N*m, usable 0.108 N*m (x1 servos per flexion; usable = min(50% stall, rated)) -> margin 1.60
- four-bar: G=(8.0, 2.703125) D=(-9.9, -2.0) Lc=44.1 mm, distal/proximal ratio 0.83, min transmission angle 37 deg, link clears MCP pin by 8.4 mm
- gate torque passed (margin 1.60)
- DFM: proximal: ok (orient y+90, overhang 135.1 mm2, wall p1 2.05 mm, 5.87 g); distal: ok (orient x180, overhang 99.5 mm2, wall p1 2.15 mm, 4.33 g); link: ok (orient x+90, overhang 0.0 mm2, wall p1 1.35 mm, 0.4 g); base: ok (orient as-modelled, overhang 191.3 mm2, wall p1 2.77 mm, 15.05 g); pad_tpu: ok (orient y-90, overhang 0.0 mm2, wall p1 1.5 mm, 0.31 g)
- strength: 1.13 MPa at the fork root under stall, safety factor 22.11
- closing limit (fingertips touch, no object): 20 deg proximal
- gate interference passed (no solid overlaps at 0, half and full closure)
- gate aperture passed (open gap 72.0 mm >= 66.0 mm)
  - cylinder_d20: held=True (approach 0.35, nominal lift 87.1 mm, pen 0.52 mm, mcp at contact [15.0, 15.0]) shake=False
  - cylinder_d40: held=True (approach 0.35, nominal lift 87.2 mm, pen 0.51 mm, mcp at contact [8.8, 8.8]) shake=False
  - cylinder_d60: held=True (approach 0.35, nominal lift 87.4 mm, pen 0.49 mm, mcp at contact [2.8, 2.8]) shake=True
  - sphere_d40: held=True (approach 0.2, nominal lift 77.8 mm, pen 0.5 mm, mcp at contact [8.9, 8.9]) shake=True
  - box_32: held=True (approach 0.35, nominal lift 83.1 mm, pen 0.43 mm, mcp at contact [11.1, 11.1]) shake=False
- physics: held 5/5 objects in all 3 variants, survived shake 2/5
- WEAK: objects slip when shaken. Repair: shorten fingers 12% for a shorter moment arm (more grip force)

## Iteration 4

- grip force 1.09 N per side at arm 54 mm -> 0.059 N*m; chose MG90S @ 6.0 V: stall 0.216 N*m, usable 0.108 N*m (x1 servos per flexion; usable = min(50% stall, rated)) -> margin 1.82
- four-bar: G=(8.0, 1.4037499999999987) D=(-10.9, -2.0) Lc=40.8 mm, distal/proximal ratio 0.81, min transmission angle 28 deg, link clears MCP pin by 7.7 mm
- gate torque passed (margin 1.82)
- DFM: proximal: ok (orient y+90, overhang 135.1 mm2, wall p1 2.06 mm, 5.17 g); distal: ok (orient x180, overhang 102.4 mm2, wall p1 2.15 mm, 3.99 g); link: ok (orient x+90, overhang 0.0 mm2, wall p1 1.35 mm, 0.37 g); base: ok (orient as-modelled, overhang 191.3 mm2, wall p1 2.62 mm, 14.99 g); pad_tpu: ok (orient y+90, overhang 0.0 mm2, wall p1 1.5 mm, 0.25 g)
- strength: 1.16 MPa at the fork root under stall, safety factor 21.62
- closing limit (fingertips touch, no object): 26 deg proximal
- gate interference passed (no solid overlaps at 0, half and full closure)
- gate aperture passed (open gap 72.0 mm >= 66.0 mm)
  - cylinder_d20: held=True (approach 0.35, nominal lift 87.5 mm, pen 0.57 mm, mcp at contact [18.1, 18.1]) shake=True
  - cylinder_d40: held=True (approach 0.35, nominal lift 87.5 mm, pen 0.55 mm, mcp at contact [10.5, 10.5]) shake=True
  - cylinder_d60: held=True (approach 0.35, nominal lift 85.8 mm, pen 0.54 mm, mcp at contact [3.4, 3.4]) shake=True
  - sphere_d40: held=True (approach 0.2, nominal lift 78.0 mm, pen 0.54 mm, mcp at contact [10.6, 10.6]) shake=True
  - box_32: held=True (approach 0.35, nominal lift 83.3 mm, pen 0.47 mm, mcp at contact [13.3, 13.3]) shake=True
- physics: held 5/5 objects in all 3 variants, survived shake 5/5
- GATE budget_usd FAILED (45.12 vs 40.0 $, 12.8% over, hard)
-   cost drivers: Power supply $19.75, Fasteners $10.0, Servo $5.18, Controller $4.99
-   blockers: no cheaper catalogued part does the same job; the servo is locked by the brief
- gate max_mass_g passed (76.4 vs 250.0 g, hard)
- build-pack checks: supply_in_servo_range ok (supply 6.0 V, servo rated 4.8-6.0 V); supply_matches_design ok (BOM supply 6 V, design runs the servos at 6 V); controller_matches_servo ok (pwm servo needs a Controller); servo_count ok (BOM 2 vs design 2); fasteners_complete ok (all joints have screws); firmware_limit_safe ok (firmware 26 deg vs collision limit 26 deg); friction_plausible ok (assumed friction 0.9 (max believable 0.95))

## Build pack (NEAR-FEASIBLE: engineering gates passed, a hard requirement was missed (see above))
- BOM total $45.12 (budget $40.0), mass 76.4 g (budget 250.0 g)
- wiring: 7 nets; firmware: ['gripper_esp32.ino', 'gripper_host.py']
- wall time 39 s