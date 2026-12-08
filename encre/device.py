"""Client de l'interface web USB de la tablette (http://10.11.99.1).

Aucun compte, aucun Wi-Fi, aucun mode développeur : uniquement le câble USB-C
et l'option « Paramètres > Stockage > Interface web USB » activée.

Garanties côté tablette
-----------------------
* Lecture seule pour tout, sauf l'envoi de nouveaux PDF/EPUB (POST /upload).
* Jamais de suppression, jamais d'écrasement : un envoi crée toujours un
  nouveau document, exactement comme la page web officielle.
* Une seule requête à la fois (verrou global) : l'envoi cible « le dernier
  dossier listé » côté tablette, donc aucune autre requête ne doit pouvoir
  s'intercaler entre le choix du dossier et l'envoi.
* Fichiers validés avant envoi (vrai PDF, vrai EPUB) pour ne jamais pousser
  un fichier corrompu sur la tablette.
"""
from __future__ import annotations

import hashlib
import json
import socket
import threading
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import requests

ProgressCb = Callable[[int, int], None]  # (octets reçus, total ou 0)

MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 Go : au-delà, refus (sécurité)


class DeviceError(RuntimeError):
    pass


class Cancelled(DeviceError):
    pass


def _first(d: dict, *keys, default=""):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


@dataclass
class Entry:
    id: str
    name: str
    is_folder: bool
    parent: str
    modified: str          # ModifiedClient (ISO) si fourni
    file_type: str         # pdf / epub / notebook / ""
    size: int
    page_count: int
    path: str = ""         # chemin lisible "Dossier/Sous-dossier/Nom"
    ancestors: list = field(default_factory=list)   # ids des dossiers parents, de la racine vers le bas

    @property
    def signature(self) -> str:
        """Empreinte de version : change dès que le document est modifié."""
        return f"{self.modified}|{self.size}|{self.page_count}"

    @property
    def strong(self) -> bool:
        """False si la tablette ne donne ni date ni taille : vérif par contenu."""
        return bool(self.modified) or self.size > 0

    @classmethod
    def from_json(cls, d: dict) -> Entry:
        def _int(v) -> int:
            try:
                return int(v)
            except (TypeError, ValueError):
                return 0

        # Noms de champs observés sur l'interface USB (+ variantes en minuscules
        # par prudence si une future version de l'OS les renomme).
        typ = _first(d, "Type", "type")
        return cls(
            id=str(_first(d, "ID", "id")),
            name=str(_first(d, "VissibleName", "VisibleName", "visibleName", default="Sans titre")).strip()
            or "Sans titre",
            is_folder=typ == "CollectionType",
            parent=str(_first(d, "Parent", "parent")),
            modified=str(_first(d, "ModifiedClient", "modifiedClient", "lastModified")),
            file_type=str(_first(d, "fileType", "FileType")),
            size=_int(_first(d, "sizeInBytes", "SizeInBytes", default=0)),
            page_count=_int(_first(d, "pageCount", "PageCount", default=0)),
        )


# ---------------------------------------------------------------- validation
def validate_local_file(file: Path) -> str:
    """Vérifie qu'un fichier est un vrai PDF/EPUB lisible. Renvoie le type MIME."""
    file = Path(file)
    if not file.is_file():
        raise DeviceError(f"Fichier introuvable : {file}")
    size = file.stat().st_size
    if size == 0:
        raise DeviceError(f"{file.name} est vide.")
    if size > MAX_UPLOAD_BYTES:
        raise DeviceError(f"{file.name} dépasse 1 Go.")
    ext = file.suffix.lower()
    if ext == ".pdf":
        with open(file, "rb") as f:
            head = f.read(1024)
        if b"%PDF-" not in head:
            raise DeviceError(f"{file.name} n'est pas un PDF valide (en-tête absent).")
        return "application/pdf"
    if ext == ".epub":
        try:
            with zipfile.ZipFile(file) as z:
                if z.testzip() is not None:
                    raise DeviceError(f"{file.name} : archive EPUB endommagée.")
                names = z.namelist()
                if "mimetype" not in names or z.read("mimetype").strip() != b"application/epub+zip":
                    raise DeviceError(f"{file.name} n'est pas un EPUB valide (mimetype).")
                if "META-INF/container.xml" not in names:
                    raise DeviceError(f"{file.name} n'est pas un EPUB valide (container.xml).")
        except zipfile.BadZipFile as e:
            raise DeviceError(f"{file.name} n'est pas un EPUB valide (pas une archive).") from e
        return "application/epub+zip"
    raise DeviceError(f"Format non supporté par la tablette : {ext} (PDF ou EPUB uniquement)")


def _is_pdf(path: Path) -> bool:
    with open(path, "rb") as f:
        return b"%PDF-" in f.read(1024)


def _is_zip(path: Path) -> bool:
    return zipfile.is_zipfile(path)


# --------------------------------------------------------------------- client
class Tablet:
    def __init__(self, host: str = "10.11.99.1", timeout: float = 15.0):
        self.host = host
        h, _, p = host.partition(":")
        self._probe = (h, int(p) if p else 80)
        self.base = f"http://{host}"
        self.timeout = timeout
        self.s = requests.Session()
        # Ne jamais passer par un proxy système (école, VPN…) pour parler à la tablette.
        self.s.trust_env = False
        self.s.headers.update({"Referer": self.base + "/", "Origin": self.base,
                               "Accept": "application/json, */*",
                               "User-Agent": "EncreSync"})
        # UNE requête à la fois, toutes origines confondues (synchro, envoi, dossiers…).
        self._io = threading.RLock()
        self.cancel = threading.Event()

    # ------------------------------------------------------------------ état
    def is_connected(self, timeout: float = 1.5) -> bool:
        """Sonde TCP : ne touche pas à l'état de la tablette (aucune requête HTTP)."""
        try:
            with socket.create_connection(self._probe, timeout=timeout):
                return True
        except OSError:
            return False

    # -------------------------------------------------------------- listing
    def list_folder(self, folder_id: str = "") -> list[Entry]:
        url = f"{self.base}/documents/{folder_id}" if folder_id else f"{self.base}/documents/"
        with self._io:
            try:
                r = self.s.get(url, timeout=self.timeout)
                r.raise_for_status()
                # La tablette envoie de l'UTF-8 sans préciser le charset : requests supposerait du latin-1
                # (« Ã© » au lieu de « é »). On décode donc nous-mêmes.
                data = json.loads(r.content.decode("utf-8-sig"))
            except (requests.RequestException, ValueError) as e:
                raise DeviceError(f"Lecture du dossier impossible ({url}) : {e}") from e
        if not isinstance(data, list):
            raise DeviceError(f"Réponse inattendue de la tablette pour {url}")
        return [Entry.from_json(d) for d in data if isinstance(d, dict) and _first(d, "ID", "id")]

    def walk(self, folder_id: str = "", prefix: str = "", _seen: Optional[set] = None,
             _anc: Optional[list] = None) -> Iterator[Entry]:
        """Parcours récursif. Remplit Entry.path (un « / » dans un nom ne crée pas de dossier)."""
        seen = _seen if _seen is not None else set()
        anc = _anc or []
        for e in self.list_folder(folder_id):
            if e.id in seen:          # garde-fou anti-boucle
                continue
            seen.add(e.id)
            clean = e.name.replace("/", "_").replace("\\", "_")
            e.path = f"{prefix}/{clean}" if prefix else clean
            e.ancestors = list(anc)
            yield e
            if e.is_folder:
                yield from self.walk(e.id, e.path, seen, anc + [e.id])

    def folders(self) -> list[Entry]:
        return [e for e in self.walk() if e.is_folder]

    # ------------------------------------------------------------ download
    def _stream(self, url: str, dest: Path, progress: Optional[ProgressCb],
                validator: Callable[[Path], bool]) -> str:
        """Télécharge vers dest de façon atomique. Renvoie le SHA-256.

        dest n'est remplacé que si le téléchargement est complet ET valide :
        un câble arraché ou une page d'erreur ne peut jamais écraser une bonne copie.
        """
        tmp = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        try:
            # Le rendu PDF d'un gros carnet peut prendre du temps côté tablette.
            with self._io, self.s.get(url, stream=True, timeout=(5, 300)) as r:
                if r.status_code == 404:
                    raise FileNotFoundError(url)
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if self.cancel.is_set():
                            raise Cancelled("Annulé")
                        if chunk:
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
            if total and done != total:
                raise DeviceError(f"Transfert incomplet ({done}/{total} octets)")
            if done == 0 or not validator(tmp):
                raise DeviceError("Fichier reçu invalide (rendu échoué côté tablette ?)")
            tmp.replace(dest)
            return h.hexdigest()
        except requests.RequestException as e:
            raise DeviceError(f"Transfert interrompu : {e}") from e
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    def download_pdf(self, doc_id: str, dest: Path, progress: Optional[ProgressCb] = None) -> str:
        # /pdf (récent) puis /placeholder (ancien firmware)
        for suffix in ("pdf", "placeholder"):
            try:
                return self._stream(f"{self.base}/download/{doc_id}/{suffix}", dest, progress, _is_pdf)
            except FileNotFoundError:
                continue
        raise DeviceError("Export PDF introuvable sur cette version de l'OS")

    def download_rmdoc(self, doc_id: str, dest: Path, progress: Optional[ProgressCb] = None) -> str:
        try:
            return self._stream(f"{self.base}/download/{doc_id}/rmdoc", dest, progress, _is_zip)
        except FileNotFoundError as e:
            raise DeviceError("Export .rmdoc indisponible sur cette version de l'OS") from e

    # -------------------------------------------------------------- upload
    def upload(self, file: Path, folder_id: str = "", allow_duplicate: bool = False,
               known_folders: Optional[set] = None) -> str:
        """Envoie un PDF/EPUB dans un dossier. Renvoie 'sent' ou 'duplicate'.

        Le choix du dossier, la vérification et l'envoi se font sous le même
        verrou : aucune autre requête ne peut changer le dossier cible entre-temps.
        known_folders : ids des dossiers existants (évite un parcours complet par fichier).
        """
        file = Path(file)
        mime = validate_local_file(file)
        stem = file.stem.strip().lower()
        with self._io:
            if folder_id:
                ids = known_folders if known_folders is not None else {e.id for e in self.folders()}
                if folder_id not in ids:
                    raise DeviceError("Le dossier de destination n'existe plus sur la tablette. Actualise la liste.")
            existing = self.list_folder(folder_id)  # positionne aussi le dossier cible
            if not allow_duplicate and any((not e.is_folder) and e.name.strip().lower() == stem for e in existing):
                return "duplicate"
            try:
                with open(file, "rb") as f:
                    r = self.s.post(f"{self.base}/upload",
                                    files={"file": (file.name, f, mime)},
                                    timeout=(5, 900))
                r.raise_for_status()
            except requests.RequestException as e:
                raise DeviceError(f"Envoi de {file.name} échoué : {e}") from e
        return "sent"

    def verify_present(self, name_stem: str, folder_id: str = "", attempts: int = 5) -> bool:
        """Vérifie que le document envoyé apparaît bien dans le bon dossier."""
        import time
        target = name_stem.strip().lower()
        for _ in range(attempts):
            try:
                if any(e.name.strip().lower() == target for e in self.list_folder(folder_id)):
                    return True
            except DeviceError:
                pass
            time.sleep(1.0)
        return False


class ReadOnlyTablet:
    """Vue en lecture seule de la tablette, donnée à la synchro et à la conversion texte.

    Seules les lectures passent ; toute tentative d'écriture (upload…) lève une erreur.
    Seule la page « Ajouter », sur action explicite de ta part, utilise la vraie tablette.
    """
    _ALLOWED = frozenset({"is_connected", "list_folder", "walk", "folders", "download_pdf",
                          "download_rmdoc", "cancel", "host", "base"})

    def __init__(self, tablet: Tablet):
        object.__setattr__(self, "_t", tablet)

    def __getattr__(self, name):
        if name not in self._ALLOWED:
            raise AttributeError(f"Écriture interdite sur la tablette pendant la synchro ({name})")
        return getattr(self._t, name)

    def __setattr__(self, name, value):
        raise AttributeError("Vue en lecture seule")
