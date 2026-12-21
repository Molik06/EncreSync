"""Tablette graphique : le stylet de la Paper Pro pilote le PC, par câble USB.

Principe : `ssh root@10.11.99.1 cat /dev/input/eventN` (lecture seule du stylet, rien n'est écrit sur la tablette)
-> décodage des événements Linux (evdev) -> conversion en coordonnées écran -> stylet Windows (pression,
inclinaison, survol, gomme) ou souris. Ce module ne dépend ni de Qt ni de Windows : il est testé sous Linux en
rejouant des événements. L'injection Windows est dans stylet_win.py.

Mesures faites sur une Paper Pro (OS 3.2x) :
  « Elan marker input »  X 0..~11180 (gauche -> droite en portrait), Y 0..~15360 (haut -> bas),
  pression 0..4095 (trait léger ~100, appui fort ~1500), inclinaison ±6000 (centièmes de degré),
  distance de survol 0..~31600, gomme = BTN_TOOL_RUBBER, ~570 rapports par seconde.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# --- evdev (struct input_event, aarch64 : timeval 2 x 64 bits + type + code + value)
EVENT = struct.Struct("<qqHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT, SYN_DROPPED = 0, 3
ABS_X, ABS_Y, ABS_PRESSURE, ABS_DISTANCE, ABS_TILT_X, ABS_TILT_Y = 0x00, 0x01, 0x18, 0x19, 0x1A, 0x1B
BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH, BTN_STYLUS, BTN_STYLUS2 = 0x140, 0x141, 0x14A, 0x14B, 0x14C

PEN_NAME = "Elan marker input"
X_MAX, Y_MAX = 11180, 15360          # valeurs par défaut ; agrandies automatiquement si dépassées
PRESSURE_RAW_MAX = 4095
WIN_PRESSURE_MAX = 1024              # échelle de pression des stylets Windows

ORIENTATIONS = {"portrait": "Portrait",
                "left": "Paysage, haut de la tablette à gauche",
                "right": "Paysage, haut de la tablette à droite"}
AREAS = {"screen": "Tout l'écran, sans déformation (une bande de la tablette)",
         "tablet": "Toute la tablette, sans déformation (une zone de l'écran)",
         "stretch": "Toute la tablette sur tout l'écran (étiré)"}


@dataclass
class PenFrame:
    """État du stylet à la fin d'un rapport (SYN_REPORT)."""
    x: int = 0
    y: int = 0
    pressure: int = 0
    distance: int = 0
    tilt_x: int = 0
    tilt_y: int = 0
    in_range: bool = False      # stylet détecté (survol ou contact)
    touching: bool = False
    eraser: bool = False
    barrel: bool = False        # bouton latéral


class Decoder:
    """Transforme le flux binaire evdev en PenFrame (un par rapport complet)."""

    def __init__(self):
        self._buf = b""
        self._pen = False
        self._rubber = False
        self.state = PenFrame()

    def feed(self, data: bytes) -> list[PenFrame]:
        self._buf += data
        n = len(self._buf) // EVENT.size
        out: list[PenFrame] = []
        s = self.state
        for i in range(n):
            _sec, _usec, typ, code, val = EVENT.unpack_from(self._buf, i * EVENT.size)
            if typ == EV_ABS:
                if code == ABS_X:
                    s.x = val
                elif code == ABS_Y:
                    s.y = val
                elif code == ABS_PRESSURE:
                    s.pressure = val
                elif code == ABS_DISTANCE:
                    s.distance = val
                elif code == ABS_TILT_X:
                    s.tilt_x = val
                elif code == ABS_TILT_Y:
                    s.tilt_y = val
            elif typ == EV_KEY:
                if code == BTN_TOOL_PEN:
                    self._pen = bool(val)
                elif code == BTN_TOOL_RUBBER:
                    self._rubber = bool(val)
                elif code == BTN_TOUCH:
                    s.touching = bool(val)
                elif code in (BTN_STYLUS, BTN_STYLUS2):
                    s.barrel = bool(val)
            elif typ == EV_SYN:
                if code == SYN_REPORT:
                    s.in_range = self._pen or self._rubber
                    s.eraser = self._rubber
                    if not s.in_range:
                        s.touching = False
                    if not s.touching:
                        s.pressure = 0
                    out.append(PenFrame(**vars(s)))
                elif code == SYN_DROPPED:        # file d'événements débordée : on repart d'un état propre
                    self._pen = self._rubber = False
                    self.state = s = PenFrame()
        self._buf = self._buf[n * EVENT.size:]
        return out


# --------------------------------------------------------------- conversion
@dataclass
class Rect:
    left: int
    top: int
    width: int
    height: int


@dataclass
class Settings:
    orientation: str = "left"       # portrait | left | right
    area: str = "screen"            # screen | tablet | stretch
    pressure_full: int = 2048       # pression brute qui donne 100 % (plus petit = plus sensible)
    x_max: int = X_MAX
    y_max: int = Y_MAX


@dataclass
class Point:
    x: int
    y: int
    pressure: int            # 0..1024
    tilt_x: int              # degrés, -90..90 (positif = vers la droite)
    tilt_y: int              # degrés, -90..90 (positif = vers l'utilisateur)


class Mapper:
    """Coordonnées tablette -> pixels de l'écran choisi, selon l'orientation et la zone utilisée."""

    def __init__(self, settings: Settings, monitor: Rect):
        self.s = settings
        self.m = monitor
        self.learned = False      # vrai si une limite a été agrandie (à enregistrer)

    def _learn(self, f: PenFrame):
        if f.x > self.s.x_max:
            self.s.x_max = f.x
            self.learned = True
        if f.y > self.s.y_max:
            self.s.y_max = f.y
            self.learned = True

    def _uv(self, f: PenFrame) -> tuple[float, float, float]:
        """Position normalisée (0..1) dans le repère de l'utilisateur, et rapport largeur/hauteur de la tablette."""
        px = min(max(f.x / self.s.x_max, 0.0), 1.0)
        py = min(max(f.y / self.s.y_max, 0.0), 1.0)
        portrait_aspect = self.s.x_max / self.s.y_max
        if self.s.orientation == "left":       # haut de la tablette à gauche : Y va vers la droite, X vers le haut
            return py, 1.0 - px, 1.0 / portrait_aspect
        if self.s.orientation == "right":      # haut à droite : Y va vers la gauche, X vers le bas
            return 1.0 - py, px, 1.0 / portrait_aspect
        return px, py, portrait_aspect

    def _tilt(self, f: PenFrame) -> tuple[int, int]:
        tx, ty = f.tilt_x / 100.0, f.tilt_y / 100.0
        if self.s.orientation == "left":
            tx, ty = ty, -tx
        elif self.s.orientation == "right":
            tx, ty = -ty, tx
        clamp = lambda v: int(round(min(max(v, -90.0), 90.0)))  # noqa: E731
        return clamp(tx), clamp(ty)

    def map(self, f: PenFrame) -> Point:
        self._learn(f)
        u, v, t_aspect = self._uv(f)
        m = self.m
        m_aspect = m.width / m.height
        if self.s.area == "screen":
            # une bande de la tablette, de même forme que l'écran, couvre tout l'écran
            if t_aspect > m_aspect:            # tablette plus large : on n'utilise qu'une bande verticale
                k = m_aspect / t_aspect
                u = (u - (1 - k) / 2) / k
            else:
                k = t_aspect / m_aspect
                v = (v - (1 - k) / 2) / k
            u, v = min(max(u, 0.0), 1.0), min(max(v, 0.0), 1.0)
            x0, y0, w, h = m.left, m.top, m.width, m.height
        elif self.s.area == "tablet":
            # toute la tablette dans la plus grande zone de l'écran qui a sa forme
            if t_aspect > m_aspect:
                w, h = m.width, m.width / t_aspect
            else:
                w, h = m.height * t_aspect, m.height
            x0, y0 = m.left + (m.width - w) / 2, m.top + (m.height - h) / 2
        else:
            x0, y0, w, h = m.left, m.top, m.width, m.height
        x = int(round(x0 + u * (w - 1)))
        y = int(round(y0 + v * (h - 1)))
        p = 0
        if f.touching:
            if f.eraser:
                p = WIN_PRESSURE_MAX // 2          # la gomme renvoie toujours 4095 : pression moyenne fixe
            else:
                p = int(round(min(f.pressure / max(self.s.pressure_full, 1), 1.0) ** 0.8 * WIN_PRESSURE_MAX))
                p = max(p, 1)
        tx, ty = self._tilt(f)
        return Point(x, y, p, tx, ty)


# ------------------------------------------------------ suite d'actions stylet
@dataclass
class Action:
    kind: str                # enter | hover | down | move | up | leave
    point: Point
    eraser: bool = False
    barrel: bool = False


@dataclass
class Translator:
    """Suite de PenFrame -> actions dans l'ordre attendu par Windows (entrée, contact, sortie...)."""
    mapper: Mapper
    _in_range: bool = False
    _touching: bool = False
    _eraser: bool = False
    _last: Point = field(default_factory=lambda: Point(0, 0, 0, 0, 0))

    def step(self, f: PenFrame) -> list[Action]:
        out: list[Action] = []
        if not f.in_range:
            out += self.release()
            return out
        p = self.mapper.map(f)
        if self._in_range and f.eraser != self._eraser:     # pointe <-> gomme : Windows veut une sortie/entrée
            out += self.release()
        entered = not self._in_range
        if entered:
            out.append(Action("enter", p, f.eraser, f.barrel))
            self._in_range, self._eraser = True, f.eraser
        if f.touching and not self._touching:
            out.append(Action("down", p, f.eraser, f.barrel))
        elif f.touching:
            out.append(Action("move", p, f.eraser, f.barrel))
        elif self._touching:
            out.append(Action("up", p, f.eraser, f.barrel))
        elif not entered:                                    # l'entrée a déjà placé le stylet
            out.append(Action("hover", p, f.eraser, f.barrel))
        self._touching = f.touching
        self._last = p
        return out

    def release(self) -> list[Action]:
        """Stylet perdu (éloigné, câble débranché, arrêt) : relâche proprement."""
        out: list[Action] = []
        if self._touching:
            out.append(Action("up", self._last, self._eraser))
        if self._in_range:
            out.append(Action("leave", self._last, self._eraser))
        self._in_range = self._touching = False
        return out


# ---------------------------------------------------------------- SSH
HOST_DEFAULT = "10.11.99.1"
KEY = Path(os.environ.get("ENCRE_RM_KEY", Path.home() / ".ssh" / "encresync_remarkable"))
# Trouve le stylet par son nom (le numéro eventN peut changer), puis le lit. `exec` : le `cat` s'arrête avec ssh.
REMOTE_CMD = (f"d=$(grep -l '{PEN_NAME}' /sys/class/input/event*/device/name 2>/dev/null | head -n 1); "
              "d=${d%/device/name}; exec cat /dev/input/${d##*/}")


def ssh_bin() -> str | None:
    return os.environ.get("ENCRE_SSH") or shutil.which("ssh")


def stream_args(host: str = HOST_DEFAULT) -> list[str]:
    exe = ssh_bin()
    if not exe:
        raise FileNotFoundError("ssh")
    args = [exe, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2"]
    if KEY.exists():
        args += ["-i", str(KEY), "-o", "IdentitiesOnly=yes"]
    return args + [f"root@{host}", REMOTE_CMD]


def no_window() -> int:
    return 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW : pas de console qui clignote


def explain_ssh_error(stderr: str, code: int | None) -> str:
    e = stderr.lower()
    if "permission denied" in e or "publickey" in e:
        return "La tablette demande un mot de passe : installe la clé SSH (bouton ci-dessous, une seule fois)."
    if "identification has changed" in e:
        return "La tablette a une nouvelle identité (réinitialisation). Lance : ssh-keygen -R 10.11.99.1"
    if "timed out" in e or "no route" in e or "unreachable" in e or "refused" in e:
        return "Tablette injoignable : câble branché, tablette déverrouillée, mode développeur activé ?"
    if "no such file" in e:
        return "Stylet introuvable sur la tablette (version de l'OS non prévue)."
    return f"Connexion interrompue ({code}). {stderr.strip()[:160]}"


def install_key(host: str = HOST_DEFAULT) -> tuple[bool, str]:
    """Crée la clé si besoin, puis l'ajoute sur la tablette (une seule fois).

    ssh s'ouvre dans sa propre console Windows pour demander le mot de passe root : EncreSync ne le voit jamais.
    Seule écriture sur la tablette : une ligne dans /home/root/.ssh/authorized_keys (comme l'outil des fonds).
    """
    exe = ssh_bin()
    keygen = shutil.which("ssh-keygen")
    if not exe or not keygen:
        return False, ("Client OpenSSH introuvable : Paramètres Windows › Applications › Fonctionnalités "
                       "facultatives › ajouter « Client OpenSSH ».")
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([keygen, "-t", "ed25519", "-N", "", "-C", "encresync", "-f", str(KEY)],
                           capture_output=True, text=True, creationflags=no_window())
        if r.returncode != 0:
            return False, f"Création de la clé impossible : {r.stderr.strip()[:200]}"
    pub = KEY.with_name(KEY.name + ".pub").read_text(encoding="utf-8").strip()
    add = ("umask 077; mkdir -p /home/root/.ssh; read k; "
           "grep -qxF \"$k\" /home/root/.ssh/authorized_keys 2>/dev/null "
           "|| echo \"$k\" >> /home/root/.ssh/authorized_keys")
    flags = 0x00000010 if sys.platform == "win32" else 0          # CREATE_NEW_CONSOLE : fenêtre du mot de passe
    r = subprocess.run([exe, "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=8",
                        "-o", "NumberOfPasswordPrompts=3", f"root@{host}", add],
                       input=pub + "\n", text=True, capture_output=True, creationflags=flags)
    if r.returncode != 0:
        return False, explain_ssh_error(r.stderr, r.returncode)
    return True, "Clé installée : la tablette graphique démarre maintenant sans mot de passe."


def start_stream(host: str = HOST_DEFAULT) -> subprocess.Popen:
    return subprocess.Popen(stream_args(host), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, bufsize=0, creationflags=no_window())
