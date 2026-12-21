"""Mises à jour côté interface : vérification périodique, proposition, téléchargement, redémarrage."""
from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
)

from .. import __version__
from ..config import APP_NAME
from ..updater import (
    CHECK_EVERY_S,
    EXE_NAME,
    GitHub,
    Release,
    UpdateError,
    UpdateSettings,
    backup_dir,
    backup_version,
    cleanup_updates,
    is_newer,
    launch_detached,
    managed_root,
    safe_extract,
    selftest_app,
    staged_app,
    take_last_result,
    updates_dir,
    valid_repo,
)
from .widgets import card, label

log = logging.getLogger("encre")


class UpdateWorker(QThread):
    checked = Signal(object, str, str)      # Release | None, type d'erreur, message
    progress = Signal(int, int)
    staged = Signal(bool, str, str, str)    # ok, type d'erreur, message, dossier de la version prête

    def __init__(self, settings: UpdateSettings, mode: str, release: Optional[Release] = None,
                 rollback_from: Optional[Path] = None):
        super().__init__()
        self.repo = settings.repo
        self.mode, self.release, self.rollback_from = mode, release, rollback_from
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self.mode == "check":
                self.checked.emit(GitHub(self.repo).latest(), "", "")
                return
            d = updates_dir()
            if self.mode == "download":
                rel = self.release
                z = GitHub(self.repo).download(rel, d / rel.zip_name, self.progress.emit,
                                                          lambda: self._cancel)
                stage = safe_extract(z, d / f"staging-{rel.version}")
                z.unlink(missing_ok=True)
            else:                                   # retour à la version précédente, gardée à côté
                stage = d / "staging-rollback"
                shutil.rmtree(stage, ignore_errors=True)
                shutil.copytree(self.rollback_from, stage / APP_NAME)
            app = staged_app(stage)
            selftest_app(app)
            self.staged.emit(True, "", "", str(app))
        except UpdateError as e:
            if self.mode == "check":
                self.checked.emit(None, e.kind, str(e))
            else:
                self.staged.emit(False, e.kind, str(e), "")
        except Exception as e:                      # filet de sécurité : jamais de plantage de l'appli
            log.exception("Mise à jour")
            if self.mode == "check":
                self.checked.emit(None, "error", f"Erreur inattendue : {e}")
            else:
                self.staged.emit(False, "error", f"Erreur inattendue : {e}", "")


class Updates(QObject):
    """Vérifie au démarrage puis toutes les 6 h ; ne remplace jamais rien pendant une synchro ou un envoi."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.s = UpdateSettings.load()
        self.root = managed_root()
        self.worker: Optional[UpdateWorker] = None
        self.release: Optional[Release] = None
        self._silent = True
        self._pending: Optional[tuple] = None           # ("download", Release) ou ("rollback", Path)
        self._offer_from_tray: Optional[Release] = None
        self._dlg: Optional[QProgressDialog] = None
        self.status_lbl = None
        self.timer = QTimer(self)
        self.timer.setInterval(3600 * 1000)
        self.timer.timeout.connect(self._maybe_check)
        self.timer.start()
        if self.enabled:
            QTimer.singleShot(20_000, self._maybe_check)
            QTimer.singleShot(30_000, lambda: cleanup_updates(self.root))

    # ------------------------------------------------------------- état
    @property
    def enabled(self) -> bool:
        return self.root is not None and valid_repo(self.s.repo)

    def _set_status(self, text: str):
        if self.status_lbl is not None:
            self.status_lbl.setText(text)

    def _busy(self) -> bool:
        return (self.worker is not None and self.worker.isRunning()) or self.win.any_busy()

    # ------------------------------------------------------------- vérification
    def _maybe_check(self):
        if self.enabled and self.s.auto_check and time.time() - self.s.last_check >= CHECK_EVERY_S - 60:
            self.check(silent=True)

    def check(self, silent: bool = False):
        if not self.enabled:
            if not silent:
                QMessageBox.information(self.win, "Mises à jour", self._disabled_reason())
            return
        if self.worker is not None and self.worker.isRunning():
            return
        self._silent = silent
        self._set_status("Recherche d'une nouvelle version…")
        self.worker = UpdateWorker(self.s, "check")
        self.worker.checked.connect(self._checked)
        self.worker.start()

    def _checked(self, rel: Optional[Release], kind: str, msg: str):
        self.s.last_check = time.time()
        self._save()
        when = datetime.now().strftime("%H:%M")
        if rel is None:
            self._set_status(f"✗ {msg}")
            if not self._silent:
                QMessageBox.warning(self.win, "Mises à jour", msg)
            return
        self.release = rel
        self.s.last_seen = rel.version
        self._save()
        if not is_newer(rel.version):
            self._set_status(f"✓ À jour — version {__version__} (vérifié à {when})")
            if not self._silent:
                QMessageBox.information(self.win, "Mises à jour", f"EncreSync est à jour (version {__version__}).")
            return
        self._set_status(f"Nouvelle version {rel.version} disponible (tu as la {__version__}).")
        if self._silent and rel.version == self.s.skipped:
            return
        if self._silent and not self.win.isVisible():
            self._offer_from_tray = rel
            self.win.notify("Mise à jour disponible", f"EncreSync {rel.version} — clique ici pour l'installer.")
            return
        self.offer(rel)

    def tray_message_clicked(self):
        rel, self._offer_from_tray = self._offer_from_tray, None
        if rel is not None:
            self.win.show_normal()
            self.offer(rel)

    def offer(self, rel: Release):
        notes = rel.notes.strip()
        if len(notes) > 900:
            notes = notes[:900].rsplit("\n", 1)[0] + "\n…"
        box = QMessageBox(self.win)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("Mise à jour disponible")
        box.setText(f"<b>EncreSync {rel.version}</b> est disponible (tu as la {__version__}).")
        box.setInformativeText((notes + "\n\n" if notes else "") +
                               "Tes notes, tes réglages et la tablette ne sont pas touchés. "
                               "EncreSync se ferme puis se rouvre tout seul (quelques secondes).")
        now = box.addButton("Mettre à jour maintenant", QMessageBox.AcceptRole)
        box.addButton("Plus tard", QMessageBox.RejectRole)
        skip = box.addButton("Ignorer cette version", QMessageBox.DestructiveRole)
        box.setDefaultButton(now)
        box.exec()
        if box.clickedButton() is now:
            self.start(("download", rel))
        elif box.clickedButton() is skip:
            self.s.skipped = rel.version
            self._save()

    # ------------------------------------------------------------- téléchargement et application
    def start(self, job: tuple):
        if self._busy():
            self._pending = job
            self.win.notify("Mise à jour en attente", "Elle démarrera à la fin de la synchro ou de l'envoi en cours.")
            self._set_status("Mise à jour en attente de la fin de la synchro…")
            return
        kind, arg = job
        if kind == "download":
            self.worker = UpdateWorker(self.s, "download", release=arg)
            title = f"Téléchargement d'EncreSync {arg.version}…"
        else:
            self.worker = UpdateWorker(self.s, "rollback", rollback_from=arg)
            title = "Préparation de la version précédente…"
        dlg = QProgressDialog(title, "Annuler", 0, 1000, self.win)
        dlg.setWindowTitle("Mise à jour")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(self.worker.cancel)
        bar = QProgressBar()
        bar.setTextVisible(False)              # barre fine : le « 40 % » s'écrasait dessus
        dlg.setBar(bar)
        if kind != "download":
            dlg.setRange(0, 0)
        self._dlg = dlg

        def prog(done: int, total: int):
            if total:
                dlg.setValue(int(done * 1000 / total))
                dlg.setLabelText(f"{title}\n{done / 1e6:.1f} / {total / 1e6:.1f} Mo")
                if done >= total:
                    dlg.setLabelText("Vérification de la nouvelle version (empreinte, auto-test)…")
                    dlg.setRange(0, 0)
                    dlg.setCancelButton(None)

        self.worker.progress.connect(prog)
        self.worker.staged.connect(self._staged)
        self.worker.start()
        dlg.show()

    def _staged(self, ok: bool, kind: str, msg: str, app: str):
        if self._dlg is not None:
            self._dlg.close()
            self._dlg = None
        if not ok:
            if kind != "cancel":
                self._set_status(f"✗ {msg}")
                QMessageBox.warning(self.win, "Mise à jour", msg)
            return
        if self.win.any_busy():                 # une synchro a démarré entre-temps : on attend
            self._pending = ("apply", Path(app))
            self._set_status("Mise à jour prête : installation à la fin de la synchro…")
            return
        self._apply(Path(app))

    def _apply(self, app: Path):
        if self.root is None:
            return
        log.info("Mise à jour : relance via %s", app)
        try:
            launch_detached([app / EXE_NAME, "--apply-update", "--target", str(self.root), "--wait-pid",
                             str(os.getpid()), "--from-version", __version__])
        except OSError as e:
            QMessageBox.warning(self.win, "Mise à jour", f"Impossible de lancer la mise à jour : {e}")
            return
        self.win.quit()

    def on_idle(self):
        """Appelé à la fin d'une synchro/d'un envoi : lance ce qui attendait."""
        if self._pending is None or self._busy():
            return
        job, self._pending = self._pending, None
        if job[0] == "apply":
            self._apply(job[1])
        else:
            self.start(job)

    def rollback(self):
        if self.root is None:
            return
        ver = backup_version(self.root)
        if not ver:
            return
        r = QMessageBox.question(self.win, "Version précédente",
                                 f"Revenir à EncreSync {ver} ? (Tu as la {__version__}.)\n\n"
                                 "Tes notes et tes réglages ne sont pas touchés.")
        if r == QMessageBox.Yes:
            if self.release is not None and self.release.version != ver:
                self.s.skipped = self.release.version      # pas de nouvelle proposition de la version quittée
                self._save()
            self.start(("rollback", backup_dir(self.root)))

    # ------------------------------------------------------------- après redémarrage
    def report_last_result(self):
        res = take_last_result()
        if not res:
            return
        if res.get("ok"):
            what = "installé" if res.get("mode") == "install" else "mis à jour"
            self.win.notify(f"EncreSync {what}", f"Version {res.get('to', __version__)} prête.")
            self._set_status(f"✓ EncreSync {what} en version {res.get('to', __version__)}.")
        else:
            QMessageBox.warning(self.win, "Mise à jour",
                                f"La mise à jour n'a pas pu être installée : {res.get('error', 'erreur inconnue')}\n\n"
                                f"La version {__version__} a été gardée telle quelle.")

    # ------------------------------------------------------------- réglages
    def _save(self):
        try:
            self.s.save()
        except OSError:
            log.exception("update.json")

    def _disabled_reason(self) -> str:
        if self.root is None:
            return ("Mises à jour automatiques désactivées : cette copie d'EncreSync n'a pas été installée avec "
                    "EncreSync-Setup.exe.")
        return "Mises à jour désactivées : dépôt GitHub non configuré (réinstalle avec EncreSync-Setup.exe)."

    def build_card(self) -> QFrame:
        c, cl = card()
        cl.addWidget(label("Mises à jour", "h2"))
        self.status_lbl = label("", "hint", True)
        cl.addWidget(self.status_lbl)
        r = QHBoxLayout()
        check = QPushButton("Vérifier maintenant")
        check.clicked.connect(lambda: self.check(silent=False))
        r.addWidget(check)
        self.rollback_btn = QPushButton("")
        self.rollback_btn.clicked.connect(self.rollback)
        r.addWidget(self.rollback_btn)
        r.addStretch()
        cl.addLayout(r)
        auto = QCheckBox("Vérifier automatiquement (au démarrage, puis toutes les 6 heures)")
        auto.setChecked(self.s.auto_check)
        auto.toggled.connect(lambda on: (setattr(self.s, "auto_check", on), self._save()))
        cl.addWidget(auto)
        for w in (check, auto):
            w.setEnabled(self.enabled)
        self.refresh_card()
        return c

    def refresh_card(self):
        if self.status_lbl is None:
            return
        if not self.enabled:
            self.status_lbl.setText(f"Version {__version__}. " + self._disabled_reason())
        elif not self.status_lbl.text():
            last = (datetime.fromtimestamp(self.s.last_check).strftime("le %d/%m à %H:%M")
                    if self.s.last_check else "jamais")
            seen = (f" · dernière version publiée : {self.s.last_seen}" if self.s.last_seen
                    and is_newer(self.s.last_seen) else "")
            self.status_lbl.setText(f"Version {__version__} · dernière vérification : {last}{seen}")
        ver = backup_version(self.root) if self.root else ""
        self.rollback_btn.setText(f"Revenir à la version {ver}")
        self.rollback_btn.setVisible(bool(ver))
