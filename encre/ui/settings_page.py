"""Page « Réglages »."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import app_dir, set_launch_at_login
from ..places import cloud_folders, is_dangerous_root, obsidian_vaults
from ..sync import INTERNAL
from ..workers import (
    TestKeysWorker,
)
from .widgets import LANGS, card, label, open_path

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class SettingsPage(QWidget):
    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        cfg = win.cfg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("root")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(16)
        lay.addWidget(label("Réglages", "h1"))

        # --- Synchro
        c, cl = card()
        cl.addWidget(label("Synchronisation", "h2"))
        self.sync_dir = self._path_row(cl, "Dossier sur le PC", cfg.sync_dir, menu=self._cloud_menu)
        cl.addWidget(label("Lier à tes comptes : « Raccourcis » propose les dossiers Google Drive, OneDrive et "
                           "Dropbox détectés sur ce PC. Tes notes partent alors dans ton cloud "
                           "(aucun mot de passe n'est demandé ni stocké).", "hint", True))
        self.auto = QCheckBox("Synchroniser automatiquement dès que la tablette est branchée")
        self.auto.setChecked(cfg.auto_sync_on_connect)
        self.pdf = QCheckBox("Exporter en PDF (notes + annotations, lisible partout)")
        self.pdf.setChecked(cfg.export_pdf)
        self.rmdoc = QCheckBox("Garder l'archive native .rmdoc "
                               "(sauvegarde fidèle, conversion texte sans retélécharger)")
        self.rmdoc.setChecked(cfg.export_rmdoc)
        self.delete = QCheckBox("Retirer du PC ce qui a été supprimé de la tablette (copie gardée dans la corbeille)")
        self.delete.setChecked(cfg.delete_removed)
        self.tags_on = QCheckBox("Étiquettes de la tablette : signets dans les PDF + index « Étiquettes.html »")
        self.tags_on.setChecked(cfg.tags_enabled)
        self.tags_on.setToolTip("Les étiquettes de page (Exercice 1, Rappels…) deviennent des signets cliquables. "
                                "Les pages du PDF ne changent pas.")
        for w in (self.auto, self.pdf, self.rmdoc, self.tags_on, self.delete):
            cl.addWidget(w)
        kr = QHBoxLayout()
        kr.addWidget(label("Conserver l'historique des versions et la corbeille pendant"))
        self.keep = QComboBox()
        for d in (7, 14, 30, 60, 90, 180, 365):
            self.keep.addItem(f"{d} jours", d)
        if self.keep.findData(cfg.keep_days) < 0:
            self.keep.addItem(f"{cfg.keep_days} jours", cfg.keep_days)
        self.keep.setCurrentIndex(self.keep.findData(cfg.keep_days))
        kr.addWidget(self.keep)
        kr.addStretch()
        cl.addLayout(kr)
        lay.addWidget(c)

        # --- Texte
        c, cl = card()
        cl.addWidget(label("Écriture → texte (MyScript)", "h2"))
        cl.addWidget(label("Crée un compte gratuit sur developer.myscript.com, ajoute une application, "
                           "puis colle sa clé d'application et sa clé HMAC. Seules les pages nouvelles ou "
                           "modifiées sont envoyées (économie de quota). Les clés sont chiffrées par Windows.",
                           "hint", True))
        self.text_on = QCheckBox("Activer la conversion en texte")
        self.text_on.setChecked(cfg.text_enabled)
        self.text_auto = QCheckBox("Convertir automatiquement les carnets modifiés après chaque synchro")
        self.text_auto.setChecked(cfg.text_auto_after_sync)
        self.text_on.toggled.connect(self.text_auto.setEnabled)
        self.text_auto.setEnabled(cfg.text_enabled)
        cl.addWidget(self.text_on)
        cl.addWidget(self.text_auto)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        self.app_key = QLineEdit(cfg.myscript_app_key)
        self.app_key.setEchoMode(QLineEdit.Password)
        self.hmac_key = QLineEdit(cfg.myscript_hmac_key)
        self.hmac_key.setEchoMode(QLineEdit.Password)
        self.lang = QComboBox()
        for name, code in LANGS:
            self.lang.addItem(name, code)
        self.lang.setCurrentIndex(max(self.lang.findData(cfg.myscript_lang), 0))
        g.addWidget(label("Clé d'application"), 0, 0)
        g.addWidget(self.app_key, 0, 1)
        g.addWidget(label("Clé HMAC"), 1, 0)
        g.addWidget(self.hmac_key, 1, 1)
        g.addWidget(label("Langue d'écriture"), 2, 0)
        g.addWidget(self.lang, 2, 1)
        cl.addLayout(g)
        self.text_dir = self._path_row(cl, "Dossier des textes (.md)", cfg.text_dir,
                                       placeholder="Par défaut : <dossier synchro>/_Texte — ou ton coffre Obsidian",
                                       menu=self._obsidian_menu)
        tr = QHBoxLayout()
        tb = QPushButton("Tester les clés")
        tb.clicked.connect(self.test_keys)
        tr.addWidget(tb)
        self.test_res = label("", "hint", True)
        tr.addWidget(self.test_res, 1)
        cl.addLayout(tr)
        lay.addWidget(c)

        # --- Système
        c, cl = card()
        cl.addWidget(label("Système", "h2"))
        self.login = QCheckBox("Lancer au démarrage de Windows (réduit dans la barre des tâches)")
        self.login.setChecked(cfg.launch_at_login)
        self.minimized = QCheckBox("Démarrer réduit")
        self.minimized.setChecked(cfg.start_minimized)
        cl.addWidget(self.login)
        cl.addWidget(self.minimized)
        lr = QHBoxLayout()
        lb = QPushButton("Ouvrir le journal technique")
        lb.clicked.connect(lambda: open_path(app_dir() / "encresync.log"))
        lr.addWidget(lb)
        lr.addStretch()
        cl.addLayout(lr)
        cl.addWidget(label(f"EncreSync {__version__} · Adresse tablette : {cfg.device_host} · "
                           "Ne modifie jamais rien sur la tablette, sauf ajouter les fichiers que tu envoies.",
                           "hint", True))
        lay.addWidget(c)
        lay.addWidget(win.updates.build_card())

        sr = QHBoxLayout()
        sr.addStretch()
        self.saved = label("", "hint")
        sr.addWidget(self.saved)
        save = QPushButton("Enregistrer")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        sr.addWidget(save)
        lay.addLayout(sr)
        lay.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll)

    def _path_row(self, parent_lay, title: str, value: str, placeholder: str = "", menu=None) -> QLineEdit:
        parent_lay.addWidget(label(title, "muted"))
        r = QHBoxLayout()
        e = QLineEdit(value)
        e.setPlaceholderText(placeholder)
        r.addWidget(e, 1)
        if menu is not None:
            tb = QToolButton()
            tb.setText("Raccourcis")
            tb.setPopupMode(QToolButton.InstantPopup)
            m = QMenu(tb)
            m.aboutToShow.connect(lambda m=m, e=e: menu(m, e))
            tb.setMenu(m)
            r.addWidget(tb)
        b = QPushButton("Choisir…")
        b.clicked.connect(lambda: (d := QFileDialog.getExistingDirectory(self, title, e.text() or str(Path.home())))
                          and e.setText(d))
        r.addWidget(b)
        parent_lay.addLayout(r)
        return e

    def _fill_menu(self, m: QMenu, e: QLineEdit, items: list, empty: str):
        m.clear()
        if not items:
            a = m.addAction(empty)
            a.setEnabled(False)
            return
        for lab, p in items:
            target = p / "Tablette"
            a = m.addAction(f"{lab}  —  {target}")
            a.triggered.connect(lambda _=False, t=target: e.setText(str(t)))

    def _cloud_menu(self, m: QMenu, e: QLineEdit):
        self._fill_menu(m, e, cloud_folders(), "Aucun dossier Google Drive / OneDrive / Dropbox détecté")

    def _obsidian_menu(self, m: QMenu, e: QLineEdit):
        self._fill_menu(m, e, obsidian_vaults(), "Aucun coffre Obsidian détecté")

    def test_keys(self):
        self.test_res.setText("Test en cours…")
        self._tw = TestKeysWorker(self.app_key.text(), self.hmac_key.text(), self.lang.currentData())
        self._tw.done.connect(lambda ok, msg: self.test_res.setText(("✓ " if ok else "✗ ") + msg))
        self._tw.start()

    def _check_dir(self, new: str, old: str, what: str) -> bool:
        if not new or Path(new) == Path(old):
            return True
        p = Path(new)
        if is_dangerous_root(p):
            QMessageBox.warning(self, what, f"« {p} » est trop général. Choisis un dossier dédié, "
                                            "par exemple un sous-dossier « Tablette ».")
            return False
        try:
            busy = p.is_dir() and any(x.name != INTERNAL for x in p.iterdir())
        except OSError:
            busy = False
        if busy and not (p / INTERNAL).exists():
            r = QMessageBox.question(self, what, f"« {p} » contient déjà des fichiers.\n\nEncreSync ne les "
                                                 "supprimera jamais : un fichier qui porterait le même nom qu'une "
                                                 "note serait mis de côté dans la corbeille. Continuer ?")
            return r == QMessageBox.Yes
        return True

    def save(self):
        c = self.win.cfg
        new_dir = self.sync_dir.text().strip() or c.sync_dir
        if not self._check_dir(new_dir, c.sync_dir, "Dossier de synchro"):
            return
        if self.win.busy() and Path(new_dir) != Path(c.sync_dir):
            QMessageBox.information(self, "Dossier de synchro", "Attends la fin de la synchro pour changer de dossier.")
            return
        c.sync_dir = new_dir
        c.auto_sync_on_connect = self.auto.isChecked()
        c.export_pdf = self.pdf.isChecked()
        c.export_rmdoc = self.rmdoc.isChecked()
        if not (c.export_pdf or c.export_rmdoc):
            c.export_pdf = True
            self.pdf.setChecked(True)
        c.tags_enabled = self.tags_on.isChecked()
        c.delete_removed = self.delete.isChecked()
        c.keep_days = int(self.keep.currentData())
        c.text_enabled = self.text_on.isChecked()
        c.text_auto_after_sync = self.text_auto.isChecked()
        c.myscript_app_key = self.app_key.text().strip()
        c.myscript_hmac_key = self.hmac_key.text().strip()
        c.myscript_lang = self.lang.currentData()
        c.text_dir = self.text_dir.text().strip()
        c.start_minimized = self.minimized.isChecked()
        if c.launch_at_login != self.login.isChecked():
            c.launch_at_login = self.login.isChecked()
            try:
                set_launch_at_login(c.launch_at_login)
            except Exception as e:
                QMessageBox.warning(self, "Démarrage", f"Impossible de modifier le démarrage automatique : {e}")
        c.save()
        self.saved.setText("Enregistré ✓")
        QTimer.singleShot(2500, lambda: self.saved.setText(""))
        self.win.library.refresh()


# =============================================================== fenêtre
