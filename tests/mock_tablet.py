"""Fausse tablette : imite l'interface web USB, y compris ses défauts possibles."""
from __future__ import annotations

import io
import json
import threading
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID

from rmscene import scene_items as si
from rmscene import simple_text_document, write_blocks
from rmscene.crdt_sequence import CrdtSequenceItem
from rmscene.scene_stream import (
    AuthorIdsBlock,
    MigrationInfoBlock,
    PageInfoBlock,
    SceneGlyphItemBlock,
    SceneGroupItemBlock,
    SceneLineItemBlock,
    SceneTreeBlock,
    TreeNodeBlock,
)
from rmscene.tagged_block_common import CrdtId, LwwValue


def annot_page(kind: str) -> bytes:
    """Page .rm d'annotation : "lines" (traits), "glyph" (surlignage), "erased" (traits effacés)."""
    def blocks():
        yield AuthorIdsBlock(author_uuids={1: UUID(int=1)})
        yield MigrationInfoBlock(migration_id=CrdtId(1, 1), is_device=True)
        yield PageInfoBlock(loads_count=1, merges_count=0, text_chars_count=0, text_lines_count=0)
        yield SceneTreeBlock(tree_id=CrdtId(0, 11), node_id=CrdtId(0, 0), is_update=True, parent_id=CrdtId(0, 1))
        yield TreeNodeBlock(si.Group(node_id=CrdtId(0, 1)))
        yield TreeNodeBlock(si.Group(node_id=CrdtId(0, 11), label=LwwValue(timestamp=CrdtId(0, 12), value="Layer 1")))
        yield SceneGroupItemBlock(parent_id=CrdtId(0, 1), item=CrdtSequenceItem(
            item_id=CrdtId(0, 13), left_id=CrdtId(0, 0), right_id=CrdtId(0, 0), deleted_length=0, value=CrdtId(0, 11)))
        if kind == "lines":
            pts = [si.Point(x=10.0 * k, y=20.0 + k, speed=1, direction=0, width=2, pressure=100) for k in range(6)]
            yield SceneLineItemBlock(parent_id=CrdtId(0, 11), item=CrdtSequenceItem(
                item_id=CrdtId(1, 20), left_id=CrdtId(0, 0), right_id=CrdtId(0, 0), deleted_length=0,
                value=si.Line(color=si.PenColor.BLACK, tool=si.Pen.BALLPOINT_2, points=pts,
                              thickness_scale=2.0, starting_length=0.0)))
        elif kind == "erased":
            yield SceneLineItemBlock(parent_id=CrdtId(0, 11), item=CrdtSequenceItem(
                item_id=CrdtId(1, 20), left_id=CrdtId(0, 0), right_id=CrdtId(0, 0), deleted_length=1, value=None))
        elif kind == "glyph":
            yield SceneGlyphItemBlock(parent_id=CrdtId(0, 11), item=CrdtSequenceItem(
                item_id=CrdtId(1, 20), left_id=CrdtId(0, 0), right_id=CrdtId(0, 0), deleted_length=0,
                value=si.GlyphRange(start=0, length=4, text="Lift", color=si.PenColor.YELLOW,
                                    rectangles=[si.Rectangle(x=1, y=2, w=30, h=8)])))
    b = io.BytesIO()
    write_blocks(b, blocks())
    return b.getvalue()


def make_pdf_rmdoc(doc_id: str, original: bytes, annot) -> bytes:
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr(f"{doc_id}.pdf", original)
        f.writestr(f"{doc_id}.content", json.dumps({"cPages": {"pages": [{"id": "p1"}]}, "fileType": "pdf"}))
        f.writestr(f"{doc_id}.metadata", "{}")
        if annot:
            f.writestr(f"{doc_id}/p1.rm", annot_page(annot))
    return z.getvalue()


def rm_page(text: str) -> bytes:
    b = io.BytesIO()
    write_blocks(b, simple_text_document(text, author_uuid=uuid.UUID(int=1)))  # déterministe
    return b.getvalue()


def make_rmdoc(doc_id: str, pages: list[tuple[str, str, str | None, bool]]) -> bytes:
    """pages = [(page_id, texte, idx, supprimée)] dans l'ordre de la LISTE (pas forcément l'ordre réel)."""
    z = io.BytesIO()
    cp = []
    with zipfile.ZipFile(z, "w") as f:  # horodatages internes variables, comme une vraie archive
        for pid, text, idx, deleted in pages:
            entry = {"id": pid}
            if idx is not None:
                entry["idx"] = {"timestamp": "1:2", "value": idx}
            if deleted:
                entry["deleted"] = {"timestamp": "1:3", "value": 1}
            cp.append(entry)
            f.writestr(f"{doc_id}/{pid}.rm", rm_page(text))
        f.writestr(f"{doc_id}.content", json.dumps({"cPages": {"pages": cp}, "fileType": "notebook"}))
        f.writestr(f"{doc_id}.metadata", "{}")
    return z.getvalue()


def real_pdf(n: int, title: str) -> bytes:
    """Vrai PDF de n pages (pour les signets d'étiquettes)."""
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(n):
        w.add_blank_page(200, 280)
    w.add_metadata({"/Title": title})
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def make_tagged_rmdoc(doc_id: str, n: int, doc_tags: list, page_tags: dict) -> bytes:
    """Carnet de n pages (p1..pn) avec étiquettes : page_tags = {n° de page 1..: [noms]}."""
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        cp = [{"id": f"p{k}", "idx": {"timestamp": "1:2", "value": f"b{k:03d}"}} for k in range(1, n + 1)]
        cp.insert(1, {"id": "gone", "idx": {"timestamp": "1:2", "value": "b001z"}, "deleted": {"value": 1}})
        pt = [{"name": nm, "pageId": f"p{k}", "timestamp": 1} for k, names in page_tags.items() for nm in names]
        f.writestr(f"{doc_id}.content", json.dumps({"cPages": {"pages": cp}, "fileType": "notebook",
                                                    "tags": [{"name": x, "timestamp": 1} for x in doc_tags],
                                                    "pageTags": pt}))
        f.writestr(f"{doc_id}.metadata", "{}")
        for k in range(1, n + 1):
            f.writestr(f"{doc_id}/p{k}.rm", rm_page(f"page {k}"))
    return z.getvalue()


class State:
    def __init__(self):
        self.items: dict[str, dict] = {}
        self.texts: dict[str, str] = {}
        self.fail: dict[str, str] = {}      # id -> "html" | "truncate"
        self.last_folder = ""
        self.uploads: list[tuple[str, str]] = []
        self.weak = False                    # ne renvoie ni date ni taille
        self.empty = False                   # renvoie une liste vide (bug simulé)
        self.static: dict[str, tuple[str, bytes]] = {}
        self.lock = threading.Lock()
        self.dead = False                    # câble arraché : plus aucune réponse
        self.die_after = None                # arracher le câble après N téléchargements
        self.served = 0
        self.on_die = None
        self.annot: dict[str, str | None] = {}
        self.tagged: dict[str, tuple[int, list, dict]] = {}   # id -> (pages, étiquettes carnet, de page)
        self.posts = 0                           # nombre total de requêtes d'écriture reçues   # pdf/epub importés : None, "lines", "glyph", "erased"

    def add(self, name, parent="", kind="notebook", folder=False, modified="2026-12-01T10:00:00Z"):
        i = str(uuid.uuid4())
        self.items[i] = {"Bookmarked": False, "ID": i, "VissibleName": name, "Parent": parent,
                         "Type": "CollectionType" if folder else "DocumentType",
                         "ModifiedClient": modified, "fileType": "" if folder else kind}
        self.texts[i] = f"Texte de {name}"
        return i


def serve(state: State, port: int):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/octet-stream", length=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body) if length is None else length))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if state.dead:
                self.close_connection = True
                return
            p = self.path
            if p in state.static:
                ctype, body = state.static[p]
                return self._send(200, body, ctype)
            if p.startswith("/documents/"):
                fid = p[len("/documents/"):]
                with state.lock:
                    state.last_folder = fid
                    items = [] if state.empty else [dict(v) for v in state.items.values() if v["Parent"] == fid]
                if state.weak:
                    for v in items:
                        v.pop("ModifiedClient", None)
                return self._send(200, json.dumps(items, ensure_ascii=False).encode("utf-8"), "text/plain")   # comme la vraie tablette : UTF-8 brut, sans charset
            if p.startswith("/download/"):
                _, _, did, kind = p.split("/")
                if did not in state.items or kind not in ("pdf", "rmdoc"):
                    return self._send(404, b"not found", "text/plain")
                mode = state.fail.get(did)
                if mode == "html":
                    return self._send(200, b"<html>Erreur de rendu</html>", "text/html")
                state.served += 1
                if state.die_after and state.served > state.die_after:
                    state.dead = True
                    self.close_connection = True
                    if state.on_die:
                        state.on_die()
                    return
                it = state.items[did]
                if did in state.tagged:
                    n, dt, pt = state.tagged[did]
                    body = (real_pdf(n, did + it["ModifiedClient"] + state.texts[did]) if kind == "pdf"
                            else make_tagged_rmdoc(did, n, dt, pt))
                elif kind == "pdf":
                    body = b"%PDF-1.4 " + did.encode() + b" " + it["ModifiedClient"].encode() + b" " + \
                           state.texts[did].encode()
                elif it["fileType"] in ("pdf", "epub"):
                    body = make_pdf_rmdoc(did, b"%PDF-1.4 original " + did.encode(), state.annot.get(did))
                else:
                    body = make_rmdoc(did, [("p1", state.texts[did], "ba", False)])
                if mode == "truncate":
                    self._send(200, body[: len(body) // 2], length=len(body))
                    self.close_connection = True
                    return
                return self._send(200, body)
            self._send(404, b"", "text/plain")

        def do_POST(self):
            state.posts += 1
            if state.dead:
                self.close_connection = True
                return
            if self.path == "/upload":
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n)
                name = raw.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
                with state.lock:
                    folder = state.last_folder
                    state.uploads.append((name, folder))
                    stem, _, ext = name.rpartition(".")
                    state.add(stem, folder, kind=ext)
                return self._send(200, b'{"status":"ok"}', "application/json")
            self._send(404, b"", "text/plain")

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
