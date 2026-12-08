"""Article web -> EPUB propre, prêt pour la tablette (remplace « Read on reMarkable »).

* Extraction du contenu principal (readability), sans pubs ni menus.
* HTML nettoyé par liste blanche (aucun script, aucun style externe).
* Images téléchargées, redimensionnées et converties en JPEG/PNG.
* EPUB 3 (+ table NCX pour compatibilité), vérifié avant l'envoi.
"""
from __future__ import annotations

import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from lxml import etree
from lxml import html as lh

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
MAX_HTML = 8 * 1024 * 1024
MAX_IMG = 6 * 1024 * 1024
MAX_IMGS = 40
MAX_IMG_TOTAL = 40 * 1024 * 1024
MAX_IMG_WIDTH = 1400

ALLOWED = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "code",
           "em", "strong", "b", "i", "u", "a", "img", "figure", "figcaption", "table", "thead",
           "tbody", "tr", "td", "th", "br", "hr", "sup", "sub", "span", "div", "section", "article"}
DROP_ALL = {"script", "style", "iframe", "form", "input", "button", "svg", "noscript", "object",
            "embed", "video", "audio", "canvas", "select", "textarea", "nav", "aside", "footer", "header"}
XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")

CSS = """body{font-family:serif;line-height:1.5;margin:0 4%;}
h1{font-size:1.6em;line-height:1.2;margin:.6em 0 .2em;}h2{font-size:1.3em;}h3{font-size:1.1em;}
p{margin:.6em 0;text-align:justify;}img{max-width:100%;height:auto;}
figure{margin:1em 0;}figcaption{font-size:.85em;font-style:italic;}
blockquote{margin:1em 1.5em;font-style:italic;}pre{white-space:pre-wrap;font-size:.85em;}
.src{font-size:.8em;color:#555;margin-bottom:1.5em;}"""


class ArticleError(RuntimeError):
    pass


@dataclass
class Article:
    title: str
    site: str
    url: str
    lang: str
    body_xhtml: str
    images: list[tuple[str, str, bytes]] = field(default_factory=list)   # (nom, type MIME, octets)


# ------------------------------------------------------------------ fetch
def _get(session: requests.Session, url: str, limit: int) -> requests.Response:
    r = session.get(url, timeout=(10, 30), stream=True, allow_redirects=True)
    r.raise_for_status()
    buf = io.BytesIO()
    for chunk in r.iter_content(64 * 1024):
        buf.write(chunk)
        if buf.tell() > limit:
            raise ArticleError("Ressource trop volumineuse.")
    r._content = buf.getvalue()  # noqa: SLF001 (réutilise l'objet Response)
    return r


def fetch_article(url: str, session: requests.Session | None = None) -> Article:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ArticleError("Adresse invalide.")
    s = session or requests.Session()
    s.headers.setdefault("User-Agent", UA)
    try:
        r = _get(s, url, MAX_HTML)
    except requests.RequestException as e:
        raise ArticleError(f"Page inaccessible : {e}") from e
    ctype = r.headers.get("Content-Type", "")
    if "html" not in ctype and "xml" not in ctype and ctype:
        raise ArticleError(f"Ce lien n'est pas une page web ({ctype}). Pour un PDF, télécharge-le puis glisse-le.")
    return extract(decode_html(r.content, ctype), r.url, s)


META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([A-Za-z0-9_\-:.]+)""", re.I)
XML_PROLOG = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)


def decode_html(raw: bytes, content_type: str = "") -> str:
    """Décode la page nous-mêmes (en-tête HTTP, puis balise meta, puis UTF-8).

    Toujours passer du texte à readability : selon sa version, il plante sur des octets.
    """
    cands = []
    m = re.search(r"charset=([^\s;]+)", content_type or "", re.I)
    if m:
        cands.append(m.group(1).strip("\"'"))
    m = META_CHARSET.search(raw[:4096])
    if m:
        cands.append(m.group(1).decode("ascii", "ignore"))
    cands += ["utf-8", "cp1252"]
    for enc in cands:
        try:
            text = raw.decode(enc)
            break
        except (LookupError, UnicodeDecodeError):
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return XML_PROLOG.sub("", text.lstrip("\ufeff"))


def extract(html_src: str | bytes, base_url: str, session: requests.Session | None = None) -> Article:
    from readability import Document

    if isinstance(html_src, bytes):
        html_src = decode_html(html_src)
    if not html_src or len(html_src) < 20:
        raise ArticleError("Page vide.")
    doc = Document(html_src)
    title = (doc.short_title() or "").strip() or urlparse(base_url).netloc
    summary = doc.summary(html_partial=True)
    lang = "fr"
    try:
        page = lh.fromstring(html_src)
        m = re.match(r"^([a-zA-Z]{2,3})\b", (page.getroottree().getroot().get("lang") or "").strip())
        if m:
            lang = m.group(1).lower()
    except Exception:
        pass
    site = urlparse(base_url).netloc.removeprefix("www.")
    root = lh.fragment_fromstring(summary, create_parent="div")
    if session is not None:
        session.headers["Referer"] = base_url        # certains sites bloquent les images sans Referer
    images = _clean_and_collect_images(root, base_url, session)
    body = etree.tostring(root, method="xml", encoding="unicode")
    body = XML_BAD.sub("", body)
    if len(re.sub(r"<[^>]+>", "", body).strip()) < 200:
        raise ArticleError("Contenu de l'article introuvable (page dynamique ou réservée aux abonnés ?).")
    return Article(title=XML_BAD.sub("", title), site=site, url=base_url, lang=lang, body_xhtml=body, images=images)


# ---------------------------------------------------------------- nettoyage
def _clean_and_collect_images(root, base_url: str, session) -> list[tuple[str, str, bytes]]:
    images: list[tuple[str, str, bytes]] = []
    total = 0
    for el in list(root.iter()):
        if el is root or not any(a is root for a in el.iterancestors()):
            continue                                  # déjà retiré avec son parent
        if not isinstance(el.tag, str):           # commentaires, instructions
            if el.getparent() is not None:
                el.drop_tree() if hasattr(el, "drop_tree") else el.getparent().remove(el)
            continue
        tag = el.tag.lower()
        if tag in DROP_ALL:
            el.drop_tree()
            continue
        if tag not in ALLOWED:
            el.drop_tag()
            continue
        attrs = dict(el.attrib)
        el.attrib.clear()
        if tag == "a":
            href = attrs.get("href", "")
            if href.startswith(("http://", "https://")):
                el.set("href", href)
            else:
                safe = href and not href.startswith(("javascript:", "data:", "#"))
                abs_href = urljoin(base_url, href) if safe else ""
                if abs_href.startswith(("http://", "https://")):
                    el.set("href", abs_href)
        elif tag == "img":
            src = attrs.get("src", "")
            if not src or src.startswith("data:"):
                src = attrs.get("data-src") or attrs.get("data-original") or attrs.get("data-lazy-src") or ""
            img = None
            if session is not None and src and len(images) < MAX_IMGS and total < MAX_IMG_TOTAL:
                img = _download_image(session, urljoin(base_url, src))
            if img is None:
                el.drop_tree()
                continue
            ext, mime, data = img
            name = f"img{len(images) + 1}.{ext}"
            images.append((name, mime, data))
            total += len(data)
            el.set("src", f"images/{name}")
            el.set("alt", (attrs.get("alt") or "")[:200])
    return images


def _download_image(session, url: str):
    if not url.startswith(("http://", "https://")):
        return None
    try:
        r = _get(session, url, MAX_IMG)
    except Exception:
        return None
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QColor, QImage, QPainter
    except Exception:
        return None
    img = QImage.fromData(r.content)
    if img.isNull() or img.width() < 24 or img.height() < 24:      # pixels espions, icônes
        return None
    if img.width() > MAX_IMG_WIDTH:
        img = img.scaledToWidth(MAX_IMG_WIDTH, Qt.SmoothTransformation)
    if img.hasAlphaChannel():                                       # fond blanc pour l'encre électronique
        flat = QImage(img.size(), QImage.Format_RGB32)
        flat.fill(QColor("white"))
        p = QPainter(flat)
        p.drawImage(0, 0, img)
        p.end()
        img = flat
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", 85)
    buf.close()
    data = bytes(ba.data())
    return ("jpg", "image/jpeg", data) if data else None


# ------------------------------------------------------------------- EPUB
def build_epub(a: Article) -> bytes:
    uid = f"urn:uuid:{uuid.uuid4()}"
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    t, site, url = escape(a.title), escape(a.site), escape(a.url)
    chapter = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{a.lang}" lang="{a.lang}">
<head><meta charset="utf-8"/><title>{t}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
<h1>{t}</h1>
<p class="src">{site} — <a href="{url}">{url}</a></p>
{a.body_xhtml}
</body>
</html>"""
    nav = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{a.lang}">
<head><meta charset="utf-8"/><title>{t}</title></head>
<body><nav epub:type="toc" id="toc"><ol><li><a href="article.xhtml">{t}</a></li></ol></nav></body>
</html>"""
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{uid}"/></head>
<docTitle><text>{t}</text></docTitle>
<navMap><navPoint id="p1" playOrder="1"><navLabel><text>{t}</text></navLabel>
<content src="article.xhtml"/></navPoint></navMap>
</ncx>"""
    img_items = "\n".join(f'<item id="i{n}" href="images/{name}" media-type="{mime}"/>'
                          for n, (name, mime, _) in enumerate(a.images, 1))
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="{a.lang}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">{uid}</dc:identifier>
<dc:title>{t}</dc:title>
<dc:language>{a.lang}</dc:language>
<dc:creator>{site}</dc:creator>
<dc:source>{url}</dc:source>
<meta property="dcterms:modified">{now}</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
<item id="c1" href="article.xhtml" media-type="application/xhtml+xml"/>
{img_items}
</manifest>
<spine toc="ncx"><itemref idref="c1"/></spine>
</package>"""
    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    # Chaque fichier XML doit être bien formé : sinon on refuse d'envoyer.
    for name, xml in (("article", chapter), ("nav", nav), ("ncx", ncx), ("opf", opf), ("container", container)):
        try:
            etree.fromstring(xml.encode("utf-8"))
        except etree.XMLSyntaxError as e:
            raise ArticleError(f"EPUB invalide ({name}) : {e}") from e

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/article.xhtml", chapter, compress_type=zipfile.ZIP_DEFLATED)
        for name, _, data in a.images:
            z.writestr(f"OEBPS/images/{name}", data, compress_type=zipfile.ZIP_STORED)
    return out.getvalue()


def save_epub(a: Article, folder: Path) -> Path:
    from .sync import safe_name

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{safe_name(a.title, 80)}.epub"
    path.write_bytes(build_epub(a))
    return path
