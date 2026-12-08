"""Page « Bibliothèque » : copie locale de la tablette, recherche, conversion en texte."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..sync import Manifest, safe_path
from ..workers import (
    ConvertWorker,
    cached_rmdoc,
)
from .widgets import label, open_path

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class LibraryPage(QWidget):
    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(14)
        head = QHBoxLayout()
        head.addWidget(label("Bibliothèque", "h1"))
        head.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher (titres + texte des notes)…")
        self.search.setFixedWidth(300)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.refresh)
        self.search.textChanged.connect(self._debounce.start)
        head.addWidget(self.search)
        lay.addLayout(head)
        lay.addWidget(label("Copie locale de ta tablette. Double-clic pour ouvrir. La recherche fouille aussi "
                            "le texte des carnets convertis.", "muted", True))

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Nom", "Type", "Modifié sur la tablette", "Texte"])
        self.tree.setColumnWidth(0, 380)
        self.tree.setColumnWidth(1, 90)
        self.tree.setColumnWidth(2, 180)
        self.tree.itemDoubleClicked.connect(self.open_item)
        self.tree.itemSelectionChanged.connect(self.update_buttons)
        lay.addWidget(self.tree, 1)

        row = QHBoxLayout()
        self.b_open = QPushButton("Ouvrir le PDF")
        self.b_open.clicked.connect(lambda: self.open_item(self.tree.currentItem()))
        self.b_text = QPushButton("Convertir en texte")
        self.b_text.setObjectName("primary")
        self.b_text.clicked.connect(self.convert)
        self.b_md = QPushButton("Ouvrir le texte")
        self.b_md.clicked.connect(self.open_text)
        for b in (self.b_open, self.b_text, self.b_md):
            row.addWidget(b)
        row.addStretch()
        self.info = label("", "hint")
        row.addWidget(self.info)
        lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.worker = None
        self.refresh()

    def _text_path(self, info: dict) -> Path:
        rel = safe_path(info["path"])
        return self.win.cfg.effective_text_dir / rel.with_name(rel.name + ".md")

    def refresh(self):
        q = self.search.text().strip().lower()
        self.tree.clear()
        docs = Manifest(Path(self.win.cfg.sync_dir)).docs
        folders: dict[str, QTreeWidgetItem] = {}

        def folder_item(path: str) -> QTreeWidgetItem | None:
            if not path:
                return None
            if path in folders:
                return folders[path]
            parent_path, _, name = path.rpartition("/")
            parent = folder_item(parent_path)
            it = QTreeWidgetItem([name, "Dossier", "", ""])
            it.setForeground(1, Qt.gray)
            (parent.addChild(it) if parent else self.tree.addTopLevelItem(it))
            folders[path] = it
            return it

        kinds = {"notebook": "Carnet", "pdf": "PDF", "epub": "EPUB"}
        n = 0
        for doc_id, info in sorted(docs.items(), key=lambda kv: kv[1].get("path", "").lower()):
            md = self._text_path(info)
            snippet = ""
            if q and q not in info.get("path", "").lower():          # pas dans le titre : on cherche dans le texte
                try:
                    txt = md.read_text(encoding="utf-8") if md.exists() else ""
                except OSError:
                    txt = ""
                pos = txt.lower().find(q)
                if pos < 0:
                    continue
                snippet = "…" + txt[max(0, pos - 60): pos + 80].replace("\n", " ") + "…"
            parent_path, _, name = info["path"].rpartition("/")
            parent = folder_item(parent_path)
            mod = (info.get("modified") or "")[:16].replace("T", " ")
            kind = kinds.get(info.get("type", ""), info.get("type", ""))
            if info.get("subject") and "pdf" not in info.get("files", {}) and info.get("annotated") is False:
                kind += " · non annoté"
            it = QTreeWidgetItem([name, kind, mod, "✓" if md.exists() else ""])
            it.setData(0, Qt.UserRole, doc_id)
            if snippet:
                it.setToolTip(0, snippet)
                it.setText(3, "✓ trouvé")
            (parent.addChild(it) if parent else self.tree.addTopLevelItem(it))
            n += 1
        self.tree.expandAll()
        self.info.setText(f"{n} document(s)" + (" trouvé(s)" if q else ""))
        self.update_buttons()

    def _selected(self) -> tuple[str, dict] | None:
        it = self.tree.currentItem()
        if not it or not it.data(0, Qt.UserRole):
            return None
        doc_id = it.data(0, Qt.UserRole)
        info = Manifest(Path(self.win.cfg.sync_dir)).docs.get(doc_id)
        return (doc_id, info) if info else None

    def update_buttons(self):
        sel = self._selected()
        busy = self.worker is not None and self.worker.isRunning()
        cfg = self.win.cfg
        self.b_open.setEnabled(bool(sel and "pdf" in sel[1].get("files", {})))
        can_read = bool(sel and (self.win.connected or (cached_rmdoc(cfg, sel[1]) or Path("-")).exists()))
        self.b_text.setEnabled(bool(sel and sel[1].get("type") == "notebook" and can_read
                                    and cfg.myscript_app_key) and not busy)
        self.b_text.setToolTip("" if cfg.myscript_app_key else "Renseigne tes clés MyScript dans Réglages.")
        self.b_md.setEnabled(bool(sel and self._text_path(sel[1]).exists()))

    def open_item(self, it):
        sel = self._selected()
        if sel and "pdf" in sel[1].get("files", {}):
            open_path(Path(self.win.cfg.sync_dir) / sel[1]["files"]["pdf"])

    def open_text(self):
        sel = self._selected()
        if sel:
            open_path(self._text_path(sel[1]))

    def convert(self):
        sel = self._selected()
        if not sel:
            return
        self.bar.show()
        self.bar.setRange(0, 0)
        self.worker = ConvertWorker(self.win.cfg, self.win.tablet, *sel)
        self.worker.progress.connect(lambda a, b: (self.bar.setRange(0, b), self.bar.setValue(a)))
        self.worker.done.connect(self._converted)
        self.worker.start()
        self.update_buttons()

    def _converted(self, ok: bool, msg: str):
        self.bar.hide()
        self.refresh()
        self.win.after_work()
        if ok:
            open_path(Path(msg))
        else:
            QMessageBox.warning(self, "Conversion", msg)
