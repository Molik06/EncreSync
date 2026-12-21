"""Étiquettes de la tablette : lecture, regroupement en plages de pages, signets PDF, index HTML.

Sur la Paper Pro, les étiquettes sont dans le fichier `.content` de chaque document :
  "tags":     [{"name": "Analyse", ...}]                         -> étiquettes du carnet (chez toi : la matière)
  "pageTags": [{"name": "Exercice 1", "pageId": "<uuid>", ...}]  -> étiquettes de page
Le numéro de page se déduit de l'ordre des pages (cPages), le même que celui du PDF exporté.

Ajouter ou retirer une étiquette ne change PAS la date de modification donnée par l'interface USB :
les étiquettes sont donc relues à part (SSH en lecture seule si la clé est installée, sinon l'archive .rmdoc).
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

OUTLINE_GROUP = "Étiquettes"
INDEX_NAME = "Étiquettes.html"
XOCHITL = "/home/root/.local/share/remarkable/xochitl"
SEP = "\x1e"


# ------------------------------------------------------------------ lecture
def page_order(c: dict) -> list[str]:
    """IDs des pages visibles, dans l'ordre d'affichage de la tablette (= ordre du PDF exporté)."""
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


@dataclass
class DocTags:
    doc: list[str] = field(default_factory=list)                 # étiquettes du carnet
    pages: dict[int, list[str]] = field(default_factory=dict)    # n° de page (1..) -> étiquettes
    page_count: int = 0

    def empty(self) -> bool:
        return not self.doc and not self.pages

    def to_json(self) -> dict:
        return {"doc": self.doc, "pages": {str(k): v for k, v in sorted(self.pages.items())},
                "page_count": self.page_count}

    @classmethod
    def from_json(cls, d: Optional[dict]) -> DocTags:
        d = d or {}
        pages = {}
        for k, v in (d.get("pages") or {}).items():
            try:
                pages[int(k)] = [str(x) for x in v]
            except (TypeError, ValueError):
                continue
        return cls([str(x) for x in d.get("doc") or []], pages, int(d.get("page_count") or 0))

    def signature(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _names(items) -> list[str]:
    out: list[str] = []
    for t in items or []:
        name = t.get("name") if isinstance(t, dict) else t
        if isinstance(name, str) and name.strip() and name.strip() not in out:
            out.append(name.strip())
    return out


def parse_content(c: dict) -> DocTags:
    order = page_order(c)
    pos = {pid: i for i, pid in enumerate(order, 1)}
    pages: dict[int, list[str]] = {}
    for t in c.get("pageTags") or []:
        if not isinstance(t, dict):
            continue
        n, name = pos.get(t.get("pageId")), (t.get("name") or "").strip()
        if n and name and name not in pages.setdefault(n, []):
            pages[n].append(name)
    return DocTags(_names(c.get("tags")), {k: v for k, v in pages.items() if v}, len(order))


def from_rmdoc(path: Path) -> Optional[DocTags]:
    try:
        with zipfile.ZipFile(path) as z:
            name = next((n for n in z.namelist() if n.endswith(".content")), None)
            return parse_content(json.loads(z.read(name))) if name else None
    except (OSError, zipfile.BadZipFile, ValueError, KeyError):
        return None


SSH_CMD = (f"cd {XOCHITL} 2>/dev/null || exit 3; for f in *.content; do "
           f"[ -f \"$f\" ] || continue; printf '%s\\n' \"${{f%.content}}\"; cat \"$f\"; printf '\\n{SEP}\\n'; done")


def parse_ssh_dump(text: str) -> dict[str, DocTags]:
    out: dict[str, DocTags] = {}
    for rec in text.split(SEP):
        rec = rec.strip()
        if not rec:
            continue
        doc_id, _, body = rec.partition("\n")
        try:
            out[doc_id.strip()] = parse_content(json.loads(body))
        except ValueError:
            continue
    return out


def read_all_ssh(host: str) -> dict[str, DocTags]:
    """Toutes les étiquettes en une commande SSH (lecture seule, < 1 s). Lève OSError si indisponible."""
    from . import stylet
    if not stylet.KEY.exists():
        raise OSError("pas de clé SSH")
    # mêmes options que la tablette graphique : BatchMode (jamais de mot de passe), clé, délais courts
    args = stylet.stream_args(host.partition(":")[0])[:-1] + [SSH_CMD]
    r = subprocess.run(args, capture_output=True, timeout=30, creationflags=stylet.no_window())
    if r.returncode != 0:
        raise OSError(stylet.explain_ssh_error(r.stderr.decode("utf-8", "replace"), r.returncode))
    return parse_ssh_dump(r.stdout.decode("utf-8", "replace"))


# ------------------------------------------------------------------ plages
def norm(name: str) -> str:
    """Clé de regroupement : « Exo », « exo », « Éxo » -> même étiquette."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"\s+", " ", s).strip()


def natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", norm(s))]


@dataclass
class Span:
    tag: str
    first: int
    last: int

    @property
    def label(self) -> str:
        return f"p. {self.first}" if self.first == self.last else f"p. {self.first}–{self.last}"


def spans(t: DocTags) -> list[Span]:
    """Pages consécutives portant la même étiquette -> une plage. Triées par première page."""
    by_tag: dict[str, tuple[str, list[int]]] = {}
    for page, names in t.pages.items():
        for n in names:
            by_tag.setdefault(norm(n), (n, []))[1].append(page)
    out: list[Span] = []
    for name, pages in by_tag.values():
        pages = sorted(set(pages))
        start = prev = pages[0]
        for p in pages[1:]:
            if p != prev + 1:
                out.append(Span(name, start, prev))
                start = p
            prev = p
        out.append(Span(name, start, prev))
    out.sort(key=lambda s: (s.first, natural(s.tag)))
    return out


# ------------------------------------------------------------------ signets PDF
def outline_titles(t: DocTags) -> list[tuple[str, int]]:
    """[(titre du signet, page 0-based)] : « Exercice 1 (p. 4–8) »."""
    return [(f"{s.tag} ({s.label})", s.first - 1) for s in spans(t)]


def _foreign_outline(reader, items, ours: set[str], depth=0):
    """Signets d'origine du PDF (cours de prof...), sans les nôtres : [(titre, page, enfants)]."""
    out = []
    i = 0
    while i < len(items):
        it = items[i]
        children = items[i + 1] if i + 1 < len(items) and isinstance(items[i + 1], list) else []
        if isinstance(it, list):
            i += 1
            continue
        title = str(getattr(it, "title", "") or "")
        if depth == 0 and (title == OUTLINE_GROUP or title in ours):
            i += 2 if children else 1
            continue
        try:
            page = reader.get_destination_page_number(it)
        except Exception:
            page = None
        if page is not None and page >= 0:
            out.append((title, page, _foreign_outline(reader, children, ours, depth + 1)))
        i += 2 if children else 1
    return out


def apply_to_pdf(src: Path, dst: Path, t: DocTags, previous_titles: list[str]) -> list[str]:
    """Écrit dst = src + signets des étiquettes (+ mots-clés). Les pages ne changent pas.

    Les signets d'origine du PDF sont gardés ; s'il en a, les nôtres sont rangés dans un groupe « Étiquettes ».
    Renvoie les titres ajoutés (pour les reconnaître à la prochaine mise à jour).
    """
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(src))
    n_pages = len(reader.pages)
    ours = [(title, p) for title, p in outline_titles(t) if 0 <= p < n_pages]
    try:
        foreign = _foreign_outline(reader, reader.outline, set(previous_titles))
    except Exception:
        foreign = []
    w = PdfWriter()
    w.append(reader, import_outline=False)

    def add(items, parent=None):
        for title, page, kids in items:
            node = w.add_outline_item(title, page, parent=parent)
            add(kids, node)

    add(foreign)
    parent = w.add_outline_item(OUTLINE_GROUP, ours[0][1]) if foreign and ours else None
    for title, page in ours:
        w.add_outline_item(title, page, parent=parent)
    meta = {k: v for k, v in (reader.metadata or {}).items() if isinstance(k, str) and isinstance(v, str)}
    keywords = sorted({*t.doc, *(s.tag for s in spans(t) if s.first <= n_pages)}, key=natural)
    if keywords:
        meta["/Keywords"] = ", ".join(keywords)
    else:
        meta.pop("/Keywords", None)
    w.add_metadata(meta)
    if ours or foreign:
        w.page_mode = "/UseOutlines"                 # panneau des signets ouvert à l'ouverture
    tmp = dst.with_name(dst.name + ".tags")
    with open(tmp, "wb") as f:
        w.write(f)
    tmp.replace(dst)
    return [title for title, _ in ours]


# ------------------------------------------------------------------ index HTML
@dataclass
class IndexDoc:
    name: str
    path: str            # chemin tablette lisible
    href: str            # lien vers le PDF (relatif ou file://)
    tags: DocTags


def _href(pdf: Path, base: Path) -> str:
    try:
        rel = pdf.resolve().relative_to(base.resolve())
        return "/".join(_q(p) for p in rel.parts)
    except ValueError:
        return pdf.resolve().as_uri()


def _q(part: str) -> str:
    from urllib.parse import quote
    return quote(part)


def build_index(docs: list[IndexDoc], title: str) -> str:
    """Page autonome : matière -> carnet -> étiquettes de page en plages, recherche et filtres."""
    subjects: dict[str, tuple[str, list[IndexDoc]]] = {}
    for d in docs:
        for s in d.tags.doc or ["Sans matière"]:
            subjects.setdefault(norm(s), (s, []))[1].append(d)
    all_tags: dict[str, str] = {}
    for d in docs:
        for s in spans(d.tags):
            all_tags.setdefault(norm(s.tag), s.tag)
    e = html.escape
    parts = []
    for _, (subject, items) in sorted(subjects.items(), key=lambda kv: (kv[0] == "sans matiere", natural(kv[1][0]))):
        parts.append(f'<section><h2>{e(subject)}</h2>')
        for d in sorted(items, key=lambda d: natural(d.path)):
            sp = spans(d.tags)
            links = "".join(
                f'<a class="tag" data-t="{e(norm(s.tag))}" href="{e(d.href)}#page={s.first}">'
                f'{e(s.tag)} <span>{e(s.label)}</span></a>' for s in sp)
            others = ", ".join(e(x) for x in d.tags.doc if norm(x) != norm(subject))
            search = norm(" ".join([d.path, *d.tags.doc, *(s.tag for s in sp)]))
            parts.append(f'<div class="doc" data-s="{e(search)}">'
                         f'<div class="name"><a href="{e(d.href)}">{e(d.name)}</a>'
                         f'<small>{e(d.path)}{" · " + others if others else ""}</small></div>'
                         f'<div class="tags">{links or "<em>aucune étiquette de page</em>"}</div></div>')
        parts.append("</section>")
    chips = "".join(f'<button data-t="{e(k)}">{e(v)}</button>'
                    for k, v in sorted(all_tags.items(), key=lambda kv: natural(kv[1])))
    n_spans = sum(len(spans(d.tags)) for d in docs)
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<style>
body{{margin:0;background:#F6F4EF;color:#161616;font:15px/1.45 "Segoe UI",system-ui,sans-serif}}
main{{max-width:980px;margin:0 auto;padding:32px 24px 60px}}
h1{{font:400 30px Georgia,serif;margin:0 0 4px}} h2{{font:400 21px Georgia,serif;margin:28px 0 10px}}
.muted{{color:#76736C}} input{{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;margin:18px 0 10px;
border:1px solid #E2DFD8;border-radius:8px;background:#fff}} input:focus{{outline:none;border-color:#161616}}
.chips button{{font:inherit;font-size:13px;margin:0 6px 6px 0;padding:4px 10px;border:1px solid #CFCBC3;
border-radius:14px;background:#fff;cursor:pointer}}
.chips button.on{{background:#161616;color:#fff;border-color:#161616}}
.doc{{background:#fff;border:1px solid #E2DFD8;border-radius:10px;padding:12px 16px;margin:8px 0}}
.name a{{color:#161616;font-weight:600;text-decoration:none}} .name small{{color:#76736C;margin-left:10px}}
.tags{{margin-top:8px}} .tag{{display:inline-block;margin:0 6px 6px 0;padding:3px 10px;border-radius:6px;
background:#F6F4EF;color:#161616;text-decoration:none;font-size:14px}} .tag span{{color:#76736C;font-size:12px}}
.tag:hover{{background:#161616;color:#fff}} .tag:hover span{{color:#ccc}} .tag.dim{{opacity:.25}}
.hide{{display:none}} em{{color:#76736C;font-size:13px}}
</style></head><body><main>
<h1>{e(title)}</h1>
<div class="muted">{len(docs)} document(s) · {n_spans} passage(s) étiqueté(s) · un clic ouvre le PDF à la bonne page
(navigateur conseillé : Edge, Chrome ou Firefox)</div>
<input id="q" placeholder="Rechercher : td7 exercice 6, rappels, analyse…" autofocus>
<div class="chips">{chips}</div>
{"".join(parts) or '<p class="muted">Aucune étiquette pour l’instant.</p>'}
</main><script>
const fold=s=>s.normalize("NFKD").replace(/[\\u0300-\\u036f]/g,"").toLowerCase();
const q=document.getElementById("q"),on=new Set();
function run(){{const words=fold(q.value).split(/\\s+/).filter(Boolean);
 document.querySelectorAll(".doc").forEach(d=>{{const s=d.dataset.s;
  const okText=words.every(w=>s.includes(w));
  const tags=[...d.querySelectorAll(".tag")];
  tags.forEach(t=>t.classList.toggle("dim",on.size>0&&!on.has(t.dataset.t)));
  const okChip=on.size===0||tags.some(t=>on.has(t.dataset.t));
  d.classList.toggle("hide",!(okText&&okChip));}});
 document.querySelectorAll("section").forEach(s=>s.classList.toggle("hide",!s.querySelector(".doc:not(.hide)")));}}
q.addEventListener("input",run);
document.querySelectorAll(".chips button").forEach(b=>b.addEventListener("click",()=>{{
 on.has(b.dataset.t)?on.delete(b.dataset.t):on.add(b.dataset.t);b.classList.toggle("on");run();}}));
</script></body></html>
"""


def write_index(path: Path, docs: list[IndexDoc], title: str) -> bool:
    """Écrit l'index s'il a changé. Renvoie True si le fichier a été (ré)écrit."""
    text = build_index(docs, title)
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True
