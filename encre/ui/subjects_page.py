"""Page « Matières » : dossier de la tablette → dossier de cours du PC (sens unique)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..places import is_dangerous_root
from .widgets import card, label, open_path

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger("encre")


class SubjectsPage(QWidget):
    """Matières : un dossier de la tablette <-> un dossier de cours sur le PC."""

    def __init__(self, win: MainWindow):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(14)
        lay.addWidget(label("Matières", "h1"))
        lay.addWidget(label("Associe un dossier de la tablette à un dossier de cours du PC (OneDrive…). "
                            "Sens unique, tablette → PC : à chaque synchro, tes carnets et les cours que tu as "
                            "annotés y sont copiés (« _paper » ajouté si le nom existe déjà). Les cours non annotés "
                            "ne sont pas recopiés. Rien n'y est jamais supprimé, et rien de ce dossier n'est envoyé "
                            "sur la tablette.",
                            "muted", True))

        c, cl = card()
        cl.addWidget(label("Nouvelle correspondance", "h2"))
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        self.tab_folder = QComboBox()
        self.tab_folder.setMinimumWidth(320)
        rf = QPushButton("Actualiser")
        rf.setToolTip("Relire les dossiers de la tablette (câble branché)")
        rf.clicked.connect(win.add_page.load_folders)
        g.addWidget(label("Dossier de la tablette"), 0, 0)
        g.addWidget(self.tab_folder, 0, 1)
        g.addWidget(rf, 0, 2)
        self.pc_dir = QLineEdit()
        self.pc_dir.setPlaceholderText("ex. Documents\\Cours\\Analyse")
        pick = QPushButton("Choisir…")
        pick.clicked.connect(self._pick)
        g.addWidget(label("Dossier du PC"), 1, 0)
        g.addWidget(self.pc_dir, 1, 1)
        g.addWidget(pick, 1, 2)
        cl.addLayout(g)
        ar = QHBoxLayout()
        ar.addStretch()
        self.msg = label("", "hint", True)
        ar.addWidget(self.msg, 1)
        add = QPushButton("Ajouter la correspondance")
        add.setObjectName("primary")
        add.clicked.connect(self.add)
        ar.addWidget(add)
        cl.addLayout(ar)
        lay.addWidget(c)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Dossier de la tablette", "→  Dossier du PC"])
        self.tree.setColumnWidth(0, 260)
        self.tree.setRootIsDecorated(False)
        self.tree.itemSelectionChanged.connect(self._buttons)
        lay.addWidget(self.tree, 1)
        br = QHBoxLayout()
        self.b_open = QPushButton("Ouvrir le dossier PC")
        self.b_open.clicked.connect(lambda: (m := self._sel()) and open_path(Path(m["pc_dir"])))
        self.b_del = QPushButton("Retirer la correspondance")
        self.b_del.clicked.connect(self.remove)
        for b in (self.b_open, self.b_del):
            br.addWidget(b)
        br.addStretch()
        lay.addLayout(br)
        self.refresh_folders()
        self.refresh()

    # ------------------------------------------------------------ données
    def refresh_folders(self):
        cur = self.tab_folder.currentData()
        self.tab_folder.clear()
        folders = sorted(self.win.cfg.known_folders or [], key=lambda x: x[0].lower())
        if not folders:
            self.tab_folder.addItem("Branche la tablette pour lister ses dossiers", "")
        for path, fid in folders:
            self.tab_folder.addItem(path, fid)
        i = self.tab_folder.findData(cur)
        if i >= 0:
            self.tab_folder.setCurrentIndex(i)

    def refresh(self):
        self.tree.clear()
        for m in self.win.cfg.mappings or []:
            ok = Path(m["pc_dir"]).is_dir()
            it = QTreeWidgetItem([m.get("tablet_path", "?"), m["pc_dir"] + ("" if ok else "   (introuvable)")])
            it.setData(0, Qt.UserRole, m["tablet_id"])
            self.tree.addTopLevelItem(it)
        self._buttons()

    def _sel(self) -> dict | None:
        it = self.tree.currentItem()
        if not it:
            return None
        tid = it.data(0, Qt.UserRole)
        return next((m for m in self.win.cfg.mappings if m["tablet_id"] == tid), None)

    def _buttons(self):
        has = self._sel() is not None
        for b in (self.b_open, self.b_del):
            b.setEnabled(has)

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Dossier de cours", self.pc_dir.text() or str(Path.home()))
        if d:
            self.pc_dir.setText(d)

    def _save(self, mappings: list):
        self.win.cfg.mappings = mappings           # nouvelle liste : une synchro en cours n'est pas affectée
        self.win.cfg.save()
        self.refresh()

    # ------------------------------------------------------------- actions
    def add(self):
        cfg = self.win.cfg
        tid = self.tab_folder.currentData() or ""
        tpath = self.tab_folder.currentText()
        pc = self.pc_dir.text().strip()
        if not tid:
            return self.msg.setText("✗ Choisis un dossier de la tablette (câble branché).")
        if not pc or not Path(pc).is_dir():
            return self.msg.setText("✗ Choisis un dossier du PC existant.")
        p = Path(pc).resolve()
        central = Path(cfg.sync_dir).resolve()
        if is_dangerous_root(p):
            return self.msg.setText("✗ Dossier trop général : choisis le dossier de la matière.")
        if p == central or central in p.parents or p in central.parents:
            return self.msg.setText("✗ Choisis un dossier en dehors du dossier de synchro général.")
        if any(m["tablet_id"] == tid for m in cfg.mappings):
            return self.msg.setText("✗ Ce dossier de la tablette est déjà associé.")
        m = {"tablet_id": tid, "tablet_path": tpath, "pc_dir": str(p)}
        self._save(list(cfg.mappings) + [m])
        self.msg.setText(f"✓ {tpath} → {p.name} ajouté. Effet à la prochaine synchro.")
        self.pc_dir.clear()

    def remove(self):
        m = self._sel()
        if not m:
            return
        r = QMessageBox.question(self, "Retirer", f"Retirer la correspondance « {m.get('tablet_path')} » ?\n\n"
                                                  "Aucun fichier n'est supprimé. Les prochains documents de ce dossier "
                                                  "iront de nouveau dans le dossier de synchro général.")
        if r == QMessageBox.Yes:
            self._save([x for x in self.win.cfg.mappings if x["tablet_id"] != m["tablet_id"]])
