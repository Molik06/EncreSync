"""Génère les visuels du README : vraies captures de l'appli, GIF d'une vraie synchro, tablette 3D animée.

    python tools/readme_assets.py            (nécessite Pillow et numpy, en plus des dépendances de l'appli)

Les captures viennent de l'appli elle-même, pilotée hors écran contre la fausse tablette des tests :
elles montrent exactement l'interface livrée. La tablette 3D est une illustration générique (aucune image
de reMarkable n'est utilisée).
"""
from __future__ import annotations

import io
import math
import os
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
TMP = Path(tempfile.mkdtemp())
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")
os.environ["LOCALAPPDATA"] = os.environ["XDG_DATA_HOME"] = str(TMP / "local")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

LIGHT_BG, DARK_BG = (255, 255, 255), (13, 17, 23)        # fonds GitHub clair / sombre


# ====================================================================== captures de l'appli
def qimage_to_pil(qimg) -> Image.Image:
    from PySide6.QtCore import QBuffer, QIODevice
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    qimg.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGB")


def framed(img: Image.Image, radius: int = 14, shadow: int = 18) -> Image.Image:
    """Coins arrondis + ombre douce, sur fond transparent (lisible en thème clair comme sombre)."""
    w, h = img.size
    pad = shadow * 2
    out = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    sh = Image.new("L", out.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle((pad, pad + 6, pad + w, pad + h + 6), radius, fill=110)
    sh = sh.filter(ImageFilter.GaussianBlur(shadow))
    out.paste((0, 0, 0, 255), (0, 0), sh)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    out.paste(img.convert("RGBA"), (pad, pad), mask)
    return out


def app_visuals():
    from mock_tablet import State, serve
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QMessageBox, QScrollArea

    st = State()
    cours = st.add("Cours", folder=True)
    maths = st.add("Maths", parent=cours, folder=True)
    phys = st.add("Physique", parent=cours, folder=True)
    for n in ("Intégrales", "Suites et séries", "Équations différentielles"):
        st.add(n, parent=maths)
    for n in ("Mécanique du point", "Thermodynamique"):
        st.add(n, parent=phys)
    poly = st.add("Polycopié d'analyse", parent=maths, kind="pdf")
    st.annot[poly] = "lines"
    st.add("Journal de bord")
    st.add("Idées et croquis")
    st.add("Les ailes delta — article", kind="epub")
    st.add("Roman du soir", kind="epub")
    integ = next(k for k, v in st.items.items() if v["VissibleName"] == "Intégrales")
    st.texts[integ] = "Changement de variable en coordonnées polaires : dx dy = r dr dθ"
    serve(st, 8799)

    import encre.device as device
    for meth in ("download_pdf", "download_rmdoc"):        # synchro ralentie et progressive : lisible dans le GIF
        orig = getattr(device.Tablet, meth)

        def slow(self, doc_id, dest, progress=None, _o=orig):
            total = 1_200_000
            for k in range(1, 10):
                time.sleep(0.045)
                if progress:
                    progress(total * k // 10, total)
            return _o(self, doc_id, dest, progress)
        setattr(device.Tablet, meth, slow)

    # carte « Mises à jour » dans l'état d'une copie installée (aucun appel réseau : API redirigée vers rien)
    os.environ["ENCRESYNC_GITHUB_API"] = "http://127.0.0.1:9"
    install_root = TMP / "EncreSync"
    install_root.mkdir()
    from encre.ui import updates as updates_ui
    updates_ui.managed_root = lambda: install_root

    from encre import updater
    from encre.config import Config
    from encre.style import qss
    from encre.text import convert_document
    from encre.ui import MainWindow
    from encre.workers import text_cache_dir

    app = QApplication(sys.argv)
    app.setStyleSheet(qss())
    updater.UpdateSettings(repo="Molik06/EncreSync", auto_check=True, last_check=time.time() - 25 * 60).save()
    pc_cours = TMP / "Documents" / "Cours" / "Analyse"
    pc_cours.mkdir(parents=True)
    cfg = Config(device_host="127.0.0.1:8799", sync_dir=str(TMP / "Documents" / "Tablette"), poll_interval_s=0.4,
                 auto_sync_on_connect=False,
                 mappings=[{"tablet_id": maths, "tablet_path": "Cours/Maths", "pc_dir": str(pc_cours)}])
    w = MainWindow(cfg)
    w.resize(1080, 700)
    w.show()
    frames: list[Image.Image] = []
    shots: dict[str, Image.Image] = {}

    def grab() -> Image.Image:
        app.processEvents()
        return qimage_to_pil(w.grab().toImage())

    def snap(page: int, name: str):
        w.go(page)
        shots[name] = grab()

    def record():
        if len(frames) < 600:
            frames.append(grab())

    rec = QTimer()
    rec.timeout.connect(record)

    def start():
        w.go(0)
        for _ in range(4):
            record()
        rec.start(90)
        w.start_sync()
        wait_sync()

    def wait_sync():
        if w.busy():
            QTimer.singleShot(200, wait_sync)
            return
        QTimer.singleShot(1200, after_sync)

    def after_sync():
        rec.stop()
        shots["sync"] = grab()
        docs = __import__("encre.sync", fromlist=["Manifest"]).Manifest(Path(cfg.sync_dir)).docs
        did = next(k for k, v in docs.items() if v["name"] == "Intégrales")
        convert_document(w.tablet, did, docs[did], cfg.effective_text_dir, text_cache_dir(cfg), None)
        w.go(2)
        w.library.search.setText("polaire")
        QTimer.singleShot(700, after_search)

    def after_search():
        shots["bibliotheque"] = grab()
        w.library.search.setText("")
        w.go(1)
        w.subjects.refresh()
        w.subjects.tree.topLevelItem(0).setText(1, "C:\\Users\\toi\\OneDrive\\Cours\\Maths")
        shots["matieres"] = grab()
        a = w.add_page
        files = []
        for n in ("TD 4 — Intégrales doubles.pdf", "Exam blanc.pdf"):
            p = TMP / n
            p.write_bytes(b"%PDF-1.4 " + b"x" * 200000)
            files.append(p)
        a.add_files(files)
        w.go(3)
        a.folder.setCurrentIndex(max(a.folder.findText("Cours/Maths"), 0))
        a.upload()
        QTimer.singleShot(3000, after_upload)

    def after_upload():
        snap(3, "ajouter")
        w.go(4)
        sc = w.settings.findChild(QScrollArea)
        app.processEvents()
        sc.verticalScrollBar().setValue(0)
        for lb in w.settings.findChildren(QLabel):          # adresse réelle de la tablette en USB
            if "127.0.0.1:8799" in lb.text():
                lb.setText(lb.text().replace("127.0.0.1:8799", "10.11.99.1"))
        for cb in w.settings.findChildren(QCheckBox):       # réglage par défaut (coupé pour piloter la démo)
            if cb.text().startswith("Synchroniser automatiquement"):
                cb.setChecked(True)
        for ed in w.settings.findChildren(QLineEdit):       # chemins Windows plutôt que le dossier temporaire
            if str(TMP) in ed.text():
                ed.setText("C:\\Users\\toi\\Documents\\Tablette")
        shots["reglages"] = grab()
        rel = updater.Release(version="1.4.0", tag="v1.4.0", name="", notes="- Nouvelle page « Fonds d'écran »\n"
                              "- Synchro plus rapide des gros carnets", url="", zip_name="", zip_api_url="",
                              zip_size=1, sha_api_url="")

        def grab_box():
            for tl in app.topLevelWidgets():
                if isinstance(tl, QMessageBox) and tl.isVisible():
                    shots["mise_a_jour"] = qimage_to_pil(tl.grab().toImage())
                    tl.reject()
        QTimer.singleShot(700, grab_box)
        w.go(0)
        w.show_normal()
        w.updates.offer(rel)
        QTimer.singleShot(300, app.quit)

    QTimer.singleShot(2500, start)
    app.exec()

    DOCS.mkdir(exist_ok=True)
    for name, img in shots.items():
        framed(img).save(DOCS / f"{name}.png", optimize=True)
    # GIF de la synchro : zone utile de la fenêtre, palette commune (pas de scintillement)
    if frames:
        frames = frames + [frames[-1]] * 12
        box = (0, 0, frames[0].width, frames[0].height)
        small = [f.crop(box).resize((860, int(860 * f.height / f.width)), Image.LANCZOS) for f in frames]
        pal = small[len(small) // 2].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
        q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in small]
        durations = [90] * (len(q) - 1) + [2600]
        q[0].save(DOCS / "synchro.gif", save_all=True, append_images=q[1:], duration=durations, loop=0,
                  optimize=True, disposal=1)
    print("captures :", ", ".join(sorted(shots)), f"| GIF : {len(frames)} images")


# ====================================================================== tablette 3D
def rounded_outline(w: float, h: float, r: float, n: int = 10) -> np.ndarray:
    pts = []
    for cx, cy, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180),
                       (w / 2 - r, -h / 2 + r, 270)):
        for k in range(n + 1):
            a = math.radians(a0 + 90 * k / n)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return np.array(pts)


def handwriting(rng: random.Random, x0: float, y0: float, length: float, size: float) -> list[tuple]:
    """Écriture cursive stylisée : cycloïde allongée (boucles liées), hampes et espaces entre les « mots »."""
    pts, x = [], x0
    while x < x0 + length:
        tall = rng.random() < 0.22                     # hampe (l, b, h…)
        r = size * (0.5 if tall else rng.uniform(0.18, 0.26))
        step = size * rng.uniform(0.30, 0.40)
        for k in range(14):
            t = k / 14
            pts.append((x + step * t - r * 0.55 * math.sin(2 * math.pi * t),
                        y0 - r * (1 - math.cos(2 * math.pi * t)) / 2 * (1.6 if tall else 1.0)))
        x += step
        if rng.random() < 0.16:                         # fin de mot : petite liaison puis espace
            pts.append((x + size * 0.15, y0))
            x += size * 0.7
            pts.append(None)
    return pts


def screen_texture(progress: float, w: int = 450, h: int = 600) -> Image.Image:
    img = Image.new("RGB", (w, h), (246, 244, 238))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSerif.ttf", 30)
    except OSError:
        font = ImageFont.load_default()
    d.text((34, 26), "EncreSync", fill=(40, 40, 40), font=font)
    d.line((34, 70, w - 34, 70), fill=(200, 196, 188), width=2)
    rng = random.Random(7)
    lines = [handwriting(rng, 36, 116 + i * 44, rng.uniform(250, 370), 24) for i in range(9)]
    total = sum(len(p) for p in lines)
    budget = int(total * progress)
    ink = (34, 52, 96)
    for pts in lines:
        if budget <= 1:
            break
        seg, budget = pts[:budget], budget - len(pts)
        word: list[tuple] = []
        for q in seg + [None]:                          # None = levée du stylo entre deux mots
            if q is None:
                if len(word) > 1:
                    d.line(word, fill=ink, width=3, joint="curve")
                word = []
            else:
                word.append(q)
    # petit schéma : axes + courbe, dessinés à la fin
    if progress > 0.75:
        a = min(1.0, (progress - 0.75) / 0.2)
        x0, y0 = 300, 582
        d.line((x0, y0, x0 + int(110 * a), y0), fill=ink, width=3)
        d.line((x0, y0, x0, y0 - int(62 * a)), fill=ink, width=3)
        curve = [(x0 + k * 1.1, y0 - 52 * math.exp(-((k - 55) / 25) ** 2)) for k in range(int(100 * a))]
        if len(curve) > 1:
            d.line(curve, fill=(183, 28, 28), width=3)
    return img


def perspective_coeffs(dst: list[tuple], src: list[tuple]) -> list[float]:
    """Coefficients PIL PERSPECTIVE : point de sortie (dst) → point de la texture (src)."""
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src, strict=True):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b += [u, v]
    return list(np.linalg.solve(np.array(a, float), np.array(b, float)))


class Pose:
    """Position de la tablette à un instant : rotation, projection perspective, éclairage."""
    LIGHT = np.array([-0.45, 0.55, 0.75]) / np.linalg.norm([-0.45, 0.55, 0.75])
    CAM_Z, FOCAL = 4.2, 2.35

    def __init__(self, t: float, size: int):
        yaw = 0.58 * math.sin(2 * math.pi * t)
        pitch = -0.20 + 0.04 * math.sin(4 * math.pi * t)
        cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
        self.rot = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]]) @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
        self.bob = 0.025 * math.sin(2 * math.pi * t)
        self.yaw, self.size = yaw, size

    def world(self, p3) -> np.ndarray:
        p = self.rot @ np.asarray(p3, float)
        p[1] += self.bob
        return p

    def screen(self, p3) -> tuple[float, float]:
        p = self.world(p3)
        k = self.FOCAL / (self.CAM_Z - p[2]) * self.size * 0.98
        return (self.size / 2 + p[0] * k, self.size * 0.45 - p[1] * k)

    def facing(self, normal, point) -> bool:
        n = self.rot @ np.asarray(normal, float)
        return float(n @ (np.array([0, 0, self.CAM_Z]) - self.world(point))) > 0

    def lit(self, normal) -> float:
        return max(0.0, float((self.rot @ np.asarray(normal, float)) @ self.LIGHT))

    def shade(self, base: tuple, normal) -> tuple:
        k = 0.58 + 0.42 * self.lit(normal)
        return tuple(int(min(255, c * k)) for c in base)


def tablet_frame(t: float, bg: tuple, size: int, ss: int = 2) -> Image.Image:
    """Une image de l'animation (t de 0 à 1), suréchantillonnée ss fois pour des bords lisses."""
    S = size * ss
    half_t = 0.013                                        # demi-épaisseur ; proportions d'une tablette 10,3"
    outline = rounded_outline(1.0, 1.394, 0.055)
    sw, sh = 0.89, 0.89 / 0.75
    screen = [(-sw / 2, sh / 2), (sw / 2, sh / 2), (sw / 2, -sh / 2), (-sw / 2, -sh / 2)]
    pose = Pose(t, S)
    img = Image.new("RGB", (S, S), bg)

    shadow = Image.new("L", (S, S), 0)                    # ombre au sol, plus large quand la tablette est de face
    w = S * (0.25 + 0.04 * abs(math.cos(pose.yaw)))
    ImageDraw.Draw(shadow).ellipse((S / 2 - w, S * 0.855, S / 2 + w, S * 0.905), fill=120)
    strength = 0.55 if sum(bg) > 300 else 0.9
    shadow = shadow.filter(ImageFilter.GaussianBlur(S * 0.025)).point(lambda v: int(v * strength))
    img.paste((0, 0, 0), (0, 0), shadow)
    d = ImageDraw.Draw(img)

    for k in range(len(outline)):                         # tranches visibles
        (x1, y1), (x2, y2) = outline[k], outline[(k + 1) % len(outline)]
        ln = math.hypot(y2 - y1, x2 - x1) or 1
        normal = ((y2 - y1) / ln, -(x2 - x1) / ln, 0)
        if pose.facing(normal, ((x1 + x2) / 2, (y1 + y2) / 2, 0)):
            quad = [pose.screen((x1, y1, half_t)), pose.screen((x2, y2, half_t)),
                    pose.screen((x2, y2, -half_t)), pose.screen((x1, y1, -half_t))]
            d.polygon(quad, fill=pose.shade((178, 174, 166), normal))

    front = pose.facing((0, 0, 1), (0, 0, half_t))
    z = half_t if front else -half_t
    d.polygon([pose.screen((x, y, z)) for x, y in outline],
              fill=pose.shade((236, 233, 226) if front else (205, 201, 193), (0, 0, 1 if front else -1)))
    if front:                                             # écran : la page s'écrit, puis s'efface en fin de boucle
        prog = min(1.0, t / 0.8) if t < 0.92 else 1.0 - (t - 0.92) / 0.08
        tex = screen_texture(max(0.0, prog))
        dst = [pose.screen((x, y, half_t + 0.0005)) for x, y in screen]
        src = [(0, 0), (tex.width, 0), (tex.width, tex.height), (0, tex.height)]
        warped = tex.transform((S, S), Image.Transform.PERSPECTIVE, perspective_coeffs(dst, src),
                               Image.Resampling.BICUBIC)
        glow = 0.85 + 0.15 * pose.lit((0, 0, 1))          # reflet discret
        warped = warped.point(lambda v: int(min(255, v * glow)))
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).polygon(dst, fill=255)
        img.paste(warped, (0, 0), mask)
        d.line(dst + [dst[0]], fill=(150, 146, 138), width=ss)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def tablet_frames(bg: tuple, size: int = 520, n: int = 72) -> list[Image.Image]:
    return [tablet_frame(i / n, bg, size) for i in range(n)]


def save_gif(frames: list[Image.Image], path: Path, bg: tuple, ms: int = 55):
    """GIF à palette commune ; le fond garde sa couleur exacte (sinon un rectangle se devine sur GitHub)."""
    pal = frames[int(len(frames) * 0.86)].quantize(colors=160, method=Image.Quantize.MEDIANCUT)  # tout est dessiné
    colors = pal.getpalette()
    i = min(range(len(colors) // 3), key=lambda k: sum(abs(colors[3 * k + j] - bg[j]) for j in range(3)))
    colors[3 * i:3 * i + 3] = list(bg)
    pal.putpalette(colors)
    q = []
    for f in frames:
        img = f.quantize(palette=pal, dither=Image.Dither.NONE)
        is_bg = (np.asarray(f) == np.array(bg, np.uint8)).all(axis=2)
        img.paste(i, None, Image.fromarray((is_bg * 255).astype(np.uint8)))
        q.append(img)
    q[0].save(path, save_all=True, append_images=q[1:], duration=ms, loop=0, optimize=True, disposal=1)


def tablet_visuals():
    DOCS.mkdir(exist_ok=True)
    for name, bg in (("tablette-3d-clair.gif", LIGHT_BG), ("tablette-3d-sombre.gif", DARK_BG)):
        save_gif(tablet_frames(bg), DOCS / name, bg)
    print("tablette 3D : ok")


# ====================================================================== bannière SVG animée
THEMES = {
    "clair": dict(bg1="#F8F6F0", bg2="#EEEAE1", border="#E2DCD1", grid="#CDC6B8", title="#161616", text="#2F2C28",
                  muted="#6F6A61", pill="#FFFFFF", pill_line="#DDD6CA", body="#E6E2D9", body_line="#C9C3B6",
                  screen="#FCFBF8", screen_line="#DAD5CB", lid="#262A30", display="#FFFFFF", disp_text="#24292F",
                  disp_muted="#57606A", disp_line="#E4E7EB", cable="#A39E94", plug="#7E796F", ok="#2E7D32",
                  lid_line="#262A30", ink2="#22345F"),
    "sombre": dict(bg1="#171C24", bg2="#0F1319", border="#30363D", grid="#2B313A", title="#F2EFE8", text="#D9D5CD",
                   muted="#8B949E", pill="#1C2128", pill_line="#363C45", body="#3A3F47", body_line="#4F555E",
                   screen="#F3F1EA", screen_line="#CFCABD", lid="#0A0D11", display="#0F1419",
                   disp_text="#E6EDF3", disp_muted="#9AA4AE", disp_line="#262C34", cable="#6E7681", plug="#8B949E",
                   ok="#3FB950", lid_line="#3D444D", ink2="#7D9BE0"),
}
INK, RED = "#22345F", "#B3261E"
SANS = "-apple-system, 'Segoe UI', 'Helvetica Neue', Helvetica, Arial, sans-serif"
SERIF = "Georgia, 'Times New Roman', 'DejaVu Serif', serif"
MONO = "ui-monospace, 'Cascadia Mono', Consolas, 'DejaVu Sans Mono', monospace"
TAGLINE2 = "Sans Wi-Fi · sans compte · sans abonnement · 100 % local"


def cursive_path(rng: random.Random, x0: float, y0: float, length: float, size: float) -> str:
    """Une ligne d'écriture liée (cycloïde allongée), en mots séparés : chemin SVG."""
    parts, word, x = [], [], x0
    while x < x0 + length:
        tall = rng.random() < 0.2
        r = size * (0.5 if tall else rng.uniform(0.17, 0.23))
        step = size * rng.uniform(0.4, 0.5)
        for k in range(12):
            t = k / 12
            word.append((x + step * t - r * 0.55 * math.sin(2 * math.pi * t),
                         y0 - r * (1 - math.cos(2 * math.pi * t)) / 2 * (1.6 if tall else 1.0)))
        x += step
        if rng.random() < 0.2 or x >= x0 + length:
            word.append((x + size * 0.12, y0))
            parts.append("M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in word))
            word, x = [], x + size * 0.8
    return " ".join(parts)


def banner_svg(theme: str) -> str:
    c = THEMES[theme]
    rng = random.Random(11)
    # --- texte et pastilles (à gauche)
    pills, x = [], 74
    for txt in ("Windows 10 / 11", "Sans Wi-Fi ni compte", "Mises à jour intégrées"):
        w = len(txt) * 8.3 + 34
        pills.append(f'<rect x="{x}" y="296" width="{w:.0f}" height="36" rx="18" fill="{c["pill"]}" '
                     f'stroke="{c["pill_line"]}"/><text x="{x + w / 2:.0f}" y="319" text-anchor="middle" '
                     f'font-size="15" fill="{c["text"]}">{txt}</text>')
        x += w + 12
    # --- tablette (écran papier, écriture qui se dessine)
    tx, ty = 712, 48
    lines = []
    for i in range(5):
        d = cursive_path(rng, 20, 66 + i * 24, rng.uniform(96, 124), 11)
        lines.append(f'<path class="l{i + 1}" pathLength="100" d="{d}"/>')
    bell = " ".join(f"L{100 + k * 2:.0f},{210 - 26 * math.exp(-((k - 12) / 5.5) ** 2):.1f}" for k in range(1, 25))
    sketch = ('<path class="l6" pathLength="100" d="M98,212 H150 M98,212 V180"/>'
              f'<path class="l6 red" pathLength="100" d="M100,210 {bell}"/>')
    tablet = f"""
  <g transform="translate({tx},{ty})">
    <rect width="172" height="240" rx="14" fill="{c['body']}" stroke="{c['body_line']}" stroke-width="1.5"/>
    <rect x="10" y="10" width="152" height="220" rx="3" fill="{c['screen']}" stroke="{c['screen_line']}"/>
    <text x="20" y="32" font-family="{SERIF}" font-size="12.5" fill="#2B2B2B">Analyse</text>
    <path d="M20,40 H152" stroke="#E2DDD3" stroke-width="1"/>
    <g fill="none" stroke="{INK}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
      {"".join(lines)}
      {sketch}
    </g>
  </g>"""
    # --- PC portable (les fichiers arrivent)
    files = ("Intégrales.pdf", "Suites et séries.pdf", "Polycopié.pdf", "Thermodynamique.pdf")
    rows = []
    for i, name in enumerate(files):
        y = 54 + i * 21
        rows.append(f'<g class="r{i + 1}"><path d="M18,{y - 9} h7 l3,3 v10 h-10 z" fill="none" '
                    f'stroke="{c["disp_muted"]}" stroke-width="1.2"/><text x="36" y="{y}" font-size="10.5" '
                    f'fill="{c["disp_text"]}">{name}</text><text x="200" y="{y}" text-anchor="end" font-size="11" '
                    f'fill="{c["ok"]}">✓</text></g>')
    laptop = f"""
  <g transform="translate(930,96)">
    <rect width="230" height="150" rx="10" fill="{c['lid']}" stroke="{c['lid_line']}" stroke-width="1.5"/>
    <rect x="9" y="9" width="212" height="128" rx="4" fill="{c['display']}"/>
    <g font-family="{SANS}" transform="translate(9,9)">
      <text x="14" y="22" font-size="10.5" font-weight="600" fill="{c['disp_text']}">Documents › Tablette › Cours</text>
      <path d="M14,30 H198" stroke="{c['disp_line']}"/>
      {"".join(rows)}
    </g>
    <path d="M-16,150 H246 L236,164 H-6 Z" fill="{c['lid']}" stroke="{c['lid_line']}" stroke-width="1.5"
          stroke-linejoin="round"/>
    <path d="M96,150 H134" stroke="{c['disp_muted']}" stroke-width="2" stroke-linecap="round"/>
  </g>"""
    cable_d = "M798,300 C798,352 906,344 922,256"
    dots = "".join(
        f'<circle class="dot" r="4.5" fill="{c["ok"]}"><animateMotion dur="1.4s" begin="{b}s" '
        f'repeatCount="indefinite" path="{cable_d}"/></circle>' for b in (0, 0.47, 0.94))
    keys = []
    for i in range(6):                                       # écriture : une ligne après l'autre
        a, b = 6 + i * 8, 14 + i * 8
        keys.append(f"@keyframes l{i + 1}{{0%,{a}%{{stroke-dashoffset:100;opacity:1}}{b}%,90%{{stroke-dashoffset:0;"
                    f"opacity:1}}96%,100%{{stroke-dashoffset:0;opacity:0}}}}.l{i + 1}{{stroke-dasharray:100;"
                    f"animation:l{i + 1} 10s linear infinite}}")
    for i in range(4):                                       # fichiers : arrivent pendant la synchro
        a, b = 30 + i * 9, 33 + i * 9
        keys.append(f"@keyframes r{i + 1}{{0%,{a}%{{opacity:0;transform:translateX(-6px)}}{b}%,90%{{opacity:1;"
                    f"transform:none}}96%,100%{{opacity:0}}}}.r{i + 1}{{animation:r{i + 1} 10s ease-out infinite}}")
    style = "".join(keys) + (
        "@keyframes u{0%{stroke-dashoffset:100}6%,100%{stroke-dashoffset:0}}"
        ".u{stroke-dasharray:100;animation:u 10s ease-out infinite}"
        "@keyframes dot{0%,26%{opacity:0}29%,68%{opacity:1}72%,100%{opacity:0}}"
        ".dot{animation:dot 10s linear infinite}.red{stroke:" + RED + "}"
        "@media (prefers-reduced-motion:reduce){*{animation:none!important}.dot{display:none}}")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 400" width="1200" height="400" role="img"
     aria-label="EncreSync : tes notes de reMarkable Paper Pro sur ton PC, par câble USB">
  <title>EncreSync</title>
  <style>{style}</style>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{c['bg1']}"/><stop offset="1" stop-color="{c['bg2']}"/>
    </linearGradient>
    <pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse">
      <circle cx="11" cy="11" r="1.1" fill="{c['grid']}"/>
    </pattern>
  </defs>
  <rect x="1" y="1" width="1198" height="398" rx="24" fill="url(#bg)" stroke="{c['border']}" stroke-width="2"/>
  <rect x="1" y="1" width="1198" height="398" rx="24" fill="url(#dots)" opacity=".55"/>
  <text x="70" y="166" font-family="{SERIF}" font-size="92" font-weight="600" letter-spacing="-1.5"
        fill="{c['title']}">EncreSync</text>
  <path class="u" pathLength="100" d="M78,190 C190,178 340,182 516,186" fill="none" stroke="{c['ink2']}"
        stroke-width="5" stroke-linecap="round" opacity=".9"/>
  <g font-family="{SANS}">
    <text x="74" y="236" font-size="25" fill="{c['text']}">Tes notes de Paper Pro sur ton PC, par câble.</text>
    <text x="74" y="270" font-size="18" fill="{c['muted']}">{TAGLINE2}</text>
    {"".join(pills)}
  </g>
  <path d="{cable_d}" fill="none" stroke="{c['cable']}" stroke-width="4" stroke-linecap="round"/>
  <rect x="792" y="286" width="12" height="16" rx="3" fill="{c['plug']}"/>
  <rect x="914" y="250" width="12" height="12" rx="3" fill="{c['plug']}" transform="rotate(-62 920 256)"/>
  {dots}
  <text x="868" y="372" text-anchor="middle" font-family="{MONO}" font-size="13"
        fill="{c['muted']}">USB-C · 10.11.99.1</text>
  {tablet}
  {laptop}
</svg>
"""


def banner_visuals():
    DOCS.mkdir(exist_ok=True)
    for theme in THEMES:
        (DOCS / f"banniere-{theme}.svg").write_text(banner_svg(theme), encoding="utf-8")
    print("bannière : ok")


if __name__ == "__main__":
    what = sys.argv[1:] or ["banniere", "3d", "app"]
    if "banniere" in what:
        banner_visuals()
    if "3d" in what:
        tablet_visuals()
    if "app" in what:
        app_visuals()
    for p in sorted(DOCS.glob("*")):
        print(f"  {p.name:28} {p.stat().st_size / 1024:8.0f} Ko")
