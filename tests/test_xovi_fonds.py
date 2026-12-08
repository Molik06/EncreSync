"""Test de l'outil fonds d'écran (xovi + randomSleepScreen) contre une fausse tablette « SSH ».

Un faux ssh / scp / ssh-keygen rejoue les commandes dans un dossier qui imite la tablette
(/home/root, /tmp, /etc…). Aucune vraie tablette, aucun réseau.
Lancer : python tests/test_xovi_fonds.py
"""
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


if sys.platform == "win32":
    print("(test prévu pour Linux/WSL : il simule la tablette avec bash) — ignoré sous Windows")
    sys.exit(0)

tmp = Path(tempfile.mkdtemp())
fake = tmp / "tablette"
(fake / "home/root/.config/remarkable").mkdir(parents=True)
(fake / "tmp").mkdir()
(fake / "etc").mkdir()
(fake / "bin").mkdir()
(fake / "etc/os-release").write_text('ID=codex\nIMG_VERSION="3.29.1.0"\nVERSION_ID=4.0.21\n')
(fake / "home/root/.config/remarkable/xochitl.conf").write_text("[General]\nIdleSuspendDelay=600000\n")
for stub in ("systemctl", "mount", "umount"):
    (fake / "bin" / stub).write_text(f'#!/bin/bash\necho "{stub} $*" >> "{fake}/actions.log"\n')
    (fake / "bin" / stub).chmod(0o755)

bins = tmp / "fakebin"
bins.mkdir()
MAP = f'''
import os, re
FAKE = {str(fake)!r}
def m(s):
    # une seule passe : le chemin de la fausse tablette (sous /tmp) n'est jamais re-traduit
    return re.sub(r"/home/root|/tmp/|/etc/|/usr/share/", lambda x: FAKE + x.group(0), s)
def skip(args):
    i = 0
    tty = False
    while i < len(args) and args[i].startswith("-"):
        if args[i] in ("-o", "-i"):
            i += 2
        else:
            tty = tty or args[i] == "-t"
            i += 1
    return args[i:], tty
'''
(bins / "ssh").write_text(f'''#!/usr/bin/env python3
import subprocess, sys
{MAP}
rest, tty = skip(sys.argv[1:])
cmd = m(" ".join(rest[1:]))
open(FAKE + "/ssh.log", "a").write(cmd + "\\n")
env = dict(os.environ, PATH=FAKE + "/bin:" + os.environ["PATH"])
sys.exit(subprocess.call(["bash", "-c", cmd], env=env))
''')
(bins / "scp").write_text(f'''#!/usr/bin/env python3
import shutil, sys
from pathlib import Path
{MAP}
rest, _ = skip(sys.argv[1:])
*files, dest = rest
d = Path(m(dest.split(":", 1)[1]))
for f in files:
    target = d / Path(f).name if (str(dest).endswith("/") or d.is_dir()) else d
    shutil.copyfile(f, target)
open(FAKE + "/scp.log", "a").write(" ".join(files) + " -> " + str(d) + "\\n")
''')
(bins / "ssh-keygen").write_text('''#!/usr/bin/env python3
import sys
f = sys.argv[sys.argv.index("-f") + 1]
open(f, "w").write("PRIVATE")
open(f + ".pub", "w").write("ssh-ed25519 AAAATEST encresync\\n")
''')
for b in bins.iterdir():
    b.chmod(0o755)

# fausse archive xovi (mêmes chemins que la vraie, scripts inoffensifs)
xtar = tmp / "xovi-aarch64.tar.gz"
scripts = {
    "xovi/start": '#!/bin/bash\ntouch "$(dirname "$0")/STARTED"\nsystemctl restart xochitl\n',
    "xovi/stock": '#!/bin/bash\ntouch "$(dirname "$0")/../STOCK"\n',
    "xovi/rebuild_hashtable": '#!/bin/bash\nread -r _ || true\nmkdir -p "$(dirname "$0")/exthome/qt-resource-rebuilder"\n'
                              'touch "$(dirname "$0")/exthome/qt-resource-rebuilder/hashtab"\n',
    "xovi/extensions.d/qt-resource-rebuilder.so": "ELF",
}
with tarfile.open(xtar, "w:gz") as t:
    for name, body in scripts.items():
        data = body.encode()
        ti = tarfile.TarInfo(name)
        ti.size = len(data)
        ti.mode = 0o755
        t.addfile(ti, io.BytesIO(data))
qmd = tmp / "randomSleepScreen.qmd"                    # faux mod (le vrai est téléchargé, version figée)
qmd.write_text("AFFECT /qt/qml/xofm/modules/sleepscreen/qml/default/sleep-window-opaque.qml\nEND AFFECT\n")

os.environ.update({
    "ENCRE_SSH": str(bins / "ssh"), "ENCRE_SCP": str(bins / "scp"), "ENCRE_SSH_KEYGEN": str(bins / "ssh-keygen"),
    "ENCRE_RM_KEY": str(tmp / "cle" / "encresync_remarkable"),
    "ENCRE_XOVI_URL": xtar.as_uri(), "ENCRE_QMD_URL": qmd.as_uri(),
    "XDG_CONFIG_HOME": str(tmp / "cfg"), "APPDATA": str(tmp / "cfg"),
})

# L'étape « appuie sur Entrée » de rebuild_hashtable lit l'entrée standard : on la branche sur un fichier vide,
# pour que le test ne bloque jamais (terminal, IDE ou CI).
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)

import xovi_fonds as xf  # noqa: E402  (lit les variables ci-dessus)

from encre.config import Config  # noqa: E402

sync_dir = tmp / "Tablette"
Config(sync_dir=str(sync_dir)).save()

print("Clé SSH")
check(xf.main(["cle"]) == 0, "clé créée et installée")
ak = (fake / "home/root/.ssh/authorized_keys").read_text()
xf.main(["cle"])
check(ak.count("AAAATEST") == 1 and (fake / "home/root/.ssh/authorized_keys").read_text().count("AAAATEST") == 1,
      "clé ajoutée une seule fois (pas de doublon)")

print("Sauvegarde brute (lecture seule)")
data = fake / "home/root/.local/share/remarkable"
(data / "xochitl" / "doc1").mkdir(parents=True)
(data / "xochitl" / "doc1.metadata").write_text('{"visibleName": "Analyse", "type": "DocumentType"}')
(data / "xochitl" / "doc1" / "p1.rm").write_bytes(b"\x00" * 5000)
(data / "xochitl" / "dossier.metadata").write_text('{"visibleName": "Cours", "type": "CollectionType"}')
(data / "templates").mkdir()
(data / "templates" / "perso.template").write_text("{}")
import hashlib  # noqa: E402


def tree_hash():
    h = hashlib.sha256()
    for f in sorted(data.rglob("*")):
        h.update(str(f).encode() + (f.read_bytes() if f.is_file() else b""))
    return h.hexdigest()

before = tree_hash()
check(xf.main(["sauvegarde"]) == 0, "sauvegarde complète réussie")
arch = list((sync_dir / ".encresync" / "sauvegardes").glob("tablette-*.tar.gz"))
with tarfile.open(arch[0]) as tf:
    names = tf.getnames()
check("xochitl/doc1/p1.rm" in names and "xochitl/dossier.metadata" in names and "templates/perso.template" in names,
      "notes, dossiers et modèles inclus dans l'archive")
check(tree_hash() == before, "tablette seulement lue : rien n'a changé dessus")
check(not list((sync_dir / ".encresync" / "sauvegardes").glob("*.part")), "aucun fichier partiel laissé")
shutil.move(str(data / "xochitl"), str(tmp / "xochitl_cache"))
shutil.move(str(data / "templates"), str(tmp / "templates_cache"))
check(xf.main(["sauvegarde"]) == 1 and len(list((sync_dir / ".encresync" / "sauvegardes").iterdir())) == 1,
      "échec propre si rien à copier (aucune archive vide ou cassée gardée)")
shutil.move(str(tmp / "xochitl_cache"), str(data / "xochitl"))
shutil.move(str(tmp / "templates_cache"), str(data / "templates"))

print("Installation")
check(xf.main(["installer"]) == 0, "installation réussie sur 3.29.1.0")
check((fake / "home/root/xovi/extensions.d/qt-resource-rebuilder.so").exists(), "xovi + qt-resource-rebuilder en place")
check((fake / "home/root/xovi/exthome/qt-resource-rebuilder/randomSleepScreen.qmd").read_text() == qmd.read_text(),
      "randomSleepScreen.qmd copié au bon endroit")
check((fake / "home/root/xovi/exthome/qt-resource-rebuilder/hashtab").exists(), "hashtab reconstruite")
check((fake / "home/root/xovi/STARTED").exists(), "xovi démarré")
check((fake / "home/root/sleepScreens").is_dir(), "dossier ~/sleepScreens créé")
check(not (fake / "tmp/xovi.tar.gz").exists(), "archive temporaire nettoyée")
log = (fake / "ssh.log").read_text()
writes = [l for l in log.replace(str(fake), "").splitlines() if "os-release" not in l]   # (lecture de version exclue)
check("rm -rf" not in log and "remount" not in log and not any("/usr/" in l or "/etc/" in l for l in writes),
      "aucune écriture hors /home/root et /tmp (partition système intacte)")

(fake / "etc/os-release").write_text('IMG_VERSION="3.30.0.10"\n')
check(xf.main(["installer"]) == 1, "autre version d'OS : installation refusée (sans --force)")
(fake / "etc/os-release").write_text('IMG_VERSION="3.29.1.0"\n')
(fake / "home/root/xovi/STARTED").unlink()
check(xf.main(["installer"]) == 0 and (fake / "home/root/xovi/STARTED").exists(), "réinstallation : garde xovi, remet le qmd")

print("Dessins → fonds d'écran")
from PySide6.QtCore import QRectF, QSizeF  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPageSize, QPainter, QPdfWriter, QPen  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication([])
pdf = sync_dir / "Fonds d'écran.pdf"
sync_dir.mkdir(parents=True, exist_ok=True)
w = QPdfWriter(str(pdf))
w.setResolution(229)
w.setPageSize(QPageSize(QSizeF(1620 / 229 * 25.4, 2160 / 229 * 25.4), QPageSize.Millimeter))
p = QPainter(w)
for i in range(3):
    if i:
        w.newPage()
    p.setPen(QPen(QColor("black"), 14))
    p.drawEllipse(QRectF(200 + 150 * i, 400, 1000, 1000))
p.end()
from encre.sync import INTERNAL  # noqa: E402

(sync_dir / INTERNAL).mkdir(parents=True, exist_ok=True)
(sync_dir / INTERNAL / "manifest.json").write_text(json.dumps({"version": 2, "docs": {
    "abc": {"name": "Fonds d'écran", "path": "Fonds d'écran", "type": "notebook", "files": {"pdf": "Fonds d'écran.pdf"}}}}))
land = tmp / "paysage.png"
QImage(3000, 1000, QImage.Format_RGB32).save(str(land))
check(xf.main(["fonds"]) == 0, "carnet « Fonds d'écran » trouvé automatiquement")
sent = sorted(x.name for x in (fake / "home/root/sleepScreens").glob("*.png"))
check(sent == ["fond_fonds_d_cran_01.png", "fond_fonds_d_cran_02.png", "fond_fonds_d_cran_03.png"],
      "une page = un fond, 3 PNG envoyés")
img = QImage(str(fake / "home/root/sleepScreens" / sent[0]))
check(img.width() == 1620 and img.height() == 2160, "format exact de l'écran : 1620×2160")
check(xf.main(["fonds", str(land)]) == 0, "image paysage acceptée")
img = QImage(str(fake / "home/root/sleepScreens/fond_paysage.png"))
check((img.width(), img.height()) == (1620, 2160) and img.pixelColor(10, 10).name() == "#ffffff",
      "image paysage centrée sur fond blanc, sans déformation")
(fake / "home/root/sleepScreens/photo_perso.png").write_bytes(b"x")
check(xf.main(["fonds", "--remplacer"]) == 0, "remplacement des anciens fonds")
left = sorted(x.name for x in (fake / "home/root/sleepScreens").glob("*.png"))
check("fond_paysage.png" not in left and "photo_perso.png" in left, "--remplacer ne retire que les fonds de l'outil")
conf_before = (fake / "home/root/.config/remarkable/xochitl.conf").read_text()
check(xf.main(["fonds", "--secours"]) == 0, "image de secours")
conf = (fake / "home/root/.config/remarkable/xochitl.conf").read_text().replace(str(fake), "")  # chemin réel tablette
check("[General]\nSleepScreenPath=/home/root/fond_secours.png\nIdleSuspendDelay=600000" in conf,
      "SleepScreenPath ajouté dans [General], réglages existants conservés")
check((fake / "home/root/.config/remarkable/xochitl.conf.avant-encresync").read_text() == conf_before,
      "copie de xochitl.conf faite avant modification")
xf.main(["fonds", "--secours"])
check((fake / "home/root/.config/remarkable/xochitl.conf").read_text().count("SleepScreenPath=") == 1,
      "relancé deux fois : une seule ligne SleepScreenPath")

print("Après un redémarrage / désinstallation")
(fake / "home/root/xovi/STARTED").unlink()
check(xf.main(["relancer"]) == 0 and (fake / "home/root/xovi/STARTED").exists(), "relance de xovi")
check(xf.main(["desinstaller"]) == 0 and not (fake / "home/root/xovi").exists() and (fake / "home/root/STOCK").exists(),
      "désinstallation : retour à l'interface d'origine puis xovi retiré")
check((fake / "home/root/sleepScreens/photo_perso.png").exists(), "tes images ne sont pas supprimées")

print("Vérification de la sauvegarde EncreSync (facultative)")
from mock_tablet import State, serve  # noqa: E402

from encre.device import ReadOnlyTablet, Tablet  # noqa: E402
from encre.sync import Syncer  # noqa: E402

st = State()
fold = st.add("Cours", folder=True)
d1 = st.add("Analyse", parent=fold)
st.add("Chapitre 1", parent=fold, kind="pdf")
srv = serve(st, 8781)
bk = tmp / "Sauvegarde"
c = Config(device_host="127.0.0.1:8781", sync_dir=str(bk))
c.save()
Syncer(c, ReadOnlyTablet(Tablet(c.device_host)), log=lambda m: None).run()
check(xf.main(["verifier"]) == 0, "sauvegarde complète détectée (PDF + archive native)")
check(list((bk / INTERNAL).glob("arborescence-*.json")), "arborescence (ids des dossiers) enregistrée pour une restauration")
st.items[d1]["ModifiedClient"] = "2026-12-08T09:00:00Z"
check(xf.main(["verifier"]) == 1, "note modifiée depuis la dernière synchro : vérification refusée")
c.export_rmdoc = False
c.save()
st.add("Nouvelle")
Syncer(c, ReadOnlyTablet(Tablet(c.device_host)), log=lambda m: None).run()
check(xf.main(["verifier"]) == 1, "document sans archive native : vérification refusée")
srv.shutdown()

print("Versions figées (chaîne d'approvisionnement)")
check(xf.XOVI_RELEASE in xf.XOVI_DEFAULT and "latest" not in xf.XOVI_DEFAULT, "xovi : version précise, pas « latest »")
check(xf.QMD_COMMIT in xf.QMD_DEFAULT and "/main/" not in xf.QMD_DEFAULT, "mod : commit précis, pas la branche main")
check(len(xf.XOVI_SHA256) == 64 and len(xf.QMD_SHA256) == 64, "empreintes SHA-256 renseignées")
bad = tmp / "pas-le-bon.qmd"
try:
    xf.download(qmd.as_uri(), bad, "0" * 64)
    refused = False
except xf.Stop:
    refused = True
check(refused and not bad.exists(), "fichier dont l'empreinte ne correspond pas : refusé et supprimé")
try:
    xf.download("http://exemple.invalid/x", tmp / "x")
    refused = False
except xf.Stop:
    refused = True
check(refused, "téléchargement non chiffré (http://) refusé")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\nTOUS LES TESTS « FONDS D'ÉCRAN » PASSENT ({len(PASSED)} vérifications)")
