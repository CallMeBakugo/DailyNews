"""Convert untrusted publisher HTML into a restricted reader document."""

from dataclasses import dataclass
from html import escape
import re
from urllib.parse import urljoin, urlsplit

from lxml import etree, html
from readability import Document


ALLOWED_TAGS = frozenset("""
    a abbr b blockquote br caption cite code dd del details div dl dt em figcaption
    figure h1 h2 h3 h4 h5 h6 hr i img kbd li mark ol p pre q s samp small span
    strong sub summary sup table tbody td th thead time tr ul
""".split())
DROP_TAGS = frozenset("""
    applet audio base button canvas embed form head input link math meta noscript
    object script select style svg template textarea
""".split())
JUNK = re.compile(
    r"(?:^|[\s_-])(?:ads?|advert(?:isement|ising)?|newsletter|"
    r"subscribe|paywall|tracking|tracker|cookie-banner|social-share|"
    r"related-posts|recommended-posts|sponsored)(?:$|[\s_-])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CleanContent:
    html: str
    text: str
    images: tuple[str, ...]


def web_url(value: str | None, base: str = "") -> str:
    if not value:
        return ""
    value = value.strip()
    if not value or any(ord(char) < 32 for char in value):
        return ""
    try:
        result = urljoin(base, value)
        parts = urlsplit(result)
        if parts.scheme in ("https", "http") and parts.hostname and not (
            parts.username or parts.password
        ):
            return result
    except ValueError:
        pass
    return ""


def parse_html(markup: str | bytes):
    return html.document_fromstring(
        markup or "<html></html>",
        parser=html.HTMLParser(no_network=True, recover=True),
    )


def clean_content(markup: str, base: str) -> CleanContent:
    root = html.fragment_fromstring(markup or "", create_parent="div")
    images: dict[str, None] = {}
    for node in list(root.iterdescendants()):
        if node.getparent() is None:
            continue
        if not isinstance(node.tag, str):
            node.getparent().remove(node)
            continue
        tag = node.tag.lower()
        attributes = dict(node.attrib)
        descriptor = " ".join(attributes.get(key, "") for key in ("class", "id"))
        if tag in DROP_TAGS or JUNK.search(descriptor) or "hidden" in attributes:
            node.drop_tree()
            continue
        if tag in ("video", "iframe"):
            source = node.find("source")
            video_file = web_url(
                attributes.get("src") or (source.get("src") if source is not None else ""), base
            )
            poster = web_url(attributes.get("poster"), base)
            host = (urlsplit(video_file).hostname or "").lower()
            if tag == "iframe" and host not in {
                "www.youtube.com", "youtube.com", "www.youtube-nocookie.com",
                "youtube-nocookie.com", "youtu.be", "player.vimeo.com",
            }:
                video_file = ""
            if not video_file:
                node.drop_tree()
                continue
            if not poster and "/embed/" in urlsplit(video_file).path and "youtube" in host:
                video_id = urlsplit(video_file).path.split("/embed/", 1)[1]
                if re.fullmatch(r"[\w-]{11}", video_id):
                    poster = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
            replacement = etree.Element("figure", {"class": "video", "data-url": video_file})
            if tag == "video":
                replacement.set("data-direct", "true")
            if poster:
                etree.SubElement(replacement, "img", src=poster, alt="Video thumbnail")
                images[poster] = None
            etree.SubElement(replacement, "a", href=video_file).text = "Open video"
            replacement.tail = node.tail
            node.getparent().replace(node, replacement)
            continue
        if tag == "source":
            node.drop_tree()
            continue
        if tag not in ALLOWED_TAGS:
            node.drop_tag()
            continue

        node.attrib.clear()
        if tag == "a":
            target = web_url(attributes.get("href"), base)
            if target:
                node.set("href", target)
        elif tag == "img":
            width = attributes.get("width", "").removesuffix("px")
            height = attributes.get("height", "").removesuffix("px")
            if any(value.isdigit() and int(value) <= 2 for value in (width, height)):
                node.drop_tree()
                continue
            source = web_url(
                attributes.get("data-src") or attributes.get("data-lazy-src")
                or attributes.get("data-original") or attributes.get("src"),
                base,
            )
            if not source:
                srcset = attributes.get("data-srcset") or attributes.get("srcset") or ""
                choices = srcset.split(",")[0].split()
                source = web_url(choices[0], base) if choices else ""
            if not source:
                node.drop_tree()
                continue
            images[source] = None
            node.set("src", source)
            node.set("alt", attributes.get("alt", ""))
        elif tag in ("td", "th"):
            for name in ("colspan", "rowspan"):
                value = attributes.get(name, "")
                if value.isdecimal() and len(value) <= 2:
                    node.set(name, value)
    text = " ".join(" ".join(root.itertext()).split())
    markup = escape(root.text or "") + "".join(
        html.tostring(node, encoding="unicode", method="html") for node in root
    )
    return CleanContent(markup, text, tuple(images))


def extract_article(markup: str, url: str) -> CleanContent:
    document = parse_html(markup)
    for node in document.xpath("//script|//style|//nav|//aside|//form|//noscript"):
        node.drop_tree()
    for node in document.xpath("//*[@class or @id]"):
        descriptor = f"{node.get('class', '')} {node.get('id', '')}"
        if node.getparent() is not None and JUNK.search(descriptor):
            node.drop_tree()

    article = document.xpath("//main//article | //body/article")
    if len(article) == 1:
        explicit = clean_content(html.tostring(article[0], encoding="unicode"), url)
        if len(explicit.text) >= 180:
            return explicit

    readable = Document(html.tostring(document, encoding="unicode"), url=url)
    try:
        summary = readable.summary(html_partial=True, keep_all_images=True)
    except TypeError:
        # Older readability-lxml builds take this option on the constructor.
        summary = Document(
            html.tostring(document, encoding="unicode"), url=url, keep_all_images=True
        ).summary(html_partial=True)
    return clean_content(summary, url)


def image_urls(markup: str) -> tuple[str, ...]:
    root = html.fragment_fromstring(markup or "", create_parent="div")
    return tuple(dict.fromkeys(root.xpath(".//img/@src")))


def display_body(markup: str, asset_keys: dict[str, str], *, printable=False, online=True) -> str:
    """Resolve sanitized image URLs against cached content and render video controls."""
    root = html.fragment_fromstring(markup or "", create_parent="div")
    for node in root.xpath(".//img"):
        key = asset_keys.get(node.get("src", ""))
        if key:
            node.set("src", f"feedsmith://library/image/{key}")
        else:
            node.drop_tree()

    for frame in root.xpath(".//figure[@class='video']"):
        url = frame.attrib.pop("data-url")
        link = frame.find("a")
        thumbnail = frame.find("img")
        direct = frame.attrib.pop("data-direct", "") == "true"
        if online and not printable and direct:
            video = etree.Element("video", src=url, controls="", preload="none")
            if thumbnail is not None:
                video.set("poster", thumbnail.get("src"))
                frame.remove(thumbnail)
            frame.insert(0, video)
        elif thumbnail is not None:
            frame.remove(thumbnail)
            link.insert(0, thumbnail)
            thumbnail.tail = link.text
            link.text = None
        if printable:
            link.text = None if len(link) else url
            if len(link):
                link[-1].tail = url
            link.set("class", "print-video")
            if not len(link):
                cover = etree.Element("span", {"class": "video-cover"})
                cover.text, cover.tail, link.text = "▶  Video", link.text, None
                link.insert(0, cover)
    return escape(root.text or "") + "".join(
        html.tostring(node, encoding="unicode", method="html") for node in root
    )
