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
from .widgets import label, open_path, open_pdf_at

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
        self.search.setPlaceholderText("Rechercher : titre, texte, ou #étiquette…")
        self.search.setFixedWidth(300)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.refresh)
        self.search.textChanged.connect(self._debounce.start)
        self.b_index = QPushButton("Index des étiquettes")
        self.b_index.setToolTip("Index des étiquettes (Étiquettes.html) : recherche et liens vers les pages")
        self.b_index.clicked.connect(self.open_index)
        self.b_reread = QPushButton("Relire les étiquettes")
        self.b_reread.setToolTip("Relire les étiquettes de tous les documents. Utile sans clé SSH : ajouter "
                                 "une étiquette ne change pas la date du carnet (plus lent).")
        self.b_reread.clicked.connect(lambda: self.win.start_sync(force_tags=True))
        head.addWidget(self.search)
        lay.addLayout(head)
        lay.addWidget(label("Copie locale de ta tablette. Double-clic pour ouvrir ; sous chaque carnet, ses "
                            "étiquettes de page ouvrent le PDF à la bonne page. La recherche fouille aussi le texte "
                            "des carnets convertis ; « #rappels » filtre par étiquette.", "muted", True))
        tr = QHBoxLayout()
        tr.addWidget(self.b_index)
        tr.addWidget(self.b_reread)
        self.tags_info = label("", "hint", True)
        tr.addWidget(self.tags_info, 1)
        lay.addLayout(tr)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Nom", "Type", "Modifié sur la tablette", "Texte", "Étiquettes"])
        self.tree.setColumnWidth(0, 330)
        self.tree.setColumnWidth(1, 100)
        self.tree.setColumnWidth(2, 165)
        self.tree.setColumnWidth(3, 60)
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
        from ..tags import DocTags, norm, spans
        q = self.search.text().strip().lower()
        tag_q = norm(q[1:]) if q.startswith("#") else ""
        if tag_q:
            q = ""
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
            dt = DocTags.from_json(info.get("tags"))
            sp = spans(dt)
            if tag_q and not any(tag_q in norm(x) for x in [*dt.doc, *(s.tag for s in sp)]):
                continue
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
            it = QTreeWidgetItem([name, kind, mod, "✓" if md.exists() else "", ", ".join(dt.doc)])
            it.setData(0, Qt.UserRole, doc_id)
            for s in sp:
                if tag_q and tag_q not in norm(s.tag) and not any(tag_q in norm(x) for x in dt.doc):
                    continue
                child = QTreeWidgetItem([f"🏷 {s.tag}", s.label, "", "", ""])
                child.setData(0, Qt.UserRole, doc_id)
                child.setData(0, Qt.UserRole + 1, s.first)
                child.setForeground(1, Qt.gray)
                it.addChild(child)
            if snippet:
                it.setToolTip(0, snippet)
                it.setText(3, "✓ trouvé")
            (parent.addChild(it) if parent else self.tree.addTopLevelItem(it))
            n += 1
        self.tree.expandAll()
        if not tag_q:                      # les étiquettes de page restent repliées, sauf pendant un filtre
            for i in range(self.tree.topLevelItemCount()):
                self._collapse_docs(self.tree.topLevelItem(i))
        self.info.setText(f"{n} document(s)" + (" trouvé(s)" if q or tag_q else ""))
        n_tagged = sum(1 for i in docs.values() if DocTags.from_json(i.get("tags")).pages)
        self.tags_info.setText(f"{n_tagged} document(s) avec des étiquettes de page" if n_tagged else
                               "Aucune étiquette pour l'instant : ajoute-en sur la tablette, puis synchronise.")
        self.update_buttons()

    def _collapse_docs(self, it: QTreeWidgetItem):
        if it.data(0, Qt.UserRole):
            it.setExpanded(False)
            return
        for i in range(it.childCount()):
            self._collapse_docs(it.child(i))

    def open_index(self):
        from ..tags import INDEX_NAME
        p = Path(self.win.cfg.sync_dir) / INDEX_NAME
        if p.exists():
            open_path(p)
        else:
            QMessageBox.information(self, "Étiquettes", "Aucune étiquette pour l'instant : l'index est créé à la "
                                    "prochaine synchro, dès qu'un carnet a une étiquette sur la tablette.")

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
        self.b_reread.setEnabled(self.win.connected and not self.win.busy() and cfg.tags_enabled)

    def open_item(self, it):
        sel = self._selected()
        if sel and "pdf" in sel[1].get("files", {}):
            page = (it.data(0, Qt.UserRole + 1) if it is not None else None) or 1
            open_pdf_at(Path(self.win.cfg.sync_dir) / sel[1]["files"]["pdf"], int(page))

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
