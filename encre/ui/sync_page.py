"""Page « Synchronisation » : état de la tablette, progression, bilan."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..style import ACCENT_OK, dot
from ..sync import INTERNAL
from .widgets import card, human_mb, label, open_path

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class SyncPage(QWidget):
    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(16)
        lay.addWidget(label("Synchronisation", "h1"))

        c, cl = card()
        top = QHBoxLayout()
        self.status_dot = QLabel()
        self.status = label("Recherche de la tablette…", "big")
        top.addWidget(self.status_dot)
        top.addWidget(self.status, 1)
        self.stop_btn = QPushButton("Arrêter")
        self.stop_btn.clicked.connect(win.stop_sync)
        self.stop_btn.hide()
        top.addWidget(self.stop_btn)
        self.btn = QPushButton("Synchroniser maintenant")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(win.start_sync)
        top.addWidget(self.btn)
        cl.addLayout(top)
        self.sub = label("Branche la tablette en USB-C, déverrouille-la, puis active "
                         "Paramètres › Stockage › Interface web USB. Selon la version de l'OS, "
                         "ce réglage est à réactiver à chaque branchement.", "muted", True)
        cl.addWidget(self.sub)
        cl.addSpacing(6)
        self.phase = label("", "hint")
        cl.addWidget(self.phase)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        cl.addWidget(self.bar)
        self.current = label("", "hint")
        cl.addWidget(self.current)
        lay.addWidget(c)

        stats = QHBoxLayout()
        self.stat_labels = {}
        for key, title in (("downloaded", "Mis à jour"), ("skipped", "Déjà à jour"),
                           ("moved", "Déplacés"), ("errors", "Erreurs")):
            sc, sl = card()
            v = label("–", "h1")
            sl.addWidget(v)
            sl.addWidget(label(title, "muted"))
            self.stat_labels[key] = v
            stats.addWidget(sc)
        lay.addLayout(stats)

        lay.addWidget(label("Journal", "h2"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        lay.addWidget(self.log, 1)

        row = QHBoxLayout()
        b = QPushButton("Ouvrir le dossier synchronisé")
        b.clicked.connect(lambda: open_path(Path(win.cfg.sync_dir)))
        row.addWidget(b)
        b2 = QPushButton("Historique et corbeille")
        b2.setToolTip("Anciennes versions et fichiers retirés, gardés plusieurs jours par sécurité")
        b2.clicked.connect(lambda: open_path(Path(win.cfg.sync_dir) / INTERNAL))
        row.addWidget(b2)
        row.addStretch()
        self.last = label("", "hint")
        row.addWidget(self.last)
        lay.addLayout(row)

    def set_connected(self, ok: bool, busy: bool):
        self.status_dot.setPixmap(dot(ACCENT_OK if ok else "#C9C5BD", 12))
        self.status.setText("Tablette connectée" if ok else "Tablette non détectée")
        self.sub.setVisible(not ok)
        self.btn.setEnabled(ok and not busy)
        self.stop_btn.setVisible(busy)

    def on_progress(self, i: int, total: int, name: str, frac: float, done_bytes: int):
        frac = max(0.0, min(frac, 1.0))
        overall = ((i - 1) + frac) / total if total else 1.0
        self.bar.setValue(int(overall * 1000))
        detail = f"{int(frac * 100)} %" if frac > 0 else ("rendu sur la tablette…" if done_bytes == 0
                                                          else human_mb(done_bytes))
        self.current.setText(f"{i} / {total}  ·  {name}  ·  {detail}")
