"""Tests des matières (dossier tablette -> dossier de cours du PC, sens unique), sur fausse tablette.

Lancer : python tests/test_matieres.py
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mock_tablet import State, serve  # noqa: E402

from encre.config import Config  # noqa: E402
from encre.device import ReadOnlyTablet, Tablet  # noqa: E402
from encre.sync import INTERNAL, Syncer  # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def old(p: Path, age=60):
    t = time.time() - age
    os.utime(p, (t, t))


tmp = Path(tempfile.mkdtemp())
central = tmp / "Tablette"
cours = tmp / "OneDrive" / "Documents" / "Cours"
ana = cours / "Analyse"
(ana / "TD").mkdir(parents=True)
(ana / "CM").mkdir()
orig = {
    "Chapitre 3.pdf": b"%PDF-1.4 ORIGINAL chap3",
    "Chapitre 4.pdf": b"%PDF-1.4 ORIGINAL chap4",
    "Chapitre 6.pdf": b"%PDF-1.4 ORIGINAL chap6",
    "Plan du cours.pdf": b"%PDF-1.4 ORIGINAL plan",
}
for n, b in orig.items():
    (ana / n).write_bytes(b)
    old(ana / n)

st = State()
f_ana = st.add("Maths - Analyse", folder=True)          # noms différents de ceux du PC : association manuelle
f_td = st.add("TD", parent=f_ana, folder=True)
f_perso = st.add("Perso", folder=True)
nb = st.add("Notes cours 1", parent=f_ana)                # carnet manuscrit
c3 = st.add("Chapitre 3", parent=f_ana, kind="pdf")
st.annot[c3] = "lines"                                    # annoté au stylet
c4 = st.add("Chapitre 4", parent=f_ana, kind="pdf")       # importé, jamais annoté
c5 = st.add("Chapitre 5", parent=f_ana, kind="pdf")
st.annot[c5] = "erased"                                   # annoté puis tout effacé
c6 = st.add("Chapitre 6", parent=f_ana, kind="pdf")
st.annot[c6] = "glyph"                                    # seulement surligné
td1 = st.add("TD1", parent=f_td)
liste = st.add("Liste", parent=f_perso)
srv = serve(st, 8771)
t = Tablet("127.0.0.1:8771")

mapping = {"tablet_id": f_ana, "tablet_path": "Maths - Analyse", "pc_dir": str(ana)}
cfg = Config(sync_dir=str(central), mappings=[mapping])


def run():
    return Syncer(cfg, ReadOnlyTablet(t), log=lambda m: None).run()   # exactement comme dans l'appli


print("Tablette → dossiers de cours")
r = run()
check(not r.errors, "synchro sans erreur")
check((ana / "Notes cours 1.pdf").exists(), "carnet copié dans le dossier de la matière")
check((ana / "Chapitre 3_paper.pdf").exists(), "cours annoté : copié avec « _paper » (nom déjà pris)")
check((ana / "Chapitre 6_paper.pdf").exists(), "cours seulement surligné : compte comme annoté")
check(not list(ana.glob("Chapitre 4*paper*")) and not list(ana.glob("Chapitre 5*")),
      "cours non annoté (ou annotations effacées) : PAS recopié")
check(all((ana / n).read_bytes() == b for n, b in orig.items()), "tes fichiers d'origine intacts, octet pour octet")
check((ana / "TD" / "TD1.pdf").exists(), "sous-dossier de la tablette → sous-dossier du PC")
check((central / "Perso" / "Liste.pdf").exists() and not (central / "Maths - Analyse").exists(),
      "dossiers non associés : synchronisés comme avant, rien en double")
check((central / INTERNAL / "rmdoc" / "Maths - Analyse" / "Chapitre 4.rmdoc").exists(),
      "sauvegarde native gardée à part (pas dans OneDrive)")
r = run()
check(r.downloaded == 0, "2e synchro : rien à refaire")

print("Évolutions")
st.annot[c4] = "lines"
st.items[c4]["ModifiedClient"] = "2026-12-08T09:00:00Z"
r = run()
check((ana / "Chapitre 4_paper.pdf").exists(), "cours annoté plus tard : copié à ce moment-là")

(ana / "Notes cours 1.pdf").write_bytes(b"%PDF-1.4 MES AJOUTS SUR LE PC")
st.items[nb]["ModifiedClient"] = "2026-12-08T10:00:00Z"
st.texts[nb] = "page 2 ajoutée"
r = run()
kept = list(ana.glob("Notes cours 1 (modifié *).pdf"))
check(kept and kept[0].read_bytes() == b"%PDF-1.4 MES AJOUTS SUR LE PC" and b"page 2" in (ana / "Notes cours 1.pdf").read_bytes(),
      "copie modifiée sur le PC : ta version gardée, la nouvelle à côté")

st.items[nb]["ModifiedClient"] = "2026-12-08T11:00:00Z"
st.texts[nb] = "page 3"
r = run()
check(b"page 3" in (ana / "Notes cours 1.pdf").read_bytes() and r.versioned >= 1,
      "carnet mis à jour : même fichier, ancienne version dans l'historique")

cfg.delete_removed = True
del st.items[c3]
r = run()
check((ana / "Chapitre 3_paper.pdf").exists(), "supprimé sur la tablette : jamais retiré du dossier de cours")
cfg.delete_removed = False

st.items[c6]["VissibleName"] = "Chapitre 6 - suites"
st.items[c6]["ModifiedClient"] = "2026-12-08T12:00:00Z"
r = run()
check((ana / "Chapitre 6_paper.pdf").exists() and (ana / "Chapitre 6 - suites.pdf").exists(),
      "renommé sur la tablette : l'ancien fichier reste, le nouveau est créé")

print("Dossier PC indisponible (OneDrive hors ligne…)")
cfg.mappings = [dict(mapping, pc_dir=str(tmp / "absent"))]
st.items[nb]["ModifiedClient"] = "2026-12-08T13:00:00Z"
r = run()
check(r.warnings and not (central / "Maths - Analyse").exists(),
      "dossier PC introuvable : avertissement, rien de dispersé ailleurs")
cfg.mappings = [mapping]
run()

print("Sens unique : la synchro n'écrit jamais sur la tablette")
for n in ("Chapitre 7.pdf", "TD/TD2.pdf"):
    (ana / n).write_bytes(b"%PDF-1.4 nouveau cours " + n.encode())
    old(ana / n)
r = run()
check(st.posts == 0 and st.uploads == [], "nouveaux PDF dans le dossier de cours : 0 envoi, 0 écriture vers la tablette")
check((ana / "Chapitre 7.pdf").read_bytes() == b"%PDF-1.4 nouveau cours Chapitre 7.pdf",
      "… et ces fichiers restent intacts sur le PC")
try:
    ReadOnlyTablet(t).upload  # noqa: B018 (doit lever AttributeError)
    check(False, "lecture seule")
except AttributeError:
    check(True, "vue lecture seule : la synchro ne peut techniquement pas envoyer de fichier")
try:
    ReadOnlyTablet(t).cancel = None
    check(False, "lecture seule (attribut)")
except AttributeError:
    check(True, "vue lecture seule non modifiable")

print("Correspondance retirée")
cfg.mappings = []
r = run()
check(not r.errors and (central / "Maths - Analyse" / "Notes cours 1.pdf").exists(),
      "documents de nouveau synchronisés dans Documents\\Tablette")
check((ana / "Notes cours 1.pdf").exists() and (ana / "Chapitre 4_paper.pdf").exists()
      and all((ana / n).read_bytes() == b for n, b in orig.items()),
      "rien retiré du dossier de cours")
cfg.mappings = [mapping]
run()

print("Dossier de la matière supprimé sur la tablette")
cfg.delete_removed = True
for k in [k for k, v in st.items.items() if v["Parent"] in (f_ana, f_td)] + [f_td, f_ana]:
    st.items.pop(k, None)
r = run()
check(not r.errors and (ana / "Notes cours 1.pdf").exists() and (ana / "TD" / "TD1.pdf").exists()
      and (ana / "Chapitre 4_paper.pdf").exists(), "tout reste dans le dossier de cours")
check(st.posts == 0, "aucune écriture vers la tablette sur toute la session")

print("Anciennes options d'envoi (version 1.2) nettoyées")
c12 = Config(mappings=[{"tablet_id": "x", "tablet_path": "A", "pc_dir": "C:/A", "push": True, "send_existing": True},
                       {"tablet_id": "", "pc_dir": "C:/B"}])
check(c12.mappings == [{"tablet_id": "x", "tablet_path": "A", "pc_dir": "C:/A"}],
      "options d'envoi retirées des réglages, entrées invalides ignorées")

srv.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
print(f"\nTOUS LES TESTS « MATIÈRES » PASSENT ({len(PASSED)} vérifications)")
