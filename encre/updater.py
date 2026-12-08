"""Installation, mises à jour (Releases GitHub) et désinstallation — Windows, sans droits administrateur.

Chaîne de confiance d'une mise à jour :
  1. l'API GitHub (HTTPS, certificat vérifié) indique la dernière version publiée ;
  2. l'archive est téléchargée ; sa taille et son SHA-256 doivent correspondre à ceux publiés par la compilation ;
  3. elle est extraite à part (aucun chemin ne peut sortir du dossier, pas de lien symbolique) ;
  4. la NOUVELLE version doit réussir son auto-test avant que quoi que ce soit soit remplacé ;
  5. le remplacement se fait application fermée, par deux renommages, avec retour automatique
     à l'ancienne version si quelque chose échoue.
Rien de tout cela ne touche la tablette, les notes synchronisées ni les réglages.

Le dépôt est public : aucun identifiant n'est nécessaire ni stocké. Les variables d'environnement
ENCRESYNC_* servent uniquement aux tests et sont ignorées par l'exe distribué.
"""
from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional

import requests

from . import __version__
from .config import APP_NAME, Config, app_dir, set_launch_at_login

log = logging.getLogger("encre")

FROZEN = bool(getattr(sys, "frozen", False))


def dev_env(name: str) -> str:
    """Variable réservée aux tests : toujours vide dans l'exe distribué (rien ne peut détourner les mises à jour)."""
    return "" if FROZEN else os.environ.get(name, "")


API = (dev_env("ENCRESYNC_GITHUB_API") or "https://api.github.com").rstrip("/")
EXE_NAME = "EncreSync.exe" if os.name == "nt" else "EncreSync"
MARKER = "encresync-install.json"
CHECK_EVERY_S = 6 * 3600
MAX_ZIP_BYTES = 700 * 1024 * 1024
MAX_UNPACKED_BYTES = 2 * 1024 ** 3
MAX_FILES = 20000
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EncreSync"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UA = f"EncreSync/{__version__}"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

Progress = Callable[[int, int], None]


class UpdateError(Exception):
    """Erreur présentable telle quelle. kind : offline, auth, access, none, rate, integrity, selftest,
    locked, disk, config, cancel, incomplete, error."""

    def __init__(self, msg: str, kind: str = "error"):
        super().__init__(msg)
        self.kind = kind


# ------------------------------------------------------------------ versions
def parse_version(s: str) -> Optional[tuple]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (s or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def is_newer(remote: str, local: str = __version__) -> bool:
    r, loc = parse_version(remote), parse_version(local)
    return bool(r and loc and r > loc)


def built_in_repo() -> str:
    """Dépôt inscrit dans l'exe par la compilation GitHub (encre/_build.py, généré)."""
    if dev_env("ENCRESYNC_NO_BUILTIN_REPO"):                 # tests : faux dépôt
        return ""
    try:
        from ._build import REPO  # type: ignore
        return str(REPO)
    except Exception:
        return ""


def valid_repo(repo: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo or ""))


# ------------------------------------------------------------------ réglages
@dataclass
class UpdateSettings:
    repo: str = ""
    auto_check: bool = True
    skipped: str = ""          # version que l'utilisateur a choisi d'ignorer
    last_check: float = 0.0
    last_seen: str = ""

    @staticmethod
    def path() -> Path:
        return app_dir() / "update.json"

    @classmethod
    def load(cls) -> UpdateSettings:
        s = cls()
        legacy_secret = False
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                s.repo = str(data.get("repo") or "")
                s.auto_check = bool(data.get("auto_check", True))
                s.skipped = str(data.get("skipped") or "")
                s.last_check = float(data.get("last_check") or 0)
                s.last_seen = str(data.get("last_seen") or "")
                legacy_secret = "token" in data          # version 1.3.0 : jeton d'un dépôt alors privé
        except FileNotFoundError:
            pass
        except Exception:
            log.warning("update.json illisible : réglages de mise à jour par défaut")
        s.repo = built_in_repo() or s.repo
        if legacy_secret:                               # le jeton ne sert plus : il est effacé du disque
            try:
                s.save()
                log.info("Ancien jeton GitHub effacé de update.json")
            except OSError:
                log.exception("update.json")
        return s

    def save(self) -> None:
        p = self.path()
        tmp = p.with_name("update.json.tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


# ------------------------------------------------------------------ emplacements
def local_appdata() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def default_install_dir() -> Path:
    """%LOCALAPPDATA%\\Programs\\EncreSync : emplacement standard des applis « par utilisateur »
    (VS Code, Discord…) — ni droits administrateur, ni fenêtre UAC à chaque mise à jour."""
    return local_appdata() / "Programs" / APP_NAME


def updates_dir() -> Path:
    d = local_appdata() / APP_NAME / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def current_app_root() -> Optional[Path]:
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def read_marker(root: Path) -> dict:
    try:
        data = json.loads((root / MARKER).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def managed_root() -> Optional[Path]:
    """Dossier d'installation si cette copie a été installée par l'installateur (sinon : pas de mise à jour auto)."""
    root = current_app_root()
    return root if root is not None and (root / MARKER).is_file() else None


def backup_dir(root: Path) -> Path:
    return root.with_name(root.name + ".old")


def backup_version(root: Path) -> str:
    b = backup_dir(root)
    return str(read_marker(b).get("version", "")) if (b / EXE_NAME).is_file() else ""


# ------------------------------------------------------------------ GitHub
@dataclass
class Release:
    version: str
    tag: str
    name: str
    notes: str
    url: str
    zip_name: str
    zip_api_url: str
    zip_size: int
    sha_api_url: str
    published: str = ""


class GitHub:
    def __init__(self, repo: str, timeout: float = 20.0):
        if not valid_repo(repo):
            raise UpdateError("Dépôt GitHub non configuré : réinstalle avec EncreSync-Setup.exe.", "config")
        self.repo, self.timeout = repo, timeout
        self.s = requests.Session()          # proxy système respecté (réseau d'école, etc.)
        self.s.headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                               "User-Agent": UA})

    def _get(self, url: str, **kw) -> requests.Response:
        url = url if url.startswith(("https://", "http://")) else API + url
        try:
            return self.s.get(url, timeout=self.timeout, **kw)
        except requests.RequestException as e:
            raise UpdateError("GitHub est injoignable : vérifie la connexion Internet.", "offline") from e

    @staticmethod
    def _raise_for(r: requests.Response, what: str) -> None:
        if r.status_code < 400:
            return
        r.close()
        if r.status_code in (403, 429) and r.headers.get("X-RateLimit-Remaining") == "0":
            raise UpdateError("Trop de demandes envoyées à GitHub : réessaie dans une heure.", "rate")
        if r.status_code in (401, 403, 404):
            raise UpdateError(f"{what} introuvable sur GitHub : le dépôt a peut-être été renommé ou rendu privé.",
                              "access")
        raise UpdateError(f"GitHub a répondu {r.status_code} ({what}).")

    def check_access(self) -> None:
        self._raise_for(self._get(f"/repos/{self.repo}"), "Dépôt")

    def latest(self, tag: str = "") -> Release:
        path = f"/repos/{self.repo}/releases/tags/{tag}" if tag else f"/repos/{self.repo}/releases/latest"
        r = self._get(path)
        if r.status_code == 404:               # pas de version publiée… ou pas d'accès : on distingue
            r.close()
            self.check_access()
            raise UpdateError("Aucune version n'est encore publiée sur GitHub.", "none")
        self._raise_for(r, "Version")
        try:
            data = r.json()
        except ValueError as e:
            raise UpdateError("Réponse de GitHub illisible.") from e
        return self.parse_release(data)

    @staticmethod
    def parse_release(data: dict) -> Release:
        tag = str(data.get("tag_name", ""))
        v = parse_version(tag)
        if not v:
            raise UpdateError(f"Numéro de version inattendu sur GitHub : {tag!r}.", "incomplete")
        version = ".".join(map(str, v))
        assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
        zname = f"EncreSync-{version}-win64.zip"
        z, h = assets.get(zname), assets.get(zname + ".sha256")
        if not z or not h:
            raise UpdateError(f"La version {version} est incomplète sur GitHub (archive ou empreinte absente).",
                              "incomplete")
        return Release(version=version, tag=tag, name=str(data.get("name") or f"EncreSync {version}"),
                       notes=str(data.get("body") or ""), url=str(data.get("html_url") or ""),
                       zip_name=zname, zip_api_url=str(z.get("url")), zip_size=int(z.get("size") or 0),
                       sha_api_url=str(h.get("url")), published=str(data.get("published_at") or ""))

    def _asset(self, api_url: str) -> requests.Response:
        r = self._get(api_url, headers={"Accept": "application/octet-stream"}, allow_redirects=False, stream=True)
        if r.status_code in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location", "")
            r.close()
            if not loc.startswith("https://") and not (API.startswith("http://") and loc.startswith("http://")):
                raise UpdateError("Redirection de téléchargement inattendue : refusée.", "integrity")
            try:
                # Lien signé et temporaire vers le stockage de GitHub.
                r = requests.get(loc, timeout=self.timeout, stream=True, headers={"User-Agent": UA})
            except requests.RequestException as e:
                raise UpdateError("Téléchargement interrompu : vérifie la connexion Internet.", "offline") from e
        self._raise_for(r, "Fichier")
        return r

    def fetch_sha256(self, rel: Release) -> str:
        r = self._asset(rel.sha_api_url)
        try:
            raw = b""
            for chunk in r.iter_content(1024):
                raw += chunk
                if len(raw) > 4096:
                    break
        except requests.RequestException as e:
            raise UpdateError("Téléchargement interrompu : vérifie la connexion Internet.", "offline") from e
        finally:
            r.close()
        sha = (raw.decode("ascii", "replace").split() or [""])[0].lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise UpdateError("Empreinte SHA-256 publiée illisible : mise à jour refusée.", "integrity")
        return sha

    def download(self, rel: Release, dest: Path, progress: Optional[Progress] = None,
                 cancel: Optional[Callable[[], bool]] = None) -> Path:
        if not 0 < rel.zip_size <= MAX_ZIP_BYTES:
            raise UpdateError("Taille d'archive inattendue : mise à jour refusée.", "integrity")
        expected = self.fetch_sha256(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        h, done = hashlib.sha256(), 0
        r = self._asset(rel.zip_api_url)
        try:
            with open(part, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if cancel and cancel():
                        raise UpdateError("Téléchargement annulé.", "cancel")
                    if not chunk:
                        continue
                    done += len(chunk)
                    if done > rel.zip_size:
                        raise UpdateError("Archive plus grosse qu'annoncé : téléchargement refusé.", "integrity")
                    h.update(chunk)
                    f.write(chunk)
                    if progress:
                        progress(done, rel.zip_size)
            if done != rel.zip_size:
                raise UpdateError("Téléchargement incomplet : réessaie.", "offline")
            if h.hexdigest() != expected:
                raise UpdateError("L'empreinte SHA-256 ne correspond pas à celle publiée : fichier refusé.",
                                  "integrity")
            os.replace(part, dest)
            return dest
        except requests.RequestException as e:
            raise UpdateError("Téléchargement interrompu : vérifie la connexion Internet.", "offline") from e
        finally:
            r.close()
            part.unlink(missing_ok=True)


# ------------------------------------------------------------------ préparation
def safe_extract(zip_path: Path, dest: Path) -> Path:
    """Extraction sûre : refuse chemins absolus, « .. », lecteurs, liens ; limite taille et nombre."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    root = dest.resolve()
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
                raise UpdateError("Archive refusée (trop volumineuse).", "integrity")
            for i in infos:
                name = i.filename.replace("\\", "/")
                p = PurePosixPath(name)
                if not p.parts:
                    continue
                if p.is_absolute() or ".." in p.parts or ":" in p.parts[0]:
                    raise UpdateError(f"Archive refusée (chemin interdit : {name}).", "integrity")
                if stat.S_ISLNK(i.external_attr >> 16):
                    raise UpdateError(f"Archive refusée (lien symbolique : {name}).", "integrity")
                target = (dest / Path(*p.parts)).resolve()
                if target != root and root not in target.parents:
                    raise UpdateError(f"Archive refusée (chemin interdit : {name}).", "integrity")
                if i.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                if os.name != "nt" and (i.external_attr >> 16) & 0o111:
                    target.chmod(target.stat().st_mode | 0o755)
    except (zipfile.BadZipFile, OSError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise UpdateError(f"Archive illisible ({e}).", "integrity") from e
    except UpdateError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


def staged_app(stage: Path) -> Path:
    for cand in (stage / APP_NAME, stage):
        if (cand / EXE_NAME).is_file():
            return cand
    raise UpdateError(f"Archive incomplète : {EXE_NAME} absent.", "integrity")


def _no_window() -> dict:
    return {"creationflags": CREATE_NO_WINDOW} if os.name == "nt" else {}


def selftest_app(app_root: Path, timeout: float = 240) -> None:
    exe = app_root / EXE_NAME
    try:
        r = subprocess.run([str(exe), "--selftest"], timeout=timeout, capture_output=True, cwd=str(app_root),
                           **_no_window())
    except subprocess.TimeoutExpired as e:
        raise UpdateError("La nouvelle version ne répond pas à son auto-test : rien n'a été remplacé.",
                          "selftest") from e
    except OSError as e:
        raise UpdateError(f"Impossible de lancer la nouvelle version ({e}) : rien n'a été remplacé.",
                          "selftest") from e
    if r.returncode != 0:
        raise UpdateError("La nouvelle version a échoué à son auto-test : rien n'a été remplacé.", "selftest")


# ------------------------------------------------------------------ remplacement atomique
def _retries() -> int:
    try:
        return max(1, int(dev_env("ENCRESYNC_SWAP_RETRIES") or "40"))
    except ValueError:
        return 40


def _retry(fn, what: str, tries: Optional[int] = None, delay: float = 0.5):
    last: Optional[BaseException] = None
    for _ in range(tries or _retries()):
        try:
            return fn()
        except OSError as e:
            last = e
            time.sleep(delay)
    raise UpdateError(f"{what} impossible ({last}). Un fichier d'EncreSync est encore ouvert "
                      "(antivirus, explorateur…) : réessaie dans une minute.", "locked")


def tree_stats(root: Path) -> tuple[int, int]:
    n = size = 0
    for p in root.rglob("*"):
        if p.is_file():
            n += 1
            size += p.stat().st_size
    return n, size


def check_target(target: Path) -> None:
    """Refuse de remplacer un dossier qui n'est pas une installation d'EncreSync."""
    t = target.absolute()
    if t.parent == t:
        raise UpdateError("Destination invalide (racine d'un disque).", "config")
    if t.exists():
        if not t.is_dir():
            raise UpdateError(f"« {t} » n'est pas un dossier : rien n'a été touché.", "config")
        if any(t.iterdir()) and not (t / EXE_NAME).is_file():
            raise UpdateError(f"« {t} » n'est pas une installation d'EncreSync : rien n'a été touché.", "config")


def swap_in(source: Path, target: Path) -> Optional[Path]:
    """Remplace `target` par une copie de `source`. Renvoie le dossier de l'ancienne version (ou None).

    Garantie : en cas d'échec, `target` est laissé exactement tel qu'il était.
    """
    source = source.resolve()
    target = target.absolute()
    if source == target.resolve() or source in target.resolve().parents or target.resolve() in source.parents:
        raise UpdateError("La source et la destination se chevauchent.", "config")
    if not (source / EXE_NAME).is_file():
        raise UpdateError(f"Version à installer incomplète ({EXE_NAME} absent).", "integrity")
    check_target(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    new = target.with_name(target.name + ".new")
    old = backup_dir(target)

    # 1) copie complète à côté (même disque → les renommages suivants sont instantanés)
    shutil.rmtree(new, ignore_errors=True)
    try:
        shutil.copytree(source, new)
        if tree_stats(new) != tree_stats(source):
            raise UpdateError("Copie incomplète (disque plein ?) : rien n'a été remplacé.", "disk")
    except OSError as e:
        shutil.rmtree(new, ignore_errors=True)
        raise UpdateError(f"Copie impossible ({e}) : rien n'a été remplacé.", "disk") from e
    except UpdateError:
        shutil.rmtree(new, ignore_errors=True)
        raise

    # 2) l'ancienne version passe en sauvegarde
    had_old = target.exists()
    if had_old:
        if old.exists():
            try:
                _retry(lambda: shutil.rmtree(old), "Nettoyage de l'ancienne sauvegarde", tries=6)
            except UpdateError:
                try:
                    os.replace(old, old.with_name(f"{old.name}-{int(time.time())}"))   # nettoyée plus tard
                except OSError:
                    pass
        try:
            _retry(lambda: os.replace(target, old), "Mise de côté de la version actuelle")
        except UpdateError:
            shutil.rmtree(new, ignore_errors=True)
            raise

    # 3) la nouvelle version prend sa place — sinon, retour immédiat de l'ancienne
    try:
        _retry(lambda: os.replace(new, target), "Mise en place de la nouvelle version")
    except UpdateError:
        if had_old and not target.exists():
            try:
                os.replace(old, target)
            except OSError:
                log.exception("Retour arrière impossible")
        shutil.rmtree(new, ignore_errors=True)
        raise
    return old if had_old else None


def write_marker(target: Path, repo: str) -> None:
    (target / MARKER).write_text(json.dumps({"version": __version__, "installed": datetime.now().isoformat(
        timespec="seconds"), "repo": repo}, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ processus
def wait_for_pid(pid: int, timeout: float) -> bool:
    """True quand le processus `pid` est terminé (ou n'existe pas)."""
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x00100000, False, pid)          # SYNCHRONIZE
        if not h:
            return True
        try:
            return k32.WaitForSingleObject(h, int(timeout * 1000)) == 0
        finally:
            k32.CloseHandle(h)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        try:                                                  # processus terminé mais pas encore récupéré
            if Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] == "Z":
                return True
        except (OSError, IndexError):
            pass
        time.sleep(0.2)
    return False


def other_instances() -> list[int]:
    """PID des autres EncreSync.exe en cours (Windows)."""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, errors="replace", timeout=30, **_no_window()).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for row in csv.reader(out.splitlines()):
        if len(row) > 1 and row[0].lower() == EXE_NAME.lower() and row[1].isdigit() and int(row[1]) != os.getpid():
            pids.append(int(row[1]))
    return pids


def pipe_name() -> str:
    return f"EncreSync-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"


def ask_running_app_to_quit() -> bool:
    """Demande à l'EncreSync ouvert de se fermer proprement (il attend la fin d'une synchro en cours)."""
    if os.name != "nt":
        return False
    for _ in range(10):
        try:
            with open(rf"\\.\pipe\{pipe_name()}", "wb", buffering=0) as f:
                f.write(b"quit")
            return True
        except FileNotFoundError:
            return False
        except OSError:
            time.sleep(0.3)
    return False


def close_other_instances(timeout: float = 120) -> None:
    pids = other_instances()
    if not pids:
        return
    ask_running_app_to_quit()
    deadline = time.time() + timeout
    for pid in pids:
        if not wait_for_pid(pid, max(1.0, deadline - time.time())):
            raise UpdateError("EncreSync est encore ouvert (synchro en cours ?). Quitte-le (clic droit sur son "
                              "icône près de l'horloge › Quitter), puis réessaie.", "locked")


def launch_detached(args: list) -> None:
    kw: dict = {"close_fds": True, "cwd": str(Path(args[0]).parent)}
    if os.name == "nt":
        kw["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen([str(a) for a in args], **kw)


# ------------------------------------------------------------------ intégration Windows
def _shell_folder(csidl: int) -> Optional[Path]:
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) != 0:
        return None
    return Path(buf.value)


def start_menu_dir() -> Optional[Path]:
    return _shell_folder(0x0002)           # CSIDL_PROGRAMS


def desktop_dir() -> Optional[Path]:
    return _shell_folder(0x0010)           # CSIDL_DESKTOPDIRECTORY (suit la redirection OneDrive)


def make_shortcut(lnk: Path, exe: Path) -> None:
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ES_LNK);"
          "$s.TargetPath=$env:ES_EXE;$s.WorkingDirectory=$env:ES_DIR;$s.IconLocation=$env:ES_EXE+',0';"
          "$s.Description='EncreSync';$s.Save()")
    env = dict(os.environ, ES_LNK=str(lnk), ES_EXE=str(exe), ES_DIR=str(exe.parent))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, timeout=90,
                   check=True, capture_output=True, **_no_window())


def shortcut_paths() -> list[Path]:
    return [d / "EncreSync.lnk" for d in (start_menu_dir(), desktop_dir()) if d]


def register_uninstall(target: Path, repo: str) -> None:
    import winreg  # type: ignore
    exe = target / EXE_NAME
    vals = {"DisplayName": "EncreSync", "DisplayVersion": __version__, "Publisher": "EncreSync",
            "DisplayIcon": f"{exe},0", "InstallLocation": str(target),
            "UninstallString": f'"{exe}" --uninstall', "QuietUninstallString": f'"{exe}" --uninstall --quiet',
            "InstallDate": datetime.now().strftime("%Y%m%d"),
            "Comments": "Synchronisation de la reMarkable par câble USB"}
    if valid_repo(repo):
        vals["URLInfoAbout"] = f"https://github.com/{repo}"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for name, val in vals.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(tree_stats(target)[1] // 1024))
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def repoint_autostart(target: Path) -> None:
    """Si le démarrage avec Windows est activé, il pointe vers la copie installée."""
    import winreg  # type: ignore
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            winreg.QueryValueEx(k, APP_NAME)
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, f'"{target / EXE_NAME}" --minimized')
    except FileNotFoundError:
        pass


def _best_effort(what: str, fn, *a) -> None:
    try:
        fn(*a)
    except Exception:
        log.exception("%s : échec (non bloquant)", what)


# ------------------------------------------------------------------ résultats
def last_result_path() -> Path:
    return updates_dir() / "last-update.json"


def _write_json(path: Optional[Path], data: dict) -> None:
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.exception("Écriture de %s impossible", path)


def take_last_result() -> Optional[dict]:
    p = last_result_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    p.unlink(missing_ok=True)
    return data if isinstance(data, dict) else None


def cleanup_updates(install_root: Optional[Path] = None, min_age_s: float = 60) -> None:
    """Supprime les téléchargements et dossiers temporaires laissés par les installations précédentes."""
    now = time.time()
    try:
        for p in updates_dir().iterdir():
            if p.name == "last-update.json":
                continue
            try:
                if now - p.stat().st_mtime < min_age_s:
                    continue
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink()
            except OSError:
                pass
    except OSError:
        pass
    if install_root:
        for p in install_root.parent.glob(install_root.name + ".old-*"):
            shutil.rmtree(p, ignore_errors=True)
        shutil.rmtree(install_root.with_name(install_root.name + ".new"), ignore_errors=True)


# ------------------------------------------------------------------ modes en ligne de commande
def cli_install(apply: bool, source: Optional[str], target: Optional[str], wait_pid: Optional[str],
                desktop: bool, launch: bool, result_file: Optional[str], from_version: Optional[str],
                autostart: bool = False) -> int:
    """--install (depuis l'installateur) et --apply-update (depuis l'appli), exécutés par la NOUVELLE version."""
    src = Path(source) if source else current_app_root()
    tgt = Path(target) if target else default_install_dir()
    res = {"ok": False, "mode": "update" if apply else "install", "from": from_version or "", "to": __version__,
           "at": time.time(), "target": str(tgt)}
    try:
        if src is None:
            raise UpdateError("Ce mode n'est disponible que dans EncreSync.exe.", "config")
        if wait_pid and not wait_for_pid(int(wait_pid), 120):
            raise UpdateError("L'ancienne version ne s'est pas fermée : mise à jour annulée.", "locked")
        close_other_instances()
        log.info("%s : %s -> %s", "Mise à jour" if apply else "Installation", src, tgt)
        swap_in(src, tgt)
        repo = UpdateSettings.load().repo                  # dépôt inscrit dans l'exe en priorité
        write_marker(tgt, repo)
        if os.name == "nt" and not dev_env("ENCRESYNC_TEST_NO_SYSTEM"):          # tests : ni registre ni raccourcis
            _best_effort("Entrée « Applications installées »", register_uninstall, tgt, repo)
            _best_effort("Démarrage avec Windows", repoint_autostart, tgt)
            if not apply:
                sm = start_menu_dir()
                if sm:
                    _best_effort("Raccourci menu Démarrer", make_shortcut, sm / "EncreSync.lnk", tgt / EXE_NAME)
                dk = desktop_dir()
                if desktop and dk:
                    _best_effort("Raccourci Bureau", make_shortcut, dk / "EncreSync.lnk", tgt / EXE_NAME)
            if autostart:
                _best_effort("Démarrage avec Windows", set_launch_at_login, True, tgt / EXE_NAME)
        if autostart:
            cfg = Config.load()
            cfg.launch_at_login = True
            _best_effort("Réglage « Lancer avec Windows »", cfg.save)
        if valid_repo(repo):
            s = UpdateSettings.load()
            s.repo = repo
            s.save()
        res["ok"] = True
        log.info("%s terminée : version %s", "Mise à jour" if apply else "Installation", __version__)
    except UpdateError as e:
        res.update(error=str(e), kind=e.kind)
        log.error("Échec : %s", e)
    except Exception as e:                                   # pragma: no cover - filet de sécurité
        log.exception("Échec inattendu")
        res.update(error=f"Erreur inattendue : {e}", kind="error")
    _write_json(Path(result_file) if result_file else None, res)
    _write_json(last_result_path(), res)
    exe = tgt / EXE_NAME
    if launch and exe.is_file():
        try:                     # même après un échec : l'ancienne version (remise en place) s'ouvre et l'explique
            launch_detached([exe, "--after-update"])
        except OSError:
            log.exception("Relance impossible")
    return 0 if res["ok"] else 1


def _message_box(text: str, title: str = "EncreSync", yes_no: bool = False) -> bool:
    if os.name != "nt":
        return True
    import ctypes
    flags = (0x04 | 0x20) if yes_no else 0x40              # MB_YESNO|MB_ICONQUESTION ou MB_ICONINFORMATION
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x10000) in (1, 6)   # MB_SETFOREGROUND


def cli_uninstall(quiet: bool) -> int:
    root = current_app_root()
    if root is None or os.name != "nt":
        return 1
    if not quiet and not _message_box(
            "Désinstaller EncreSync ?\n\nTes notes synchronisées (dossier Tablette) et tes réglages sont conservés. "
            "Rien n'est modifié sur la tablette.", "Désinstaller EncreSync", yes_no=True):
        return 1
    try:
        close_other_instances()
    except UpdateError as e:
        if not quiet:
            _message_box(str(e))
        return 1
    for lnk in shortcut_paths():
        try:
            lnk.unlink(missing_ok=True)
        except OSError:
            pass
    import winreg  # type: ignore
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, APP_NAME)
    except OSError:
        pass
    shutil.rmtree(updates_dir(), ignore_errors=True)
    # Un exe ne peut pas effacer son propre dossier : cmd s'en charge 3 s après notre fermeture.
    # Ligne de commande passée telle quelle (une liste ferait échapper les guillemets en \" , que cmd ne comprend pas) ;
    # /s : cmd retire seulement les guillemets extérieurs.
    cmd = (f'cmd.exe /d /s /c "ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{root}" '
           f'& if exist "{backup_dir(root)}" rmdir /s /q "{backup_dir(root)}""')
    subprocess.Popen(cmd, cwd=str(root.parent), close_fds=True, creationflags=CREATE_NO_WINDOW)
    log.info("Désinstallation : %s", root)
    return 0


def cli_check(result_file: Optional[str], tag: Optional[str], download: bool) -> int:
    """Vérification (et téléchargement optionnel) en ligne de commande — utilisé par les tests de publication."""
    s = UpdateSettings.load()
    res: dict = {"ok": False}
    try:
        gh = GitHub(s.repo)
        rel = gh.latest(tag or "")
        res.update(version=rel.version, size=rel.zip_size)
        if download:
            d = updates_dir() / "check"
            z = gh.download(rel, d / rel.zip_name)
            app = staged_app(safe_extract(z, d / "stage"))
            res["staged"] = str(app)
            shutil.rmtree(d, ignore_errors=True)
        res["ok"] = True
    except UpdateError as e:
        res.update(error=str(e), kind=e.kind)
    _write_json(Path(result_file) if result_file else None, res)
    return 0 if res["ok"] else 1
