"""Thème « papier » : blanc cassé, encre noire, filets fins, zéro fioriture."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

PAPER = "#F6F4EF"
SHEET = "#FFFFFF"
INK = "#161616"
MUTED = "#76736C"
RULE = "#E2DFD8"
ACCENT_OK = "#2F6B3A"
ACCENT_ERR = "#A23B2C"

def _arrow_path() -> str:
    from .config import app_dir
    p = app_dir() / "arrow.png"
    if not p.exists():
        pm = QPixmap(20, 20)
        pm.fill(Qt.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(QPen(QColor(INK), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath(QPointF(4, 7))
        path.lineTo(QPointF(10, 13))
        path.lineTo(QPointF(16, 7))
        q.drawPath(path)
        q.end()
        pm.save(str(p))
    return p.as_posix()


QSS_TEMPLATE = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 10.5pt; color: {INK}; }}
QMainWindow, QWidget#root {{ background: {PAPER}; }}
QWidget#sidebar {{ background: {SHEET}; border-right: 1px solid {RULE}; }}
QLabel#brand {{ font-family: Georgia, "Times New Roman", serif; font-size: 17pt; padding: 4px 0 18px 2px; }}
QLabel#h1 {{ font-family: Georgia, "Times New Roman", serif; font-size: 22pt; }}
QLabel#h2 {{ font-family: Georgia, "Times New Roman", serif; font-size: 13pt; padding-top: 8px; }}
QLabel#muted, QLabel#hint {{ color: {MUTED}; }}
QLabel#hint {{ font-size: 9.5pt; }}
QLabel#big {{ font-size: 13pt; }}

QPushButton#nav {{ text-align: left; padding: 10px 14px; border: none; border-radius: 6px; background: transparent; font-size: 11pt; }}
QPushButton#nav:hover {{ background: {PAPER}; }}
QPushButton#nav:checked {{ background: {INK}; color: {SHEET}; }}

QPushButton {{ background: {SHEET}; border: 1px solid {INK}; border-radius: 6px; padding: 8px 16px; }}
QPushButton:hover {{ background: {PAPER}; }}
QPushButton:disabled {{ color: #B5B2AB; border-color: #CFCBC3; }}
QPushButton#primary {{ background: {INK}; color: {SHEET}; border: 1px solid {INK}; }}
QPushButton#primary:hover {{ background: #333; }}
QPushButton#primary:disabled {{ background: #CFCBC3; border-color: #CFCBC3; color: {SHEET}; }}

QDialog, QMessageBox, QProgressDialog, QInputDialog {{ background: {SHEET}; }}
QMessageBox QLabel, QProgressDialog QLabel {{ color: {INK}; background: transparent; }}

QFrame#card {{ background: {SHEET}; border: 1px solid {RULE}; border-radius: 10px; }}
QFrame#drop {{ background: {SHEET}; border: 1.5px dashed #B9B5AD; border-radius: 10px; }}
QFrame#drop[hover="true"] {{ border-color: {INK}; background: #FBFAF7; }}

QProgressBar {{ background: {RULE}; border: none; border-radius: 2px; height: 6px; max-height: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {INK}; border-radius: 2px; }}

QLineEdit, QComboBox {{ background: {SHEET}; border: 1px solid {RULE}; border-radius: 6px; padding: 7px 9px; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {INK}; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 26px; border: none; }}
QComboBox::down-arrow {{ image: url("{{ARROW}}"); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {SHEET}; border: 1px solid {RULE}; selection-background-color: {PAPER}; selection-color: {INK}; }}
QToolButton {{ background: {SHEET}; border: 1px solid {INK}; border-radius: 6px; padding: 7px 12px; }}
QToolButton:hover {{ background: {PAPER}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QSpinBox {{ background: {SHEET}; border: 1px solid {RULE}; border-radius: 6px; padding: 5px 8px; }}
QMenu {{ background: {SHEET}; border: 1px solid {RULE}; padding: 4px; }}
QMenu::item {{ padding: 6px 14px; border-radius: 4px; }}
QMenu::item:selected {{ background: {PAPER}; }}
QCheckBox {{ spacing: 9px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {INK}; border-radius: 3px; background: {SHEET}; }}
QCheckBox::indicator:checked {{ background: {INK}; }}
QCheckBox:disabled {{ color: #B5B2AB; }}
QCheckBox::indicator:disabled {{ border-color: #CFCBC3; background: {PAPER}; }}
QCheckBox::indicator:checked:disabled {{ background: #CFCBC3; }}

QListWidget, QTreeWidget, QPlainTextEdit {{ background: {SHEET}; border: 1px solid {RULE}; border-radius: 10px; padding: 6px; }}
QTreeWidget::item, QListWidget::item {{ padding: 5px 2px; border-bottom: 1px solid #F0EEE9; }}
QTreeWidget::item:selected, QListWidget::item:selected {{ background: {PAPER}; color: {INK}; }}
QHeaderView::section {{ background: {SHEET}; border: none; border-bottom: 1px solid {RULE}; padding: 6px; color: {MUTED}; }}
QPlainTextEdit {{ font-family: Consolas, "Cascadia Mono", monospace; font-size: 9.5pt; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #D6D3CC; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollArea {{ border: none; background: transparent; }}
"""


def apply_light(app) -> None:
    """Thème clair imposé : en mode sombre, Windows donnerait un fond noir aux boîtes de dialogue (texte illisible)."""
    from PySide6.QtGui import QPalette
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)     # Qt 6.8+
    except AttributeError:
        pass
    pal = QPalette()
    for role, color in ((QPalette.Window, PAPER), (QPalette.Base, SHEET), (QPalette.AlternateBase, PAPER),
                        (QPalette.Button, SHEET), (QPalette.ToolTipBase, SHEET), (QPalette.WindowText, INK),
                        (QPalette.Text, INK), (QPalette.ButtonText, INK), (QPalette.ToolTipText, INK),
                        (QPalette.PlaceholderText, MUTED), (QPalette.Highlight, INK),
                        (QPalette.HighlightedText, SHEET)):
        pal.setColor(role, QColor(color))
    app.setPalette(pal)


def qss() -> str:
    """Feuille de style finale (nécessite une QApplication : la flèche est dessinée par Qt)."""
    return QSS_TEMPLATE.replace("{ARROW}", _arrow_path())


def app_icon(size: int = 256) -> QIcon:
    """Icône originale : une feuille avec un trait d'encre."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64
    p.setPen(QPen(QColor(INK), 2.2 * s))
    p.setBrush(QColor(SHEET))
    p.drawRoundedRect(QRectF(12 * s, 6 * s, 40 * s, 52 * s), 5 * s, 5 * s)
    path = QPainterPath(QPointF(20 * s, 40 * s))
    path.cubicTo(QPointF(26 * s, 26 * s), QPointF(32 * s, 48 * s), QPointF(44 * s, 22 * s))
    p.setPen(QPen(QColor(INK), 3.2 * s, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.end()
    return QIcon(pm)


def dot(color: str, size: int = 10) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(0, 0, size, size)
    p.end()
    return pm
