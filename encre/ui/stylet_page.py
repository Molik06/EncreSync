"""Page « Tablette graphique » : le stylet de la Paper Pro pilote le PC (USB, lecture seule)."""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import stylet
from ..style import ACCENT_ERR, ACCENT_OK, MUTED, dot
from .widgets import card, label

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class StyletWorker(QThread):
    status = Signal(str, str)        # texte, état : ok | wait | err
    rate = Signal(int)               # rapports par seconde
    learned = Signal(int, int)       # nouvelles limites X / Y mesurées

    def __init__(self, host: str, mode: str, settings: stylet.Settings, monitor: stylet.Rect):
        super().__init__()
        self.host, self.mode = host, mode
        self._settings, self._monitor = settings, monitor
        self._pending: tuple | None = None
        self._lock = threading.Lock()
        self._stop = False
        self.proc = None

    def apply(self, settings: stylet.Settings, monitor: stylet.Rect) -> None:
        with self._lock:
            self._pending = (settings, monitor)

    def stop(self) -> None:
        self._stop = True
        p = self.proc
        if p is not None and p.poll() is None:
            p.kill()

    def run(self):
        from ..stylet_win import make_injector
        try:
            inj, real_mode = make_injector(self.mode)
        except Exception as e:                      # hors Windows / API absente
            self.status.emit(f"Injection impossible sur ce PC : {e}", "err")
            return
        if real_mode != self.mode:
            self.status.emit("Stylet Windows indisponible sur ce PC : mode souris utilisé.", "wait")
        tr = stylet.Translator(stylet.Mapper(self._settings, self._monitor))
        try:
            while not self._stop:
                fatal = self._session(tr, inj, real_mode)
                for a in tr.release():
                    inj.send(a)
                if tr.mapper.learned:
                    self.learned.emit(tr.mapper.s.x_max, tr.mapper.s.y_max)
                    tr.mapper.learned = False
                if fatal or self._stop:
                    break
                for _ in range(30):                 # tablette débranchée : nouvel essai toutes les 3 s
                    if self._stop:
                        break
                    time.sleep(0.1)
        finally:
            inj.close()

    def _session(self, tr: stylet.Translator, inj, mode: str) -> bool:
        """Une connexion SSH. Renvoie True si l'erreur ne se réglera pas toute seule (clé manquante...)."""
        try:
            self.proc = p = stylet.start_stream(self.host)
        except FileNotFoundError:
            self.status.emit("Client OpenSSH introuvable : Paramètres Windows › Applications › "
                             "Fonctionnalités facultatives › « Client OpenSSH ».", "err")
            return True
        dec = stylet.Decoder()
        fd = p.stdout.fileno()
        frames, t0, started = 0, time.monotonic(), False
        self.status.emit("Connexion à la tablette…", "wait")
        while not self._stop:
            try:
                data = os.read(fd, 4096)            # rend ce qui est arrivé, sans attendre un bloc plein
            except OSError:
                break
            if not data:
                break
            if not started:
                started = True
                self.status.emit("Stylet actif" + (" (souris)" if mode == "mouse" else ""), "ok")
            with self._lock:
                if self._pending:
                    s, m = self._pending
                    s.x_max, s.y_max = max(s.x_max, tr.mapper.s.x_max), max(s.y_max, tr.mapper.s.y_max)
                    tr.mapper = stylet.Mapper(s, m)
                    self._pending = None
            for f in dec.feed(data):
                frames += 1
                for a in tr.step(f):
                    try:
                        inj.send(a)
                    except OSError as e:
                        log.warning("Injection refusée : %s", e)
            now = time.monotonic()
            if now - t0 >= 1.0:
                self.rate.emit(int(frames / (now - t0)))
                frames, t0 = 0, now
        try:
            p.kill()
            err = p.stderr.read().decode("utf-8", "replace")
            p.wait(3)
        except Exception:
            err = ""
        self.rate.emit(0)
        if self._stop:
            return True
        msg = stylet.explain_ssh_error(err, p.returncode)
        fatal = "mot de passe" in msg or "OpenSSH" in msg or "introuvable" in msg or "identité" in msg
        log.info("Tablette graphique : %s", msg)
        self.status.emit(msg if fatal else msg + " Nouvel essai automatique…", "err" if fatal else "wait")
        return fatal


class KeyWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, host: str):
        super().__init__()
        self.host = host

    def run(self):
        try:
            ok, msg = stylet.install_key(self.host)
        except Exception as e:
            ok, msg = False, f"Échec : {e}"
        self.done.emit(ok, msg)


class StyletPage(QWidget):
    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        cfg = win.cfg
        self.worker: StyletWorker | None = None
        self.key_worker: KeyWorker | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(16)
        lay.addWidget(label("Tablette graphique", "h1"))

        c, cl = card()
        top = QHBoxLayout()
        self.dot = QLabel()
        self.state = label("Arrêtée", "big")
        top.addWidget(self.dot)
        top.addWidget(self.state, 1)
        self.rate = label("", "hint")
        top.addWidget(self.rate)
        self.btn = QPushButton("Démarrer")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(self.toggle)
        top.addWidget(self.btn)
        cl.addLayout(top)
        self.detail = label("Le stylet de la Paper Pro devient un stylet pour le PC : pression, inclinaison, "
                            "survol et gomme. Ouvre un carnet vierge sur la tablette : elle continue d'afficher "
                            "ce que tu traces.", "muted", True)
        cl.addWidget(self.detail)
        lay.addWidget(c)

        c, cl = card()
        cl.addWidget(label("Réglages", "h2"))
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        self.mode = QComboBox()
        self.mode.addItem("Stylet Windows (pression, inclinaison, gomme)", "pen")
        self.mode.addItem("Souris (pointe = clic, bouton latéral = clic droit)", "mouse")
        self.monitor = QComboBox()
        self.orientation = QComboBox()
        for k, v in stylet.ORIENTATIONS.items():
            self.orientation.addItem(v, k)
        self.area = QComboBox()
        for k, v in stylet.AREAS.items():
            self.area.addItem(v, k)
        self.sens = QSlider(Qt.Orientation.Horizontal)
        self.sens.setRange(0, 100)
        self.sens.setToolTip("À droite : un appui léger suffit pour un trait épais")
        rows = (("Mode", self.mode), ("Écran", self.monitor), ("Tenue de la tablette", self.orientation),
                ("Zone utilisée", self.area), ("Sensibilité à la pression", self.sens))
        for i, (name, w) in enumerate(rows):
            g.addWidget(label(name), i, 0)
            g.addWidget(w, i, 1)
        g.setColumnStretch(1, 1)
        cl.addLayout(g)
        self._select(self.mode, cfg.stylet_mode)
        self._select(self.orientation, cfg.stylet_orientation)
        self._select(self.area, cfg.stylet_area)
        self.sens.setValue(self._sens_from_full(cfg.stylet_pressure_full))
        self.refresh_monitors()
        for w in (self.mode, self.monitor, self.orientation, self.area):
            w.currentIndexChanged.connect(self.on_settings)
        self.sens.valueChanged.connect(self.on_settings)
        lay.addWidget(c)

        c, cl = card()
        cl.addWidget(label("Avant la première utilisation", "h2"))
        cl.addWidget(label("1. Mode développeur activé sur la tablette "
                           "(déjà fait si tu utilises les fonds de veille).\n"
                           "2. Clé SSH installée une fois : la connexion se fait ensuite sans mot de passe. "
                           "Une console s'ouvre et demande le mot de passe root (Paramètres › Aide › "
                           "Informations sur le logiciel › Copyrights and Licenses). EncreSync ne le voit pas.\n"
                           "Rien d'autre n'est écrit sur la tablette : EncreSync lit seulement le stylet.",
                           "muted", True))
        kr = QHBoxLayout()
        self.key_btn = QPushButton("Installer la clé SSH")
        self.key_btn.clicked.connect(self.install_key)
        kr.addWidget(self.key_btn)
        self.key_state = label("", "hint", True)
        kr.addWidget(self.key_state, 1)
        cl.addLayout(kr)
        lay.addWidget(c)
        lay.addStretch()
        self._update_key_state()
        self._set_state("Arrêtée", "off")

    # ---------------------------------------------------------- réglages
    @staticmethod
    def _select(box: QComboBox, value):
        i = box.findData(value)
        if i >= 0:
            box.setCurrentIndex(i)

    @staticmethod
    def _sens_from_full(full: int) -> int:     # 4095 (peu sensible) .. 512 (très sensible) -> 0..100
        return int(round((4095 - min(max(full, 512), 4095)) / (4095 - 512) * 100))

    @staticmethod
    def _full_from_sens(v: int) -> int:
        return int(round(4095 - v / 100 * (4095 - 512)))

    def refresh_monitors(self):
        from ..stylet_win import monitors
        self._monitors = monitors()
        self.monitor.blockSignals(True)
        self.monitor.clear()
        for i, (_name, r, primary) in enumerate(self._monitors):
            self.monitor.addItem(f"Écran {i + 1}{' (principal)' if primary else ''} · {r.width} × {r.height}", i)
        self.monitor.setCurrentIndex(min(max(self.win.cfg.stylet_monitor, 0), len(self._monitors) - 1))
        self.monitor.blockSignals(False)

    def _settings(self) -> tuple[stylet.Settings, stylet.Rect]:
        cfg = self.win.cfg
        s = stylet.Settings(orientation=cfg.stylet_orientation, area=cfg.stylet_area,
                            pressure_full=cfg.stylet_pressure_full, x_max=cfg.stylet_x_max, y_max=cfg.stylet_y_max)
        idx = min(max(cfg.stylet_monitor, 0), len(self._monitors) - 1)
        return s, self._monitors[idx][1]

    def on_settings(self, *_):
        cfg = self.win.cfg
        cfg.stylet_mode = self.mode.currentData()
        cfg.stylet_monitor = self.monitor.currentData() or 0
        cfg.stylet_orientation = self.orientation.currentData()
        cfg.stylet_area = self.area.currentData()
        cfg.stylet_pressure_full = self._full_from_sens(self.sens.value())
        cfg.save()
        if self.running():
            if self.worker.mode != cfg.stylet_mode:        # changement de mode : on relance
                self.stop()
                self.start()
            else:
                self.worker.apply(*self._settings())

    # ---------------------------------------------------------- marche / arrêt
    def running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def toggle(self):
        self.stop() if self.running() else self.start()

    def start(self):
        if self.running():
            return
        if sys.platform != "win32":
            self._set_state("Disponible seulement sous Windows", "err")
            return
        self.refresh_monitors()
        self.worker = StyletWorker(self.win.cfg.device_host, self.win.cfg.stylet_mode, *self._settings())
        self.worker.status.connect(self._on_status)
        self.worker.rate.connect(lambda n: self.rate.setText(f"{n} rapports/s" if n else ""))
        self.worker.learned.connect(self._on_learned)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()
        self.btn.setText("Arrêter")
        self.win.stylet_changed(True)

    def stop(self):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(5000)

    def _on_finished(self):
        self.btn.setText("Démarrer")
        if not self.state.property("err"):
            self._set_state("Arrêtée", "off")
        self.rate.setText("")
        self.win.stylet_changed(False)

    def _on_learned(self, x_max: int, y_max: int):
        cfg = self.win.cfg
        cfg.stylet_x_max, cfg.stylet_y_max = max(cfg.stylet_x_max, x_max), max(cfg.stylet_y_max, y_max)
        cfg.save()

    def _on_status(self, text: str, kind: str):
        self._set_state(text, kind)

    def _set_state(self, text: str, kind: str):
        color = {"ok": ACCENT_OK, "err": ACCENT_ERR, "wait": "#B7812A"}.get(kind, "#C9C5BD")
        self.dot.setPixmap(dot(color, 12))
        self.state.setText(text)
        self.state.setProperty("err", kind == "err")
        self.state.setStyleSheet(f"color: {ACCENT_ERR};" if kind == "err" else "")

    # ---------------------------------------------------------- clé SSH
    def _update_key_state(self):
        ok = stylet.KEY.exists()
        self.key_state.setText("Clé présente sur ce PC." if ok else "Aucune clé sur ce PC pour l'instant.")
        self.key_state.setStyleSheet(f"color: {ACCENT_OK if ok else MUTED};")

    def install_key(self):
        if self.key_worker is not None and self.key_worker.isRunning():
            return
        self.key_btn.setEnabled(False)
        self.key_state.setText("Tape le mot de passe root dans la console qui vient de s'ouvrir…")
        self.key_worker = KeyWorker(self.win.cfg.device_host)
        self.key_worker.done.connect(self._key_done)
        self.key_worker.start()

    def _key_done(self, ok: bool, msg: str):
        self.key_btn.setEnabled(True)
        self.key_state.setText(msg)
        self.key_state.setStyleSheet(f"color: {ACCENT_OK if ok else ACCENT_ERR};")
