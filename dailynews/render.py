"""Isolated WebEngine reader and article print layout."""

from datetime import date, datetime
from html import escape
import re
from uuid import uuid4

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor, QWebEngineUrlRequestJob,
    QWebEngineUrlScheme, QWebEngineUrlSchemeHandler,
)

from .content import display_body, image_urls
from .store import read_asset


SCHEME = b"feedsmith"
BASE = "feedsmith://library"

LIGHT = {
    "paper": "#fffdf8", "ink": "#232a25", "muted": "#58665d", "accent": "#236350",
    "line": "#e4e6dc", "panel": "#edf1e9",
}
DARK = {
    "paper": "#1c2421", "ink": "#ebeee4", "muted": "#acbaae", "accent": "#96ceb1",
    "line": "#39473e", "panel": "#28362e",
}

ARTICLE_CSS = """
    * { box-sizing: border-box; }
    html { background: var(--paper); color: var(--ink); }
    body { margin: 0; font: var(--size)/1.69 "Crimson Text", "Noto Serif", Georgia, serif; overflow-wrap: anywhere; }
    main { max-width: 44em; margin: 0 auto; padding: 46px 53px 78px; }
    .meta { color: var(--accent); font: 600 .7em/1.4 "Inter", "Noto Sans", sans-serif; letter-spacing: .06em; }
    .meta span { color: var(--muted); letter-spacing: 0; font-weight: 400; }
    h1 { font-size: clamp(1.9em, 4vw, 2.64em); font-weight: 650; line-height: 1.12;
         letter-spacing: -.04em; margin: .28em 0 .44em; }
    h2, h3, h4 { line-height: 1.25; margin: 1.35em 0 .4em; }
    header { border-bottom: 1px solid var(--line); margin-bottom: 1.35em; padding-bottom: 1.05em; }
    p { margin: .8em 0; }
    .labels { color: var(--muted); font: .69em/1.5 "Inter", "Noto Sans", sans-serif; }
    .badge { display: inline-block; padding: .16em .62em; margin: .1em .22em .1em 0;
             background: var(--panel); color: var(--accent); border-radius: 4px; }
    a { color: var(--accent); text-decoration-thickness: .07em; text-underline-offset: .18em; }
    figure { margin: 1.3em 0; }
    img, video { max-width: 100%; height: auto; display: block; margin: .75em auto; border-radius: 5px; }
    figcaption { font: .76em/1.55 "Inter", "Noto Sans", sans-serif; color: var(--muted); margin: .4em 0; }
    blockquote { margin: 1.3em 0; padding: .25em 1.05em; border-left: 3px solid var(--accent); }
    pre { white-space: pre-wrap; line-height: 1.5; }
    pre, code, kbd { background: var(--panel); border-radius: 4px; font-size: .86em; }
    pre { padding: .9em; }
    table { width: 100%; border-collapse: collapse; font-size: .85em; }
    td, th { text-align: left; padding: .36em; border-bottom: 1px solid var(--line); }
    hr { border: 0; border-top: 1px solid var(--line); }
    .video { padding: .65em 1em; background: var(--panel); border-radius: 5px;
             font: .78em/1.5 "Inter", "Noto Sans", sans-serif; }
    .video img { max-height: 340px; object-fit: contain; }
    .video-cover { display: block; padding: 1em; text-align: center; }
    .source { margin-top: 2em; font: .7em/1.5 "Inter", "Noto Sans", sans-serif; }
    .empty { padding-top: 17vh; max-width: 33em; text-align: center; }
    .empty h1 { font-size: 2em; }
    .empty p { color: var(--muted); }
    @media (max-width: 580px) { main { padding: 30px 28px 60px; } }
    @media print {
       html { background: white; }
       body { font-size: 10.8pt; line-height: 1.62; }
       main { max-width: none; padding: 0; }
       h1 { font-size: 30pt; }
       h2, h3, h4, header { break-after: avoid; }
       figure, blockquote, tr, .video { break-inside: avoid; }
       img, .video img { max-height: 170mm; object-fit: contain; }
       .labels, .source { display: none; }
       .video { border: 1px solid #d4ddd6; }
       p { orphans: 3; widows: 3; }
    }
"""


def register_scheme():
    scheme = QWebEngineUrlScheme(SCHEME)
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme)
    QWebEngineUrlScheme.registerScheme(scheme)


class LibraryScheme(QWebEngineUrlSchemeHandler):
    def __init__(self, db_path, parent):
        super().__init__(parent)
        self.db_path = db_path
        self.documents: dict[str, bytes] = {}

    def add(self, document: str) -> QUrl:
        token = uuid4().hex
        self.documents[token] = document.encode("utf-8")
        return QUrl(f"{BASE}/document/{token}")

    def discard(self, url: QUrl):
        self.documents.pop(url.path().rsplit("/", 1)[-1], None)

    def requestStarted(self, job):
        url = job.requestUrl()
        key = url.path().rsplit("/", 1)[-1]
        result = None
        if url.host() == "library" and url.path().startswith("/document/") and key in self.documents:
            result = self.documents[key], "text/html"
        elif (url.host() == "library" and url.path().startswith("/image/")
              and re.fullmatch(r"[0-9a-f]{64}", key)):
            result = read_asset(self.db_path, key)
        if result is None:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        payload, mime = result
        device = QBuffer(job)
        device.setData(QByteArray(payload))
        device.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(mime.encode(), device)


class ReaderRequests(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, request):
        url = request.requestUrl()
        if url.scheme() == "feedsmith" and url.host() == "library":
            return
        if (url.scheme() in ("https", "http") and request.resourceType()
                == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMedia):
            return
        request.block(True)


class ReaderPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        if url.scheme() == "feedsmith" and url.host() == "library":
            return is_main_frame
        if url.scheme() in ("https", "http") and (
            is_main_frame and navigation_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
        ):
            QDesktopServices.openUrl(url)
        return False


class ReaderProfile(QWebEngineProfile):
    def __init__(self, db_path, parent):
        super().__init__(parent)
        self.library = LibraryScheme(db_path, self)
        self.requests = ReaderRequests(self)
        self.installUrlSchemeHandler(SCHEME, self.library)
        self.setUrlRequestInterceptor(self.requests)
        self.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        settings = self.settings()
        attributes = QWebEngineSettings.WebAttribute
        for flag in (
            attributes.JavascriptEnabled, attributes.JavascriptCanOpenWindows,
            attributes.LocalStorageEnabled, attributes.LocalContentCanAccessFileUrls,
            attributes.LocalContentCanAccessRemoteUrls, attributes.PluginsEnabled,
            attributes.DnsPrefetchEnabled, attributes.PrintHeaderAndFooter,
            attributes.AutoLoadIconsForPage,
        ):
            settings.setAttribute(flag, False)
        settings.setAttribute(attributes.PlaybackRequiresUserGesture, True)


def format_date(timestamp, *, short=False) -> str:
    value = datetime.fromtimestamp(timestamp).date()
    if short and value.year == date.today().year:
        return value.strftime("%b %-d")
    return value.strftime("%b %-d, %Y")


def document(headline: str, body: str, *, dark: bool, font_size: int, online=True) -> str:
    theme = DARK if dark else LIGHT
    colors = ";".join(f"--{name}:{value}" for name, value in theme.items())
    media = "https: http:" if online else "'none'"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; img-src feedsmith:; media-src {media};
               base-uri 'none'; form-action 'none'">
    <meta name="referrer" content="no-referrer"><title>{escape(headline)}</title>
    <style>:root {{{colors};--size:{int(font_size)}px}}{ARTICLE_CSS}</style>
    </head><body>{body}</body></html>"""


def article_document(store, article, *, dark=False, font_size=19, printable=False, online=True):
    title, source, url = (escape(article[field], quote=True) for field in ("title", "source", "url"))
    published = format_date(article["published"] or article["first_seen"])
    badges = "".join(f'<span class="badge">{escape(badge)}</span>' for badge in store.badges(article["id"]))
    if article["saved_path"]:
        badges += '<span class="badge">Saved</span>'
    markup = article["full_html"] or article["feed_html"]
    body = display_body(markup, store.asset_keys(image_urls(markup)), printable=printable, online=online)
    if not body.strip():
        body = "<p>This entry has no article text. Open the original to read it.</p>"
    source_link = f'<p class="source"><a href="{url}">Open original article ↗</a></p>' if url else ""
    return document(article["title"], f"""
      <main><header><div class="meta">{source} <span> · {published}</span></div>
      <h1>{title}</h1><div class="labels">{badges}</div></header>
      <article>{body}</article>{source_link}</main>""",
      dark=dark, font_size=font_size, online=online and not printable)
