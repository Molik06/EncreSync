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


def _browser() -> str | None:
    """Navigateur qui sait ouvrir un PDF à une page précise (#page=N) : Edge, présent sur Windows 10/11."""
    if sys.platform != "win32":
        return None
    import winreg  # type: ignore
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
                path = winreg.QueryValue(k, None)
                if path and Path(path).exists():
                    return path
        except OSError:
            continue
    for base in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", "")):
        p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and p.exists():
            return str(p)
    return None


def open_pdf_at(path: Path, page: int):
    """Ouvre le PDF à la page voulue (Edge), sinon simplement avec la visionneuse par défaut."""
    path = Path(path)
    if not path.exists():
        return
    exe = _browser() if page > 1 else None
    if exe:
        try:
            subprocess.Popen([exe, path.resolve().as_uri() + f"#page={page}"])
            return
        except OSError:
            pass
    open_path(path)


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
