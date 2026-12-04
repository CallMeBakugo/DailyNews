"""Standard OPML with optional DailyNews filter and refresh attributes."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from lxml import etree

from .content import web_url
from .network import normalized_url


@dataclass(frozen=True)
class Outline:
    url: str
    title: str
    site_url: str
    keywords: str = ""
    paused: bool = False
    interval: int | None = None


def read_opml(path: Path) -> list[Outline]:
    with path.open("rb") as stream:
        data = stream.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("This OPML file is larger than 10 MB.")
    try:
        root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as error:
        raise ValueError(f"Could not read this OPML file. {error}") from error
    if etree.QName(root).localname != "opml" or root.getroottree().docinfo.doctype:
        raise ValueError("Choose a valid OPML file.")
    entries = []
    for outline in root.xpath("//*[local-name()='outline' and @xmlUrl]"):
        try:
            url = normalized_url(outline.get("xmlUrl"))
        except (ValueError, TypeError):
            continue
        origin = urlsplit(url)
        site = web_url(outline.get("htmlUrl")) or f"{origin.scheme}://{origin.netloc}/"
        title = outline.get("title") or outline.get("text") or origin.hostname or url
        interval = outline.get("feedsmithInterval", "")
        minutes = int(interval) if interval.isascii() and interval.isdigit() and len(interval) <= 4 else None
        entries.append(Outline(
            url, title, site, outline.get("feedsmithFilter", ""),
            outline.get("feedsmithPaused", "").lower() == "true",
            minutes if minutes and minutes <= 1440 else None,
        ))
    if not entries:
        raise ValueError("This OPML file contains no valid feed URLs.")
    return entries


def write_opml(path: Path, subscriptions):
    root = etree.Element("opml", version="2.0")
    etree.SubElement(etree.SubElement(root, "head"), "title").text = "DailyNews subscriptions"
    body = etree.SubElement(root, "body")
    for subscription in subscriptions:
        attributes = {
            "type": "rss", "text": subscription["title"], "title": subscription["title"],
            "xmlUrl": subscription["url"], "htmlUrl": subscription["site_url"],
        }
        if subscription["filter"]:
            attributes["feedsmithFilter"] = subscription["filter"]
        if subscription["paused"]:
            attributes["feedsmithPaused"] = "true"
        if subscription["interval_minutes"] is not None:
            attributes["feedsmithInterval"] = str(subscription["interval_minutes"])
        etree.SubElement(body, "outline", **attributes)
    path.write_bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True))
