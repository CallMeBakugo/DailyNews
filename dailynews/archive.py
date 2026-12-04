"""PDF rendering and crash-safe, non-overwriting archive writes."""

from datetime import datetime
import errno
import os
from pathlib import Path
import re
import tempfile
import unicodedata

import pymupdf
from PySide6.QtCore import QMarginsF, QObject, QTimer, Signal
from PySide6.QtGui import QPageLayout, QPageSize

from .render import ReaderPage, article_document


def filename(article) -> str:
    article_date = datetime.fromtimestamp(article["published"] or article["first_seen"]).date()

    def safe(value, byte_limit, fallback):
        value = unicodedata.normalize("NFC", value)
        value = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', " ", value)
        value = " ".join(value.split()).strip(". ")
        return value.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore").rstrip(". ") or fallback

    source = safe(article["source"], 65, "Source")
    title = safe(article["title"], 136, "Untitled article")
    return f"{article_date} — {source} — {title}.pdf"


def stamp_pdf(raw: bytes, article) -> bytes:
    if not raw:
        raise ValueError("The article could not be printed.")
    source = article["url"]
    retrieved = datetime.fromtimestamp(article["retrieved"] or article["first_seen"]).date()
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        pdf.set_metadata({"title": article["title"], "subject": source, "creator": "DailyNews"})
        for page in pdf:
            left, right = 45, page.rect.width - 45
            footer = page.rect.height - 38
            ink = (0.25, 0.35, 0.31)
            page.draw_line((left, footer - 7), (right, footer - 7), color=(0.78, 0.83, 0.80), width=0.5)
            page.insert_text((left, footer + 12), f"Retrieved {retrieved}", fontsize=8, color=ink)
            page.insert_text((right - 36, footer + 12), f"{page.number + 1} / {len(pdf)}", fontsize=8, color=ink)
            if source:
                label = source.encode("ascii", errors="replace").decode()
                while pymupdf.get_text_length(label, fontsize=8) > right - left:
                    label = label[:-5] + "..." if label.endswith("...") else label[:-4] + "..."
                page.insert_text((left, footer), label, fontsize=8, color=ink)
                page.insert_link({
                    "kind": pymupdf.LINK_URI, "from": pymupdf.Rect(left, footer - 7, right, footer + 2),
                    "uri": source,
                })
            else:
                page.insert_text((left, footer), "Source: " + article["source"].encode("latin-1", "replace").decode("latin-1"),
                                 fontsize=8, color=ink)
        return pdf.tobytes(garbage=3, deflate=True)


def write_pdf(directory: Path, name: str, data: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    name = Path(name)
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".dailynews-", delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            number = 1
            while True:
                filename = name.name if number == 1 else f"{name.stem} ({number}){name.suffix}"
                path = directory / filename
                try:
                    try:
                        os.link(pending, path)
                    except OSError as error:
                        if error.errno not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM):
                            raise
                        with path.open("xb") as output:
                            try:
                                output.write(data)
                                output.flush()
                                os.fsync(output.fileno())
                            except OSError:
                                path.unlink(missing_ok=True)
                                raise
                    return path
                except FileExistsError:
                    number += 1
        finally:
            pending.unlink(missing_ok=True)


class ArchiveJob(QObject):
    finished = Signal(int, str, str)

    def __init__(self, store, profile, article, destination, parent):
        super().__init__(parent)
        self.article = article
        self.destination = destination
        self.profile = profile
        self.page = ReaderPage(profile, self)
        self.page.loadFinished.connect(self._loaded)
        self.url = profile.library.add(article_document(store, article, printable=True))
        self.done = False

    def start(self):
        QTimer.singleShot(30_000, self, self._timeout)
        self.page.load(self.url)

    def _timeout(self):
        self._finish("", "The article timed out while preparing the PDF.")

    def _loaded(self, success):
        if not success:
            self._finish("", "The article could not be rendered.")
            return
        layout = QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
            QMarginsF(16, 14, 16, 21), QPageLayout.Unit.Millimeter,
        )
        self.page.printToPdf(self._printed, layout)

    def _printed(self, pdf):
        if self.done:
            return
        try:
            data = stamp_pdf(bytes(pdf), self.article)
            path = write_pdf(self.destination, filename(self.article), data)
        except (OSError, ValueError, RuntimeError) as error:
            self._finish("", str(error))
        else:
            self._finish(str(path), "")

    def _finish(self, path, error):
        if self.done:
            return
        self.done = True
        self.profile.library.discard(self.url)
        self.finished.emit(self.article["id"], path, error)
        self.deleteLater()
