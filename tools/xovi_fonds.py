"""Fonds d'écran de veille aléatoires sur reMarkable Paper Pro (xovi + randomSleepScreen.qmd).

Tout passe par le câble USB (10.11.99.1) : la tablette n'a jamais besoin du Wi-Fi.
C'est le PC qui télécharge xovi et l'extension, puis les copie par SSH.

Commandes (lancées par xovi-fonds.bat, ou à la main) :
  cle                      installe une clé SSH (mot de passe root demandé une seule fois)
  sauvegarde               copie brute complète de la tablette sur le PC (lecture seule) — avant l'installation
  verifier                 (facultatif) chaque document a-t-il son PDF + archive native dans EncreSync ?
  installer                xovi + qt-resource-rebuilder + randomSleepScreen.qmd (3.29)
  fonds [fichier|dossier]  dessins (PDF/PNG/JPG) -> PNG 1620x2160 -> ~/sleepScreens sur la tablette
        --remplacer        retire d'abord les anciens fonds envoyés par cet outil (fond_*.png)
        --secours          image de secours affichée quand xovi n'est pas lancé (après un redémarrage)
  relancer                 relance xovi après un redémarrage de la tablette
  desinstaller             retire xovi de la tablette (tes dessins restent sur le PC)

Sources : xovi (asivery/rm-xovi-extensions, licence GPL-3.0),
randomSleepScreen.qmd (ingatellent/xovi-qmd-extensions).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HOST = os.environ.get("ENCRE_RM_HOST", "root@10.11.99.1")
KEY = Path(os.environ.get("ENCRE_RM_KEY", Path.home() / ".ssh" / "encresync_remarkable"))
# Versions FIGÉES et vérifiées par empreinte : ce qui est installé (en root) sur la tablette ne peut pas
# changer à l'insu de l'utilisateur, même si les dépôts d'origine sont modifiés ou compromis.
# Pour passer à une version plus récente : changer l'URL ET l'empreinte, après relecture.
XOVI_RELEASE = "v19-23052026"
XOVI_DEFAULT = (f"https://github.com/asivery/rm-xovi-extensions/releases/download/{XOVI_RELEASE}/"
                "xovi-aarch64.tar.gz")
XOVI_SHA256 = "32d64d1262ddc984e3235c7d0340a398fe6d5b3efa6a979865f5977b32630d27"
QMD_COMMIT = "d8d50987c5b3263d82f6386ed475d3bfa5a87909"
QMD_DEFAULT = (f"https://raw.githubusercontent.com/ingatellent/xovi-qmd-extensions/{QMD_COMMIT}/"
               "3.29/randomSleepScreen.qmd")
QMD_SHA256 = "c5e0102c7bd0f1e92cec720a6c8d91471d043208e0e08d76a6365fd96b8f19f6"
XOVI_URL = os.environ.get("ENCRE_XOVI_URL", XOVI_DEFAULT)      # surcharges : tests uniquement
QMD_URL = os.environ.get("ENCRE_QMD_URL", QMD_DEFAULT)
QMD_OS = "3.29."                      # version d'OS pour laquelle l'extension est faite
W, H = 1620, 2160                     # écran Paper Pro, portrait
REMOTE_DIR = "/home/root/sleepScreens"
QRR_DIR = "/home/root/xovi/exthome/qt-resource-rebuilder"
SECOURS = "/home/root/fond_secours.png"
CONF = "/home/root/.config/remarkable/xochitl.conf"


class Stop(Exception):
    pass


# ---------------------------------------------------------------- SSH
def _bin(name: str) -> str:
    override = os.environ.get(f"ENCRE_{name.upper().replace('-', '_')}")
    if override:
        return override
    found = shutil.which(name)
    if not found:
        raise Stop(f"« {name} » introuvable. Windows : Paramètres › Applications › Fonctionnalités facultatives › "
                   "ajouter « Client OpenSSH ».")
    return found


def _opts() -> list[str]:
    o = ["-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=8"]
    if KEY.exists():
        o += ["-i", str(KEY)]
    return o


def ssh(cmd: str, tty: bool = False, input: str | None = None, capture: bool = False) -> str:
    args = [_bin("ssh")] + _opts() + (["-t"] if tty else []) + [HOST, cmd]
    r = subprocess.run(args, input=input, text=True, capture_output=capture)
    if r.returncode != 0:
        err = (r.stderr or "") if capture else ""
        if "IDENTIFICATION HAS CHANGED" in err:
            raise Stop("La tablette a une nouvelle identité (réinitialisation). Lance : ssh-keygen -R 10.11.99.1")
        raise Stop(f"Commande refusée par la tablette ({r.returncode}) : {cmd.split(';')[0][:80]} {err.strip()[:200]}")
    return (r.stdout or "") if capture else ""


def scp(files: list[Path], dest: str) -> None:
    args = [_bin("scp")] + _opts() + [str(f) for f in files] + [f"{HOST}:{dest}"]
    if subprocess.run(args).returncode != 0:
        raise Stop(f"Copie vers la tablette échouée ({dest}).")


def reachable() -> None:
    try:
        ssh("echo ok", capture=True)
    except Stop as e:
        raise Stop("Tablette injoignable en SSH. Vérifie : câble branché, tablette déverrouillée, "
                   f"mode développeur activé. ({e})") from e


def tablet_version() -> str:
    # Lecture brute + analyse côté PC : la tablette n'a que BusyBox (pas de « head -1 », options GNU limitées).
    out = ssh("cat /etc/os-release /usr/share/remarkable/update.conf 2>/dev/null; true", capture=True)
    for line in out.splitlines():
        if line.split("=", 1)[0].strip() in ("IMG_VERSION", "REMARKABLE_RELEASE_VERSION"):
            m = re.search(r"\d+\.\d+\.\d+\.\d+", line)
            if m:
                return m.group(0)
    return ""


def download(url: str, dest: Path, sha256: str = "") -> Path:
    """Téléchargement ; si une empreinte est fournie, le fichier est refusé s'il ne correspond pas."""
    if not url.startswith(("https://", "file:")):
        raise Stop(f"Adresse refusée (HTTPS obligatoire) : {url}")
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    if sha256:
        got = hashlib.sha256(dest.read_bytes()).hexdigest()
        if got != sha256:
            dest.unlink(missing_ok=True)
            raise Stop(f"{dest.name} : empreinte SHA-256 inattendue ({got[:12]}…) — fichier refusé, rien n'a été "
                       "installé sur la tablette.")
    return dest


# ---------------------------------------------------------------- étapes
def verifier() -> int:
    """Avant la réinitialisation : chaque document de la tablette a-t-il sa sauvegarde ?"""
    from encre.config import Config
    from encre.device import DeviceError, Tablet
    from encre.sync import INTERNAL, Manifest

    cfg = Config.load()
    root = Path(cfg.sync_dir)
    docs = Manifest(root).docs
    try:
        entries = list(Tablet(cfg.device_host).walk())       # lecture seule (interface USB)
    except DeviceError as e:
        raise Stop(f"Tablette injoignable par l'interface USB : {e}") from e
    on_tab = [e for e in entries if not e.is_folder]
    missing, no_native = [], []
    for e in on_tab:
        info = docs.get(e.id)
        if not info or info.get("signature") != e.signature:
            missing.append(e.path)
            continue
        rm = info.get("files", {}).get("rmdoc")
        if not rm or not (root / rm).exists():
            no_native.append(e.path)
    snap = root / INTERNAL / f"arborescence-{datetime.now():%Y-%m-%d_%H%M}.json"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps([{"id": e.id, "path": e.path, "folder": e.is_folder, "parent": e.parent,
                                 "type": e.file_type} for e in entries], ensure_ascii=False, indent=1),
                    encoding="utf-8")
    print(f"Tablette : {len(on_tab)} document(s), {len(entries) - len(on_tab)} dossier(s).")
    print(f"Arborescence enregistrée : {snap}")
    if missing:
        print(f"\n✗ {len(missing)} document(s) pas à jour sur le PC, par ex. : {missing[:5]}")
        print("  → Lance « Synchroniser maintenant » dans EncreSync, puis relance cette vérification.")
    if no_native:
        print(f"\n✗ {len(no_native)} document(s) sans archive native .rmdoc (sauvegarde fidèle), "
              f"par ex. : {no_native[:5]}")
        print("  → Réglages › coche « Garder l'archive native .rmdoc », synchronise, puis relance.")
    if missing or no_native:
        return 1
    print("\n✓ Sauvegarde complète : PDF + archive native de chaque document.")
    print("  Non sauvegardés par EncreSync : réglages, Wi-Fi, code de verrouillage, modèles personnalisés.")
    return 0


def sauvegarde() -> int:
    """Copie brute de tout le contenu de la tablette (notes, dossiers, modèles). Lecture seule."""
    from encre.config import Config
    from encre.sync import INTERNAL

    reachable()
    dest_dir = Path(Config.load().sync_dir) / INTERNAL / "sauvegardes"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"tablette-{datetime.now():%Y-%m-%d_%H%M}.tar.gz"
    part = dest.with_name(dest.name + ".part")
    cmd = ("cd /home/root/.local/share/remarkable && "
           "tar -czf - $(ls -d xochitl templates 2>/dev/null)")
    print("Copie brute de la tablette vers le PC (la tablette est seulement lue)…")
    with open(part, "wb") as f:
        r = subprocess.run([_bin("ssh")] + _opts() + [HOST, cmd], stdout=f)
    try:
        if r.returncode != 0:
            raise Stop("Sauvegarde échouée (connexion coupée ?). Rien n'a été modifié.")
        try:
            with tarfile.open(part) as t:                      # l'archive doit être lisible en entier
                names = t.getnames()
        except (tarfile.TarError, EOFError, OSError) as e:
            raise Stop(f"Archive de sauvegarde incomplète : {e}") from e
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    items = sum(1 for n in names if n.endswith(".metadata"))
    print(f"✓ Sauvegarde complète : {dest}")
    print(f"  {items} document(s) et dossier(s), {dest.stat().st_size / 1e6:.1f} Mo.")
    return 0


def cle() -> int:
    if not KEY.exists():
        KEY.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([_bin("ssh-keygen"), "-t", "ed25519", "-N", "", "-C", "encresync", "-f", str(KEY)],
                       check=True, stdout=subprocess.DEVNULL)
    pub = KEY.with_name(KEY.name + ".pub").read_text(encoding="utf-8").strip()
    print("Saisis le mot de passe root de la tablette (Paramètres › Général › Aide › À propos › "
          "Copyrights and Licenses) — une seule fois :")
    ssh("umask 077; mkdir -p /home/root/.ssh; read k; "
        "grep -qxF \"$k\" /home/root/.ssh/authorized_keys 2>/dev/null "
        "|| echo \"$k\" >> /home/root/.ssh/authorized_keys",
        input=pub + "\n")
    ssh("echo ok", capture=True)
    print("✓ Clé installée : plus de mot de passe à taper.")
    return 0


def installer(force: bool = False) -> int:
    reachable()
    ver = tablet_version()
    print(f"Version de la tablette : {ver or 'inconnue'}")
    if not ver.startswith(QMD_OS) and not force:
        raise Stop(f"randomSleepScreen.qmd est prévu pour {QMD_OS}x. Ta tablette est en {ver or '?'} : "
                   "installation arrêtée (relance avec --force pour essayer quand même).")
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        print("Téléchargement de xovi et de randomSleepScreen.qmd (sur le PC)…")
        tar = download(XOVI_URL, td / "xovi-aarch64.tar.gz", XOVI_SHA256 if XOVI_URL == XOVI_DEFAULT else "")
        qmd = download(QMD_URL, td / "randomSleepScreen.qmd", QMD_SHA256 if QMD_URL == QMD_DEFAULT else "")
        if tar.read_bytes()[:2] != b"\x1f\x8b":
            raise Stop("Archive xovi invalide (téléchargement corrompu ?).")
        if not qmd.read_text(encoding="utf-8", errors="replace").lstrip().startswith("AFFECT"):
            raise Stop("Fichier randomSleepScreen.qmd invalide.")
        already = ssh("test -x /home/root/xovi/start && echo oui || echo non", capture=True).strip() == "oui"
        if already:
            print("xovi déjà présent : on garde l'installation existante.")
        else:
            print("Copie de xovi sur la tablette…")
            scp([tar], "/tmp/xovi.tar.gz")
            ssh("tar -xzf /tmp/xovi.tar.gz -C /home/root && rm -f /tmp/xovi.tar.gz")
        ssh(f"mkdir -p {QRR_DIR} {REMOTE_DIR}")
        scp([qmd], f"{QRR_DIR}/randomSleepScreen.qmd")
    print("\nConstruction de la table de correspondance (hashtab), indispensable pour l'extension.")
    print("Appuie sur Entrée quand c'est demandé ; si ta tablette a un code, saisis-le SUR la tablette.")
    print("Ça peut prendre une à deux minutes : l'écran de la tablette va redémarrer.\n")
    ssh("/home/root/xovi/rebuild_hashtable", tty=True)
    print("\nDémarrage de xovi…")
    ssh("/home/root/xovi/start")
    print("\n✓ Installé. Il reste à envoyer tes dessins (menu : « Envoyer mes dessins »).")
    return 0


def _render_sources(sources: list[Path], out: Path) -> list[Path]:
    """PDF / PNG / JPG -> PNG 1620x2160 (centré, fond blanc). Une page = un fond."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QRectF, QSize, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
    from PySide6.QtPdf import QPdfDocument

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    out.mkdir(parents=True, exist_ok=True)
    made = []

    def place(img: QImage, name: str):
        canvas = QImage(W, H, QImage.Format_RGB32)
        canvas.fill(QColor("white"))
        s = img.size().scaled(QSize(W, H), Qt.KeepAspectRatio)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(QRectF((W - s.width()) / 2, (H - s.height()) / 2, s.width(), s.height()), img)
        p.end()
        dest = out / name
        canvas.save(str(dest), "PNG")
        made.append(dest)

    for src in sources:
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", src.stem).strip("_").lower()[:40] or "dessin"
        if src.suffix.lower() == ".pdf":
            doc = QPdfDocument()
            doc.load(str(src))
            if doc.pageCount() <= 0:
                print(f"  ✗ PDF illisible : {src.name}")
                continue
            for i in range(doc.pageCount()):
                ps = doc.pagePointSize(i)
                size = ps.toSize().scaled(QSize(W, H), Qt.KeepAspectRatio) if ps.width() > 0 else QSize(W, H)
                place(doc.render(i, size), f"fond_{slug}_{i + 1:02d}.png")
        else:
            img = QImage(str(src))
            if img.isNull():
                print(f"  ✗ Image illisible : {src.name}")
                continue
            place(img, f"fond_{slug}.png")
    return made


def _simplify(name: str) -> str:
    """« Fonds d’Écran », « fonds d'ecran », « Fonds d'Ã©cran » (ancien bug d'accents) → « fonds d ecran »."""
    try:
        name = name.encode("latin-1").decode("utf-8")      # répare un nom abîmé par l'ancien décodage
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    name = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in name if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name).split())


def _is_wallpaper_name(name: str) -> bool:
    return _simplify(name) in ("fonds d ecran", "fond d ecran", "fonds ecran", "fond ecran", "fonds")


def _find_sources(arg: str | None) -> list[Path]:
    from encre.config import Config
    from encre.sync import Manifest

    if arg:
        p = Path(arg)
        if p.is_dir():
            return sorted(x for x in p.iterdir() if x.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg"))
        if p.is_file():
            return [p]
        raise Stop(f"Introuvable : {arg}")
    cfg = Config.load()
    root = Path(cfg.sync_dir)
    for info in Manifest(root).docs.values():         # carnet « Fonds d'écran » synchronisé par EncreSync
        if _is_wallpaper_name(info.get("name", "")) and "pdf" in info.get("files", {}):
            pdf = root / info["files"]["pdf"]
            if pdf.exists():
                return [pdf]
    raise Stop("Aucun carnet « Fonds d'écran » trouvé. Crée-le sur la tablette (une page = un dessin), "
               "synchronise avec EncreSync, ou donne un fichier/dossier.")


def fonds(arg: str | None, remplacer: bool, secours: bool) -> int:
    from encre.config import Config

    sources = _find_sources(arg)
    out = Path(Config.load().sync_dir) / "_Fonds d'écran"
    for old in out.glob("fond_*.png"):
        old.unlink()
    made = _render_sources(sources, out)
    if not made:
        raise Stop("Aucun dessin exploitable.")
    print(f"{len(made)} fond(s) préparé(s) en {W}×{H} : {out}")
    reachable()
    ssh(f"mkdir -p {REMOTE_DIR}")
    if remplacer:
        ssh(f"rm -f {REMOTE_DIR}/fond_*.png")              # seulement les fonds envoyés par cet outil
    scp(made, REMOTE_DIR + "/")
    print(f"✓ Envoyé(s) dans {REMOTE_DIR} : un dessin au hasard à chaque mise en veille (xovi lancé).")
    if secours:
        scp([made[0]], SECOURS)
        ssh(f"cp {CONF} {CONF}.avant-encresync 2>/dev/null; systemctl stop xochitl; "
            f"if grep -q '^SleepScreenPath=' {CONF}; then "
            f"sed -i 's#^SleepScreenPath=.*#SleepScreenPath={SECOURS}#' {CONF}; "
            f"else sed -i 's#^\\[General\\]$#[General]\\nSleepScreenPath={SECOURS}#' {CONF}; fi; "
            "systemctl start xochitl")
        print(f"✓ Image de secours réglée ({made[0].name}) : visible même sans xovi, après un redémarrage.")
    return 0


def relancer() -> int:
    reachable()
    ssh("/home/root/xovi/start")
    print("✓ xovi relancé : les fonds aléatoires sont de nouveau actifs.")
    return 0


def desinstaller() -> int:
    reachable()
    ssh("test -x /home/root/xovi/stock && /home/root/xovi/stock; rm -rf /home/root/xovi")
    print("✓ xovi retiré. Tes images restent dans ~/sleepScreens (et sur le PC).")
    print("  Pour retirer aussi l'image de secours : restaure la copie "
          f"{CONF}.avant-encresync")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fonds d'écran de veille aléatoires (xovi + randomSleepScreen)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verifier")
    sub.add_parser("cle")
    sub.add_parser("sauvegarde")
    i = sub.add_parser("installer")
    i.add_argument("--force", action="store_true")
    f = sub.add_parser("fonds")
    f.add_argument("source", nargs="?")
    f.add_argument("--remplacer", action="store_true")
    f.add_argument("--secours", action="store_true")
    sub.add_parser("relancer")
    sub.add_parser("desinstaller")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "verifier":
            return verifier()
        if a.cmd == "cle":
            return cle()
        if a.cmd == "sauvegarde":
            return sauvegarde()
        if a.cmd == "installer":
            return installer(a.force)
        if a.cmd == "fonds":
            return fonds(a.source, a.remplacer, a.secours)
        if a.cmd == "relancer":
            return relancer()
        if a.cmd == "desinstaller":
            return desinstaller()
    except Stop as e:
        print(f"\n✗ {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
