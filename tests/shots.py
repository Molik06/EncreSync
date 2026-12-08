"""Test de l'interface hors écran : synchro auto au branchement, envois, recherche, captures."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = Path(tempfile.mkdtemp())
os.environ["XDG_CONFIG_HOME"] = str(tmp / "cfg")
os.environ["APPDATA"] = str(tmp / "cfg")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mock_tablet import State, serve  # noqa: E402

st = State()
c = st.add("Cours", folder=True)
m = st.add("Maths", parent=c, folder=True)
for n in ["Intégrales", "Suites et séries", "Équations diff"]:
    st.add(n, parent=m)
st.add("Mécanique du vol", parent=c)
st.add("Idées et croquis")
st.add("Aerodynamics", kind="pdf")
st.add("Livre", kind="epub")
st.texts[next(k for k, v in st.items.items() if v["VissibleName"] == "Intégrales")] = "Changement de variable polaire"
serve(st, 8766)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from encre.config import Config  # noqa: E402
from encre.style import qss  # noqa: E402
from encre.sync import Manifest  # noqa: E402
from encre.text import convert_document  # noqa: E402
from encre.ui import MainWindow  # noqa: E402

app = QApplication(sys.argv)
app.setStyleSheet(qss())
cours = tmp / "Documents" / "Cours" / "Analyse"
cours.mkdir(parents=True)
cfg = Config(device_host="127.0.0.1:8766", sync_dir=str(tmp / "Tablette"), poll_interval_s=0.5,
             mappings=[{"tablet_id": m, "tablet_path": "Cours/Maths", "pc_dir": str(cours)}])
w = MainWindow(cfg)
w.resize(1100, 780)
w.show()
out = tmp / "captures"                  # captures de contrôle, dans le dossier temporaire du test
out.mkdir()
results = {}


def snap(i, name):
    w.go(i)
    app.processEvents()
    w.grab().save(str(out / f"{name}.png"))


def step1():                       # après la synchro auto
    results["log"] = w.sync_page.log.toPlainText()
    snap(0, "1_sync")
    p = tmp / "Cours TD3.pdf"
    p.write_bytes(b"%PDF-1.4 " + b"x" * 300000)
    bad = tmp / "Faux.pdf"
    bad.write_bytes(b"<html>")
    w.add_page.add_files([p, bad])
    w.go(3)
    w.add_page.folder.setCurrentIndex(max(w.add_page.folder.findText("Cours/Maths"), 0))
    w.add_page.upload()
    QTimer.singleShot(3500, step2)


def step2():
    ap = w.add_page
    results["states"] = [j["state"] for j in ap.jobs]
    results["send_enabled_after"] = ap.send.isEnabled()
    results["uploads"] = list(st.uploads)
    snap(3, "3_ajouter")
    # recherche dans le texte converti
    docs = Manifest(Path(cfg.sync_dir)).docs
    did = next(k for k, v in docs.items() if v["name"] == "Intégrales")
    from encre.workers import text_cache_dir
    convert_document(w.tablet, did, docs[did], cfg.effective_text_dir, text_cache_dir(cfg), None)
    w.go(2)
    w.library.search.setText("polaire")
    QTimer.singleShot(600, step3)


def step3():
    results["search_hits"] = w.library.info.text()
    snap(2, "2_biblio_recherche")
    w.library.search.setText("")
    QTimer.singleShot(400, lambda: (snap(2, "2_biblio"), snap(4, "4_reglages"), snap(1, "5_matieres"), finish()))


def finish():
    print("journal:\n" + results["log"])
    print("états envoi:", results["states"], "| bouton actif après:", results["send_enabled_after"])
    print("envois reçus par la tablette:", results["uploads"])
    print("recherche « polaire »:", results["search_hits"])
    print("copiés dans Cours/Analyse:", sorted(p.name for p in cours.rglob("*.pdf")))
    app.quit()


QTimer.singleShot(4000, step1)
app.exec()
