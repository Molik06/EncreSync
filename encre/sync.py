"""Synchronisation différentielle tablette -> PC.

Principe : un manifeste local mémorise, pour chaque document, son empreinte
(ModifiedClient fourni par la tablette) et le SHA-256 de chaque fichier.
Seuls les documents nouveaux ou modifiés sont téléchargés ; un document
simplement renommé/déplacé est déplacé en local, sans re-téléchargement.

Règles de sûreté (côté PC)
--------------------------
* Rien n'est jamais écrasé ni supprimé définitivement :
  - ancienne version d'une note mise à jour -> .encresync/historique/<date>/
  - fichier supprimé sur la tablette (option) -> .encresync/corbeille/<date>/
  - fichier étranger qui occupe la place d'une note -> .encresync/corbeille/<date>/
  Ces copies de sécurité sont purgées après `keep_days` jours (30 par défaut).
* Écritures atomiques (fichier .part puis renommage) : une coupure ne laisse
  jamais un PDF à moitié écrit.
* Garde-fou anti-suppression massive : si une grosse partie de la bibliothèque
  disparaît d'un coup (bug, liste vide…), rien n'est supprimé.
* Côté tablette : lecture seule (voir device.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .config import Config
from .device import Cancelled, DeviceError, Entry, Tablet

INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
INTERNAL = ".encresync"
STAMP_FMT = "%Y-%m-%d_%H%M%S"


def safe_name(name: str, maxlen: int = 100) -> str:
    """Nom de fichier valide sous Windows (caractères, noms réservés, longueur)."""
    n = INVALID.sub("_", name).strip().rstrip(". ")
    if not n:
        n = "Sans titre"
    if n.split(".")[0].strip().upper() in RESERVED:   # « CON », « con.txt »…
        n = "_" + n
    if len(n) > maxlen:
        n = n[:maxlen].rstrip(". ") or "Sans titre"
    return n


def safe_path(path: str) -> Path:
    parts = [safe_name(p) for p in path.split("/") if p.strip()]
    if not parts:
        parts = ["Sans titre"]
    if parts[0].lower() == INTERNAL:                    # ne jamais écrire dans notre dossier interne
        parts[0] = "_encresync"
    return Path(*parts)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


PDF_VOLATILE = re.compile(rb"/(?:CreationDate|ModDate)\s*\([^)]*\)|/ID\s*\[[^\]]*\]")


def content_hash(path: Path, kind: str) -> str:
    """Empreinte du CONTENU (ignore horodatages de l'archive et dates internes du PDF)."""
    h = hashlib.sha256()
    if kind == "rmdoc":
        try:
            with zipfile.ZipFile(path) as z:
                for name in sorted(z.namelist()):
                    h.update(name.encode())
                    h.update(hashlib.sha256(z.read(name)).digest())
            return h.hexdigest()
        except zipfile.BadZipFile:
            pass
    data = Path(path).read_bytes()
    if kind == "pdf":
        data = PDF_VOLATILE.sub(b"", data)
    h.update(data)
    return h.hexdigest()


def replace_retry(src: Path, dst: Path, tries: int = 8) -> None:
    """os.replace qui patiente si OneDrive/Drive/antivirus verrouille brièvement le fichier."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.25 * (i + 1))


def _key(rel: str | Path) -> str:
    return Path(rel).as_posix().lower()


IMPORT_TYPES = ("pdf", "epub")


@dataclass
class DocAction:
    e: Entry
    info: Optional[dict]
    targets: dict[str, Path]
    move: bool = False
    need: set = field(default_factory=set)
    sig_changed: bool = True
    mapping: Optional[dict] = None       # matière (dossier tablette associé à un dossier PC)
    sub: list = field(default_factory=list)
    drop: dict = field(default_factory=dict)   # fichiers centraux devenus inutiles -> corbeille


@dataclass
class Plan:
    actions: list[DocAction] = field(default_factory=list)
    removed: list[tuple[str, dict]] = field(default_factory=list)
    entries: int = 0

    @property
    def new(self):
        return [a for a in self.actions if a.info is None]

    @property
    def changed(self):
        return [a for a in self.actions if a.info is not None and a.sig_changed and a.need]

    @property
    def moved(self):
        return [a for a in self.actions if a.move]

    @property
    def to_download(self):
        return [a for a in self.actions if a.need]

    @property
    def unchanged(self):
        return [a for a in self.actions if a.info is not None and not a.need and not a.move]


@dataclass
class SyncReport:
    downloaded: int = 0
    to_subjects: int = 0
    moved: int = 0
    skipped: int = 0
    removed: int = 0
    versioned: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    updated_docs: list[str] = field(default_factory=list)  # ids dont le contenu a changé
    tags_updated: int = 0          # PDF dont seuls les signets d'étiquettes ont changé
    tags_source: str = ""          # ssh | archives | "" (désactivé)
    aborted: bool = False
    duration_s: float = 0.0


# Callbacks UI
Log = Callable[[str], None]
Progress = Callable[[int, int, str, float, int], None]  # (index, total, nom, fraction du doc, octets reçus)


class Manifest:
    def __init__(self, root: Path):
        self.file = root / INTERNAL / "manifest.json"
        self.docs: dict[str, dict] = {}
        self.recovered = False
        if self.file.exists():
            try:
                self.docs = json.loads(self.file.read_text(encoding="utf-8")).get("docs", {})
            except Exception:
                # Manifeste illisible : on le garde de côté et on repart proprement.
                bad = self.file.with_name(f"manifest.corrompu-{datetime.now():{STAMP_FMT}}.json")
                try:
                    self.file.replace(bad)
                except OSError:
                    pass
                self.docs = {}
                self.recovered = True

    def save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name("manifest.json.tmp")
        tmp.write_text(json.dumps({"version": 2, "docs": self.docs}, indent=1, ensure_ascii=False), encoding="utf-8")
        replace_retry(tmp, self.file)


class Syncer:
    def __init__(self, cfg: Config, tablet: Tablet, log: Log = print, progress: Optional[Progress] = None,
                 should_stop: Callable[[], bool] = lambda: False, force_tags: bool = False):
        self.cfg = replace(cfg)          # copie figée : changer les réglages pendant la synchro est sans effet
        self.force_tags = force_tags        # relire les étiquettes via les archives (sans SSH)
        self.live_tags: Optional[dict] = None   # id -> DocTags lus en direct (SSH)
        self.t = tablet
        self.log = log
        self.progress = progress or (lambda *a: None)
        self.should_stop = should_stop
        self.root = Path(self.cfg.sync_dir)
        self.internal = self.root / INTERNAL
        self.stamp = datetime.now().strftime(STAMP_FMT)
        self.tmp_dir = self.internal / "tmp"
        self.trash_dir = self.internal / "corbeille" / self.stamp
        self.history_dir = self.internal / "historique" / self.stamp
        self.owned: dict[str, str] = {}   # chemin (minuscule) -> id du document propriétaire
        self.claimed: dict[str, str] = {}  # noms réservés pendant cette synchro
        self.touched_dirs: set[Path] = set()
        self.versioned = 0
        self.maps = {m["tablet_id"]: m for m in (self.cfg.mappings or [])
                     if isinstance(m, dict) and m.get("tablet_id") and m.get("pc_dir")}
        self.missing_maps: set[str] = set()

    # ---------------------------------------------------------------- matières
    def _mapping_for(self, e: Entry) -> tuple[Optional[dict], list]:
        """Matière la plus profonde qui contient ce document + sous-dossiers intermédiaires."""
        parts = e.path.split("/")
        for depth in range(len(e.ancestors) - 1, -1, -1):
            m = self.maps.get(e.ancestors[depth])
            if m:
                return m, parts[depth + 1:-1]
        return None, []

    @staticmethod
    def _family(stem: str, name: str) -> bool:
        return stem == name or stem == f"{name}_paper" or bool(re.fullmatch(re.escape(name) + r"_paper \d+", stem))

    def _candidates(self, base: Path, name: str):
        yield base / f"{name}.pdf"
        yield base / f"{name}_paper.pdf"
        for n in range(2, 200):
            yield base / f"{name}_paper {n}.pdf"

    def _free_name(self, base: Path, name: str, doc_id: str) -> Path:
        """Premier nom libre : « nom.pdf », sinon « nom_paper.pdf », « nom_paper 2.pdf »…"""
        for cand in self._candidates(base, name):
            k = _key(cand)
            if self.claimed.get(k, doc_id) != doc_id:
                continue
            if not cand.exists() or self.owned.get(k) == doc_id:
                self.claimed[k] = doc_id
                return cand
        raise OSError(f"Aucun nom libre pour {name} dans {base}")

    def _mapped_pdf_path(self, e: Entry, m: dict, sub: list, info: Optional[dict]) -> Path:
        base = Path(m["pc_dir"]).joinpath(*[safe_name(x) for x in sub])
        name = safe_name(e.path.rsplit("/", 1)[-1])
        old = (info or {}).get("files", {}).get("pdf")
        if old:
            op = Path(old)
            if op.is_absolute() and _key(op.parent) == _key(base) and self._family(op.stem, name):
                self.claimed[_key(op)] = e.id
                return op                                  # nom déjà attribué : stable
        return self._free_name(base, name, e.id)

    # ---------------------------------------------------------------- utils
    def _targets(self, e: Entry, info: Optional[dict], m: Optional[dict], sub: list,
                 annotated: Optional[bool]) -> dict[str, Path]:
        rel = safe_path(e.path)
        out: dict[str, Path] = {}
        is_import = e.file_type in IMPORT_TYPES
        if self.cfg.export_rmdoc or (m is not None and is_import):
            # archive native : sauvegarde fidèle + permet de savoir si un cours a été annoté
            out["rmdoc"] = Path(INTERNAL) / "rmdoc" / rel.with_name(rel.name + ".rmdoc")
        if m is None:
            if self.cfg.export_pdf:
                out["pdf"] = rel.with_name(rel.name + ".pdf")
        else:
            old = (info or {}).get("files", {}).get("pdf", "")
            already = bool(old) and Path(old).is_absolute()
            if not is_import or annotated or already:
                out["pdf"] = self._mapped_pdf_path(e, m, sub, info)
        return out

    @staticmethod
    def _dedupe(docs: list[Entry]) -> None:
        """Deux documents au même chemin (Windows ignore la casse) -> suffixe id court."""
        count: dict[str, int] = {}
        for e in docs:
            k = _key(safe_path(e.path))
            count[k] = count.get(k, 0) + 1
        for e in docs:
            if count[_key(safe_path(e.path))] > 1:
                e.path = f"{e.path} ({e.id[:6]})"

    def _set_aside(self, abs_path: Path, base: Path, why: str) -> None:
        """Déplace un fichier dans la corbeille/l'historique (jamais de suppression)."""
        try:
            rel = abs_path.relative_to(self.root)
        except ValueError:
            rel = Path(abs_path.name)
        dst = base / rel
        n = 2
        while dst.exists():
            dst = dst.with_name(f"{dst.stem} ({n}){dst.suffix}")
            n += 1
        dst.parent.mkdir(parents=True, exist_ok=True)
        replace_retry(abs_path, dst)
        self.touched_dirs.add(abs_path.parent)
        if why:
            self.log(f"  ↳ {why} : {rel.as_posix()} → {dst.relative_to(self.root).as_posix()}")

    def _place(self, src: Path, rel: Path, doc_id: str, new_hash: str, old_hash: str = "",
               kind: str = "pdf") -> tuple[bool, Path]:
        """Met src à l'emplacement rel. Renvoie (fichier modifié ?, emplacement final).

        Dans un dossier de cours (chemin absolu) : un fichier qui n'est pas à nous n'est
        jamais déplacé ni écrasé, on prend un autre nom (« _paper »).
        """
        user_area = Path(rel).is_absolute()
        dst = self.root / rel
        if dst.exists():
            owner = self.owned.get(_key(rel))
            if owner == doc_id:
                cur = content_hash(dst, kind)
                if cur == new_hash:
                    src.unlink(missing_ok=True)            # contenu identique : on ne touche à rien
                    return False, Path(rel)
                if old_hash and cur != old_hash:
                    # Tu as modifié ce fichier sur le PC : ta version est gardée à côté.
                    keep = dst.with_name(f"{dst.stem} (modifié {datetime.now():%Y-%m-%d %H%M}){dst.suffix}")
                    n = 2
                    while keep.exists():
                        keep = dst.with_name(f"{dst.stem} (modifié {datetime.now():%Y-%m-%d %H%M}) {n}{dst.suffix}")
                        n += 1
                    replace_retry(dst, keep)
                    self.log(f"  ↳ Ta version modifiée est conservée : {keep.name}")
                else:
                    self._set_aside(dst, self.history_dir, "")   # version précédente conservée
                    self.versioned += 1
            elif user_area:
                base = dst.parent
                name = re.sub(r"_paper( \d+)?$", "", dst.stem)
                dst = self._free_name(base, name, doc_id)
                rel = dst
            else:
                if new_hash and content_hash(dst, kind) == new_hash:   # même contenu déjà présent : adopté
                    src.unlink(missing_ok=True)
                    self.owned[_key(rel)] = doc_id
                    return True, Path(rel)
                self._set_aside(dst, self.trash_dir, "Fichier existant mis de côté (jamais écrasé)")
        dst.parent.mkdir(parents=True, exist_ok=True)
        replace_retry(src, dst)
        self.owned[_key(rel)] = doc_id
        return True, Path(rel)

    def _rescue_tmp(self) -> None:
        """Les fichiers « .move » sont de vraies copies en transit : on les garde (corbeille)."""
        if self.tmp_dir.is_dir():
            for f in self.tmp_dir.iterdir():
                if f.is_file() and f.name.endswith(".move"):
                    try:
                        self._set_aside(f, self.trash_dir, "Copie récupérée d'une synchro interrompue")
                    except OSError:
                        pass
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _purge_old(self) -> None:
        limit = datetime.now() - timedelta(days=max(1, self.cfg.keep_days))
        for sub in ("corbeille", "historique"):
            base = self.internal / sub
            if not base.is_dir():
                continue
            for d in base.iterdir():
                try:
                    if d.is_dir() and datetime.strptime(d.name, STAMP_FMT) < limit:
                        shutil.rmtree(d, ignore_errors=True)
                except ValueError:
                    continue   # dossier qui n'est pas à nous : on n'y touche pas

    def _prune_empty_dirs(self) -> None:
        for d in sorted(self.touched_dirs, key=lambda p: len(p.parts), reverse=True):
            cur = d
            while cur != self.root and self.root in cur.parents:
                try:
                    cur.rmdir()          # échoue (sans dommage) si le dossier n'est pas vide
                except OSError:
                    break
                cur = cur.parent

    # ------------------------------------------------------------- étiquettes
    def _read_live_tags(self, rep: SyncReport) -> None:
        """Étiquettes de tous les documents en une lecture SSH (la date de modification ne les reflète pas)."""
        from .tags import read_all_ssh
        try:
            self.live_tags = read_all_ssh(self.t.host)
            rep.tags_source = "ssh"
            self.log(f"Étiquettes lues en direct ({len(self.live_tags)} documents).")
        except Exception as ex:
            self.live_tags = None
            rep.tags_source = "archives"
            self.log(f"Étiquettes : lues dans les archives ({ex}). « Relire les étiquettes » les rafraîchit.")

    def _tags_for(self, doc_id: str, info: Optional[dict]):
        from .tags import DocTags
        if self.live_tags is not None and doc_id in self.live_tags:
            return self.live_tags[doc_id]
        return DocTags.from_json((info or {}).get("tags")) if (info or {}).get("tags") else None

    def _bookmark(self, pdf: Path, t, previous: list, name: str) -> tuple[list, str]:
        """Ajoute les signets d'étiquettes à pdf (sur place). Renvoie (titres ajoutés, signature appliquée)."""
        from .tags import DocTags, apply_to_pdf
        t = t or DocTags()
        if t.empty() and not previous:
            return [], t.signature()
        try:
            titles = apply_to_pdf(pdf, pdf, t, previous)
            return titles, t.signature()
        except Exception as ex:
            self.log(f"  ⚠ Signets impossibles pour {name} : {ex}")
            return previous, ""

    def _refresh_tags(self, plan: Plan, manifest: Manifest, rep: SyncReport) -> None:
        """Étiquettes modifiées sans que le document change : met à jour les signets du PDF déjà sur le PC."""
        for a in plan.actions:
            d = manifest.docs.get(a.e.id)
            if not d:
                continue
            t = self._tags_for(a.e.id, d)
            if t is None:
                continue
            d["tags"] = t.to_json()
            rel = d.get("files", {}).get("pdf")
            if not rel or d.get("pdf_tags") == t.signature():
                continue
            f = self.root / rel
            if not f.exists():
                continue
            if d.get("hashes", {}).get("pdf") and content_hash(f, "pdf") != d["hashes"]["pdf"]:
                self.log(f"  ⚠ {a.e.path} : PDF modifié sur le PC, signets non mis à jour (ta version est gardée).")
                d["pdf_tags"] = t.signature()
                continue
            tmp = self.tmp_dir / f"{a.e.id}.tags.pdf"
            shutil.copyfile(f, tmp)
            titles, sig = self._bookmark(tmp, t, d.get("outline", []), a.e.path)
            if not sig:
                tmp.unlink(missing_ok=True)
                continue
            replace_retry(tmp, f)
            d["outline"], d["pdf_tags"] = titles, sig
            d.setdefault("hashes", {})["pdf"] = content_hash(f, "pdf")
            rep.tags_updated += 1
            self.log(f"🏷 Signets mis à jour : {a.e.path}")
        manifest.save()

    def _write_indexes(self, manifest: Manifest) -> None:
        """Étiquettes.html dans le dossier synchronisé, et dans chaque dossier de matière."""
        from .tags import INDEX_NAME, DocTags, IndexDoc, _href, write_index
        tagged = []
        for d in manifest.docs.values():
            t = DocTags.from_json(d.get("tags"))
            pdf = d.get("files", {}).get("pdf")
            if t.empty() or not pdf:
                continue
            tagged.append((d, t, self.root / pdf))

        def docs_for(base: Path, keep) -> list:
            return [IndexDoc(d.get("name", ""), d.get("path", ""), _href(p, base), t)
                    for d, t, p in tagged if keep(d)]

        main = self.root / INDEX_NAME
        if (tagged or main.exists()) and write_index(main, docs_for(self.root, lambda d: True),
                                                     "Étiquettes de la tablette"):
            self.log(f"🏷 Index des étiquettes : {main}")
        for m in self.maps.values():
            base = Path(m["pc_dir"])
            if not base.is_dir():
                continue
            name = m.get("tablet_path") or ""
            docs = docs_for(base, lambda d, n=name: d.get("subject") == n)
            if docs or (base / INDEX_NAME).exists():
                write_index(base / INDEX_NAME, docs, f"Étiquettes · {name.rsplit('/', 1)[-1] or base.name}")

    # ----------------------------------------------------------------- plan
    def plan(self, manifest: Manifest) -> Plan:
        from .text import rmdoc_annotated

        self.log("Lecture de l'arborescence de la tablette…")
        entries = list(self.t.walk())
        docs = [e for e in entries if not e.is_folder]
        self._dedupe(docs)
        p = Plan(entries=len(entries))
        for e in docs:
            info = manifest.docs.get(e.id)
            m, sub = self._mapping_for(e)
            if m is not None and not Path(m["pc_dir"]).is_dir():
                self.missing_maps.add(m.get("tablet_path") or m["tablet_id"])
                continue                     # dossier PC inaccessible : on attend qu'il revienne
            ann = (info or {}).get("annotated")
            if m is not None and e.file_type in IMPORT_TYPES and info and ann is None:
                rp = info.get("files", {}).get("rmdoc")
                if rp and (self.root / rp).exists():
                    ann = rmdoc_annotated(self.root / rp)
                    info["annotated"] = ann
            a = DocAction(e=e, info=info, targets=self._targets(e, info, m, sub, ann), mapping=m, sub=sub)
            if info is None:
                a.need = set(a.targets)
            else:
                files = info.get("files", {})
                a.sig_changed = (info.get("signature") != e.signature) or not e.strong
                for k, tgt in a.targets.items():
                    old = files.get(k)
                    if old and _key(old) != _key(tgt):
                        if Path(old).is_absolute():
                            a.need.add(k)    # ancien fichier dans un dossier de cours : laissé en place
                        else:
                            a.move = True
                    if a.sig_changed or k not in files or not (self.root / files[k]).exists():
                        a.need.add(k)
                if self.force_tags and "rmdoc" in a.targets:
                    a.need.add("rmdoc")      # « Relire les étiquettes » : archive fraîche
                if m is not None:
                    old_pdf = files.get("pdf")
                    if "pdf" not in a.targets and old_pdf and not Path(old_pdf).is_absolute():
                        a.drop["pdf"] = old_pdf   # copie centrale d'un cours non annoté : plus utile
            p.actions.append(a)
        ids = {e.id for e in docs}
        p.removed = [(i, info) for i, info in manifest.docs.items() if i not in ids]
        return p

    # ------------------------------------------------------------------ run
    def run(self) -> SyncReport:
        from .text import rmdoc_annotated

        t0 = time.time()
        rep = SyncReport()
        self.root.mkdir(parents=True, exist_ok=True)
        self._rescue_tmp()                                    # restes d'une synchro interrompue
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self._purge_old()
        manifest = Manifest(self.root)
        if manifest.recovered:
            rep.warnings.append("Manifeste illisible : mis de côté, vérification complète effectuée.")
            self.log("⚠ Manifeste illisible : mis de côté, tout sera revérifié.")
        self.owned = {_key(rel): i for i, info in manifest.docs.items() for rel in info.get("files", {}).values()}

        plan = self.plan(manifest)
        if plan.entries == 0 and manifest.docs:
            raise DeviceError("La tablette renvoie une liste vide : synchro annulée par sécurité.")
        for name in sorted(self.missing_maps):
            msg = f"Dossier PC introuvable pour « {name} » : ses documents attendent qu'il soit de nouveau accessible."
            rep.warnings.append(msg)
            self.log("⚠ " + msg)
        if self.cfg.tags_enabled:
            self._read_live_tags(rep)
        rep.skipped = len(plan.unchanged)
        self.log(f"{len(plan.new)} nouveau(x), {len(plan.changed)} modifié(s), "
                 f"{len(plan.moved)} déplacé(s), {len(plan.unchanged)} déjà à jour.")

        # 1) documents disparus de la tablette (jamais rien retiré des dossiers de cours)
        if plan.removed:
            massive = len(plan.removed) > max(5, len(manifest.docs) // 2)
            if self.cfg.delete_removed and massive:
                msg = (f"{len(plan.removed)} documents ont disparu d'un coup de la tablette : "
                       "par sécurité, rien n'a été retiré du PC.")
                rep.warnings.append(msg)
                self.log("⚠ " + msg)
            for doc_id, info in plan.removed:
                central = [r for r in info.get("files", {}).values() if not Path(r).is_absolute()]
                if self.cfg.delete_removed and not massive and central:
                    for rel in central:
                        f = self.root / rel
                        if f.exists():
                            self._set_aside(f, self.trash_dir, "")
                    rep.removed += 1
                    self.log(f"🗑 Retiré (copie gardée {self.cfg.keep_days} j dans la corbeille) : {info.get('path')}")
                for rel in info.get("files", {}).values():
                    self.owned.pop(_key(rel), None)
                manifest.docs.pop(doc_id, None)
            manifest.save()

        # 1b) copies centrales devenues inutiles (cours non annoté d'une matière)
        for a in plan.actions:
            for k, old in a.drop.items():
                f = self.root / old
                if f.exists():
                    self._set_aside(f, self.trash_dir, "Cours non annoté (matière) : copie centrale retirée")
                self.owned.pop(_key(old), None)
                if a.info is not None:
                    a.info.get("files", {}).pop(k, None)
                    a.info.get("hashes", {}).pop(k, None)
                    manifest.docs[a.e.id] = a.info

        # 2) déplacements / renommages, en deux temps (gère les échanges de noms)
        staged: list[tuple[DocAction, dict[str, Path]]] = []
        for a in plan.moved:
            moved_out: dict[str, Path] = {}
            origins: dict[str, Path] = {}
            files0 = a.info.get("files", {})
            try:
                for k, old in files0.items():
                    src = self.root / old
                    if (k in a.targets and not Path(old).is_absolute() and _key(old) != _key(a.targets[k])
                            and src.exists()):
                        tmp = self.tmp_dir / f"{a.e.id}.{k}.move"
                        replace_retry(src, tmp)
                        moved_out[k], origins[k] = tmp, src
                staged.append((a, moved_out))
                for k in moved_out:
                    self.touched_dirs.add((self.root / files0[k]).parent)
                    self.owned.pop(_key(files0[k]), None)
            except OSError as ex:
                for k, tmp in moved_out.items():          # retour arrière : rien ne se perd
                    try:
                        replace_retry(tmp, origins[k])
                    except OSError:
                        pass
                rep.errors.append(f"{a.e.path} (déplacement) : {ex}")
                a.move = False
        for a, moved_out in staged:
            files = dict(a.info.get("files", {}))
            try:
                for k, tmp in moved_out.items():
                    _, final = self._place(tmp, a.targets[k], a.e.id, a.info.get("hashes", {}).get(k, ""), kind=k)
                    files[k] = final.as_posix()
                    a.targets[k] = final
                manifest.docs[a.e.id] = {**a.info, "path": a.e.path, "name": a.e.name,
                                         "files": {k: v for k, v in files.items() if k in a.targets}}
                rep.moved += 1
                self.log(f"↪ Déplacé : {a.e.path}")
            except OSError as ex:
                rep.errors.append(f"{a.e.path} (déplacement) : {ex}")
                a.need = set(a.targets)
            for k in a.targets:   # fichier absent après déplacement -> à retélécharger
                if k not in moved_out and k not in a.need:
                    cur = manifest.docs.get(a.e.id, {}).get("files", {}).get(k)
                    if not cur or not (self.root / cur).exists():
                        a.need.add(k)
        if staged:
            manifest.save()

        # 3) téléchargements (seulement ce qui a changé ou manque)
        todo = plan.to_download
        total = len(todo)
        for i, a in enumerate(todo, 1):
            if self.should_stop():
                self.log("Synchro interrompue.")
                rep.aborted = True
                break
            e = a.e
            info = manifest.docs.get(e.id, a.info or {})
            files = dict(info.get("files", {}))
            hashes = dict(info.get("hashes", {}))
            annotated = info.get("annotated")
            doc_tags = self._tags_for(e.id, info)
            outline = list(info.get("outline", []))
            pdf_tags = info.get("pdf_tags", "")
            content_changed = info == {} or (a.sig_changed and e.strong)
            ok = True
            queue = [k for k in ("rmdoc", "pdf") if k in a.need]
            step = 0
            while queue:
                k = queue.pop(0)
                n_steps = step + 1 + len(queue)
                tmp = self.tmp_dir / f"{e.id}.{k}"

                def cb(done: int, tot: int, _i=i, _s=step, _n=n_steps, _p=e.path):
                    frac = (_s + (done / tot if tot else 0.0)) / _n
                    self.progress(_i, total, _p, frac, done)

                self.progress(i, total, e.path, step / n_steps, 0)
                step += 1
                try:
                    (self.t.download_pdf if k == "pdf" else self.t.download_rmdoc)(e.id, tmp, cb)
                    if k == "pdf" and self.cfg.tags_enabled:
                        outline, pdf_tags = self._bookmark(tmp, doc_tags, [], e.path)
                    h = content_hash(tmp, k)
                    old_file = files.get(k)
                    changed, final = self._place(tmp, a.targets[k], e.id, h, hashes.get(k, ""), kind=k)
                    if changed and hashes.get(k) != h:
                        content_changed = True
                    if old_file and _key(old_file) != _key(final):
                        self.owned.pop(_key(old_file), None)   # ancien fichier laissé en place, non suivi
                    files[k] = final.as_posix()
                    hashes[k] = h
                    if k == "pdf" and Path(final).is_absolute() and changed:
                        rep.to_subjects += 1
                        self.log(f"  → {a.mapping.get('tablet_path', '')} : {Path(final).name}")
                    if k == "rmdoc":
                        annotated = rmdoc_annotated(self.root / final)
                        if self.live_tags is None or e.id not in self.live_tags:
                            from .tags import from_rmdoc
                            got = from_rmdoc(self.root / final)
                            if got is not None:
                                doc_tags = got
                        if a.mapping is not None and e.file_type in IMPORT_TYPES:
                            already = bool(files.get("pdf")) and Path(files["pdf"]).is_absolute()
                            if annotated and "pdf" not in a.targets:
                                a.targets["pdf"] = self._mapped_pdf_path(e, a.mapping, a.sub, info)
                                queue.append("pdf")
                            elif not annotated and not already and "pdf" in queue:
                                queue.remove("pdf")
                                a.targets.pop("pdf", None)
                except Cancelled:
                    rep.aborted = True
                    ok = False
                    break
                except (DeviceError, OSError) as ex:
                    ok = False
                    rep.errors.append(f"{e.path} : {ex}")
                    self.log(f"✗ {e.path} : {ex}")
                    if isinstance(ex, DeviceError) and not self.t.is_connected():
                        rep.aborted = True
                        self.log("Tablette débranchée : synchro interrompue (elle reprendra au prochain branchement).")
                    break
            entry = {
                "signature": e.signature if ok else info.get("signature", ""),
                "path": e.path, "name": e.name, "type": e.file_type, "modified": e.modified,
                "files": {k: v for k, v in files.items() if k in a.targets},
                "hashes": {k: v for k, v in hashes.items() if k in a.targets},
                "annotated": annotated,
                "tags": doc_tags.to_json() if doc_tags is not None else info.get("tags"),
                "outline": outline if "pdf" in files else [],
                "pdf_tags": pdf_tags if "pdf" in files else "",
                "subject": (a.mapping or {}).get("tablet_path", ""),
                "synced_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            }
            if ok or files:
                manifest.docs[e.id] = entry
                manifest.save()          # après chaque doc : une coupure ne perd rien
            if ok:
                rep.downloaded += 1
                if content_changed:
                    rep.updated_docs.append(e.id)
                self.log(f"✓ {e.path}")
            self.progress(i, total, e.path, 1.0, 0)
            if rep.aborted:
                break

        # 4) noms et chemins à jour pour tout le monde (bibliothèque, texte)
        dirty = False
        for a in plan.actions:
            d = manifest.docs.get(a.e.id)
            if d and (d.get("path") != a.e.path or d.get("name") != a.e.name):
                d["path"], d["name"] = a.e.path, a.e.name
                dirty = True
        if dirty:
            manifest.save()

        if self.cfg.tags_enabled and not rep.aborted:
            try:
                self._refresh_tags(plan, manifest, rep)
                self._write_indexes(manifest)
            except Exception as ex:                       # les étiquettes ne doivent jamais casser une synchro
                rep.warnings.append(f"Étiquettes : {ex}")
                self.log(f"⚠ Étiquettes : {ex}")

        self._rescue_tmp()
        self._prune_empty_dirs()
        rep.versioned = self.versioned
        rep.duration_s = time.time() - t0
        return rep
