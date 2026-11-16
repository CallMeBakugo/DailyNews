"""Reader list drawing and WebEngine scroll reporting."""

from PySide6.QtCore import QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QTextLayout, QTextOption
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from .render import format_date
from .theme import DARK, LIGHT


ARTICLE_DATA = Qt.ItemDataRole.UserRole + 1


class ArticleDelegate(QStyledItemDelegate):
    def __init__(self, view, dark):
        super().__init__(view)
        self.dark = dark

    def sizeHint(self, option, index):
        return QSize(220, 84)

    def paint(self, painter, option, index):
        article = index.data(ARTICLE_DATA)
        colors = DARK if self.dark() else LIGHT
        rect = option.rect
        state = option.state
        selected = bool(state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setClipRect(rect)
        background = colors["soft"] if selected else (
            colors["hover"] if state & QStyle.StateFlag.State_MouseOver else colors["list"]
        )
        painter.fillRect(rect, QColor(background))
        if selected:
            painter.fillRect(QRect(rect.x(), rect.y(), 3, rect.height()), QColor(colors["accent"]))
        painter.setPen(QColor(colors["line"]))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())

        x = rect.x() + 25
        width = max(24, rect.width() - 53)
        title_font = QFont(option.font)
        title_font.setPixelSize(14)
        title_font.setWeight(QFont.Weight.Bold if not article["is_read"] else QFont.Weight.Medium)
        painter.setFont(title_font)
        painter.setPen(QColor(colors["text"]))
        text = article["title"]
        layout = QTextLayout(text, title_font)
        text_option = QTextOption()
        text_option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(text_option)
        layout.beginLayout()
        first = layout.createLine()
        if first.isValid():
            first.setLineWidth(width)
            first.draw(painter, QPointF(x, rect.y() + 11))
            second = layout.createLine()
            if second.isValid():
                second.setLineWidth(width)
                # QTextLayout indexes UTF-16 code units, including emoji pairs.
                remainder = text.encode("utf-16-le")[second.textStart() * 2:].decode("utf-16-le", errors="ignore")
                painter.drawText(
                    QRect(x, rect.y() + 12 + int(first.height()), width, int(first.height()) + 2),
                    Qt.AlignmentFlag.AlignTop, QFontMetrics(title_font).elidedText(
                        remainder.strip(), Qt.TextElideMode.ElideRight, width
                    ),
                )
        layout.endLayout()

        if not article["is_read"]:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["accent"]))
            painter.drawEllipse(QPointF(rect.x() + 13, rect.y() + 21), 3, 3)

        meta_font = QFont(option.font)
        meta_font.setPixelSize(11)
        painter.setFont(meta_font)
        painter.setPen(QColor(colors["muted"]))
        published = format_date(article["published"] or article["first_seen"], short=True)
        meta = f"{article['source']}  ·  {published}"
        if article["saved_path"]:
            meta += "  ·  Saved"
        painter.drawText(
            QRect(x, rect.y() + 59, width, 16), Qt.AlignmentFlag.AlignVCenter,
            QFontMetrics(meta_font).elidedText(meta, Qt.TextElideMode.ElideRight, width),
        )
        if article["starred"]:
            title_font.setPixelSize(15)
            painter.setFont(title_font)
            painter.setPen(QColor(colors["accent"]))
            painter.drawText(QRect(rect.right() - 23, rect.y() + 11, 19, 20),
                             Qt.AlignmentFlag.AlignCenter, "★")
        painter.restore()
