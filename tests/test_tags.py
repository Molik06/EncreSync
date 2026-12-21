"""Tests des étiquettes : lecture, plages, signets PDF, index, synchro complète (fausse tablette).

Lancer : python tests/test_tags.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mock_tablet import State, serve  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402

from encre import tags  # noqa: E402
from encre.config import Config  # noqa: E402
from encre.device import ReadOnlyTablet, Tablet  # noqa: E402
from encre.sync import INTERNAL, Manifest, Syncer, content_hash  # noqa: E402
from encre.tags import DocTags, apply_to_pdf, parse_content, spans  # noqa: E402

PASSED = []


def check(cond, label):
    if not cond:
        raise AssertionError(label)
    PASSED.append(label)
    print(f"  ✓ {label}")


def outline(pdf: Path):
    r = PdfReader(str(pdf))

    def walk(items, depth=0):
        out = []
        for it in items:
            if isinstance(it, list):
                out += walk(it, depth + 1)
            else:
                out.append(("  " * depth + it.title, r.get_destination_page_number(it) + 1))
        return out
    return walk(r.outline)


print("Lecture du .content (format réel de la Paper Pro)")
content = {
    "cPages": {"pages": [
        {"id": "c", "idx": {"value": "bc"}}, {"id": "a", "idx": {"value": "ba"}},
        {"id": "x", "idx": {"value": "bb"}, "deleted": {"value": 1}}, {"id": "b", "idx": {"value": "bb"}},
        {"id": "d", "idx": {"value": "bd"}}]},
    "tags": [{"name": "Analyse", "timestamp": 1796641668613}],
    "pageTags": [{"name": "Exercice 1", "pageId": "a", "timestamp": 1}, {"name": "Exercice 1", "pageId": "b"},
                 {"name": "Rappels", "pageId": "a"}, {"name": "Exercice 2", "pageId": "d"},
                 {"name": "Exercice 1", "pageId": "x"}, {"name": "Exercice 1", "pageId": "inconnue"}]}
t = parse_content(content)
check(t.doc == ["Analyse"], "étiquette du carnet")
check(t.page_count == 4, "pages supprimées ignorées")
check(t.pages == {1: ["Exercice 1", "Rappels"], 2: ["Exercice 1"], 4: ["Exercice 2"]},
      "n° de page selon l'ordre réel (idx), page supprimée et page inconnue ignorées")
check(DocTags.from_json(json.loads(json.dumps(t.to_json()))).pages == t.pages, "aller-retour JSON (manifeste)")

print("Plages de pages")
sp = spans(DocTags(["Analyse"], {4: ["Exercice 1"], 5: ["Exercice 1"], 6: ["exercice 1", "Rappels"],
                                 8: ["Exercice 1"], 9: ["Exercice 2"], 2: ["Rappels"]}, 10))
check([(s.tag, s.first, s.last) for s in sp] == [("Rappels", 2, 2), ("Exercice 1", 4, 6), ("Rappels", 6, 6),
                                                 ("Exercice 1", 8, 8), ("Exercice 2", 9, 9)],
      "pages consécutives regroupées, casse ignorée, triées par page")
check(sp[1].label == "p. 4–6" and sp[0].label == "p. 2", "libellés « p. 4–6 » / « p. 2 »")
check(tags.norm("Électrocinétique ") == tags.norm("electrocinetique"), "accents et majuscules ignorés")
check(sorted(["Exercice 10", "Exercice 2", "Exercice 1"], key=tags.natural) == ["Exercice 1", "Exercice 2", "Exercice 10"],
      "tri naturel (2 avant 10)")

print("Signets PDF")
tmp = Path(tempfile.mkdtemp())
w = PdfWriter()
for _ in range(10):
    w.add_blank_page(200, 280)
w.add_outline_item("Chapitre du prof", 2)
w.add_metadata({"/Title": "Cours"})
src = tmp / "cours.pdf"
with open(src, "wb") as f:
    w.write(f)
t1 = DocTags(["Analyse"], {4: ["Exercice 1"], 5: ["Exercice 1"], 9: ["Exercice 2"], 30: ["Hors PDF"]}, 10)
dst = tmp / "a.pdf"
titles = apply_to_pdf(src, dst, t1, [])
ol = outline(dst)
check(("Chapitre du prof", 3) in ol, "signets d'origine du PDF gardés")
check(("Étiquettes", 4) in ol and ("  Exercice 1 (p. 4–5)", 4) in ol and ("  Exercice 2 (p. 9)", 9) in ol,
      "nos signets regroupés sous « Étiquettes » quand le PDF en avait déjà")
check(all("Hors PDF" not in x for x, _ in ol), "étiquette d'une page hors du PDF ignorée")
r = PdfReader(str(dst))
check(len(r.pages) == 10 and r.metadata.get("/Title") == "Cours", "pages et métadonnées intactes")
check(r.metadata.get("/Keywords") == "Analyse, Exercice 1, Exercice 2", "mots-clés du PDF")
check(r.trailer["/Root"].get("/PageMode") == "/UseOutlines", "panneau des signets ouvert à l'ouverture")
dst2 = tmp / "b.pdf"
apply_to_pdf(src, dst2, t1, [])
check(content_hash(dst, "pdf") == content_hash(dst2, "pdf"), "résultat identique d'une fois sur l'autre")
t2 = DocTags(["Analyse"], {7: ["Rappels"]}, 10)
apply_to_pdf(dst, dst, t2, titles)
ol = outline(dst)
check(("Chapitre du prof", 3) in ol and ("  Rappels (p. 7)", 7) in ol and all("Exercice" not in x for x, _ in ol),
      "mise à jour : anciens signets d'étiquettes remplacés, ceux du prof gardés")
apply_to_pdf(dst, dst, DocTags(), ["Rappels (p. 7)"])
check(outline(dst) == [("Chapitre du prof", 3)], "étiquettes retirées : signets retirés")
plain = tmp / "plain.pdf"
w = PdfWriter()
for _ in range(3):
    w.add_blank_page(200, 280)
with open(plain, "wb") as f:
    w.write(f)
apply_to_pdf(plain, plain, DocTags([], {2: ["Exercice 1"]}, 3), [])
check(outline(plain) == [("Exercice 1 (p. 2)", 2)], "carnet sans signets : les nôtres directement à la racine")

print("Lecture SSH (commande exécutée sur une fausse arborescence)")
if sys.platform == "win32":
    print("  (sh absent sous Windows : partie testée sous Linux)")
x = tmp / "xochitl"
x.mkdir()
(x / "doc-1.content").write_text(json.dumps(content))
(x / "doc-2.content").write_text(json.dumps({"cPages": {"pages": [{"id": "p"}]}, "tags": [], "pageTags": []}))
(x / "doc-1.metadata").write_text("{}")
if sys.platform != "win32":
    out = subprocess.run(["sh", "-c", tags.SSH_CMD.replace(tags.XOCHITL, str(x))], capture_output=True, text=True)
    got = tags.parse_ssh_dump(out.stdout)
    check(set(got) == {"doc-1", "doc-2"} and got["doc-1"].pages == t.pages, "tous les .content lus en une commande")
check(">" not in tags.SSH_CMD.replace("2>/dev/null", "") and "rm " not in tags.SSH_CMD, "commande en lecture seule")

print("Index HTML")
doc = tags.IndexDoc("TD3", "Cours/Maths/TD3", "Cours/Maths/TD3.pdf",
                    DocTags(["Analyse"], {4: ["Exercice 1"], 5: ["Exercice 1"], 9: ["Rappels"]}, 10))
other = tags.IndexDoc("Oscillateurs", "Physique/Oscillateurs", "file:///C:/Cours/Osc.pdf",
                      DocTags([], {1: ["Exercice <de> cours"]}, 3))
page = tags.build_index([doc, other], "Étiquettes")
check('href="Cours/Maths/TD3.pdf#page=4"' in page and "p. 4–5" in page, "lien direct vers la page de l'exercice")
check(page.index("<h2>Analyse</h2>") < page.index("<h2>Sans matière</h2>"), "rangé par matière, « Sans matière » à la fin")
check("Exercice &lt;de&gt; cours" in page and "<de>" not in page, "noms échappés (pas d'injection HTML)")
check('data-t="rappels"' in page, "filtres par étiquette")
check(tags._href(tmp / "a" / "b c.pdf", tmp) == "a/b%20c.pdf", "lien relatif encodé")

print("Synchro complète (fausse tablette)")
st = State()
cours = st.add("Cours", folder=True)
td = st.add("TD3", parent=cours)
osc = st.add("Oscillateurs", parent=cours)
nu = st.add("Sans étiquette")
st.tagged[td] = (10, ["Analyse"], {4: ["Exercice 1"], 5: ["Exercice 1"], 9: ["Exercice 2"]})
st.tagged[osc] = (4, ["Mécanique du point"], {2: ["Exercice de cours"]})
st.tagged[nu] = (2, [], {})
srv = serve(st, 8771)
root = tmp / "Tablette"
subject_dir = tmp / "Mes cours" / "Physique"
subject_dir.mkdir(parents=True)
cfg = Config(sync_dir=str(root))
tab = Tablet("127.0.0.1:8771")
tags.read_all_ssh = lambda host: (_ for _ in ()).throw(OSError("pas de clé SSH"))   # pas de vraie tablette


def run(force=False, c=None):
    logs = []
    rep = Syncer(c or cfg, ReadOnlyTablet(tab), log=logs.append, force_tags=force).run()
    return rep, logs


rep, logs = run()
pdf = root / "Cours" / "TD3.pdf"
check(not rep.errors and rep.tags_source == "archives", "sans clé SSH : étiquettes lues dans les archives")
check(outline(pdf) == [("Exercice 1 (p. 4–5)", 4), ("Exercice 2 (p. 9)", 9)], "PDF exporté avec ses signets")
idx = (root / tags.INDEX_NAME).read_text(encoding="utf-8")
check("Cours/TD3.pdf#page=4" in idx and "Mécanique du point" in idx and "Sans étiquette" not in idx,
      "index : documents étiquetés seulement, liens relatifs")
rep, _ = run()
check(rep.downloaded == 0 and rep.tags_updated == 0, "2e synchro : rien à refaire (signets stables)")

# Étiquette ajoutée sur la tablette, SANS changement de date (comportement réel) :
st.tagged[td] = (10, ["Analyse"], {4: ["Exercice 1"], 5: ["Exercice 1"], 9: ["Exercice 2"], 10: ["Rappels"]})
rep, _ = run()
check(rep.downloaded == 0 and ("Rappels (p. 10)", 10) not in outline(pdf),
      "sans SSH, une étiquette seule ne se voit pas (date inchangée)")
rep, _ = run(force=True)
check(("Rappels (p. 10)", 10) in outline(pdf), "« Relire les étiquettes » : prise en compte via l'archive")
check(rep.tags_updated == 1 and not list((root / INTERNAL / "historique").rglob("TD3.pdf")),
      "relecture : le PDF garde ses pages, seuls ses signets changent (pas de copie d'historique du PDF)")
check("Rappels" in (root / tags.INDEX_NAME).read_text(encoding="utf-8"), "index mis à jour")

# Lecture SSH disponible : changement d'étiquette pris en compte sans rien retélécharger
live = {}


def fake_ssh(host):
    return {i: DocTags(dt, pt, n) for i, (n, dt, pt) in live.items()}


tags.read_all_ssh = fake_ssh
live.update(st.tagged)
live[td] = (10, ["Analyse"], {2: ["Exercice 3"]})
h_before = content_hash(pdf, "pdf")
rep, logs = run()
check(rep.tags_source == "ssh" and rep.downloaded == 0 and rep.tags_updated == 1,
      "avec SSH : signets mis à jour sans retéléchargement")
check(outline(pdf) == [("Exercice 3 (p. 2)", 2)] and content_hash(pdf, "pdf") != h_before, "nouveaux signets écrits")
check(len(PdfReader(str(pdf)).pages) == 10, "pages intactes")
m = Manifest(root).docs[td]
check(m["hashes"]["pdf"] == content_hash(pdf, "pdf"), "manifeste à jour (pas pris pour une modification de ta part)")

# Ta propre modification du PDF sur le PC n'est jamais écrasée par une mise à jour de signets
with open(pdf, "ab") as f:
    f.write(b"\n% annotation ajoutee sur le PC\n")
mine = pdf.read_bytes()
live[td] = (10, ["Analyse"], {3: ["Exercice 4"]})
rep, logs = run()
check(pdf.read_bytes() == mine and any("modifié sur le PC" in x for x in logs), "PDF modifié par toi : jamais touché")

# Document modifié sur la tablette : retéléchargé, signets remis, ancienne version dans l'historique
st.items[osc]["ModifiedClient"] = "2026-12-21T19:00:00Z"
st.texts[osc] = "v2"
rep, _ = run()
check(rep.downloaded == 1 and outline(root / "Cours" / "Oscillateurs.pdf") == [("Exercice de cours (p. 2)", 2)],
      "nouvelle version : signets remis")

# Option désactivée : aucun signet ajouté
off = Config(sync_dir=str(tmp / "SansEtiquettes"), tags_enabled=False)
rep, _ = run(c=off)
check(outline(tmp / "SansEtiquettes" / "Cours" / "TD3.pdf") == [] and
      not (tmp / "SansEtiquettes" / tags.INDEX_NAME).exists(), "option désactivée : PDF bruts, pas d'index")

# Matière : index propre au dossier de cours
cfg2 = Config(sync_dir=str(tmp / "AvecMatiere"),
              mappings=[{"tablet_id": cours, "tablet_path": "Cours", "pc_dir": str(subject_dir)}])
rep, _ = run(c=cfg2)
sub_idx = subject_dir / tags.INDEX_NAME
check(sub_idx.exists() and "TD3.pdf#page=" in sub_idx.read_text(encoding="utf-8"), "index dans le dossier de la matière")
check(outline(subject_dir / "TD3.pdf"), "le PDF copié dans la matière a aussi ses signets")

srv.shutdown()
print(f"\nTOUS LES TESTS PASSENT ({len(PASSED)} vérifications)")
