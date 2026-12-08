"""Page « Ajouter » : envoi de PDF/EPUB et d'articles web vers la tablette."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..device import DeviceError, validate_local_file
from ..workers import (
    ArticleWorker,
    FoldersWorker,
    UploadWorker,
)
from .widgets import card, human_mb, label

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class DropZone(QFrame):
    def __init__(self, on_files, on_url):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(150)
        self.on_files, self.on_url = on_files, on_url
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        t = label("Dépose tes PDF et EPUB ici", "h2")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        s = label("ou un lien depuis la barre d'adresse de ton navigateur", "muted")
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)
        b = QPushButton("Parcourir…")
        b.clicked.connect(self.browse)
        lay.addWidget(b, 0, Qt.AlignCenter)

    def browse(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Choisir des fichiers", str(Path.home()),
                                                "Documents (*.pdf *.epub)")
        if files:
            self.on_files([Path(f) for f in files])

    def _hover(self, on: bool):
        self.setProperty("hover", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()
            self._hover(True)

    def dragLeaveEvent(self, e):
        self._hover(False)

    def dropEvent(self, e):
        self._hover(False)
        files = []
        md = e.mimeData()
        urls = md.urls() if md.hasUrls() else [QUrl(md.text().strip())]
        for u in urls:
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.is_dir():
                    files += [f for f in p.rglob("*") if f.suffix.lower() in (".pdf", ".epub")]
                elif p.suffix.lower() in (".pdf", ".epub"):
                    files.append(p)
            elif u.scheme() in ("http", "https"):
                self.on_url(u.toString())
        if files:
            self.on_files(files)


class AddPage(QWidget):
    ICON = {"pending": "○", "sending": "…", "sent": "✓", "duplicate": "=", "error": "✗", "invalid": "✗"}

    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        self.jobs: list[dict] = []    # {"path", "state", "detail"}
        self.worker = None
        self.article_worker = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(14)
        lay.addWidget(label("Ajouter à la tablette", "h1"))

        row = QHBoxLayout()
        row.addWidget(label("Dossier de destination :"))
        self.folder = QComboBox()
        self.folder.setMinimumWidth(300)
        self.folder.addItem("Mes fichiers (racine)", "")
        self.folder.currentIndexChanged.connect(self._remember_folder)
        row.addWidget(self.folder)
        rb = QPushButton("Actualiser")
        rb.setToolTip("Recharger les dossiers de la tablette")
        rb.clicked.connect(self.load_folders)
        row.addWidget(rb)
        row.addStretch()
        self.dups = QCheckBox("Autoriser les doublons")
        self.dups.setChecked(win.cfg.allow_duplicates)
        self.dups.toggled.connect(lambda v: (setattr(win.cfg, "allow_duplicates", v), win.cfg.save()))
        row.addWidget(self.dups)
        lay.addLayout(row)

        # --- article web
        c, cl = card()
        cl.addWidget(label("Article web", "h2"))
        ar = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("Colle l'adresse d'un article (https://…)")
        self.url.returnPressed.connect(self.send_article)
        ar.addWidget(self.url, 1)
        self.art_btn = QPushButton("Envoyer l'article")
        self.art_btn.setObjectName("primary")
        self.art_btn.clicked.connect(self.send_article)
        ar.addWidget(self.art_btn)
        cl.addLayout(ar)
        self.art_status = label("Converti en EPUB lisible (texte + images, sans pubs). "
                                "Les articles réservés aux abonnés ne sont pas récupérables.", "hint", True)
        cl.addWidget(self.art_status)
        lay.addWidget(c)

        lay.addWidget(DropZone(self.add_files, self._url_dropped))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        r2 = QHBoxLayout()
        clear = QPushButton("Retirer les envoyés")
        clear.clicked.connect(self.clear_done)
        r2.addWidget(clear)
        clear_all = QPushButton("Vider la liste")
        clear_all.clicked.connect(self.clear_all)
        r2.addWidget(clear_all)
        r2.addStretch()
        self.summary = label("", "hint")
        r2.addWidget(self.summary)
        self.send = QPushButton("Envoyer sur la tablette")
        self.send.setObjectName("primary")
        self.send.clicked.connect(self.upload)
        r2.addWidget(self.send)
        lay.addLayout(r2)
        self.update_state()

    # ---------------------------------------------------------------- file
    def _render(self, i: int):
        j = self.jobs[i]
        size = human_mb(j["size"]) if j["size"] else ""
        self.list.item(i).setText(f"{self.ICON[j['state']]}  {j['path'].name}    —    {j['detail']}  {size}")

    def add_files(self, files: list[Path]):
        known = {j["path"].resolve() for j in self.jobs}
        for f in files:
            try:
                if f.resolve() in known:
                    continue
                size = f.stat().st_size
                try:
                    validate_local_file(f)
                    state, detail = "pending", "en attente"
                except DeviceError as e:
                    state, detail = "invalid", str(e)
            except OSError as e:
                size, state, detail = 0, "invalid", f"illisible : {e}"
            self.jobs.append({"path": f, "state": state, "detail": detail, "size": size})
            self.list.addItem(QListWidgetItem(""))
            self._render(len(self.jobs) - 1)
        self.update_state()

    def _pending(self) -> list[int]:
        return [i for i, j in enumerate(self.jobs) if j["state"] in ("pending", "error")]

    def clear_done(self):
        if self.busy():
            return
        keep = [j for j in self.jobs if j["state"] not in ("sent", "duplicate")]
        self.jobs = keep
        self.list.clear()
        for i in range(len(self.jobs)):
            self.list.addItem(QListWidgetItem(""))
            self._render(i)
        self.update_state()

    def clear_all(self):
        if self.busy():
            return
        self.jobs.clear()
        self.list.clear()
        self.bar.setValue(0)
        self.summary.setText("")
        self.update_state()

    # ------------------------------------------------------------ dossiers
    def load_folders(self):
        if not self.win.connected:
            return
        self._fw = FoldersWorker(self.win.tablet)
        self._fw.done.connect(self._folders_loaded)
        self._fw.start()

    def _folders_loaded(self, folders: list):
        if folders:
            self.win.cfg.known_folders = [[p, i] for p, i in folders]
            for m in self.win.cfg.mappings:            # dossier renommé sur la tablette : libellé à jour
                m["tablet_path"] = next((p for p, i in folders if i == m["tablet_id"]), m.get("tablet_path", ""))
            self.win.cfg.save()
            if hasattr(self.win, "subjects"):
                self.win.subjects.refresh_folders()
                self.win.subjects.refresh()
        want = self.win.cfg.upload_folder_id
        self.folder.blockSignals(True)
        self.folder.clear()
        self.folder.addItem("Mes fichiers (racine)", "")
        for path, fid in sorted(folders, key=lambda x: x[0].lower()):
            self.folder.addItem(path, fid)
        self.folder.setCurrentIndex(max(self.folder.findData(want), 0))
        self.folder.blockSignals(False)

    def _remember_folder(self):
        self.win.cfg.upload_folder_id = self.folder.currentData() or ""
        self.win.cfg.save()

    # --------------------------------------------------------------- envoi
    def busy(self) -> bool:
        return (self.worker is not None and self.worker.isRunning()) or \
               (self.article_worker is not None and self.article_worker.isRunning())

    def update_state(self):
        pend = len(self._pending())
        self.send.setEnabled(pend > 0 and self.win.connected and not self.busy())
        self.send.setText(f"Envoyer sur la tablette ({pend})" if pend else "Envoyer sur la tablette")
        self.art_btn.setEnabled(self.win.connected and not self.busy())

    def upload(self):
        idx = self._pending()
        if not idx:
            return
        jobs = [(i, self.jobs[i]["path"]) for i in idx]
        self.worker = UploadWorker(self.win.tablet, jobs, self.folder.currentData() or "", self.dups.isChecked())
        self.bar.setRange(0, len(jobs))
        self.bar.setValue(0)
        self.worker.item.connect(self._job_update)
        self.worker.progress.connect(lambda d, t: self.bar.setValue(d))
        self.worker.done.connect(self._uploaded)
        self.worker.start()
        self.update_state()

    def _job_update(self, i: int, state: str, detail: str):
        if 0 <= i < len(self.jobs):
            self.jobs[i]["state"], self.jobs[i]["detail"] = state, detail
            self._render(i)

    def _uploaded(self, sent: int, dup: int, total: int):
        self.update_state()
        msg = f"{sent} envoyé(s)" + (f", {dup} déjà présent(s)" if dup else "")
        errs = total - sent - dup
        if errs:
            msg += f", {errs} échec(s)"
        self.summary.setText(msg)
        self.win.notify("Envoi terminé", msg)
        self.win.after_work()

    # ------------------------------------------------------------- article
    def _url_dropped(self, url: str):
        self.url.setText(url)
        self.send_article()

    def send_article(self):
        url = self.url.text().strip()
        if not url or self.busy() or not self.win.connected:
            return
        self.art_status.setText("Récupération et mise en page de l'article…")
        self.article_worker = ArticleWorker(self.win.tablet, url, self.folder.currentData() or "",
                                            self.dups.isChecked())
        self.article_worker.done.connect(self._article_done)
        self.article_worker.start()
        self.update_state()

    def _article_done(self, ok: bool, msg: str):
        self.art_status.setText(("✓ " if ok else "✗ ") + msg)
        if ok:
            self.url.clear()
        self.update_state()
        self.win.after_work()
