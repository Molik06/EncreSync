"""Écriture manuscrite -> texte.

1. Récupère l'archive .rmdoc d'un carnet (traits bruts, format v6).
2. Extrait les traits page par page (rmscene), ignore gomme, surligneur, ombrage.
3. Envoie à MyScript Cloud (tes clés, API REST batch) UNIQUEMENT les pages
   nouvelles ou modifiées : un cache par page économise ton quota.
4. Écrit un fichier Markdown par carnet (idéal pour Obsidian).

Le texte tapé au clavier (Type Folio) est extrait directement, sans MyScript.
Un .md que tu as modifié à la main n'est jamais écrasé : il est renommé.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

try:
    from rmscene import read_tree
    from rmscene import scene_items as si
    from rmscene.text import TextDocument
except Exception:  # pragma: no cover
    read_tree = None  # type: ignore

MYSCRIPT_URL = "https://cloud.myscript.com/api/v4.0/iink/batch"
DPI = 226
IGNORED_TOOLS = {"ERASER", "ERASER_AREA", "HIGHLIGHTER_1", "HIGHLIGHTER_2", "SHADER"}

Stroke = tuple[list[float], list[float]]


@dataclass
class PageContent:
    index: int
    id: str = ""
    strokes: list[Stroke] = field(default_factory=list)
    typed: str = ""
    unreadable: bool = False

    def fingerprint(self) -> str:
        h = hashlib.sha1()
        for xs, ys in self.strokes:
            h.update(json.dumps([[round(x, 1) for x in xs], [round(y, 1) for y in ys]]).encode())
        return h.hexdigest()


class MyScriptError(RuntimeError):
    pass


# ------------------------------------------------------------------ rmdoc
def _page_order(z: zipfile.ZipFile) -> list[str]:
    """IDs des pages visibles, dans l'ordre d'affichage de la tablette."""
    content = next((n for n in z.namelist() if n.endswith(".content")), None)
    if not content:
        return []
    try:
        c = json.loads(z.read(content))
    except Exception:
        return []
    cp = (c.get("cPages") or {}).get("pages")
    if cp:
        live = []
        for n, p in enumerate(cp):
            if not isinstance(p, dict) or "id" not in p:
                continue
            d = p.get("deleted")
            if d and (not isinstance(d, dict) or d.get("value", 1)):
                continue                                    # page supprimée
            idx = p.get("idx")
            live.append(((idx or {}).get("value", "") if isinstance(idx, dict) else "", n, p["id"]))
        if live and all(t[0] for t in live):
            live.sort(key=lambda t: (t[0], t[1]))           # ordre réel (index fractionnaire)
        return [t[2] for t in live]
    if c.get("pages"):
        return [str(p) for p in c["pages"]]
    return []


def read_rmdoc(path: Path) -> list[PageContent]:
    if read_tree is None:
        raise RuntimeError("Module rmscene manquant")
    pages: list[PageContent] = []
    with zipfile.ZipFile(path) as z:
        rm_files = {Path(n).stem: n for n in z.namelist() if n.endswith(".rm")}
        order = [pid for pid in _page_order(z) if pid in rm_files] or sorted(rm_files)
        for i, pid in enumerate(order, 1):
            pc = PageContent(index=i, id=pid)
            try:
                tree = read_tree(io.BytesIO(z.read(rm_files[pid])))
            except Exception:
                pc.unreadable = True      # format plus récent que rmscene : signalé, pas de plantage
                pages.append(pc)
                continue
            for item in tree.walk():
                if isinstance(item, si.Line) and item.points:
                    if getattr(item.tool, "name", "") in IGNORED_TOOLS:
                        continue
                    pc.strokes.append(([p.x for p in item.points], [p.y for p in item.points]))
            root_text = getattr(tree, "root_text", None)
            if root_text is not None:
                try:
                    doc = TextDocument.from_scene_item(root_text)
                    pc.typed = "\n".join(str(p) for p in doc.contents).strip()
                except Exception:
                    pass
            pages.append(pc)
    return pages


def rmdoc_annotated(path: Path) -> bool:
    """True si le document porte au moins un trait, un surlignage ou du texte tapé.

    Dans le doute (archive ou page illisible), répond True : mieux vaut copier
    un PDF de trop que perdre des annotations.
    """
    if read_tree is None:
        return True
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return True
    with z:
        for n in z.namelist():
            if not n.endswith(".rm"):
                continue
            try:
                tree = read_tree(io.BytesIO(z.read(n)))
            except Exception:
                return True
            for item in tree.walk():
                if item is None:                                   # trait effacé
                    continue
                if isinstance(item, si.Line):
                    if item.points and getattr(item.tool, "name", "") not in ("ERASER", "ERASER_AREA"):
                        return True
                elif isinstance(item, si.GlyphRange):              # surlignage de texte
                    return True
            root_text = getattr(tree, "root_text", None)
            if root_text is not None:
                try:
                    if any(str(p).strip() for p in TextDocument.from_scene_item(root_text).contents):
                        return True
                except Exception:
                    return True
    return False


# --------------------------------------------------------------- MyScript
class MyScript:
    def __init__(self, app_key: str, hmac_key: str, lang: str = "fr_FR"):
        if not app_key.strip():
            raise MyScriptError("Clé d'application MyScript manquante (Réglages › Écriture → texte).")
        self.app_key, self.hmac_key, self.lang = app_key.strip(), hmac_key.strip(), lang
        self.calls = 0

    def _headers(self, body: bytes) -> dict:
        h = {"applicationKey": self.app_key,
             "Accept": "application/vnd.myscript.jiix,application/json",
             "Content-Type": "application/json"}
        if self.hmac_key:
            # HMAC-SHA512, clé = clé d'application + clé HMAC, message = corps JSON envoyé
            h["hmac"] = hmac.new((self.app_key + self.hmac_key).encode(), body, hashlib.sha512).hexdigest()
        return h

    def build_payload(self, strokes: list[Stroke]) -> dict:
        xs = [x for s in strokes for x in s[0]]
        ys = [y for s in strokes for y in s[1]]
        minx, miny = min(xs), min(ys)
        w, h = int(max(xs) - minx) + 20, int(max(ys) - miny) + 20
        return {
            "configuration": {"lang": self.lang,
                              "export": {"jiix": {"strokes": False,
                                                  "text": {"chars": False, "words": False}}}},
            "xDPI": DPI, "yDPI": DPI, "contentType": "Text",
            "width": w, "height": h,
            "strokeGroups": [{"strokes": [
                {"x": [round(x - minx + 10, 1) for x in sx],
                 "y": [round(y - miny + 10, 1) for y in sy]}
                for sx, sy in strokes if len(sx) > 0]}],
        }

    def recognize(self, strokes: list[Stroke]) -> str:
        if not strokes:
            return ""
        body = json.dumps(self.build_payload(strokes), separators=(",", ":")).encode()
        try:
            r = requests.post(MYSCRIPT_URL, data=body, headers=self._headers(body), timeout=60)
        except requests.RequestException as e:
            raise MyScriptError(f"MyScript injoignable (Internet requis pour cette étape) : {e}") from e
        self.calls += 1
        if r.status_code in (401, 403):
            raise MyScriptError("Clés MyScript refusées : vérifie la clé d'application et la clé HMAC.")
        if r.status_code == 429:
            raise MyScriptError("Quota MyScript atteint pour le moment.")
        if not r.ok:
            raise MyScriptError(f"MyScript a répondu {r.status_code} : {r.text[:200]}")
        try:
            return (r.json().get("label") or "").strip()
        except ValueError:
            return r.text.strip()

    def test(self) -> str:
        """Un trait en forme de « l » pour valider les clés (1 requête)."""
        return self.recognize([([100.0] * 20, [100.0 + 5 * i for i in range(20)])])


# ------------------------------------------------------------------ export
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def notebook_to_markdown(title: str, tablet_path: str, doc_id: str, pages: list[PageContent],
                         ms: Optional[MyScript], cache: dict,
                         progress: Callable[[int, int], None] = lambda a, b: None) -> str:
    """cache = {"pages": {page_id: {"h": empreinte, "t": texte}}} — mis à jour sur place."""
    cpages: dict = cache.setdefault("pages", {})
    out = ["---", "source: EncreSync", f"tablette: {json.dumps(tablet_path, ensure_ascii=False)}",
           f"id: {doc_id}", "---", "", f"# {title}", ""]
    seen = set()
    for p in pages:
        progress(p.index, len(pages))
        key = p.id or str(p.index)
        seen.add(key)
        parts = []
        if p.typed:
            parts.append(p.typed)
        if p.strokes and ms is not None:
            fp = p.fingerprint()
            hit = cpages.get(key)
            if hit and hit.get("h") == fp:
                txt = hit.get("t", "")
            else:
                txt = ms.recognize(p.strokes)
                cpages[key] = {"h": fp, "t": txt}
            if txt:
                parts.append(txt)
        if p.unreadable:
            parts.append("> ⚠ Page illisible : format plus récent que la bibliothèque rmscene "
                         "(mets-la à jour : pip install -U rmscene). Le PDF de cette page reste complet.")
        if parts:
            out += [f"## Page {p.index}", "", "\n\n".join(parts), ""]
    for k in [k for k in cpages if k not in seen]:
        cpages.pop(k, None)
    return "\n".join(out).rstrip() + "\n"


def convert_document(tablet, doc_id: str, info: dict, out_dir: Path, cache_dir: Path,
                     ms: Optional[MyScript], cached_rmdoc: Optional[Path] = None,
                     progress: Callable[[int, int], None] = lambda a, b: None) -> Path:
    """Convertit un carnet en <out_dir>/<chemin>.md (sans jamais écraser une version modifiée)."""
    from .sync import replace_retry, safe_path

    with tempfile.TemporaryDirectory() as td:
        if cached_rmdoc is not None and cached_rmdoc.exists():
            rmdoc = cached_rmdoc
        else:
            rmdoc = Path(td) / "doc.rmdoc"
            tablet.download_rmdoc(doc_id, rmdoc)
        pages = read_rmdoc(rmdoc)

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{doc_id}.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        cache = {}

    rel = safe_path(info["path"])
    rel_md = rel.with_name(rel.name + ".md")
    dest = out_dir / rel_md
    try:
        md = notebook_to_markdown(info["name"], info["path"], doc_id, pages, ms, cache, progress)
        data = md.encode("utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)

        # Carnet renommé/déplacé sur la tablette : on déplace l'ancien .md s'il est intact.
        old_rel = cache.get("md_rel")
        if old_rel and old_rel != rel_md.as_posix():
            old = out_dir / old_rel
            if old.exists() and not dest.exists() and _sha(old.read_bytes()) == cache.get("md_sha"):
                replace_retry(old, dest)

        if dest.exists():
            current = dest.read_bytes()
            if current == data:
                cache["md_rel"] = rel_md.as_posix()
                return dest                                     # rien n'a changé
            if _sha(current) != cache.get("md_sha"):           # modifié par toi (ou fichier à toi)
                keep = dest.with_name(f"{dest.stem} (modifié {datetime.now():%Y-%m-%d %H%M}).md")
                n = 2
                while keep.exists():
                    keep = dest.with_name(f"{dest.stem} (modifié {datetime.now():%Y-%m-%d %H%M}) {n}.md")
                    n += 1
                replace_retry(dest, keep)
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_bytes(data)
        replace_retry(tmp, dest)
        cache["md_sha"] = _sha(data)
        cache["md_rel"] = rel_md.as_posix()
        return dest
    finally:
        # Toujours sauver le cache : les pages déjà reconnues ne seront pas renvoyées à MyScript.
        tmpc = cache_file.with_name(cache_file.name + ".tmp")
        tmpc.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        replace_retry(tmpc, cache_file)
