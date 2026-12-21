"""Configuration persistante (JSON dans %APPDATA%/EncreSync).

Les clés MyScript sont chiffrées avec DPAPI (Windows) : elles ne sont lisibles
que par ta session Windows, même si le fichier de config est copié ailleurs.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

APP_NAME = "EncreSync"
SECRET_FIELDS = ("myscript_app_key", "myscript_hmac_key")


def app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_sync_dir() -> str:
    """Vrai dossier Documents (gère la redirection OneDrive de Windows)."""
    docs = ""
    try:
        from PySide6.QtCore import QStandardPaths
        docs = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
    except Exception:
        pass
    return str(Path(docs or Path.home() / "Documents") / "Tablette")


# ------------------------------------------------------------ secrets (DPAPI)
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    CRYPTPROTECT_UI_FORBIDDEN = 0x01
    if not fn(ctypes.byref(blob_in), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def seal(value: str) -> str:
    if not value:
        return ""
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(value.encode(), True)).decode()
        except Exception:
            pass
    return "plain:" + value


def unseal(value: str) -> str:
    if not value:
        return ""
    if value.startswith("dpapi:"):
        try:
            return _dpapi(base64.b64decode(value[6:]), False).decode()
        except Exception:
            return ""          # autre PC / autre session : la clé doit être ressaisie
    if value.startswith("plain:"):
        return value[6:]
    return value               # ancien format en clair : sera chiffré au prochain enregistrement


@dataclass
class Config:
    # Tablette
    device_host: str = "10.11.99.1"
    poll_interval_s: float = 3.0
    auto_sync_on_connect: bool = True

    # Synchro
    sync_dir: str = field(default_factory=default_sync_dir)
    export_pdf: bool = True          # rendu PDF officiel (notes + annotations)
    export_rmdoc: bool = True        # archive native : sauvegarde fidèle + conversion texte sans retélécharger
    delete_removed: bool = False     # retirer du PC ce qui a disparu de la tablette (copie gardée keep_days)
    keep_days: int = 30              # durée de conservation de l'historique et de la corbeille

    # Texte (MyScript + texte tapé au clavier)
    text_enabled: bool = False
    text_auto_after_sync: bool = True
    text_dir: str = ""               # vide = <sync_dir>/_Texte ; ou un coffre Obsidian
    myscript_app_key: str = ""
    myscript_hmac_key: str = ""
    myscript_lang: str = "fr_FR"

    # Étiquettes de la tablette -> signets dans les PDF + index Étiquettes.html
    tags_enabled: bool = True

    # Envois
    upload_folder_id: str = ""
    allow_duplicates: bool = False

    # Matières : dossier tablette -> dossier de cours du PC (sens unique, tablette vers PC)
    # [{"tablet_id", "tablet_path", "pc_dir"}]
    mappings: list = field(default_factory=list)
    known_folders: list = field(default_factory=list)   # cache [[chemin, id]] des dossiers tablette

    # Tablette graphique (stylet de la Paper Pro -> PC)
    stylet_mode: str = "pen"          # pen (stylet Windows) | mouse
    stylet_monitor: int = 0           # index dans la liste des écrans (0 = principal)
    stylet_orientation: str = "left"  # portrait | left | right
    stylet_area: str = "screen"       # screen | tablet | stretch
    stylet_pressure_full: int = 2048  # pression brute donnant 100 %
    stylet_x_max: int = 11180         # limites du capteur, agrandies automatiquement à l'usage
    stylet_y_max: int = 15360

    # Système
    start_minimized: bool = False
    launch_at_login: bool = False

    def __post_init__(self):
        # Ne garde que les champs utiles (efface les options d'envoi PC -> tablette des versions précédentes).
        clean = []
        for m in self.mappings or []:
            if isinstance(m, dict) and m.get("tablet_id") and m.get("pc_dir"):
                clean.append({"tablet_id": str(m["tablet_id"]), "tablet_path": str(m.get("tablet_path", "")),
                              "pc_dir": str(m["pc_dir"])})
        self.mappings = clean

    @property
    def effective_text_dir(self) -> Path:
        return Path(self.text_dir) if self.text_dir else Path(self.sync_dir) / "_Texte"

    # --- persistance -------------------------------------------------------
    @classmethod
    def path(cls) -> Path:
        return app_dir() / "config.json"

    @classmethod
    def load(cls) -> Config:
        p = cls.path()
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
                for k in SECRET_FIELDS:
                    known[k] = unseal(known.get(k, ""))
                return cls(**known)
            except Exception:
                try:
                    p.replace(p.with_name("config.corrompu.json"))
                except OSError:
                    pass
        return cls()

    def save(self) -> None:
        data = asdict(self)
        for k in SECRET_FIELDS:
            data[k] = seal(data[k])
        p = self.path()
        tmp = p.with_name("config.json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


def set_launch_at_login(enabled: bool, exe: Optional[Path] = None) -> None:
    """Démarrage avec Windows (clé Run de l'utilisateur, sans droits admin). Version .exe uniquement.

    `exe` : exe à lancer (par défaut celui en cours ; l'installateur passe celui qu'il vient d'installer).
    """
    if sys.platform != "win32" or (exe is None and not getattr(sys, "frozen", False)):
        return
    import winreg  # type: ignore

    target = Path(exe) if exe is not None else Path(sys.executable)
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'"{target}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass
