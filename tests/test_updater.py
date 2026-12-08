"""Mises à jour : faux GitHub (API + serveur de téléchargement séparé), extraction sûre, remplacement atomique.

Lancer : python tests/test_updater.py
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TMP = Path(tempfile.mkdtemp())
os.environ["ENCRESYNC_GITHUB_API"] = "http://127.0.0.1:8791"
os.environ["ENCRESYNC_SWAP_RETRIES"] = "2"
os.environ["ENCRESYNC_TEST_NO_SYSTEM"] = "1"
os.environ["ENCRESYNC_NO_BUILTIN_REPO"] = "1"        # le dépôt inscrit par la compilation ne compte pas ici          # jamais de registre ni de raccourci pendant les tests
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")
os.environ["LOCALAPPDATA"] = os.environ["XDG_DATA_HOME"] = str(TMP / "local")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))

from encre import __version__, updater  # noqa: E402
from encre.updater import (  # noqa: E402
    EXE_NAME,
    GitHub,
    UpdateError,
    UpdateSettings,
    is_newer,
    parse_version,
    safe_extract,
    selftest_app,
    staged_app,
    swap_in,
)

PASSED = []
WIN = os.name == "nt"


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def raises(kind, fn, *a, **kw):
    try:
        fn(*a, **kw)
    except UpdateError as e:
        return e.kind == kind
    return False


def tree(p: Path) -> dict:
    return {x.relative_to(p).as_posix(): x.read_bytes() for x in sorted(p.rglob("*")) if x.is_file()}


# ---------------------------------------------------------------- fausse appli et archive
def fake_app(version: str, selftest_code: int = 0) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo(f"EncreSync/{EXE_NAME}")
        info.external_attr = 0o755 << 16
        z.writestr(info, f"#!/bin/sh\n[ \"$1\" = \"--selftest\" ] && exit {selftest_code}\nexit 0\n")
        z.writestr("EncreSync/_internal/version.txt", version)
        z.writestr("EncreSync/_internal/lib/data.bin", os.urandom(50_000))
    return buf.getvalue()


NEW_VERSION = "9.9.9"
ZIP = fake_app(NEW_VERSION)


class GH:
    zip = ZIP
    sha = hashlib.sha256(ZIP).hexdigest()
    release = True
    api_auth: list = []
    blob_auth: list = []
    size_override = None
    truncate = False
    tamper = False


def release_json():
    base = "http://127.0.0.1:8791/repos/o/r/releases/assets"
    z = f"EncreSync-{NEW_VERSION}-win64.zip"
    return {"tag_name": f"v{NEW_VERSION}", "name": f"EncreSync {NEW_VERSION}", "body": "- Nouveautés\n- Corrections",
            "html_url": "https://github.com/o/r/releases/v9.9.9", "published_at": "2026-12-08T12:00:00Z",
            "assets": [{"name": z, "url": f"{base}/1", "size": GH.size_override or len(GH.zip)},
                       {"name": z + ".sha256", "url": f"{base}/2", "size": 90}]}


class Api(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        GH.api_auth.append(self.headers.get("Authorization"))
        if self.path == "/repos/o/r":
            return self._json(200, {"full_name": "o/r", "private": True})
        if self.path == "/repos/o/r/releases/latest":
            return self._json(200, release_json()) if GH.release else self._json(404, {"message": "Not Found"})
        if self.path.startswith("/repos/o/r/releases/assets/"):
            if self.headers.get("Accept") != "application/octet-stream":
                return self._json(415, {})
            what = "zip" if self.path.endswith("/1") else "sha"
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:8792/blob/{what}?sig=temporaire")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(404, {})


class Blob(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        GH.blob_auth.append(self.headers.get("Authorization"))
        if self.path.startswith("/blob/sha"):
            body = f"{GH.sha}  EncreSync-{NEW_VERSION}-win64.zip\n".encode()
        else:
            body = GH.zip
            if GH.tamper:
                body = body[:-1] + bytes([body[-1] ^ 1])
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[: len(body) // 2] if GH.truncate and self.path.startswith("/blob/zip") else body)


api = ThreadingHTTPServer(("127.0.0.1", 8791), Api)
blob = ThreadingHTTPServer(("127.0.0.1", 8792), Blob)
for srv in (api, blob):
    threading.Thread(target=srv.serve_forever, daemon=True).start()

# ---------------------------------------------------------------- versions
print("Versions")
check(parse_version("v1.3.0") == (1, 3, 0) and parse_version("1.10.2") == (1, 10, 2), "lecture des numéros")
check(parse_version("1.3") is None and parse_version("v1.3.0-beta") is None, "numéros invalides refusés")
check(is_newer("1.10.0", "1.9.9") and not is_newer("1.3.0", "1.3.0") and not is_newer("1.2.9", "1.3.0"),
      "comparaison numérique (1.10 > 1.9)")
check(is_newer(NEW_VERSION, __version__), "la fausse version est plus récente")

# ---------------------------------------------------------------- GitHub
print("GitHub (faux serveur)")
rel = GitHub("o/r").latest()
check(rel.version == NEW_VERSION and rel.zip_size == len(ZIP) and "Nouveautés" in rel.notes,
      "dernière version lue (numéro, taille, notes)")
check(raises("access", GitHub("o/disparu").latest), "dépôt introuvable (renommé, privé) : message clair")
GH.release = False
check(raises("none", GitHub("o/r").latest), "aucune version publiée : message clair")
GH.release = True
check(raises("config", GitHub, "pas un dépôt"), "nom de dépôt invalide refusé")
_api = updater.API
updater.API = "http://127.0.0.1:1"
check(raises("offline", GitHub("o/r").latest), "hors ligne : message clair, pas de plantage")
updater.API = _api

print("Téléchargement")
dl = TMP / "dl"
GH.api_auth.clear()
GH.blob_auth.clear()
z = GitHub("o/r").download(rel, dl / rel.zip_name)
check(hashlib.sha256(z.read_bytes()).hexdigest() == GH.sha, "archive téléchargée, SHA-256 conforme")
check(GH.api_auth and GH.blob_auth and all(a is None for a in GH.api_auth + GH.blob_auth),
      "aucun identifiant envoyé, ni à l'API ni au serveur de fichiers")
z.unlink()

GH.tamper = True
check(raises("integrity", GitHub("o/r").download, rel, dl / rel.zip_name), "archive modifiée : refusée")
GH.tamper = False
check(not (dl / rel.zip_name).exists() and not list(dl.glob("*.part")), "rien de gardé après un refus")
GH.truncate = True
check(raises("offline", GitHub("o/r").download, rel, dl / rel.zip_name), "téléchargement coupé : refusé")
GH.truncate = False
GH.size_override = 1000
small = GitHub("o/r").latest()
check(raises("integrity", GitHub("o/r").download, small, dl / small.zip_name),
      "archive plus grosse qu'annoncé : refusée")
GH.size_override = None
check(raises("cancel", GitHub("o/r").download, rel, dl / rel.zip_name, None, lambda: True),
      "annulation prise en compte")

# ---------------------------------------------------------------- extraction
print("Extraction sûre")


def evil_zip(name, data=b"x", attr=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zz:
        zz.writestr("EncreSync/ok.txt", "ok")
        info = zipfile.ZipInfo(name)
        if attr is not None:
            info.external_attr = attr
        zz.writestr(info, data)
    p = TMP / "evil.zip"
    p.write_bytes(buf.getvalue())
    return p


outside = TMP / "evil.txt"
for name, label in (("../evil.txt", "« ../ » (sortie du dossier)"), ("/tmp/evil.txt", "chemin absolu"),
                    ("C:/evil.txt", "lecteur Windows"), ("EncreSync/../../evil.txt", "« .. » au milieu")):
    check(raises("integrity", safe_extract, evil_zip(name), TMP / "stage-evil"), f"refusé : {label}")
check(not outside.exists() and not (TMP / "stage-evil").exists(), "rien n'a été écrit, dossier nettoyé")
check(raises("integrity", safe_extract, evil_zip("EncreSync/lien", b"/etc/passwd", 0o120777 << 16),
             TMP / "stage-evil"), "lien symbolique refusé")
bad = TMP / "bad.zip"
bad.write_bytes(b"ceci n'est pas un zip")
check(raises("integrity", safe_extract, bad, TMP / "stage-bad"), "archive corrompue refusée")

zp = TMP / "good.zip"
zp.write_bytes(ZIP)
stage = safe_extract(zp, TMP / "stage")
app = staged_app(stage)
check(app.name == "EncreSync" and (app / "_internal/version.txt").read_text() == NEW_VERSION,
      "archive valide extraite, appli trouvée")
if not WIN:
    selftest_app(app)
    check(True, "auto-test de la nouvelle version réussi")
    zp2 = TMP / "ko.zip"
    zp2.write_bytes(fake_app("9.9.9", selftest_code=3))
    check(raises("selftest", selftest_app, staged_app(safe_extract(zp2, TMP / "stage-ko"))),
          "nouvelle version qui échoue à son auto-test : refusée")

# ---------------------------------------------------------------- remplacement
print("Remplacement atomique")


def make_install(p: Path, version: str):
    shutil.rmtree(p, ignore_errors=True)
    (p / "_internal").mkdir(parents=True)
    (p / EXE_NAME).write_text("ancien exe")
    (p / "_internal" / "version.txt").write_text(version)
    (p / "_internal" / "vieux_fichier.txt").write_text("disparu dans la nouvelle version")


inst = TMP / "Programs" / "EncreSync"
check(swap_in(app, inst) is None and tree(inst) == tree(app), "première installation : copie exacte")
make_install(inst, "1.0.0")
before = tree(inst)
old = swap_in(app, inst)
check(tree(inst) == tree(app), "mise à jour : nouvelle version exacte (fichiers obsolètes retirés)")
check(old is not None and tree(old) == before, "ancienne version gardée à côté (.old)")
check(not inst.with_name("EncreSync.new").exists(), "aucun dossier temporaire laissé")

make_install(inst, "1.0.0")
shutil.rmtree(updater.backup_dir(inst), ignore_errors=True)
before = tree(inst)
real_replace = os.replace


def fail_on_new(src, dst):
    if str(src).endswith(".new"):
        raise PermissionError("fichier verrouillé (simulation)")
    return real_replace(src, dst)


updater.os.replace = fail_on_new
try:
    check(raises("locked", swap_in, app, inst), "échec au moment de la mise en place détecté")
finally:
    updater.os.replace = real_replace
check(tree(inst) == before, "retour arrière : l'ancienne version est intacte")
check(not inst.with_name("EncreSync.new").exists(), "copie temporaire supprimée")


def fail_on_target(src, dst):
    if Path(src) == inst:
        raise PermissionError("EncreSync encore ouvert (simulation)")
    return real_replace(src, dst)


updater.os.replace = fail_on_target
try:
    check(raises("locked", swap_in, app, inst), "version actuelle verrouillée : refus propre")
finally:
    updater.os.replace = real_replace
check(tree(inst) == before and not inst.with_name("EncreSync.new").exists(), "rien n'a bougé")

other = TMP / "Documents"
other.mkdir()
(other / "cours.pdf").write_text("précieux")
check(raises("config", swap_in, app, other) and (other / "cours.pdf").read_text() == "précieux",
      "refuse d'écraser un dossier qui n'est pas EncreSync")
check(raises("config", swap_in, app, app / "sous"), "source et destination imbriquées refusées")

# ---------------------------------------------------------------- réglages
print("Réglages de mise à jour")
UpdateSettings.path().write_text('{"repo": "o/r", "token": "dpapi:QUFB", "skipped": "9.9.8"}', encoding="utf-8")
s2 = UpdateSettings.load()
raw = json.loads(UpdateSettings.path().read_text(encoding="utf-8"))
check("token" not in raw, "ancien jeton (version 1.3.0) effacé du disque dès la lecture")
check((s2.repo, s2.skipped) == ("o/r", "9.9.8"), "autres réglages conservés à l'identique")

# ---------------------------------------------------------------- mode --apply-update réel
print("Mode --apply-update (processus séparé)")
make_install(inst, "1.0.0")
before = tree(inst)
res_file = TMP / "res.json"
env = dict(os.environ, PYTHONPATH=str(ROOT))
waiter = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
t0 = time.time()
r = subprocess.run([sys.executable, "-m", "encre", "--apply-update", "--source", str(app), "--target", str(inst),
                    "--wait-pid", str(waiter.pid), "--from-version", "1.0.0", "--no-launch", "--result-file",
                    str(res_file)], env=env, cwd=str(TMP), timeout=120)
waiter.wait()
res = json.loads(res_file.read_text(encoding="utf-8"))
check(r.returncode == 0 and res["ok"] and res["from"] == "1.0.0", "mise à jour appliquée (code 0, résultat écrit)")
check(time.time() - t0 >= 1.2, "a attendu la fermeture de l'ancienne version")
check(tree(updater.backup_dir(inst)) == before, "ancienne version gardée pour un retour en arrière")
marker = json.loads((inst / updater.MARKER).read_text(encoding="utf-8"))
check(marker["version"] == __version__ and marker["repo"] == "o/r", "installation marquée (version, dépôt)")
last = updater.take_last_result()
check(last and last["ok"] and updater.take_last_result() is None, "résultat lu une seule fois après redémarrage")

res_file.unlink()
r = subprocess.run([sys.executable, "-m", "encre", "--apply-update", "--source", str(app), "--target",
                    str(other), "--wait-pid", "0", "--no-launch", "--result-file", str(res_file)],
                   env=dict(os.environ, PYTHONPATH=str(ROOT)), cwd=str(TMP), timeout=120)
res = json.loads(res_file.read_text(encoding="utf-8"))
check(r.returncode == 1 and not res["ok"] and res["kind"] == "config" and (other / "cours.pdf").exists(),
      "cible invalide : échec propre, rien touché")

# ---------------------------------------------------------------- interface (contrôleur)
print("Interface : proposition et application")
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from encre.ui import updates as updates_ui  # noqa: E402

qapp = QApplication.instance() or QApplication(sys.argv)


class FakeWin(QWidget):
    def __init__(self):
        super().__init__()
        self.busy_flag, self.notes, self.quitted = False, [], False

    def any_busy(self):
        return self.busy_flag

    def notify(self, t, m):
        self.notes.append((t, m))

    def quit(self):
        self.quitted = True

    def show_normal(self):
        pass


launched = []
updates_ui.launch_detached = lambda args: launched.append([str(a) for a in args])
updates_ui.managed_root = lambda: inst
st = UpdateSettings.load()
st.repo, st.skipped, st.last_check = "o/r", "", 0
st.save()
win = FakeWin()
u = updates_ui.Updates(win)
check(u.enabled, "mises à jour actives pour une copie installée")


def run_worker(timeout=60):
    t = time.time()
    while u.worker is not None and (u.worker.isRunning() or time.time() - t < 0.3) and time.time() - t < timeout:
        qapp.processEvents()
        time.sleep(0.02)
    for _ in range(20):
        qapp.processEvents()


u.check(silent=True)                                   # fenêtre cachée : notification, pas de fenêtre modale
run_worker()
check(any("Mise à jour disponible" in t for t, _ in win.notes) and u._offer_from_tray is not None,
      "fenêtre cachée : notification « mise à jour disponible »")
st.skipped = NEW_VERSION
u.s.skipped = NEW_VERSION
win.notes.clear()
u.check(silent=True)
run_worker()
check(not win.notes, "version ignorée : plus proposée automatiquement")

if not WIN:
    win.busy_flag = True
    u.start(("download", rel))
    check(u._pending is not None and not (u.worker and u.worker.isRunning()),
          "synchro en cours : la mise à jour attend")
    win.busy_flag = False
    u.on_idle()
    run_worker(120)
    check(launched and "--apply-update" in launched[-1] and str(inst) in launched[-1]
          and str(os.getpid()) in launched[-1], "après la synchro : téléchargée, vérifiée, relancée")
    check(win.quitted, "l'appli se ferme pour laisser la place à la nouvelle version")

api.shutdown()
blob.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nTOUS LES TESTS « MISES À JOUR » PASSENT ({len(PASSED)} vérifications)")
