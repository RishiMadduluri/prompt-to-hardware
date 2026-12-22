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
    # then pads, then nothing: each repair is tried once
    _, sp, op = repair_rules("shake", {}, s, {"L1_cur": 39.6, "L2_cur": 30.0}, tried)
    assert sp == {"tpu_pads": True, "friction": 0.9} and op == {}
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


def test_pads_repair_keeps_the_servo():
    from p2h.agent import _apply, repair_rules
    s = parse_prompt("a two-finger gripper that can lift 100 g objects up to 85 mm wide, under $80")
    d = size_design(s, {})
    over, tried = {"L1_cur": d.L1, "L2_cur": d.L2}, {"short"}
    rep = repair_rules("shake", {"servo": d.servo}, s, over, tried)
    _apply(s, over, rep)
    assert s.tpu_pads and size_design(s, over).servo == d.servo


def test_worse_repair_is_undone(tmp_path, monkeypatch):
    """If every later repair is worse, the result is the earlier design, rebuilt."""
    from p2h import agent, sim
    shakes = iter([4, 3, 2, 1, 4])
    def fake(d, *a, **k):
        n = next(shakes)
        return [{"object": f"o{i}", "approach_frac": 0.35, "pass_all": True, "shake_all": i < n,
                 "nominal": {"lifted_hold_mm": 80, "max_penetration_mm": 0.1}} for i in range(5)]
    monkeypatch.setattr(sim, "grasp_suite", fake)
    monkeypatch.setattr(agent, "write_assembly", lambda *a: None)
    first = size_design(parse_prompt("gripper 100 g up to 60 mm, under $80"), {})
    r = agent.run("gripper 100 g up to 60 mm, under $80", tmp_path)
    assert sum(q["shake_all"] for q in r["suite"]) == 4
    assert (r["design"].L1, r["design"].servo, r["design"].servo_v) == (first.L1, first.servo, first.servo_v)
    assert DesignSpec.from_json((tmp_path / "spec.json").read_text()).tpu_pads is False


def test_hand_firmware_loads_and_matches_simulated_ik(tmp_path):
    import importlib.util
    from p2h import hand_agent
    g = hand.HandGeom(L1=31.68, L2=25.34, W=16.0, T=12.0, r_h=15.0, z2=-39.0)
    row = {"object": "cylinder_d50", "preset": {"palm_offset_mm": -6.0, "inward_deg": 10.0}}
    hand_agent.hand_firmware(g, None, tmp_path, 90, {0: 20, 45: 20, 90: 20}, [row])
    sp = importlib.util.spec_from_file_location("hand_host", tmp_path / "firmware" / "hand_host.py")
    fw = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(fw)          # the generated file must at least start
    for abd, flex in ((0, 0), (10, 90), (-10, 45)):
        a = math.radians(abd), math.radians(flex)
        assert fw.ik(*a) == pytest.approx(hand.ik(g, *a), abs=1e-9)
    assert fw.GRASPS["cylinder_d50"]["abd_deg"] == [10, 0, -10, 0]
    assert max(map(abs, fw.GRASPS["cylinder_d50"]["abd_deg"])) <= min(fw.ABD_LIMIT.values())


def test_tip_tracking_picks_up_a_small_ball(tmp_path):
    """A 19 mm ball slips when the arm stays still while the fingers curl, and holds when it follows the fingertips."""
    from p2h import sim
    from p2h.agent import closing_limit, finger_parts
    d = size_design(parse_prompt("a two-finger gripper that can lift 100 g objects up to 25 mm wide, with soft pads"), {})
    cad.export_parts(d, tmp_path)
    lim = closing_limit(d, finger_parts(d))
    ball = next(o for o in sim.object_suite(d) if o["type"] == "sphere")
    xml = sim.gripper_mjcf(d, tmp_path / "stl", ball, flex_limit_deg=lim, approach_frac=0.35)
    assert not sim.run_grasp(xml, math.radians(lim))["held"]
    assert sim.run_grasp(xml, math.radians(lim), track=sim.tip_track(d, ball, 0.35))["held"]


def test_default_budget_only_warns():
    from p2h.agent import requirement_gate
    b = {"total_usd": 75.0, "mass_g": 100.0, "rows": []}
    free, asked = parse_prompt("gripper for 300 g parts, max 60 mm"), parse_prompt("gripper for 300 g parts, max 60 mm, under $60")
    r = requirement_gate(free, b)
    assert r["status"] == "PASS" and any("WARNING: budget_usd" in x for x in r["lines"])
    assert requirement_gate(asked, b)["status"] == "FAIL"                       # a stated budget still decides
    assert requirement_gate(free, b | {"mass_g": 400.0})["status"] == "FAIL"    # and mass always does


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
