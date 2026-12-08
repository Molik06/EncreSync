"""Détection des dossiers cloud (Google Drive, OneDrive, Dropbox) et des coffres Obsidian.

Lecture seule : on regarde seulement où ces applications de bureau rangent
leurs fichiers, on ne se connecte à aucun compte et on ne stocke aucun jeton.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _add(out: list, label: str, p) -> None:
    try:
        p = Path(p)
        if p.is_dir() and all(Path(x).resolve() != p.resolve() for _, x in out):
            out.append((label, p))
    except OSError:
        pass


def _fixed_drive_letters() -> list[str]:
    if sys.platform != "win32":
        return []
    import ctypes
    letters = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            # 3 = disque local ; on ignore lecteurs réseau/CD (peuvent bloquer plusieurs secondes)
            if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:
                letters.append(root)
    return letters


def cloud_folders() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    home = Path.home()
    for var, label in (("OneDriveConsumer", "OneDrive"), ("OneDrive", "OneDrive"),
                       ("OneDriveCommercial", "OneDrive (pro/école)")):
        if os.environ.get(var):
            _add(out, label, os.environ[var])
    for base in (os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        info = Path(base) / "Dropbox" / "info.json"
        try:
            data = json.loads(info.read_text(encoding="utf-8"))
            for k, label in (("personal", "Dropbox"), ("business", "Dropbox (pro)")):
                if isinstance(data.get(k), dict) and data[k].get("path"):
                    _add(out, label, data[k]["path"])
        except (OSError, ValueError):
            pass
    names = ("Mon Drive", "My Drive", "Mon disque")
    for name in names:                                    # Google Drive en mode « mise en miroir »
        _add(out, "Google Drive", home / name)
    _add(out, "Google Drive", home / "Google Drive")
    for root in _fixed_drive_letters():                    # Google Drive en mode « streaming » (G:)
        for name in names:
            _add(out, "Google Drive", Path(root) / name)
    return out


def obsidian_vaults() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    cands = []
    if os.environ.get("APPDATA"):
        cands.append(Path(os.environ["APPDATA"]) / "obsidian" / "obsidian.json")
    cands += [Path.home() / ".config" / "obsidian" / "obsidian.json",
              Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json"]
    for c in cands:
        try:
            vaults = json.loads(c.read_text(encoding="utf-8")).get("vaults", {})
        except (OSError, ValueError):
            continue
        for v in sorted(vaults.values(), key=lambda v: -int(v.get("ts", 0) or 0)):
            if v.get("path"):
                _add(out, f"Obsidian · {Path(v['path']).name}", v["path"])
    return out


def is_dangerous_root(p: Path) -> bool:
    """Racine de disque, dossier utilisateur entier, Bureau/Documents/Téléchargements eux-mêmes."""
    try:
        p = p.resolve()
    except OSError:
        return True
    home = Path.home().resolve()
    if p.parent == p or p == home:
        return True
    return p in {home / n for n in ("Desktop", "Bureau", "Documents", "Downloads", "Téléchargements")}
