"""Prépare les fichiers d'une version : archive de l'appli, empreinte SHA-256, notes de version.

  python tools/make_release.py --dist dist/EncreSync --out release
→ release/EncreSync-X.Y.Z-win64.zip, release/EncreSync-X.Y.Z-win64.zip.sha256, release/notes.md
"""
import argparse
import hashlib
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from encre import __version__  # noqa: E402


def notes_for(version: str) -> str:
    """Section « ## X.Y.Z » du CHANGELOG.md."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else f"EncreSync {version}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    dist, out = Path(a.dist), Path(a.out)
    exe = dist / "EncreSync.exe"
    if not exe.is_file() or exe.stat().st_size < 100_000:
        print(f"{exe} absent ou tronqué")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    name = f"EncreSync-{__version__}-win64.zip"
    zpath = out / name
    files = sorted(p for p in dist.rglob("*") if p.is_file())
    # Chemins en « / » quel que soit le système, dossier racine « EncreSync/ ».
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            z.write(p, "EncreSync/" + p.relative_to(dist).as_posix())
    with zipfile.ZipFile(zpath) as z:                       # relecture complète : archive saine
        bad = z.testzip()
        if bad:
            print(f"Archive corrompue : {bad}")
            return 1
        if len(z.infolist()) != len(files):
            print("Nombre de fichiers incohérent")
            return 1
    sha = hashlib.sha256(zpath.read_bytes()).hexdigest()
    (out / (name + ".sha256")).write_text(f"{sha}  {name}\n", encoding="ascii")
    (out / "notes.md").write_text(notes_for(__version__) + "\n\n---\nSHA-256 de l'archive : `" + sha + "`\n",
                                  encoding="utf-8")
    print(f"{name} : {len(files)} fichiers, {zpath.stat().st_size / 1e6:.1f} Mo, SHA-256 {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
