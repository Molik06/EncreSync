"""Petits éléments partagés par les pages (libellés, cartes, ouverture de fichiers)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QVBoxLayout,
)

log = logging.getLogger("encre")


LANGS = [("Français", "fr_FR"), ("English (US)", "en_US"), ("English (UK)", "en_GB"),
         ("Español", "es_ES"), ("Deutsch", "de_DE"), ("Italiano", "it_IT"), ("中文 (简体)", "zh_CN")]


def open_path(path: Path):
    path = Path(path)
    if not path.exists():
        return
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(22, 20, 22, 20)
    lay.setSpacing(10)
    return f, lay


def human_mb(n: int) -> str:
    return f"{n / 1e6:.1f} Mo"


# ===================================================================== pages
