"""Fast checks for each stage (run: pytest -q). The slow end-to-end runs are marked `slow`."""
import math
from pathlib import Path

import pytest


from p2h.spec import DesignSpec, parse_prompt
from p2h.sizing import size_design, solve_fourbar, servo_torque, KGCM
from p2h import cad, checks, hand


def test_parse_gripper():
    s = parse_prompt("a two-finger gripper for 120 g objects up to 50 mm, MG90S, under $35")
    assert s.template == "gripper2" and s.payload_g == 120 and s.object_diam_mm[1] == 50
    assert s.actuator_pref == "MG90S" and s.budget_usd == 35


def test_parse_hand():
    s = parse_prompt("design an Amazing Hand style robot hand")
    assert s.template == "hand4" and s.differential_abduction and s.actuator_pref == "SCS0009"


def test_spec_roundtrip():
    s = parse_prompt("gripper 80 g")
    assert DesignSpec.from_json(s.to_json()) == s


def test_servo_torque_interpolation():
    t48, _ = servo_torque("MG90S", 4.8)
    t60, _ = servo_torque("MG90S", 6.0)
    assert abs(t48 - 1.8 * KGCM) < 1e-9 and abs(t60 - 2.2 * KGCM) < 1e-9   # conservative maker figures


def test_fourbar_identity_and_parallelogram():
    assert solve_fourbar(45, (-3, 0), (-3, 0), 45, 0.0) == 0.0
    sol = solve_fourbar(45, (-3, 0), (-3, 0), 45, 0.5)
    assert any(abs(s + 0.5) < 1e-6 for s in sol)        # parallelogram keeps distal orientation


def test_sizing_gripper_synthesizes_linkage():
    s = parse_prompt("gripper 100 g up to 60 mm MG90S")
    s.supply_v, s.tpu_pads, s.friction = 6.0, True, 0.9   # bare PLA at 6 V is margin 0.89 with conservative torque
    d = size_design(s)
    fb = d.fourbar
    assert fb is not None and 0.6 < fb.ratio_mean < 1.2 and fb.min_transmission_deg >= 25
    assert fb.min_clear_mcp_mm >= 4.6
    assert d.torque_margin >= 1.0


def test_cad_parts_valid_and_printable():
    s = parse_prompt("gripper 100 g up to 60 mm MG90S"); s.supply_v = 6.0
    d = size_design(s)
    for name, fn in [("proximal", cad.proximal), ("distal", cad.distal), ("link", cad.link)]:
        r = checks.dfm_part(name, fn(d))
        assert r["valid_brep"] and r["watertight"] and r["solids"] == 1, r
        assert r["pass"], r


def test_no_interference_open_pose():
    s = parse_prompt("gripper 100 g up to 60 mm MG90S"); s.supply_v = 6.0
    d = size_design(s)
    assert checks.interference(cad.gripper_assembly, d, [0]) == {}


def test_hand_ik_roundtrip_and_differential():
    s = parse_prompt("Amazing Hand style hand")
    d = size_design(s)
    g = hand.make_geom(d)
    a = hand.ik(g, 0.0, 0.0)
    assert max(abs(x) for x in a) < 1e-9                  # rest pose = centred horns
    ap, am = hand.ik(g, 0.0, math.radians(40))
    assert ap > 0 and am > 0 and abs(ap - am) < math.radians(2)   # pure flexion: both servos push alike
    bp, bm = hand.ik(g, math.radians(10), math.radians(40))
    assert bp > ap > bm                                   # abduction: they split


def test_supply_matches_design_voltage():
    from p2h.sizing import pick_supply
    assert pick_supply(6.0, 1.0)[1]["v"] == 6.0 and pick_supply(5.0, 1.0)[1]["v"] == 5.0
    assert pick_supply(7.4, 1.0) is None and pick_supply(6.0, 50.0) is None      # never substitute silently


def test_shake_repair_shortens_fingers_once():
    from p2h.agent import repair_rules
    s, tried = parse_prompt("gripper 100 g up to 60 mm MG90S"), set()
    _, sp, op = repair_rules("shake", {}, s, {"L1_cur": 45.0, "L2_cur": 34.0}, tried)
    assert sp == {} and abs(op["L1"] - 39.6) < 1e-9
    assert repair_rules("shake", {}, s, {"L1_cur": 39.6, "L2_cur": 30.0}, tried) is None


@pytest.mark.slow
def test_gripper_end_to_end(tmp_path):
    from p2h.agent import run
    res = run("a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S", tmp_path)
    assert res and res["status"] == "PASS"
    assert all(v["pass"] for v in res["build_pack"].values())
    assert all(r["pass_all"] and r["shake_all"] for r in res["suite"])
    assert (tmp_path / "bom.md").exists() and (tmp_path / "firmware" / "gripper_esp32.ino").exists()


@pytest.mark.slow
def test_hand_end_to_end(tmp_path):
    from p2h.hand_agent import run_hand
    res = run_hand("design an Amazing Hand style robot hand that can pick up a 150 g bottle", tmp_path)
    assert res["interference"] == [] and max(r["err_deg"] for r in res["sim_kinematics"]) < 5
    assert sum(r["held"] for r in res["grasps"]) >= 3
    assert res["plate_screws"] >= 6 and (tmp_path / "stl" / "chassis_plate.stl").exists()
    assert res["status"] in ("PASS", "NEAR_FEASIBLE") and res["torque_margin"] >= 0.85


def test_budget_is_hard():
    from p2h.agent import requirement_gate
    from p2h.spec import parse_prompt
    sp = parse_prompt("a two-finger gripper for 100 g objects up to 60 mm, MG90S, under $40")
    rows = [{"item": "Servo", "ext_usd": 10.0}]
    assert requirement_gate(sp, {"total_usd": 40.43, "mass_g": 80, "rows": rows})["status"] == "NEAR_FEASIBLE"
    assert requirement_gate(sp, {"total_usd": 60.0, "mass_g": 80, "rows": rows})["status"] == "FAIL"
    assert requirement_gate(sp, {"total_usd": 39.0, "mass_g": 80, "rows": rows})["status"] == "PASS"
    assert sp.actuator_locked


def test_usable_torque_never_above_rated():
    from p2h.sizing import usable_torque, CATALOG, KGCM
    s = CATALOG["servos"]["SCS0009"]
    assert usable_torque("SCS0009", 5.0) <= s["rated_kgcm"] * KGCM + 1e-9


def test_reward_rejects_loosened_brief():
    from p2h.spec import parse_prompt
    from train.rewards import level1
    brief = "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S"
    for k, v in (("object_diam_mm", (55.0, 60.0)), ("max_mass_g", 5000.0), ("hard", []), ("printer_bed_mm", (1000.0, 1000.0, 1000.0))):
        s = parse_prompt(brief); setattr(s, k, v)
        assert level1(s, brief)[0] < 1.0, k
