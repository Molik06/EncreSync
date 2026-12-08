"""Inscrit le dépôt GitHub et la version dans l'appli (encre/_build.py) et l'installateur (installer/BuildInfo.cs).

Appelé par la compilation GitHub :  python tools/write_buildinfo.py --repo Proprietaire/EncreSync
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from encre import __version__  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", a.repo):
        print(f"Dépôt invalide : {a.repo!r}")
        return 1
    (ROOT / "encre" / "_build.py").write_text(
        f'"""Généré par tools/write_buildinfo.py lors de la compilation : ne pas modifier."""\n'
        f"REPO = {a.repo!r}\nVERSION = {__version__!r}\n", encoding="utf-8")
    (ROOT / "installer" / "BuildInfo.cs").write_text(
        "// Généré par tools/write_buildinfo.py lors de la compilation : ne pas modifier.\n"
        "using System.Reflection;\n"
        '[assembly: AssemblyTitle("Installateur EncreSync")]\n'
        '[assembly: AssemblyDescription("Installe et met à jour EncreSync depuis GitHub")]\n'
        '[assembly: AssemblyProduct("EncreSync")]\n'
        f'[assembly: AssemblyVersion("{__version__}.0")]\n'
        f'[assembly: AssemblyFileVersion("{__version__}.0")]\n'
        "namespace EncreSyncSetup\n{\n    static class BuildInfo\n    {\n"
        f'        public const string Repo = "{a.repo}";\n'
        f'        public const string Version = "{__version__}";\n'
        "    }\n}\n", encoding="utf-8")
    print(f"Build : {a.repo} · version {__version__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
