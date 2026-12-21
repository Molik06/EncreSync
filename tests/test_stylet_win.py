"""Tablette graphique, côté Windows : structures du stylet synthétique et vraie injection.

Lancer sous Windows : python tests/test_stylet_win.py
"""
import ctypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.platform != "win32":
    print("(test Windows) — ignoré sur ce système")
    sys.exit(0)

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # comme Qt : pixels physiques

from encre import stylet_win  # noqa: E402
from encre.stylet import Action, Point  # noqa: E402

sizes = stylet_win.struct_sizes()
print("Tailles :", sizes)
assert sizes == {"POINTER_INFO": 96, "POINTER_PEN_INFO": 120, "POINTER_TYPE_INFO": 152, "INPUT": 40}, sizes
print("  ✓ disposition mémoire conforme à winuser.h (x64)")

mons = stylet_win.monitors()
assert mons and mons[0][2] and mons[0][1].width > 0, mons
print(f"  ✓ écrans : {[(n, r.width, r.height, p) for n, r, p in mons]}")

r = mons[0][1]
cx, cy = r.left + r.width // 2, r.top + r.height // 2
seq = [Action("enter", Point(cx, cy, 0, 0, 0)), Action("down", Point(cx, cy, 300, 10, -5)),
       Action("move", Point(cx + 40, cy + 20, 700, 12, -4)), Action("up", Point(cx + 40, cy + 20, 0, 0, 0)),
       Action("leave", Point(cx + 40, cy + 20, 0, 0, 0))]
try:
    pen = stylet_win.PenInjector()
except OSError as e:
    print(f"  ! stylet synthétique refusé sur cette machine ({e}) : repli souris")
    pen = None
if pen is not None:
    for a in seq:
        pen.send(a)
    pen.close()
    print("  ✓ stylet synthétique : entrée, contact, trait, levée, sortie injectés sans erreur")
mouse = stylet_win.MouseInjector()
for a in seq:
    mouse.send(a)
pt = ctypes.wintypes.POINT()
ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
print(f"  curseur après la souris : ({pt.x}, {pt.y}), attendu ({cx + 40}, {cy + 20})")
assert abs(pt.x - (cx + 40)) <= 2 and abs(pt.y - (cy + 20)) <= 2, "la souris n'est pas allée au bon endroit"
print("  ✓ souris : curseur placé au pixel près")
inj, mode = stylet_win.make_injector("pen")
inj.close()
print(f"  ✓ make_injector('pen') -> {mode}")
