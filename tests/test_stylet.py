"""Tests de la tablette graphique (décodage evdev, conversion écran, suite d'actions, fil de lecture).

Aucune tablette ni Windows : flux d'événements synthétiques, faux ssh, injecteur qui enregistre.
Lancer : python tests/test_stylet.py
Option : ENCRE_STYLET_CAPTURE=chemin/stylet.bin rejoue une vraie capture (cat /dev/input/eventN).
"""
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from encre import stylet  # noqa: E402
from encre.stylet import (  # noqa: E402
    ABS_DISTANCE,
    ABS_PRESSURE,
    ABS_TILT_X,
    ABS_TILT_Y,
    ABS_X,
    ABS_Y,
    BTN_STYLUS,
    BTN_TOOL_PEN,
    BTN_TOOL_RUBBER,
    BTN_TOUCH,
    EV_ABS,
    EV_KEY,
    EV_SYN,
    SYN_DROPPED,
    SYN_REPORT,
    Decoder,
    Mapper,
    PenFrame,
    Rect,
    Settings,
    Translator,
)

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def ev(t, c, v):
    return struct.pack("<qqHHi", 1, 0, t, c, v)


def syn():
    return ev(EV_SYN, SYN_REPORT, 0)


def stroke(points, rubber=False, barrel=False):
    """Approche en survol, contact sur `points`, levée, éloignement."""
    tool = BTN_TOOL_RUBBER if rubber else BTN_TOOL_PEN
    x0, y0 = points[0]
    b = ev(EV_KEY, tool, 1) + ev(EV_ABS, ABS_X, x0) + ev(EV_ABS, ABS_Y, y0) + ev(EV_ABS, ABS_DISTANCE, 300) + syn()
    if barrel:
        b += ev(EV_KEY, BTN_STYLUS, 1)
    b += ev(EV_KEY, BTN_TOUCH, 1) + ev(EV_ABS, ABS_PRESSURE, 800) + ev(EV_ABS, ABS_TILT_X, 1500) + \
        ev(EV_ABS, ABS_TILT_Y, -2000) + syn()
    for x, y in points[1:]:
        b += ev(EV_ABS, ABS_X, x) + ev(EV_ABS, ABS_Y, y) + ev(EV_ABS, ABS_PRESSURE, 1600) + syn()
    b += ev(EV_KEY, BTN_TOUCH, 0) + ev(EV_ABS, ABS_PRESSURE, 0) + syn()
    if barrel:
        b += ev(EV_KEY, BTN_STYLUS, 0)
    b += ev(EV_KEY, tool, 0) + syn()
    return b


print("Décodage evdev")
data = stroke([(100, 200), (5000, 7000), (11000, 15000)])
frames = Decoder().feed(data)
check(len(frames) == 6, "un PenFrame par SYN_REPORT (approche, contact, 2 mouvements, levée, sortie)")
check(frames[0].in_range and not frames[0].touching, "approche : en survol, pas de contact")
check(frames[1].touching and frames[1].pressure == 800 and frames[1].tilt_x == 1500, "contact : pression et inclinaison")
check(frames[3].x == 11000 and frames[3].y == 15000, "position suivie")
check(not frames[4].touching and frames[4].pressure == 0, "levée : pression remise à zéro")
check(not frames[5].in_range, "sortie de portée")
dec, out = Decoder(), []
for i in range(0, len(data), 7):                  # morceaux qui coupent les événements en plein milieu
    out += dec.feed(data[i:i + 7])
check([vars(f) for f in out] == [vars(f) for f in frames], "flux reçu par morceaux arbitraires : même résultat")
fr = Decoder().feed(stroke([(1, 1), (2, 2)], rubber=True))
check(fr[1].eraser and fr[1].touching, "gomme détectée (BTN_TOOL_RUBBER)")
d = Decoder()
d.feed(ev(EV_KEY, BTN_TOOL_PEN, 1) + ev(EV_KEY, BTN_TOUCH, 1) + syn())
fr = d.feed(ev(EV_SYN, SYN_DROPPED, 0) + syn())
check(fr and not fr[-1].in_range and not fr[-1].touching, "SYN_DROPPED : état remis à zéro")

print("Conversion vers l'écran")
MON = Rect(100, 50, 1920, 1080)


def corner(orient, area, x, y, mon=MON):
    s = Settings(orientation=orient, area=area, x_max=10000, y_max=15000)
    p = Mapper(s, mon).map(PenFrame(x=x, y=y, in_range=True))
    return p.x, p.y


R, B = MON.left + MON.width - 1, MON.top + MON.height - 1
check(corner("portrait", "stretch", 0, 0) == (MON.left, MON.top), "portrait étiré : haut-gauche")
check(corner("portrait", "stretch", 10000, 15000) == (R, B), "portrait étiré : bas-droit")
check(corner("left", "stretch", 10000, 0) == (MON.left, MON.top), "haut à gauche : coin haut-droit tablette -> haut-gauche écran")
check(corner("left", "stretch", 0, 15000) == (R, B), "haut à gauche : coin bas-gauche tablette -> bas-droit écran")
check(corner("right", "stretch", 0, 15000) == (MON.left, MON.top), "haut à droite : bas-gauche tablette -> haut-gauche écran")
check(corner("right", "stretch", 10000, 0) == (R, B), "haut à droite : haut-droit tablette -> bas-droit écran")
# Paysage (aspect tablette 1,5) sur 16:9 (1,78) : « screen » utilise une bande, « tablet » une zone de l'écran.
x, y = corner("left", "screen", 5000, 7500)
check((x, y) == (MON.left + 960, MON.top + 540), "centre de la tablette -> centre de l'écran")
check(corner("left", "screen", 10000, 0) == (MON.left, MON.top) and corner("left", "screen", 0, 15000) == (R, B),
      "« tout l'écran » : les coins de l'écran restent atteignables")
xa, ya = corner("left", "screen", 0, 7500)
xb, yb = corner("left", "screen", 0, 7600)
check(ya == B and yb == B, "« tout l'écran » : les bords inutilisés de la tablette restent collés au bord")
x0, y0 = corner("left", "tablet", 10000, 0)
x1, y1 = corner("left", "tablet", 0, 15000)
w, h = x1 - x0 + 1, y1 - y0 + 1
check(y0 == MON.top and y1 == B and abs(w / h - 1.5) < 0.01 and x0 > MON.left, "« toute la tablette » : proportions gardées")
check(abs((x0 - MON.left) - (R - x1)) <= 1, "« toute la tablette » : zone centrée")

s = Settings(pressure_full=2048, x_max=10000, y_max=15000)
m = Mapper(s, MON)
p_light = m.map(PenFrame(pressure=100, touching=True, in_range=True)).pressure
p_full = m.map(PenFrame(pressure=2048, touching=True, in_range=True)).pressure
p_over = m.map(PenFrame(pressure=4095, touching=True, in_range=True)).pressure
check(0 < p_light < 150 and p_full == 1024 and p_over == 1024, "pression : 0..1024, plafonnée")
check(m.map(PenFrame(pressure=900, touching=False, in_range=True)).pressure == 0, "pas de pression en survol")
check(m.map(PenFrame(pressure=4095, touching=True, eraser=True, in_range=True)).pressure == 512, "gomme : pression fixe")
pt = Mapper(Settings(orientation="portrait"), MON).map(PenFrame(tilt_x=2500, tilt_y=-6000, in_range=True))
check((pt.tilt_x, pt.tilt_y) == (25, -60), "inclinaison en degrés (portrait)")
pt = Mapper(Settings(orientation="left"), MON).map(PenFrame(tilt_x=2500, tilt_y=-6000, in_range=True))
check((pt.tilt_x, pt.tilt_y) == (-60, -25), "inclinaison tournée avec la tablette")
m = Mapper(Settings(x_max=10000, y_max=15000), MON)
m.map(PenFrame(x=10400, y=100, in_range=True))
check(m.learned and m.s.x_max == 10400, "limite du capteur agrandie automatiquement")

print("Suite d'actions")
tr = Translator(Mapper(Settings(), MON))
kinds = [a.kind for f in Decoder().feed(stroke([(1, 1), (5, 5), (9, 9)])) for a in tr.step(f)]
check(kinds == ["enter", "down", "move", "move", "up", "leave"], "entrée, contact, mouvements, levée, sortie")
tr = Translator(Mapper(Settings(), MON))
fs = Decoder().feed(stroke([(1, 1), (5, 5)]))
acts = [a for f in fs[:3] for a in tr.step(f)] + tr.release()
check([a.kind for a in acts][-2:] == ["up", "leave"], "arrêt en plein trait : levée puis sortie")
check(tr.release() == [], "release sans stylet : rien")
tr = Translator(Mapper(Settings(), MON))
seq = []
for f in Decoder().feed(stroke([(1, 1)])[:-2 * 24]):      # approche + contact au stylo
    seq += tr.step(f)
seq += tr.step(PenFrame(in_range=True, eraser=True))
check([a.kind for a in seq][-4:] == ["down", "up", "leave", "enter"] and seq[-1].eraser,
      "pointe -> gomme : sortie puis nouvelle entrée en gomme")
tr = Translator(Mapper(Settings(), MON))
acts = [a for f in Decoder().feed(stroke([(1, 1), (2, 2)], barrel=True)) for a in tr.step(f)]
check(any(a.kind == "down" and a.barrel for a in acts), "bouton latéral transmis")

if sys.platform == "win32":
    print(f"\n{len(PASSED)} vérifications OK (la suite simule ssh avec sh : Linux uniquement)")
    sys.exit(0)

print("Commande lancée sur la tablette")
tmp = Path(tempfile.mkdtemp())
for n, name in (("event0", "30370000.snvs:snvs-powerkey"), ("event2", "Elan marker input"),
                ("event3", "Elan touch input")):
    (tmp / "sys" / n / "device").mkdir(parents=True)
    (tmp / "sys" / n / "device" / "name").write_text(name + "\n")
(tmp / "dev").mkdir()
for n in ("event0", "event2", "event3"):
    (tmp / "dev" / n).write_text(f"contenu de {n}")
cmd = stylet.REMOTE_CMD.replace("/sys/class/input", str(tmp / "sys")).replace("/dev/input", str(tmp / "dev"))
r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
check(r.returncode == 0 and r.stdout == "contenu de event2", "le stylet est trouvé par son nom, pas par son numéro")
check("rm " not in stylet.REMOTE_CMD and ">" not in stylet.REMOTE_CMD.replace("2>/dev/null", ""),
      "la commande ne fait que lire (aucune écriture sur la tablette)")
args = stylet.stream_args() if stylet.ssh_bin() else ["BatchMode=yes"]
check(any("BatchMode=yes" in a for a in args), "jamais de demande de mot de passe en arrière-plan")
check("mot de passe" in stylet.explain_ssh_error("root@10.11.99.1: Permission denied (publickey,password).", 255),
      "erreur de clé expliquée")

print("Fil de lecture complet (faux ssh, injecteur qui enregistre)")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from encre import stylet_win  # noqa: E402
from encre.ui import stylet_page  # noqa: E402

flux = tmp / "flux.bin"
flux.write_bytes(stroke([(10, 10), (5000, 7000), (11180, 15360)]) * 3)
fake = tmp / "ssh"
fake.write_text(f'#!/bin/sh\ncat "{flux}"\necho "root@10.11.99.1: Permission denied (publickey)." >&2\nexit 255\n')
fake.chmod(0o755)
os.environ["ENCRE_SSH"] = str(fake)


class Rec:
    def __init__(self):
        self.actions = []
        self.closed = False

    def send(self, a):
        self.actions.append(a)

    def close(self):
        self.closed = True


rec = Rec()
stylet_win.make_injector = lambda mode: (rec, mode)
w = stylet_page.StyletWorker("10.11.99.1", "pen", Settings(x_max=10000, y_max=15000), MON)
msgs = []
w.status.connect(lambda t, k: msgs.append((t, k)))
learned = []
w.learned.connect(lambda x, y: learned.append((x, y)))
w.run()                                            # synchrone : pas besoin de boucle Qt
kinds = [a.kind for a in rec.actions]
check(kinds.count("down") == 3 and kinds.count("up") == 3 and kinds.count("leave") == 3, "3 traits rejoués en entier")
check(all(MON.left <= a.point.x < MON.left + MON.width and MON.top <= a.point.y < MON.top + MON.height
          for a in rec.actions), "tous les points tombent sur l'écran choisi")
check(rec.closed, "injecteur fermé à la fin")
check(msgs and msgs[-1][1] == "err" and "clé" in msgs[-1][0], "clé manquante : arrêt avec explication, sans boucle")
check(learned and learned[0] == (11180, 15360), "limites mesurées renvoyées pour être enregistrées")

cap = os.environ.get("ENCRE_STYLET_CAPTURE")
if cap and Path(cap).exists():
    print("Capture réelle")
    tr = Translator(Mapper(Settings(), MON))
    acts = [a for f in Decoder().feed(Path(cap).read_bytes()) for a in tr.step(f)] + tr.release()
    kinds = [a.kind for a in acts]
    check(kinds.count("down") == kinds.count("up") > 0, f"capture : {kinds.count('down')} traits complets")
    check(kinds.count("enter") == kinds.count("leave"), "capture : chaque entrée a sa sortie")
    check(all(MON.left <= a.point.x <= R and MON.top <= a.point.y <= B for a in acts), "capture : tout sur l'écran")
    check(any(a.eraser for a in acts), "capture : gomme reconnue")

print(f"\n{len(PASSED)} vérifications OK")
