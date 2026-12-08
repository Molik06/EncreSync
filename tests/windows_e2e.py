"""Tests de bout en bout sous Windows (machine de compilation GitHub), avec les vrais exe :
installateur, installation, mise à jour, retour arrière, fermeture propre, désinstallation.

  python tests/windows_e2e.py --setup release/EncreSync-Setup.exe --zip release/EncreSync-X-win64.zip
  python tests/windows_e2e.py --network --setup release/EncreSync-Setup.exe --tag vX   (dépôt public, sans jeton)
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import winreg  # noqa: E402

from encre import __version__  # noqa: E402
from encre.config import Config  # noqa: E402
from encre.updater import (  # noqa: E402
    MARKER,
    RUN_KEY,
    UNINSTALL_KEY,
    UpdateSettings,
    backup_dir,
    default_install_dir,
    desktop_dir,
    start_menu_dir,
)

PASSED = []
T = default_install_dir()
EXE = T / "EncreSync.exe"
SETUP_LOG = Path(os.environ["LOCALAPPDATA"]) / "EncreSync" / "setup.log"
APP_LOG = Path(os.environ["APPDATA"]) / "EncreSync" / "encresync.log"


def dump_logs():
    for p in (SETUP_LOG, APP_LOG):
        if p.exists():
            print(f"----- {p} -----")
            print(p.read_text(encoding="utf-8", errors="replace")[-6000:])


def check(cond, label):
    if not cond:
        print(f"  ✗ {label}")
        dump_logs()
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def run(args, timeout=900, env=None) -> int:
    t = time.time()
    code = subprocess.run([str(a) for a in args], timeout=timeout, env=env).returncode
    print(f"    ({Path(str(args[0])).name} {args[1] if len(args) > 1 else ''} → {code} en {time.time() - t:.0f} s)")
    return code


def reg(name, key=UNINSTALL_KEY):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def shortcuts():
    return [d / "EncreSync.lnk" for d in (start_menu_dir(), desktop_dir()) if d]


def wait_gone(p: Path, timeout=60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if not p.exists():
            return True
        time.sleep(1)
    return False


def read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def uninstall():
    print("Désinstallation")
    check(run([EXE, "--uninstall", "--quiet"]) == 0, "désinstallation lancée")
    check(wait_gone(T, 60), "dossier du programme supprimé")
    check(not backup_dir(T).exists(), "ancienne version supprimée aussi")
    check(reg("DisplayName") is None, "retiré de « Applications installées »")
    check(not any(p.exists() for p in shortcuts()), "raccourcis retirés")
    check(reg("EncreSync", RUN_KEY) is None, "plus de démarrage avec Windows")


def offline(setup: Path, zpath: Path):
    sha = hashlib.sha256(zpath.read_bytes()).hexdigest()
    version = zpath.name.split("-")[1]
    check(version == __version__, f"archive de la version {__version__}")
    tmp = Path(tempfile.mkdtemp())

    print("Installateur")
    check(run([setup, "--selftest"], 120) == 0, "auto-test de l'installateur (JSON, DPAPI, zip, TLS 1.2)")
    res = tmp / "setup.json"
    legacy = UpdateSettings.path()                     # réglages d'une 1.3.0 avec jeton : il doit disparaître
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text('{"repo": "x/y", "token": "dpapi:QUFB", "auto_check": true}', encoding="utf-8")
    check(run([setup, "--silent", "--from-zip", zpath, "--sha256", sha, "--no-launch", "--desktop",
               "--autostart", "--result-file", res]) == 0, "installation silencieuse réussie")
    r = read_json(res)
    check(r and r.get("ok") and r.get("version") == version, "résultat de l'installateur correct")
    check(EXE.is_file() and (T / "_internal").is_dir(), f"installé dans {T}")
    check(read_json(T / MARKER).get("version") == version, "installation marquée avec sa version")
    check(reg("DisplayVersion") == version and str(T) in (reg("UninstallString") or ""),
          "visible dans Paramètres › Applications (version, désinstallation)")
    check(all(p.exists() for p in shortcuts()), "raccourcis menu Démarrer et Bureau créés")
    run_cmd = reg("EncreSync", RUN_KEY) or ""
    check(str(EXE) in run_cmd and "--minimized" in run_cmd, "démarrage avec Windows activé (clé Run de l'utilisateur)")
    check(Config.load().launch_at_login, "case « Lancer avec Windows » cochée dans les Réglages")
    raw = read_json(UpdateSettings.path())
    check("token" not in raw, "ancien jeton GitHub effacé du disque")
    expected_repo = os.environ.get("GITHUB_REPOSITORY", "")
    check(not expected_repo or UpdateSettings.load().repo == expected_repo, "dépôt GitHub enregistré")
    check(run([EXE, "--selftest"], 300) == 0, "l'appli installée réussit son auto-test")

    print("Archive falsifiée")
    stamp = (T / MARKER).read_text(encoding="utf-8")
    check(run([setup, "--silent", "--from-zip", zpath, "--sha256", "0" * 64, "--no-launch"]) != 0,
          "empreinte fausse : installation refusée")
    check((T / MARKER).read_text(encoding="utf-8") == stamp, "installation existante intacte")

    print("Mise à jour (--apply-update)")
    stage = tmp / "stage"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(stage)
    new_exe = stage / "EncreSync" / "EncreSync.exe"
    check(run([new_exe, "--apply-update", "--target", T, "--wait-pid", "0", "--from-version", "0.0.1",
               "--no-launch"]) == 0, "mise à jour appliquée")
    last = read_json(Path(os.environ["LOCALAPPDATA"]) / "EncreSync" / "updates" / "last-update.json")
    check(last and last.get("ok") and last.get("from") == "0.0.1", "résultat transmis à la version relancée")
    check((backup_dir(T) / "EncreSync.exe").is_file(), "ancienne version gardée (retour arrière possible)")
    check(EXE.is_file() and not T.with_name("EncreSync.new").exists(), "nouvelle version en place, rien de temporaire")

    print("Fichier verrouillé → retour arrière")
    locked = next(p for p in (T / "_internal").rglob("*.dll"))
    before = locked.read_bytes()
    env = dict(os.environ, ENCRESYNC_SWAP_RETRIES="3")
    with open(locked, "rb"):
        code = run([new_exe, "--apply-update", "--target", T, "--wait-pid", "0", "--no-launch"], env=env)
    last = read_json(Path(os.environ["LOCALAPPDATA"]) / "EncreSync" / "updates" / "last-update.json")
    check(code == 1 and last and not last.get("ok") and last.get("kind") == "locked",
          "mise à jour refusée proprement (fichier en cours d'utilisation)")
    check(EXE.is_file() and locked.read_bytes() == before and not T.with_name("EncreSync.new").exists(),
          "version installée intacte")

    print("Appli ouverte pendant une mise à jour")
    app = subprocess.Popen([str(EXE), "--minimized"])
    time.sleep(12)
    check(app.poll() is None, "EncreSync démarre et reste ouvert")
    code = run([new_exe, "--apply-update", "--target", T, "--wait-pid", "0", "--no-launch"])
    check(code == 0 and app.poll() is not None, "fermeture propre demandée puis mise à jour appliquée")
    if app.poll() is None:
        app.kill()

    print("Fenêtre de l'installateur")
    gui = subprocess.Popen([str(setup)])
    time.sleep(6)
    check(gui.poll() is None, "la fenêtre de l'installateur s'ouvre sans erreur")
    gui.kill()

    uninstall()
    shutil.rmtree(tmp, ignore_errors=True)


def network(setup: Path, tag: str):
    version = tag.lstrip("v")
    env = {k: v for k, v in os.environ.items() if "TOKEN" not in k}      # aucun identifiant : dépôt public
    print("Téléchargement réel depuis GitHub (dépôt public, sans identifiant)")
    res = Path(tempfile.mkdtemp()) / "net.json"
    check(run([setup, "--silent", "--tag", tag, "--no-launch", "--result-file", res], env=env) == 0,
          "installateur : téléchargement, empreinte, auto-test, installation")
    check(read_json(T / MARKER).get("version") == version, f"version {version} installée")
    check(run([EXE, "--update-check", "--tag", tag, "--download", "--result-file", res], env=env) == 0,
          "l'appli retrouve la version publiée, la télécharge et la vérifie")
    r = read_json(res)
    check(r and r.get("ok") and r.get("version") == version, "vérification de mise à jour correcte")
    check(run([setup, "--silent", "--tag", tag, "--no-launch"], env=env) == 0, "réinstallation par-dessus")
    uninstall()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", required=True)
    ap.add_argument("--zip")
    ap.add_argument("--network", action="store_true")
    ap.add_argument("--tag")
    a = ap.parse_args()
    if a.network:
        network(Path(a.setup).resolve(), a.tag)
    else:
        offline(Path(a.setup).resolve(), Path(a.zip).resolve())
    print(f"\nTESTS WINDOWS DE BOUT EN BOUT : {len(PASSED)} vérifications")
    return 0


if __name__ == "__main__":
    sys.exit(main())
