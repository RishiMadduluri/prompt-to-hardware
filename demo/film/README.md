# The film

Every grasp and the hand motion come from MuJoCo; Blender only replays recorded poses. The assembly, linkage and
print-bed shots are animated from the CAD. Text on screen is read from the run files.

```bash
python -m p2h "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under \$50" --out runs/film/gripper
python -c "from pathlib import Path; from p2h.hand_agent import run_hand; run_hand('design an Amazing Hand style robot hand that can pick up a 150 g bottle', Path('runs/film/hand4'))"
python demo/film/scenes.py                       # real parts + the same trials the gates grade
python -m train.prompt_sweep --out runs/sweep2    # 64 designs for the wide shot (~20 min)
python demo/film/scenes.py --field runs/sweep2
blender -b -P demo/film/shots.py -- --shot hero,assembly,linkage,before_after,suite,printbed,hand_hero,hand_suite,field \
    --scenes runs/film/scenes --out runs/film/frames --samples 40
python demo/film/edit.py --crf 23 --out docs/media/p2h_film.mp4   # under 10 MB
python demo/film/web.py                          # data for the 3D viewer
```

Shots resume where they stopped; delete `runs/film/frames` after changing a design. The servo bodies, horns and
screws are drawn from catalog sizes for the film and are not printed parts.
