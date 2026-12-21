"""Point d'entrée : python -m encre  (ou EncreSync.exe).

Options : --minimized (démarrage réduit), --selftest (vérification du paquet, sans fenêtre).
Modes utilisés par l'installateur et les mises à jour (voir encre/updater.py) :
  --install [--target D] [--desktop] [--autostart] [--no-launch] [--result-file F]
  --apply-update --target D --wait-pid P [--from-version V] [--no-launch]
  --uninstall [--quiet]       --update-check [--tag vX] [--download] [--result-file F]
"""
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import __version__


def _std_streams():
    # Exe « fenêtré » : pas de console, sys.stdout/stderr valent None -> on les neutralise.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 (vit tout le processus)
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def _logging():
    from .config import app_dir
    h = RotatingFileHandler(app_dir() / "encresync.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)

    def hook(t, v, tb):
        logging.getLogger("encre").critical("Erreur non gérée", exc_info=(t, v, tb))
    sys.excepthook = hook


def selftest() -> int:
    """Importe tout ce que l'exe embarque et fabrique un EPUB : détecte un paquet incomplet."""
    try:
        import lxml.etree  # noqa: F401
        import readability  # noqa: F401
        import rmscene  # noqa: F401

        from . import device, places, stylet, sync, tags, text, ui, updater, webarticle, workers  # noqa: F401
        from .ui import (  # noqa: F401
            add_page,
            library_page,
            main_window,
            settings_page,
            stylet_page,
            subjects_page,
            sync_page,
            updates,
        )
        assert updater.parse_version(__version__) is not None
        page = ("<html lang='fr'><head><meta charset='utf-8'><title>Test & essai</title></head><body>"
                "<article><p>" + "Portance et traînée. " * 40 + "</p></article></body></html>").encode()
        art = webarticle.extract(page, "https://exemple.fr/a")     # vraie extraction readability
        data = webarticle.build_epub(art)
        assert data[:2] == b"PK" and b"application/epub+zip" in data[:100]
        assert sync.safe_name("con.txt") == "_con.txt"
        import tempfile  # signets d'étiquettes : pypdf bien embarqué
        from pathlib import Path

        from pypdf import PdfReader, PdfWriter
        with tempfile.TemporaryDirectory() as td:
            w = PdfWriter()
            for _ in range(3):
                w.add_blank_page(100, 100)
            f = Path(td) / "t.pdf"
            with open(f, "wb") as fh:
                w.write(fh)
            tags.apply_to_pdf(f, f, tags.DocTags(["Analyse"], {2: ["Exercice 1"]}, 3), [])
            assert PdfReader(str(f)).outline[0].title == "Exercice 1 (p. 2)"
        if sys.platform == "win32":                       # disposition mémoire des structures du stylet Windows
            from . import stylet_win
            sizes = stylet_win.struct_sizes()
            assert sizes["POINTER_INFO"] == 96 and sizes["POINTER_PEN_INFO"] == 120, sizes
            assert sizes["POINTER_TYPE_INFO"] == 152 and sizes["INPUT"] == 40, sizes
        try:                                              # la synchro ne doit jamais pouvoir écrire
            device.ReadOnlyTablet(device.Tablet()).upload  # noqa: B018 (doit lever AttributeError)
            return 1
        except AttributeError:
            pass
        return 0
    except Exception:
        logging.getLogger("encre").exception("selftest")
        return 1


def _arg(name: str):
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def main() -> int:
    _std_streams()
    _logging()
    argv = sys.argv
    if "--selftest" in argv:
        return selftest()
    if "--install" in argv or "--apply-update" in argv:
        from .updater import cli_install
        return cli_install("--apply-update" in argv, _arg("--source"), _arg("--target"), _arg("--wait-pid"),
                           "--desktop" in argv, "--no-launch" not in argv, _arg("--result-file"),
                           _arg("--from-version"), "--autostart" in argv)
    if "--uninstall" in argv:
        from .updater import cli_uninstall
        return cli_uninstall("--quiet" in argv)
    if "--update-check" in argv:
        from .updater import cli_check
        return cli_check(_arg("--result-file"), _arg("--tag"), "--download" in argv)

    from PySide6.QtCore import QLockFile, Qt
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    from .config import Config, app_dir
    from .style import app_icon, apply_light, qss
    from .ui import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("EncreSync")

    # Une seule instance : deux EncreSync écriraient les mêmes fichiers en même temps.
    server_name = f"EncreSync-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"
    lock = QLockFile(str(app_dir() / "instance.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        sock = QLocalSocket()
        sock.connectToServer(server_name)
        if sock.waitForConnected(1000):
            sock.write(b"show")
            sock.waitForBytesWritten(1000)
        return 0

    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    apply_light(app)
    app.setStyleSheet(qss())
    cfg = Config.load()
    w = MainWindow(cfg)

    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # réservé à ta session Windows
    server.listen(server_name)

    def on_message():
        # « show » : un 2e lancement ramène la fenêtre ; « quit » : l'installateur demande une fermeture propre.
        sock = server.nextPendingConnection()
        if sock is None:
            return
        if not sock.bytesAvailable():
            sock.waitForReadyRead(500)
        data = bytes(sock.readAll()).strip()
        sock.disconnectFromServer()
        if data == b"quit":
            w.quit_when_idle()
        else:
            w.show_normal()
    server.newConnection.connect(on_message)

    logging.getLogger("encre").info("Démarrage EncreSync")
    if "--after-update" in argv or not (cfg.start_minimized or "--minimized" in argv) or w.tray is None:
        w.show()
    if "--after-update" in argv:
        w.updates.report_last_result()
    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
