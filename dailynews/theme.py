"""Qt colors, typography, and small application graphics."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


LIGHT = {
    "shell": "#f7f7f0", "side": "#edf0e6", "list": "#f9f9f2", "paper": "#fffdf8",
    "text": "#242e27", "muted": "#566459", "line": "#dce2d6", "soft": "#e6eee2",
    "hover": "#edf2e8", "accent": "#236350", "primary": "#245c48",
    "active": "#33735a", "white": "#ffffff", "warning": "#88521e",
}
DARK = {
    "shell": "#202925", "side": "#222d27", "list": "#242f29", "paper": "#1c2421",
    "text": "#ebeee4", "muted": "#b3c1b4", "line": "#3a4a40", "soft": "#354b3f",
    "hover": "#2d4035", "accent": "#a0d6b7", "primary": "#a0d6b7",
    "active": "#b7e6cb", "white": "#15271f", "warning": "#efbf8f",
}


def stylesheet(dark):
    c = DARK if dark else LIGHT
    return f"""
    QWidget {{ color: {c['text']}; font-family: "Inter"; font-size: 13px; }}
    QMainWindow, QDialog, QMenu, #chrome, #discoverPage, #status {{
        background: {c['shell']};
    }}
    #sidebar {{ background: {c['side']}; }}
    #listPane, QListWidget, QTableWidget {{ background: {c['list']}; }}
    #readerPane, #readerHeader, #discoverDetail {{ background: {c['paper']}; }}
    #readerHeader {{ border-bottom: 1px solid {c['line']}; }}
    #chrome {{ border-bottom: 1px solid {c['line']}; }}
    #status {{ border-top: 1px solid {c['line']}; }}
    QLabel#brand {{ font-family: "Crimson Text", "Noto Serif", Georgia, serif; font-size: 23px; font-weight: 650; }}
    QLabel#pageTitle {{ font-family: "Crimson Text", "Noto Serif", Georgia, serif; font-size: 30px; font-weight: 650; }}
    QLabel#panelTitle {{ font-size: 16px; font-weight: 650; }}
    QLabel#sectionTitle {{ font-size: 13px; font-weight: 700; }}
    QLabel#muted, QLabel[role="muted"] {{ color: {c['muted']}; }}
    QLabel#accent {{ color: {c['accent']}; font-weight: 650; }}
    QLabel#warning {{ color: {c['warning']}; }}
    QPushButton, QToolButton, QComboBox, QSpinBox {{
       background: {c['paper']}; border: 1px solid {c['line']}; border-radius: 6px;
       padding: 6px 10px; min-height: 18px; font-weight: 570;
    }}
    QToolButton {{ padding-right: 18px; }}
    QToolButton::menu-indicator {{ subcontrol-origin: padding; subcontrol-position: right center; right: 5px; }}
    QPushButton:hover, QToolButton:hover, QComboBox:hover, QSpinBox:hover {{
       background: {c['hover']}; border-color: {c['accent']};
    }}
    QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus {{
       border: 1px solid {c['accent']};
    }}
    QPushButton:disabled, QToolButton:disabled {{
       color: {c['muted']}; background: {c['shell']}; border-color: {c['line']};
    }}
    QPushButton[variant="primary"], QToolButton[variant="primary"] {{
       color: {c['white']}; background: {c['primary']}; border: 1px solid {c['primary']};
    }}
    QPushButton[variant="primary"]:hover, QToolButton[variant="primary"]:hover {{
       background: {c['active']};
    }}
    QPushButton[variant="primary"]:focus, QToolButton[variant="primary"]:focus {{
       border: 1px solid {c['text']};
    }}
    QPushButton[variant="primary"]:disabled {{
       color: {c['muted']}; background: {c['soft']}; border-color: {c['line']};
    }}
    QPushButton[variant="ghost"], QToolButton[variant="ghost"] {{
       background: transparent; border-color: transparent;
    }}
    QPushButton[variant="ghost"]:hover, QToolButton[variant="ghost"]:hover {{
       color: {c['accent']}; background: {c['hover']}; border-color: {c['line']};
    }}
    QPushButton[variant="ghost"]:focus, QToolButton[variant="ghost"]:focus {{
       border-color: {c['accent']};
    }}
    QLineEdit {{
       background: {c['paper']}; border: 1px solid {c['line']}; padding: 7px 10px;
       border-radius: 6px; selection-background-color: {c['soft']}; selection-color: {c['text']};
    }}
    QLineEdit::placeholder {{ color: {c['muted']}; }}
    QSplitter::handle {{ background: {c['line']}; }}
    QTreeWidget {{
       background: transparent; alternate-background-color: transparent; border: none;
       outline: 0; color: {c['text']}; show-decoration-selected: 1;
    }}
    QTreeWidget::item {{ min-height: 31px; border-radius: 4px; padding: 0 5px; }}
    QTreeWidget::item:hover, QListWidget::item:hover, QTableWidget::item:hover {{ background: {c['hover']}; }}
    QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{
       background: {c['soft']}; color: {c['text']};
    }}
    QListWidget, QTableWidget {{ border: 1px solid {c['line']}; border-radius: 6px; outline: 0; }}
    QListWidget#articleList {{ border: none; border-radius: 0px; }}
    QListWidget#previewList::item, QListWidget#candidateList::item {{ min-height: 34px; padding: 1px 8px; }}
    QHeaderView::section {{
       background: {c['side']}; color: {c['muted']}; border: none;
       border-bottom: 1px solid {c['line']}; padding: 8px 10px; font-weight: 650;
    }}
    QTableWidget {{ gridline-color: {c['line']}; }}
    QTableWidget::item {{ padding-left: 6px; }}
    QMenu {{ border: 1px solid {c['line']}; border-radius: 5px; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; }}
    QMenu::item:selected {{ background: {c['soft']}; }}
    QMenu::separator {{ background: {c['line']}; height: 1px; margin: 3px 5px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 1px; }}
    QScrollBar::handle:vertical {{ background: {c['line']}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0px; width: 0px; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QToolTip {{ background: {c['paper']}; color: {c['text']}; border: 1px solid {c['line']}; }}
    """


def app_icon(number=""):
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#245c48"))
    painter.drawRoundedRect(QRectF(1, 1, 62, 62), 16, 16)
    painter.setBrush(QColor("#e5efe4"))
    if number:
        font = painter.font()
        font.setPixelSize(23 if len(number) < 3 else 17)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#f7fbf6"))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, number)
    else:
        painter.drawEllipse(QPointF(20, 44), 4.5, 4.5)
        pen = QPen(QColor("#e5efe4"), 4.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(QRectF(7, 31, 26, 26), 0, 90 * 16)
        painter.drawArc(QRectF(-4, 20, 48, 48), 0, 90 * 16)
    painter.end()
    return QIcon(pixmap)
