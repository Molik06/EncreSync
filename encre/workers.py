"""Threads Qt : surveillance du câble, synchro, envois, conversion texte, articles web."""
from __future__ import annotations

import logging
import tempfile
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .config import Config
from .device import DeviceError, ReadOnlyTablet, Tablet
from .sync import INTERNAL, Manifest, Syncer, SyncReport
from .text import MyScript, MyScriptError, convert_document

log = logging.getLogger("encre")


def text_cache_dir(cfg: Config) -> Path:
    return Path(cfg.sync_dir) / INTERNAL / "textcache"


def cached_rmdoc(cfg: Config, info: dict) -> Path | None:
    rel = info.get("files", {}).get("rmdoc")
    return Path(cfg.sync_dir) / rel if rel else None


class DeviceWatcher(QThread):
    """Sonde TCP toutes les N secondes (aucune requête vers la tablette) ; émet au changement."""
    changed = Signal(bool)

    def __init__(self, tablet: Tablet, interval: float):
        super().__init__()
        self.tablet, self.interval, self._run = tablet, interval, True
        self.state: bool | None = None

    def run(self):
        while self._run:
            ok = self.tablet.is_connected()
            if ok != self.state:
                self.state = ok
                log.info("Tablette %s", "connectée" if ok else "déconnectée")
                self.changed.emit(ok)
            for _ in range(int(self.interval * 10)):
                if not self._run:
                    break
                self.msleep(100)

    def stop(self):
        self._run = False


class SyncWorker(QThread):
    log = Signal(str)
    progress = Signal(int, int, str, float, int)
    phase = Signal(str)
    done = Signal(object)  # SyncReport

    def __init__(self, cfg: Config, tablet: Tablet, force_tags: bool = False):
        super().__init__()
        self.force_tags = force_tags
        # copie profonde des matières : les modifier pendant une synchro est sans effet
        self.cfg = replace(cfg, mappings=[dict(m) for m in (cfg.mappings or [])])
        self.tablet, self._stop = tablet, False

    def stop(self):
        self._stop = True
        self.tablet.cancel.set()

    def _log(self, msg: str):
        log.info(msg)
        self.log.emit(msg)

    def run(self):
        self.tablet.cancel.clear()
        rep = SyncReport()
        try:
            self.phase.emit("Synchronisation")
            # Vue en lecture seule : la synchro ne PEUT PAS écrire sur la tablette.
            s = Syncer(self.cfg, ReadOnlyTablet(self.tablet), log=self._log, progress=self.progress.emit,
                       should_stop=lambda: self._stop, force_tags=self.force_tags)
            rep = s.run()
            if (self.cfg.text_enabled and self.cfg.text_auto_after_sync and rep.updated_docs
                    and not rep.aborted and not self._stop):
                self._convert(rep)
        except DeviceError as e:
            rep.errors.append(str(e))
            self._log(f"✗ {e}")
        except Exception as e:  # ne jamais planter l'interface
            log.exception("Erreur de synchro")
            rep.errors.append(repr(e))
            self._log(f"✗ Erreur inattendue : {e!r}")
        finally:
            self.tablet.cancel.clear()   # une annulation ne doit pas bloquer les opérations suivantes
        self.done.emit(rep)

    def _convert(self, rep: SyncReport):
        docs = Manifest(Path(self.cfg.sync_dir)).docs
        notebooks = [i for i in rep.updated_docs if docs.get(i, {}).get("type") == "notebook"]
        if not notebooks:
            return
        self.phase.emit("Conversion en texte")
        try:
            ms = MyScript(self.cfg.myscript_app_key, self.cfg.myscript_hmac_key, self.cfg.myscript_lang)
        except MyScriptError as e:
            self._log(f"Texte ignoré : {e}")
            return
        for n, doc_id in enumerate(notebooks, 1):
            if self._stop:
                break
            info = docs[doc_id]
            try:
                dest = convert_document(ReadOnlyTablet(self.tablet), doc_id, info, self.cfg.effective_text_dir,
                                        text_cache_dir(self.cfg), ms, cached_rmdoc(self.cfg, info),
                                        progress=lambda a, b, _n=n, _p=info["path"]:
                                        self.progress.emit(_n, len(notebooks), _p, a / max(b, 1), 0))
                self._log(f"✎ Texte : {dest.name}")
            except (MyScriptError, DeviceError, OSError) as e:
                rep.errors.append(f"{info['path']} (texte) : {e}")
                self._log(f"✗ Texte {info['path']} : {e}")
                if isinstance(e, MyScriptError) and ("Clés" in str(e) or "Quota" in str(e)):
                    break
        self._log(f"MyScript : {ms.calls} requête(s) utilisée(s) (pages inchangées non renvoyées).")


class UploadWorker(QThread):
    item = Signal(int, str, str)   # index, état court, détail
    progress = Signal(int, int)    # fichiers traités, total
    done = Signal(int, int, int)   # envoyés, doublons ignorés, total

    def __init__(self, tablet: Tablet, jobs: list[tuple[int, Path]], folder_id: str, allow_duplicate: bool):
        super().__init__()
        self.tablet, self.jobs, self.folder_id, self.allow_duplicate = tablet, jobs, folder_id, allow_duplicate

    def run(self):
        sent = dup = 0
        try:
            known = {e.id for e in self.tablet.folders()} if self.folder_id else None
        except DeviceError as e:
            for idx, _ in self.jobs:
                self.item.emit(idx, "error", str(e))
            self.done.emit(0, 0, len(self.jobs))
            return
        for n, (idx, f) in enumerate(self.jobs, 1):
            self.item.emit(idx, "sending", "Envoi…")
            try:
                res = self.tablet.upload(f, self.folder_id, self.allow_duplicate, known)
                if res == "duplicate":
                    dup += 1
                    self.item.emit(idx, "duplicate", "Déjà sur la tablette (ignoré)")
                else:
                    sent += 1
                    ok = self.tablet.verify_present(f.stem, self.folder_id)
                    msg = "Envoyé et vérifié ✓" if ok else "Envoyé ✓ (import en cours sur la tablette)"
                    self.item.emit(idx, "sent", msg)
                    log.info("Envoyé : %s", f.name)
            except Exception as e:
                self.item.emit(idx, "error", str(e))
                log.warning("Envoi échoué %s : %s", f, e)
            self.progress.emit(n, len(self.jobs))
        self.done.emit(sent, dup, len(self.jobs))


class ArticleWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, tablet: Tablet, url: str, folder_id: str, allow_duplicate: bool):
        super().__init__()
        self.tablet, self.url, self.folder_id, self.allow_duplicate = tablet, url, folder_id, allow_duplicate

    def run(self):
        from .webarticle import ArticleError, fetch_article, save_epub
        try:
            art = fetch_article(self.url)
            with tempfile.TemporaryDirectory() as td:
                epub = save_epub(art, Path(td))
                res = self.tablet.upload(epub, self.folder_id, self.allow_duplicate)
                if res == "duplicate":
                    self.done.emit(False, f"« {art.title} » est déjà sur la tablette.")
                    return
                self.tablet.verify_present(epub.stem, self.folder_id)
            self.done.emit(True, f"« {art.title} » envoyé ({len(art.images)} image(s)).")
        except (ArticleError, DeviceError) as e:
            self.done.emit(False, str(e))
        except Exception as e:
            log.exception("Article")
            self.done.emit(False, f"Échec : {e}")


class FoldersWorker(QThread):
    done = Signal(list)

    def __init__(self, tablet: Tablet):
        super().__init__()
        self.tablet = tablet

    def run(self):
        try:
            self.done.emit([(e.path, e.id) for e in self.tablet.folders()])
        except Exception:
            self.done.emit([])


class ConvertWorker(QThread):
    done = Signal(bool, str)
    progress = Signal(int, int)

    def __init__(self, cfg: Config, tablet: Tablet, doc_id: str, info: dict):
        super().__init__()
        self.cfg, self.tablet, self.doc_id, self.info = replace(cfg), tablet, doc_id, info

    def run(self):
        try:
            ms = MyScript(self.cfg.myscript_app_key, self.cfg.myscript_hmac_key, self.cfg.myscript_lang)
            dest = convert_document(ReadOnlyTablet(self.tablet), self.doc_id, self.info, self.cfg.effective_text_dir,
                                    text_cache_dir(self.cfg), ms, cached_rmdoc(self.cfg, self.info),
                                    progress=self.progress.emit)
            self.done.emit(True, str(dest))
        except Exception as e:
            self.done.emit(False, str(e))


class TestKeysWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, app_key: str, hmac_key: str, lang: str):
        super().__init__()
        self.args = (app_key, hmac_key, lang)

    def run(self):
        try:
            label = MyScript(*self.args).test()
            self.done.emit(True, f"Clés valides. Reconnu : « {label or '(vide)'} »")
        except Exception as e:
            self.done.emit(False, str(e))
