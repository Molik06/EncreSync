"""Fenêtre principale : navigation, icône près de l'horloge, synchro au branchement."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..config import Config
from ..device import Tablet
from ..style import ACCENT_ERR, ACCENT_OK, MUTED, app_icon
from ..workers import (
    DeviceWatcher,
    SyncWorker,
)
from .add_page import AddPage
from .library_page import LibraryPage
from .settings_page import SettingsPage
from .stylet_page import StyletPage
from .subjects_page import SubjectsPage
from .sync_page import SyncPage
from .updates import Updates
from .widgets import label, open_path

log = logging.getLogger("encre")


class MainWindow(QMainWindow):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.tablet = Tablet(cfg.device_host)
        self.connected = False
        self.sync_worker: SyncWorker | None = None
        self.last_sync_end = 0.0
        self._tray_hint_shown = False
        self.setWindowTitle("EncreSync")
        self.setWindowIcon(app_icon())
        self.resize(1080, 780)
        self.setMinimumSize(QSize(920, 640))

        root = QWidget()
        root.setObjectName("root")
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(220)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 24, 16, 20)
        sl.setSpacing(4)
        sl.addWidget(label("EncreSync", "brand"))
        self._quit_pending = False
        self._resume_tries = 0
        self.updates = Updates(self)
        self.stack = QStackedWidget()
        self.sync_page = SyncPage(self)
        self.library = LibraryPage(self)
        self.add_page = AddPage(self)
        self.subjects = SubjectsPage(self)
        self.stylet = StyletPage(self)
        self.settings = SettingsPage(self)
        group = QButtonGroup(self)
        self.nav_buttons = []
        for i, (name, page) in enumerate((("Synchronisation", self.sync_page), ("Matières", self.subjects),
                                          ("Bibliothèque", self.library), ("Ajouter", self.add_page),
                                          ("Tablette graphique", self.stylet), ("Réglages", self.settings))):
            self.stack.addWidget(page)
            b = QPushButton(name)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _=False, idx=i: self.go(idx))
            group.addButton(b)
            self.nav_buttons.append(b)
            sl.addWidget(b)
        sl.addStretch()
        self.side_status = label("", "hint", True)
        sl.addWidget(self.side_status)
        h.addWidget(side)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self._tray()
        self.watcher = DeviceWatcher(self.tablet, cfg.poll_interval_s)
        self.watcher.changed.connect(self.on_device)
        self.watcher.start()
        self.on_device(False, initial=True)

    # ------------------------------------------------------------- tray
    def _tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("EncreSync")
        m = QMenu()
        for text, fn in (("Ouvrir EncreSync", self.show_normal), ("Synchroniser maintenant", self.start_sync),
                         ("Ouvrir le dossier", lambda: open_path(Path(self.cfg.sync_dir)))):
            a = QAction(text, self)
            a.triggered.connect(fn)
            m.addAction(a)
        self.stylet_action = QAction("Tablette graphique", self)
        self.stylet_action.setCheckable(True)
        self.stylet_action.triggered.connect(lambda on: self.stylet.start() if on else self.stylet.stop())
        m.addAction(self.stylet_action)
        u = QAction("Rechercher des mises à jour", self)
        u.triggered.connect(lambda: self.updates.check(silent=False))
        m.addAction(u)
        m.addSeparator()
        q = QAction("Quitter", self)
        q.triggered.connect(self.quit)
        m.addAction(q)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_normal() if r == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self.updates.tray_message_clicked)
        self.tray.show()
        self._tray_menu = m

    def stylet_changed(self, on: bool):
        if self.tray:
            self.stylet_action.setChecked(on)

    def notify(self, title: str, msg: str):
        if self.tray:
            self.tray.showMessage(title, msg, app_icon(), 5000)

    def show_normal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        if self.tray:
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.notify("EncreSync reste actif",
                            "La synchro au branchement continue. Clic droit sur l'icône pour quitter.")
        else:
            e.ignore()
            self.quit()

    def quit(self):
        self.stylet.stop()
        self.watcher.stop()
        if self.sync_worker and self.sync_worker.isRunning():
            self.sync_worker.stop()
            self.sync_worker.wait(15000)
        for w in (self.add_page.worker, self.add_page.article_worker, self.library.worker):
            if w is not None and w.isRunning():
                w.wait(15000)        # un envoi en cours va jusqu'au bout plutôt que d'être coupé
        self.watcher.wait(3000)
        QApplication.quit()

    # ----------------------------------------------------------- logique
    def go(self, idx: int):
        self.stack.setCurrentIndex(idx)
        self.nav_buttons[idx].setChecked(True)
        if self.stack.currentWidget() is self.library:
            self.library.refresh()
        elif self.stack.currentWidget() is self.settings:
            self.updates.refresh_card()

    def busy(self) -> bool:
        return self.sync_worker is not None and self.sync_worker.isRunning()

    def any_busy(self) -> bool:
        """Synchro, envoi, article ou conversion en cours : jamais de fermeture ni de mise à jour pendant ce temps."""
        workers = (self.add_page.worker, self.add_page.article_worker, self.library.worker)
        return self.busy() or any(w is not None and w.isRunning() for w in workers)

    def quit_when_idle(self):
        """Fermeture demandée par l'installateur : immédiate, ou à la fin du travail en cours."""
        if self.any_busy():
            self._quit_pending = True
            self.notify("EncreSync va se fermer", "Pour une mise à jour, dès la fin de la synchro en cours.")
        else:
            self.quit()

    def after_work(self):
        """Fin d'une synchro / d'un envoi : reprend ce qui attendait (fermeture, mise à jour)."""
        self._resume_tries = 0
        QTimer.singleShot(300, self._resume)

    def _resume(self):
        if self.any_busy():                       # le fil n'est pas encore tout à fait terminé
            self._resume_tries += 1
            if self._resume_tries < 40:
                QTimer.singleShot(500, self._resume)
            return
        if self._quit_pending:
            self.quit()
        else:
            self.updates.on_idle()

    def on_device(self, ok: bool, initial: bool = False):
        self.connected = ok
        self.sync_page.set_connected(ok, self.busy())
        self.side_status.setText("● Tablette connectée" if ok else "○ Tablette débranchée")
        self.side_status.setStyleSheet(f"color: {ACCENT_OK if ok else MUTED};")
        self.add_page.update_state()
        self.library.update_buttons()
        if ok and not initial:
            self.add_page.load_folders()
            if self.cfg.auto_sync_on_connect:
                self.start_sync()

    def start_sync(self, force_tags: bool = False):
        if self.busy() or not self.connected:
            return
        p = self.sync_page
        p.log.clear()
        p.bar.setValue(0)
        p.current.setText("")
        for v in p.stat_labels.values():
            v.setText("–")
        self.sync_worker = SyncWorker(self.cfg, self.tablet, force_tags=force_tags)
        if force_tags:
            self.go(0)
        self.sync_worker.log.connect(p.log.appendPlainText)
        self.sync_worker.progress.connect(p.on_progress)
        self.sync_worker.phase.connect(lambda s: p.phase.setText(s.upper()))
        self.sync_worker.done.connect(self.on_sync_done)
        self.sync_worker.start()
        p.set_connected(self.connected, True)

    def stop_sync(self):
        if self.busy():
            self.sync_worker.stop()
            self.sync_page.phase.setText("ARRÊT EN COURS…")

    def on_sync_done(self, rep):
        p = self.sync_page
        p.bar.setValue(1000)
        p.phase.setText("INTERROMPU" if rep.aborted else "TERMINÉ")
        extra = f"  ·  {rep.versioned} ancienne(s) version(s) gardée(s)" if rep.versioned else ""
        if rep.to_subjects:
            extra += f"  ·  {rep.to_subjects} copié(s) dans les matières"
        p.current.setText(f"Durée : {rep.duration_s:.1f} s{extra}")
        p.stat_labels["downloaded"].setText(str(rep.downloaded))
        p.stat_labels["skipped"].setText(str(rep.skipped))
        p.stat_labels["moved"].setText(str(rep.moved))
        p.stat_labels["errors"].setText(str(len(rep.errors)))
        if rep.tags_updated:
            p.current.setText(p.current.text() + f"  ·  {rep.tags_updated} PDF avec signets mis à jour")
        p.stat_labels["errors"].setStyleSheet(f"color: {ACCENT_ERR if rep.errors else MUTED};")
        for w in rep.warnings:
            p.log.appendPlainText("⚠ " + w)
        from datetime import datetime
        p.last.setText(f"Dernière synchro : {datetime.now():%d/%m %H:%M}")
        p.set_connected(self.connected, False)
        self.library.refresh()
        self.last_sync_end = time.time()
        if rep.downloaded or rep.moved or rep.removed or rep.errors or rep.warnings:
            msg = f"{rep.downloaded} mis à jour, {rep.skipped} déjà à jour"
            if rep.errors:
                msg += f", {len(rep.errors)} erreur(s)"
            self.notify("Synchronisation terminée", msg)
        self.after_work()
