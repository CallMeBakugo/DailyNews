"""Feed discovery, conditional HTTP requests, and article/media retrieval."""

from calendar import timegm
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from hashlib import sha256
from html import escape, unescape
from io import BytesIO
import logging
import re
import time
from urllib.parse import urldefrag, urlsplit

import feedparser
import httpx
from lxml import etree
from PIL import Image, ImageOps
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from .content import CleanContent, clean_content, extract_article, parse_html, web_url


LOG = logging.getLogger(__name__)
FEED_MIME = {"application/rss+xml", "application/atom+xml", "application/rdf+xml"}
FALLBACKS = ("/feed", "/rss.xml", "/index.xml", "/atom.xml", "/rss", "/feed.xml")
USER_AGENT = "DailyNews/0.1 (desktop RSS reader)"
MAX_DOCUMENT = 12 * 1024 * 1024


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    url: str
    published: int | None
    content: CleanContent


@dataclass(frozen=True)
class Feed:
    url: str
    title: str
    site_url: str
    icon_url: str
    entries: tuple[Entry, ...]
    etag: str = ""
    modified: str = ""


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    body: bytes
    headers: httpx.Headers
    encoding: str


@dataclass(frozen=True)
class ArticleFetch:
    content: CleanContent | None
    assets: tuple[tuple[str, bytes, str], ...]
    attempted_at: int
    error: str = ""


def origin(url: str) -> str:
    parsed = httpx.URL(url)
    return f"{parsed.scheme}://{parsed.netloc.decode('ascii')}"


def log_failure(url: str, error: Exception):
    try:
        host = urlsplit(url).hostname
    except ValueError:
        host = None
    LOG.debug("Fetch failed for %s (%s)", host or "unknown", type(error).__name__)


class FetchError(ValueError):
    """A message safe for display and storage, without request details."""


def failure_message(error: Exception) -> str:
    if isinstance(error, FetchError):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        return f"Server returned HTTP {error.response.status_code}."
    if isinstance(error, httpx.TimeoutException):
        return "The request timed out."
    return "Could not retrieve the requested content."


def normalized_url(value: str) -> str:
    value = value.strip()
    if "://" not in value and not value.startswith(("http:", "https:")):
        value = f"https://{value}"
    url = web_url(value)
    if not url or urlsplit(url).scheme != "https":
        raise FetchError("Enter an HTTPS feed or website URL.")
    return str(httpx.URL(urldefrag(url).url))


def request(client: httpx.Client, url: str, *, headers=None, limit=MAX_DOCUMENT) -> Response:
    # Follow only web redirects and avoid carrying cookies from one request to the next.
    deadline = time.monotonic() + 22
    for _ in range(8):
        if httpx.URL(url).scheme != "https":
            raise FetchError("HTTPS required. Review the feed URL and redirects.")
        client.cookies.clear()
        with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.is_redirect and "location" in response.headers:
                url = web_url(response.headers["location"], str(response.url))
                if not url:
                    raise FetchError("The server redirected to an unsupported URL.")
                if headers and origin(url) != origin(str(response.url)):
                    headers = {k: v for k, v in headers.items()
                               if k.lower() not in ("if-none-match", "if-modified-since")}
                continue
            if response.status_code != 304:
                response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise FetchError("The response took too long.")
                body.extend(chunk)
                if len(body) > limit:
                    raise FetchError("The download exceeds DailyNews’s size limit.")
            return Response(
                str(response.url), response.status_code, bytes(body), response.headers,
                response.encoding or "utf-8",
            )
    raise FetchError("The server redirected too many times.")


def client_for_fetch() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(8.0, connect=5.0),
    )


def plain_title(value: str, fallback: str) -> str:
    return " ".join(unescape(value).split()) or fallback


def parse_feed(response: Response) -> Feed | None:
    parsed = feedparser.parse(
        response.body,
        response_headers={
            "content-location": response.url,
            "content-type": response.headers.get("content-type", ""),
        },
        resolve_relative_uris=False,
        sanitize_html=False,
    )
    if not parsed.version.startswith(("rss", "atom")):
        return None
    metadata = parsed.feed
    title = plain_title(metadata.get("title", ""), urlsplit(response.url).hostname or response.url)
    site_url = web_url(metadata.get("link"), response.url)
    if not site_url:
        parts = urlsplit(response.url)
        site_url = f"{parts.scheme}://{parts.netloc}/"
    image = metadata.get("image", {})
    icon_url = web_url(metadata.get("icon") or image.get("href"), response.url)
    if not icon_url:
        icon_url = web_url("/favicon.ico", site_url)
    entries = []
    for item in parsed.entries:
        details = item.get("title_detail", {})
        title_value = item.get("title", "")
        entry_title = (
            clean_content(title_value, response.url).text
            if "html" in details.get("type", "") else plain_title(title_value, "")
        ) or "Untitled article"
        link = web_url(item.get("link"), response.url)
        rich = next((part for part in item.get("content", []) if part.get("value")), {})
        detail = rich or item.get("summary_detail", {})
        raw = detail.get("value") or item.get("summary", "")
        if detail.get("type") == "text/plain":
            raw = "<p>" + escape(raw).replace("\n", "<br>") + "</p>"
        thumbnails = item.get("media_thumbnail", ())
        thumbnail = web_url(thumbnails[0].get("url"), response.url) if thumbnails else ""
        media = [*item.get("enclosures", ()), *item.get("media_content", ())]
        for enclosure in media:
            media_url = web_url(enclosure.get("href") or enclosure.get("url"), response.url)
            if media_url and (
                enclosure.get("type", "").startswith("video/") or enclosure.get("medium") == "video"
            ):
                raw += f'<video src="{escape(media_url, quote=True)}" poster="{escape(thumbnail, quote=True)}"></video>'
                break
        content = clean_content(raw, web_url(detail.get("base"), link or response.url) or link or response.url)
        date = item.get("published_parsed") or item.get("updated_parsed") or item.get("created_parsed")
        identity = item.get("id") or link or f"{entry_title}\n{str(date or '')}\n{content.text[:120]}"
        entries.append(Entry(sha256(identity.encode()).hexdigest(), entry_title, link, timegm(date) if date else None, content))
    return Feed(
        response.url, title, site_url, icon_url, tuple(entries),
        response.headers.get("etag", ""), response.headers.get("last-modified", ""),
    )


def site_feed_links(response: Response) -> tuple[str, ...]:
    try:
        root = parse_html(response.body)
    except (etree.ParserError, ValueError):
        return ()
    base = root.find(".//base")
    base_url = web_url(base.get("href"), response.url) if base is not None else ""
    base_url = base_url or response.url
    links = {}
    for node in root.xpath("//link[@href] | //a[@href]"):
        rel = node.get("rel", "").lower().split()
        media_type = node.get("type", "").split(";")[0].lower()
        target = web_url(node.get("href"), base_url)
        if not target:
            continue
        path = urlsplit(target).path.lower().rstrip("/")
        label = " ".join(node.text_content().casefold().split())
        if media_type in FEED_MIME or (
            node.tag == "link" and "alternate" in rel and path.endswith((".rss", ".atom", ".xml"))
        ) or (
            node.tag == "a" and (label in {"rss", "atom", "rss feed", "atom feed", "xml feed"}
                                or path.endswith(("/rss.xml", "/atom.xml", ".rss", ".atom")))
        ):
            links[urldefrag(target).url] = None
    return tuple(links)


def optional_feed(url: str) -> Feed | None:
    try:
        with client_for_fetch() as client:
            return parse_feed(request(client, url))
    except (httpx.HTTPError, ValueError, etree.LxmlError):
        return None


def discover(value: str) -> list[Feed]:
    url = normalized_url(value)
    initial_error = None
    with client_for_fetch() as client:
        try:
            response = request(client, url)
        except (httpx.HTTPError, ValueError) as error:
            initial_error = error
        else:
            feed = parse_feed(response)
            if feed is not None:
                return [feed]
            url = response.url

    advertised = site_feed_links(response) if initial_error is None else ()
    paths = dict.fromkeys((*advertised, *(web_url(path, url) for path in FALLBACKS)))
    paths.pop(url, None)
    with ThreadPoolExecutor(max_workers=6) as pool:
        candidates = list(pool.map(optional_feed, paths))
    unique = {candidate.url: candidate for candidate in candidates if candidate is not None}
    if not unique and initial_error is not None:
        raise FetchError(f"Could not reach the site or find a feed. {failure_message(initial_error)}") from initial_error
    return list(unique.values())


def refresh(url: str, etag: str, modified: str) -> Feed | None:
    headers = {}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    with client_for_fetch() as client:
        response = request(client, url, headers=headers)
        if response.status == 304:
            return None
        feed = parse_feed(response)
    if feed is None:
        raise FetchError("The server did not return an RSS or Atom feed.")
    # Refresh keeps the original subscription URL, even after a redirect.
    if origin(feed.url) != origin(url):
        return replace(feed, etag="", modified="")
    return feed


def rasterize_svg(payload: bytes, size: int) -> bytes | None:
    if len(payload) > 1024 * 1024:
        return None
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(payload, parser)
    namespace = "{http://www.w3.org/2000/svg}"
    if root.tag != namespace + "svg" or root.getroottree().docinfo.doctype:
        return None
    for node in list(root.iter()):
        if not isinstance(node.tag, str) or not node.tag.startswith(namespace) or (
            etree.QName(node).localname in {"script", "style", "image", "foreignObject", "a"}
        ):
            node.getparent().remove(node)
            continue
        for key, value in list(node.attrib.items()):
            if key == "style" or key.lower().startswith("on") or (
                etree.QName(key).localname == "href" and not value.startswith("#")
            ) or ("url(" in value and not re.fullmatch(r"url\(#[\w.-]+\)", value)):
                del node.attrib[key]

    svg = QSvgRenderer(QByteArray(etree.tostring(root)))
    if not svg.isValid():
        return None
    dimensions = svg.defaultSize()
    if not dimensions.isValid() or min(dimensions.width(), dimensions.height()) <= 2:
        return None
    if max(dimensions.width(), dimensions.height()) > size:
        dimensions = dimensions.scaled(QSize(size, size), Qt.AspectRatioMode.KeepAspectRatio)
    image = QImage(dimensions, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    svg.render(painter)
    painter.end()
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    return bytes(output.data()) if image.save(output, "PNG") else None


def fetch_asset(url: str, *, icon=False) -> tuple[str, bytes, str] | None:
    try:
        with client_for_fetch() as client:
            result = request(client, url, limit=2 * 1024 * 1024 if icon else MAX_DOCUMENT)
        media_type = result.headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type == "image/svg+xml" or re.search(rb"<svg[\s>]", result.body[:1024]):
            png = rasterize_svg(result.body, 64 if icon else 2400)
            return (url, png, "image/png") if png else None
        with Image.open(BytesIO(result.body)) as image:
            if image.width * image.height > 48_000_000 or min(image.size) <= 2:
                return None
            image = ImageOps.exif_transpose(image)
            image.thumbnail((64, 64) if icon else (2400, 2400))
            output = BytesIO()
            if icon or image.mode in ("RGBA", "LA") or "transparency" in image.info:
                image.convert("RGBA").save(output, format="PNG")
                return url, output.getvalue(), "image/png"
            image.convert("RGB").save(output, format="JPEG", quality=88)
            return url, output.getvalue(), "image/jpeg"
    except (httpx.HTTPError, ValueError, OSError, Image.DecompressionBombError, etree.LxmlError):
        return None


def fetch_icon(site_url: str, preferred_url: str):
    if preferred_url:
        icon = fetch_asset(preferred_url, icon=True)
        if icon:
            return icon
    if not site_url:
        return None
    try:
        with client_for_fetch() as client:
            response = request(client, site_url)
        root = parse_html(response.body)
        for node in root.xpath("//link[@href and @rel]"):
            rel = node.get("rel", "").lower().split()
            if "icon" in rel or "apple-touch-icon" in rel:
                url = web_url(node.get("href"), response.url)
                if url and url != preferred_url:
                    icon = fetch_asset(url, icon=True)
                    if icon:
                        return icon
    except (httpx.HTTPError, ValueError, etree.LxmlError) as error:
        log_failure(site_url, error)
    return None


def fetch_article(url: str, fallback: CleanContent, cached: set[str], *, extract=True, images=True) -> ArticleFetch:
    full_content = None
    error = ""
    attempted = int(time.time())
    if extract and url:
        try:
            with client_for_fetch() as client:
                response = request(client, url)
            if "html" not in response.headers.get("content-type", "").lower() and not (
                response.body.lstrip().startswith(b"<")
            ):
                raise FetchError("The source returned a non-HTML document.")
            markup = html_body(response)
            candidate = extract_article(markup, response.url)
            if len(candidate.text) >= max(80, len(fallback.text) * 0.8) or (
                candidate.images and not fallback.text
            ):
                full_content = candidate
            else:
                error = "Full article unavailable. Showing the feed copy."
        except (httpx.HTTPError, ValueError, etree.LxmlError) as failure:
            log_failure(url, failure)
            error = f"Showing the feed copy. {failure_message(failure)}"
    if not images:
        return ArticleFetch(full_content, (), attempted, error)
    asset_urls = [image for image in (full_content or fallback).images if image not in cached]
    with ThreadPoolExecutor(max_workers=5) as pool:
        assets = tuple(asset for asset in pool.map(fetch_asset, asset_urls) if asset is not None)
    return ArticleFetch(full_content, assets, attempted, error)


def html_body(response: Response) -> str:
    content_type = response.headers.get("content-type", "").lower()
    if "charset=" in content_type:
        return response.body.decode(response.encoding, errors="replace")
    return etree.tostring(parse_html(response.body), encoding="unicode", method="html")
