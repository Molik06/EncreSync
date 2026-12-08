"""Tests de bout en bout contre une fausse tablette (aucun matériel requis).

Lancer : python tests/test_sync.py
"""
import hashlib
import hmac as hmaclib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mock_tablet import State, make_rmdoc, serve  # noqa: E402

from encre import text as textmod  # noqa: E402
from encre.config import Config, seal, unseal  # noqa: E402
from encre.device import DeviceError, ReadOnlyTablet, Tablet, validate_local_file  # noqa: E402
from encre.sync import INTERNAL, Manifest, Syncer, safe_name, safe_path  # noqa: E402
from encre.text import MyScript, PageContent, convert_document, notebook_to_markdown, read_rmdoc  # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def ls(root: Path):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


# ---------------------------------------------------------------- noms
print("Noms de fichiers Windows")
check(safe_name("CON") == "_CON" and safe_name("con.backup") == "_con.backup", "noms réservés (CON, con.x)")
check(safe_name("a:b?c*") == "a_b_c_" and safe_name("...") == "Sans titre", "caractères interdits, noms vides")
check(len(safe_name("x" * 300)) == 100, "longueur limitée (chemins Windows)")
check(safe_path(".encresync/x").parts[0] == "_encresync", "dossier interne protégé")

# ---------------------------------------------------------------- synchro
print("Synchronisation")
st = State()
cours = st.add("Cours", folder=True)
maths = st.add("Maths", parent=cours, folder=True)
integ = st.add("Intégrales", parent=maths)
meca = st.add("Mécanique", parent=cours)
art = st.add("Article: drones?", kind="pdf")
livre = st.add("Livre", kind="epub")
slash = st.add("TD 1/2")
a = st.add("Alpha")
b = st.add("Beta")
srv = serve(st, 8765)

tmp = Path(tempfile.mkdtemp())
root = tmp / "Tablette"
cfg = Config(sync_dir=str(root))            # défauts : PDF + archive native
t = Tablet("127.0.0.1:8765")
check(t.is_connected(), "détection par sonde TCP (aucune requête HTTP)")
check(not Tablet("127.0.0.1:1").is_connected(), "tablette absente détectée")
check(t.s.trust_env is False, "proxy système ignoré pour la tablette")


def run(c=None):
    return Syncer(c or cfg, ReadOnlyTablet(t), log=lambda m: None).run()   # comme dans l'appli


r = run()
check(r.downloaded == 7 and not r.errors, "1re synchro : 7 documents")
check((root / "TD 1_2.pdf").exists(), "« / » dans un nom ne crée pas de dossier")
check((root / "Article_ drones_.pdf").exists(), "nom nettoyé pour Windows")
check((root / INTERNAL / "rmdoc/Cours/Maths/Intégrales.rmdoc").exists(), "archive native gardée")
r = run()
check(r.downloaded == 0 and r.skipped == 7, "2e synchro : rien à retélécharger")

st.items[integ]["ModifiedClient"] = "2026-12-06T22:00:00Z"
st.texts[integ] = "Nouvelle version"
r = run()
check(r.downloaded == 1 and r.versioned == 2, "note modifiée : 1 téléchargement, anciennes versions gardées")
hist = [p for p in (root / INTERNAL / "historique").rglob("Intégrales.pdf")]
check(hist and b"Texte de" in hist[0].read_bytes(), "ancienne version récupérable dans l'historique")

st.items[a]["VissibleName"], st.items[b]["VissibleName"] = "Beta", "Alpha"   # échange de noms
r = run()
check(r.moved == 2 and r.downloaded == 0, "échange de noms : déplacements sans téléchargement")
check(a.encode() in (root / "Beta.pdf").read_bytes() and b.encode() in (root / "Alpha.pdf").read_bytes(),
      "échange de noms : aucun contenu mélangé")

st.items[cours]["VissibleName"] = "Cours S1"
r = run()
check((root / "Cours S1/Maths/Intégrales.pdf").exists() and not (root / "Cours").exists(),
      "dossier renommé : fichiers déplacés, ancien dossier vide retiré")

(root / "Livre.pdf").unlink()
r = run()
check(r.downloaded == 1, "fichier effacé sur le PC : retéléchargé")

mine = root / "Perso.pdf"
mine.write_bytes(b"%PDF-1.4 MON FICHIER A MOI")
st.add("Perso")
r = run()
trashed = list((root / INTERNAL / "corbeille").rglob("Perso.pdf"))
check(trashed and trashed[0].read_bytes() == b"%PDF-1.4 MON FICHIER A MOI", "fichier personnel jamais écrasé")

good = (root / "Cours S1/Mécanique.pdf").read_bytes()
st.items[meca]["ModifiedClient"] = "2026-12-07T01:00:00Z"
st.fail[meca] = "html"
r = run()
check(r.errors and (root / "Cours S1/Mécanique.pdf").read_bytes() == good, "page d'erreur reçue : bonne copie conservée")
st.fail[meca] = "truncate"
r = run()
check(r.errors and (root / "Cours S1/Mécanique.pdf").read_bytes() == good, "transfert coupé : bonne copie conservée")
check(not list(root.rglob("*.part")), "aucun fichier partiel laissé")
st.fail.pop(meca)
r = run()
check(r.downloaded == 1 and not r.errors, "synchro suivante : reprise automatique")

cfg.delete_removed = True
del st.items[livre]
r = run()
check(r.removed == 1 and not (root / "Livre.pdf").exists(), "supprimé sur la tablette : retiré du PC")
check(list((root / INTERNAL / "corbeille").rglob("Livre.pdf")), "… mais gardé dans la corbeille")

st.empty = True
try:
    run()
    check(False, "liste vide")
except DeviceError:
    check(len(Manifest(root).docs) > 0 and (root / "Alpha.pdf").exists(), "liste vide : synchro annulée, rien touché")
st.empty = False

hidden = {k: st.items.pop(k) for k in list(st.items) if st.items[k]["Type"] == "DocumentType"
          and k not in (a,)}
r = run()
check(r.removed == 0 and r.warnings and (root / "Alpha.pdf").exists() and (root / "Perso.pdf").exists(),
      "disparition massive : rien retiré du PC, avertissement")
st.items.update(hidden)
r = run()
check(not r.errors, "retour des documents : resynchronisés sans perte")
cfg.delete_removed = False

# copie en transit lors d'un plantage
(root / INTERNAL / "tmp").mkdir(parents=True, exist_ok=True)
(root / INTERNAL / "tmp" / "x.pdf.move").write_bytes(b"%PDF-1.4 en transit")
run()
check(list((root / INTERNAL / "corbeille").rglob("x.pdf.move")), "plantage pendant un déplacement : copie sauvée")

# mode « faible » : la tablette ne donne pas de date
st.weak = True
r = run()
check(r.downloaded > 0 and r.versioned == 0 and not r.updated_docs, "sans date : vérification par contenu, rien de faux")
st.weak = False
run()

# coupure en pleine synchro
for n in range(6):
    st.add(f"Gros {n}")
old_srv = srv


def unplug():
    threading.Thread(target=lambda: (old_srv.shutdown(), old_srv.server_close())).start()


st.served, st.die_after, st.on_die = 0, 2, unplug
t0 = time.time()
r = run()
check(r.aborted and r.downloaded <= 1 and time.time() - t0 < 15,
      "câble arraché en plein transfert : arrêt rapide, rien de cassé")
check(not list(root.rglob("*.part")) and not list((root / INTERNAL / "tmp").glob("*")) if (root / INTERNAL / "tmp").exists() else True,
      "aucun fichier temporaire laissé après la coupure")
time.sleep(0.5)
st.dead, st.die_after = False, None
srv = serve(st, 8765)
r = run()
check(r.downloaded >= 5 and not r.errors, "rebranchement : la synchro reprend où elle s'était arrêtée")

# ---------------------------------------------------------------- envois
print("Envois vers la tablette")
up = tmp / "up"
up.mkdir()
fake = up / "faux.pdf"
fake.write_bytes(b"<html>pas un pdf</html>")
try:
    validate_local_file(fake)
    check(False, "faux PDF")
except DeviceError:
    check(True, "faux PDF refusé avant envoi")
good_pdfs = []
for n in range(8):
    f = up / f"td{n}.pdf"
    f.write_bytes(b"%PDF-1.4 td " + str(n).encode())
    good_pdfs.append(f)

stop = threading.Event()


def spam():                           # une autre tâche liste la racine en boucle (comme une synchro)
    while not stop.is_set():
        try:
            t.list_folder("")
        except DeviceError:
            pass


th = threading.Thread(target=spam)
th.start()
known = {e.id for e in t.folders()}
for f in good_pdfs:
    t.upload(f, maths, known_folders=known)
stop.set()
th.join()
mine_ups = [u for u in st.uploads if u[0].startswith("td")]
check(len(mine_ups) == 8 and all(fld == maths for _, fld in mine_ups), "8 envois simultanés : tous dans le bon dossier")
check(t.upload(good_pdfs[0], maths, known_folders=known) == "duplicate", "doublon détecté, pas renvoyé")
try:
    t.upload(good_pdfs[1], "dossier-inexistant", known_folders=known)
    check(False, "dossier disparu")
except DeviceError:
    check(True, "dossier disparu : envoi refusé")
check(t.verify_present("td3", maths), "présence vérifiée après envoi")

# ---------------------------------------------------------------- texte
print("Écriture → texte")
rd = tmp / "nb.rmdoc"
rd.write_bytes(make_rmdoc("doc", [("pA", "deuxième", "bb", False), ("pB", "première", "ba", False),
                                  ("pC", "effacée", "bc", True)]))
pages = read_rmdoc(rd)
check([p.typed for p in pages] == ["première", "deuxième"], "ordre réel des pages, page supprimée ignorée")

bad = tmp / "bad.rmdoc"
with zipfile.ZipFile(bad, "w") as z:
    z.writestr("d.content", json.dumps({"cPages": {"pages": [{"id": "p1"}]}}))
    z.writestr("d/p1.rm", b"reMarkable .lines file, version=9          " + b"\x00" * 40)
bp = read_rmdoc(bad)
check(bp[0].unreadable and "illisible" in notebook_to_markdown("X", "X", "x", bp, None, {}),
      "format inconnu : page signalée dans le texte, pas de plantage")

calls = []


class FakeResp:
    status_code, ok, text = 200, True, ""

    def __init__(self, label):
        self._l = label

    def json(self):
        return {"type": "Text", "label": self._l}


def fake_post(url, data=None, headers=None, timeout=None):
    calls.append((data, headers))
    n = len(json.loads(data)["strokeGroups"][0]["strokes"])
    return FakeResp(f"{n} traits")


textmod.requests.post = fake_post
ms = MyScript("APP", "SECRET")
p1 = PageContent(1, "a", [([0.0, 5.0], [0.0, 5.0])])
p2 = PageContent(2, "b", [([1.0, 2.0], [3.0, 4.0]), ([7.0, 8.0], [9.0, 9.0])])
cache: dict = {}
md = notebook_to_markdown("Carnet", "Cours/Carnet", "id1", [p1, p2], ms, cache)
check(len(calls) == 2 and "2 traits" in md, "reconnaissance page par page")
body, headers = calls[0]
expected = hmaclib.new(b"APPSECRET", body, hashlib.sha512).hexdigest()
check(headers["hmac"] == expected and headers["applicationKey"] == "APP", "signature HMAC-SHA512 conforme")
check("application/json" in headers["Accept"], "en-tête Accept conforme")
check("pointerType" not in json.loads(body)["strokeGroups"][0]["strokes"][0], "champs facultatifs omis")
calls.clear()
notebook_to_markdown("Carnet", "Cours/Carnet", "id1", [p1, p2], ms, cache)
check(len(calls) == 0, "pages inchangées : 0 requête MyScript (quota préservé)")
p2.strokes.append(([4.0, 4.0], [4.0, 6.0]))
notebook_to_markdown("Carnet", "Cours/Carnet", "id1", [p1, p2], ms, cache)
check(len(calls) == 1, "une page modifiée : 1 seule requête")

info = Manifest(root).docs[integ]
out = tmp / "Obsidian"
cdir = tmp / "cache"
d1 = convert_document(ReadOnlyTablet(t), integ, info, out, cdir, None)
check("Nouvelle version" in d1.read_text(encoding="utf-8") and d1.read_text(encoding="utf-8").startswith("---"),
      "Markdown généré (texte tapé + en-tête Obsidian)")
m1 = d1.stat().st_mtime_ns
time.sleep(0.05)
convert_document(ReadOnlyTablet(t), integ, info, out, cdir, None)
check(d1.stat().st_mtime_ns == m1, "contenu identique : fichier non réécrit")
d1.write_text(d1.read_text(encoding="utf-8") + "\nMes notes perso\n", encoding="utf-8")
st.texts[integ] = "Version 3"
convert_document(ReadOnlyTablet(t), integ, info, out, cdir, None)
kept = [p for p in d1.parent.glob("*modifié*.md")]
check(kept and "Mes notes perso" in kept[0].read_text(encoding="utf-8") and "Version 3" in d1.read_text(encoding="utf-8"),
      ".md modifié à la main : jamais écrasé (renommé)")

# ---------------------------------------------------------------- config
print("Réglages")
check(unseal(seal("clé")) == "clé", "chiffrement des clés : aller-retour")
if sys.platform == "win32":
    check(seal("clé").startswith("dpapi:"), "clés chiffrées par DPAPI Windows")
os.environ["XDG_CONFIG_HOME"] = str(tmp / "cfg")
os.environ["APPDATA"] = str(tmp / "cfg")
c2 = Config(myscript_app_key="APPKEY123", myscript_hmac_key="HMAC456")
c2.save()
raw = Config.path().read_text(encoding="utf-8")
if sys.platform == "win32":
    check("APPKEY123" not in raw and "HMAC456" not in raw, "aucune clé en clair dans config.json")
check(Config.load().myscript_hmac_key == "HMAC456", "relecture des réglages")

# ---------------------------------------------------------------- comptes
print("Liaison aux comptes (détection locale)")
from encre.places import cloud_folders, is_dangerous_root, obsidian_vaults  # noqa: E402

fake = tmp / "fakehome"
(fake / "OneDrive").mkdir(parents=True)
(fake / "Dropbox").mkdir()
(fake / "Coffre").mkdir()
os.environ["OneDrive"] = str(fake / "OneDrive")  # noqa: SIM112 (nom réel de la variable Windows)
(tmp / "cfg" / "Dropbox").mkdir(parents=True, exist_ok=True)
(tmp / "cfg" / "Dropbox" / "info.json").write_text(json.dumps({"personal": {"path": str(fake / "Dropbox")}}))
(tmp / "cfg" / "obsidian").mkdir(parents=True, exist_ok=True)
(tmp / "cfg" / "obsidian" / "obsidian.json").write_text(json.dumps({"vaults": {"x": {"path": str(fake / "Coffre"), "ts": 1}}}))
labels = [l for l, _ in cloud_folders()]
check("OneDrive" in labels and "Dropbox" in labels, "OneDrive et Dropbox détectés")
check([p for _, p in obsidian_vaults()] == [fake / "Coffre"], "coffre Obsidian détecté")
check(is_dangerous_root(Path.home()) and is_dangerous_root(Path(Path.home().anchor))
      and not is_dangerous_root(Path.home() / "Documents" / "Tablette"), "dossiers trop généraux refusés")

# ---------------------------------------------------------------- article web
print("Article web → EPUB")
import requests  # noqa: E402
from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

app = QGuiApplication.instance() or QGuiApplication(sys.argv)
img = QImage(400, 300, QImage.Format_ARGB32)
img.fill(0x80336699)
ba = QByteArray()
buf = QBuffer(ba)
buf.open(QIODevice.WriteOnly)
img.save(buf, "PNG")
st.static["/img/schema.png"] = ("image/png", bytes(ba.data()))
para = "<p>" + "La portance dépend de la vitesse & de l'incidence. " * 12 + "</p>"
st.static["/article"] = ("text/html", f"""<html lang="fr-FR"><head><meta charset="utf-8"><title>Portance — Le Blog</title>
<script>alert(1)</script></head><body><nav>Menu</nav><article><h1>Portance</h1>{para}
<img src="/img/schema.png" alt="schéma" onerror="alert(1)"><p>Fin \x0b propre.</p>{para}
<a href="javascript:alert(1)">x</a><iframe src="https://pub"></iframe></article><footer>©</footer></body></html>""".encode())
from lxml import etree  # noqa: E402

from encre.webarticle import build_epub, fetch_article, save_epub  # noqa: E402

sess = requests.Session()
sess.trust_env = False
art_ = fetch_article("http://127.0.0.1:8765/article", sess)
check(art_.lang == "fr" and len(art_.images) == 1, "contenu extrait, image récupérée, langue détectée")
check("script" not in art_.body_xhtml and "iframe" not in art_.body_xhtml and "onerror" not in art_.body_xhtml
      and "javascript:" not in art_.body_xhtml, "aucun script ni code actif dans l'EPUB")
data = build_epub(art_)
z = zipfile.ZipFile(__import__("io").BytesIO(data))
first = z.infolist()[0]
check(first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED, "EPUB : mimetype en tête, non compressé")
for n in z.namelist():
    if n.endswith((".xhtml", ".opf", ".ncx", ".xml")):
        etree.fromstring(z.read(n))
check(True, "EPUB : tous les fichiers XML bien formés")
ep = save_epub(art_, tmp / "ep")
validate_local_file(ep)
check(t.upload(ep, "") == "sent", "EPUB validé puis envoyé")
latin = ("<html><head><meta charset='iso-8859-1'><title>Été</title></head><body><article><p>"
         + "Aérodynamique élémentaire. " * 30 + "</p></article></body></html>").encode("latin-1")
st.static["/latin"] = ("text/html", latin)
check("Aérodynamique" in fetch_article("http://127.0.0.1:8765/latin", sess).body_xhtml,
      "page non UTF-8 : accents corrects")

print("Migration après le bug d'accents (v1.2.1)")
mst = State()
mf = mst.add("Mécanique", folder=True)
mo = mst.add("Oscillateurs amortis", parent=mf)
mfd = mst.add("Fonds d'écran")
msrv = serve(mst, 8767)
mtmp = Path(tempfile.mkdtemp())
mcfg = Config(sync_dir=str(mtmp / "Tablette"), device_host="127.0.0.1:8767")


class _Mojibake(Tablet):          # reproduit l'ancien décodage (latin-1) de la v1.2.1
    def list_folder(self, folder_id=""):
        out = super().list_folder(folder_id)
        for e in out:
            e.name = e.name.encode("utf-8").decode("latin-1")
        return out


mroot = Path(mcfg.sync_dir)
Syncer(mcfg, ReadOnlyTablet(_Mojibake("127.0.0.1:8767")), log=lambda m: None).run()
check(any("Ã" in x for x in ls(mroot)), "situation d'avant : noms abîmés (« MÃ©canique »)")
rep = Syncer(mcfg, ReadOnlyTablet(Tablet("127.0.0.1:8767")), log=lambda m: None).run()
names = [x for x in ls(mroot) if not x.startswith(INTERNAL)]
check(not any("Ã" in x for x in names) and "Mécanique/Oscillateurs amortis.pdf" in names
      and "Fonds d'écran.pdf" in names, "synchro suivante : fichiers renommés avec les bons accents")
check(not (mroot / "MÃ©canique").exists(), "ancien dossier abîmé retiré (vide)")
check(any(i.get("name") == "Fonds d'écran" for i in Manifest(mroot).docs.values()), "manifeste corrigé")
msrv.shutdown()
shutil.rmtree(mtmp, ignore_errors=True)

srv.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
print(f"\nTOUS LES TESTS PASSENT ({len(PASSED)} vérifications)")
