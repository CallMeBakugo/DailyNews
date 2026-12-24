from contextlib import closing
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx
from lxml import html
from PIL import Image

from dailynews import network, opml
from dailynews.archive import filename, write_pdf
from dailynews.content import clean_content, display_body
from dailynews.store import Store, matches_filter


SITE = "https://publisher.example"
RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Publisher</title><link>https://publisher.example/</link>
<description>Test RSS</description><item><guid isPermaLink="false">news-one</guid>
<title>Privacy in the city</title><link>https://publisher.example/articles/news</link>
<description><![CDATA[<p>Excerpt only.</p>]]></description></item></channel></rss>"""
ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://publisher.example/">
<title>Release notes</title><id>urn:test:release</id><link href="/"/>
<entry><title>First release</title><id>urn:test:first</id><link href="releases/one"/>
<updated>2026-05-13T11:22:33Z</updated><content type="text">Privacy &lt;tag&gt; update</content>
</entry></feed>"""


class NetworkTests(TestCase):
    def mock_client(self, handler):
        return patch.object(network, "client_for_fetch", side_effect=lambda: httpx.Client(
            transport=httpx.MockTransport(handler)
        ))

    def test_discover_publisher_links_and_fallback_paths(self):
        def response(request):
            path = request.url.path
            if path == "/":
                return httpx.Response(200, text="""<html><head>
                <link rel="alternate" href="/news/rss.xml" type="application/rss+xml"/>
                <body><a href="/old">Atom feed</a></body></html>""")
            if path in ("/old", "/feed"):
                return httpx.Response(302, headers={"Location": "/news/rss.xml"})
            if path == "/news/rss.xml":
                return httpx.Response(200, text=RSS, headers={"Content-Type": "application/rss+xml"})
            if path == "/atom.xml":
                return httpx.Response(200, text=ATOM, headers={"Content-Type": "application/atom+xml"})
            return httpx.Response(404)

        with self.mock_client(response):
            feeds = network.discover("publisher.example")
            self.assertEqual(len(feeds), 2)
            self.assertEqual(feeds[0].url, SITE + "/news/rss.xml")
            self.assertEqual(feeds[1].entries[0].url, SITE + "/releases/one")
            self.assertEqual(feeds[1].entries[0].content.text, "Privacy <tag> update")
            self.assertEqual(len(network.discover(SITE + "/news/rss.xml")), 1)

    def test_refresh_uses_conditional_headers(self):
        def server(request):
            self.assertEqual(request.headers["if-none-match"], '"feed-rev"')
            self.assertEqual(request.headers["if-modified-since"], "Wed, 13 May 2026 11:22:33 GMT")
            return httpx.Response(304)

        with self.mock_client(server):
            self.assertIsNone(network.refresh(SITE + "/rss", '"feed-rev"', "Wed, 13 May 2026 11:22:33 GMT"))

    def test_http_entry_and_downgrade_never_reach_transport(self):
        seen = []

        def server(request):
            seen.append(str(request.url))
            return httpx.Response(302, headers={"Location": "http://publisher.example/private"})

        with self.mock_client(server):
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                network.discover("http://publisher.example/rss")
            for url in ("http://publisher.example/rss", SITE):
                with self.assertRaisesRegex(ValueError, "HTTPS"):
                    network.refresh(url, "", "")
        self.assertEqual(seen, [SITE])

    def test_redirects_scope_validators_to_the_subscription_origin(self):
        def server(request):
            if request.url.path == "/end":
                self.assertNotIn("if-none-match", request.headers)
                self.assertNotIn("if-modified-since", request.headers)
                return httpx.Response(200, text=RSS, headers={"ETag": "other", "Last-Modified": "other"})
            self.assertEqual(request.headers["if-none-match"], "private")
            self.assertEqual(request.headers["if-modified-since"], "date")
            location = "/same" if request.url.path == "/rss" else target
            return httpx.Response(302, headers={"Location": location})

        for target in ("https://other.example/end", SITE + ":8443/end"):
            with self.mock_client(server):
                feed = network.refresh(SITE + "/rss", "private", "date")
            self.assertEqual((feed.etag, feed.modified), ("", ""))

    def test_fetch_log_excludes_private_path_query_and_exception_text(self):
        url = SITE + "/private?token=secret"
        with self.mock_client(lambda request: httpx.Response(403)), self.assertLogs(network.LOG, "DEBUG") as logs:
            network.fetch_icon(url, "")
            network.fetch_article(url, clean_content("", SITE), set(), images=False)
        self.assertEqual([record.getMessage() for record in logs.records],
                         ["Fetch failed for publisher.example (HTTPStatusError)"] * 2)
        self.assertNotIn("secret", str(logs.output))

    def test_error_messages_hide_urls_in_discovery_refresh_and_article_view(self):
        url = SITE + "/private?token=secret"
        with self.mock_client(lambda request: httpx.Response(403)):
            with self.assertRaises(ValueError) as discovery:
                network.discover(url)
            with self.assertRaises(httpx.HTTPStatusError) as refresh:
                network.refresh(url, "", "")
            article = network.fetch_article(url, clean_content("", SITE), set(), images=False)
        for message in (str(discovery.exception), network.failure_message(refresh.exception), article.error):
            self.assertIn("403", message)
            self.assertNotIn("private", message)
            self.assertNotIn("secret", message)
        self.assertNotIn("secret", network.failure_message(ValueError(url)))

    def test_extraction_retains_media_and_removes_active_content(self):
        page = """<html><body><main><article>
        <div class="ad-slot">Sponsored words</div><script>alert("BAD")</script>
        <p>""" + ("The policy affects the city and a data-breach appears in the body. " * 8) + """</p>
        <img src="/photo.png" alt="The scene" onerror="alert(1)" />
        <img src="/track.gif" width="1" height="1" />
        <a href="javascript:alert(1)">bad link</a>
        <iframe src="https://example.com/tracker"></iframe>
        <iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>
        <video poster="/photo.png"><source src="/reel.webm" type="video/webm"></video>
        </article></main></body></html>"""
        image = BytesIO()
        Image.new("RGB", (50, 50), "#347059").save(image, "PNG")

        def server(request):
            if request.url.path == "/articles/news":
                return httpx.Response(200, text=page, headers={"Content-Type": "text/html; charset=utf-8"})
            if request.url.path.endswith("photo.png"):
                return httpx.Response(200, content=image.getvalue(), headers={"Content-Type": "image/png"})
            return httpx.Response(404)

        fallback = clean_content("<p>Feed copy.</p>", SITE)
        with self.mock_client(server):
            result = network.fetch_article(SITE + "/articles/news", fallback, set())

        self.assertIn("data-breach", result.content.text)
        self.assertNotIn("Sponsored words", result.content.text)
        self.assertNotIn("javascript:", result.content.html)
        self.assertNotIn("onerror", result.content.html)
        self.assertNotIn("track.gif", result.content.html)
        self.assertEqual(len(result.assets), 1)
        cache = {SITE + "/photo.png": "f" * 64}
        online = html.fragment_fromstring(display_body(result.content.html, cache), create_parent=True)
        printed = html.fragment_fromstring(display_body(result.content.html, cache, printable=True), create_parent=True)
        self.assertEqual(online.xpath(".//video/@src"), [SITE + "/reel.webm"])
        self.assertFalse(online.xpath(".//iframe|.//script"))
        self.assertEqual(len(printed.xpath(".//a[@href][@class='print-video']")), 2)
        self.assertEqual(len(printed.xpath(".//a/img")), 1)

    def test_failed_retrieval_can_cache_feed_images(self):
        fallback = clean_content('<p>Feed copy.</p><img src="/feed-media.png">', SITE)
        image = BytesIO()
        Image.new("RGBA", (50, 50), "#347059").save(image, "PNG")

        def server(request):
            if request.url.path == "/feed-media.png":
                return httpx.Response(200, content=image.getvalue())
            return httpx.Response(403)

        with self.mock_client(server):
            result = network.fetch_article(SITE + "/members", fallback, set())
        self.assertIsNone(result.content)
        self.assertIn("feed copy", result.error)
        self.assertEqual(result.assets[0][0], SITE + "/feed-media.png")


class StoreTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.store = Store(self.folder / "library.sqlite3")
        self.addCleanup(self.store.close)
        self.feed = network.parse_feed(network.Response(
            SITE + "/rss", 200, RSS.encode(), httpx.Headers({"content-type": "application/rss+xml"}), "utf-8"
        ))

    def test_upgrade_flags_http_and_discards_only_legacy_validators(self):
        db = self.store.db
        with db:
            db.execute("PRAGMA user_version=0")
            db.execute("""INSERT INTO feeds(url,title,site_url,site_key,etag,modified)
                          VALUES('http://old.example/rss','Old','','','unknown','date')""")
        with closing(Store(self.folder / "library.sqlite3")) as updated:
            row = updated.feed(1)
            self.assertIn("HTTPS", row["error"])
            self.assertEqual((row["etag"], row["modified"]), ("", ""))
            with updated.db:
                updated.db.execute("UPDATE feeds SET etag='known'")
        with closing(Store(self.folder / "library.sqlite3")) as reopened:
            self.assertEqual(reopened.feed(1)["etag"], "known")

    def test_upgrade_clears_old_request_errors_and_retains_current_validators(self):
        self.store.add_feed(self.feed, "", 100)
        with self.store.db:
            self.store.db.execute("PRAGMA user_version=1")
            self.store.db.execute("UPDATE feeds SET error='HTTP 403 https://example.org/?token=secret',etag='ok'")
        with closing(Store(self.folder / "library.sqlite3")) as updated:
            self.assertNotIn("secret", updated.feed(1)["error"])
            self.assertEqual(updated.feed(1)["etag"], "ok")

    def test_multiple_filters_deduplicate_and_index_article_text(self):
        flock = self.store.add_feed(self.feed, "flock", 100)
        privacy = self.store.add_feed(self.feed, "PRIVACY", 100)
        breach = self.store.add_feed(self.feed, "data-breach", 100)
        self.assertIsNone(self.store.add_feed(self.feed, "privacy", 100))
        self.assertTrue(matches_filter("missing OR PRIVACY", "Not an entry title", "text with privacy"))
        self.assertFalse(matches_filter("priv acy, flock", "Privacy in the city"))
        self.assertEqual(len({sub["feed_id"] for sub in self.store.subscriptions()}), 1)
        self.assertFalse(self.store.articles(("subscription", flock), ""))
        self.assertFalse(self.store.articles(("subscription", breach), ""))
        article = self.store.articles(("subscription", privacy), "")[0]
        article_id = article["id"]
        full = clean_content("<p>The body mentions flock and a data-breach. Technical detail.</p>", SITE)
        self.store.record_article(article_id, self.feed.entries[0].url, network.ArticleFetch(
            full, (), 110
        ), extracted=True, images=False)
        for sub in (flock, privacy, breach):
            self.assertEqual(self.store.articles(("subscription", sub), "")[0]["id"], article_id)
        self.assertEqual(len(self.store.articles(("site", "publisher.example"), "technical details")), 0)
        self.assertEqual(len(self.store.articles(("all", None), "tech detail")), 1)
        self.assertEqual(len(self.store.badges(article_id)), 3)
        self.store.mark_read(article_id, True)
        self.assertEqual(self.store.unread_count(), 0)
        self.store.toggle_star(article_id)
        self.store.mark_saved(article_id, self.folder / "archive.pdf")
        self.store.record_refresh(1, self.feed, 240)
        self.assertEqual(self.store.articles(("saved", None), "")[0]["id"], article_id)
        self.assertTrue(self.store.article(article_id)["starred"])

    def test_paused_subscription_and_opml_round_trip(self):
        sub = self.store.add_feed(self.feed, "privacy", 100)
        self.store.update_subscription(sub, "privacy", True, 30)
        update = replace(self.feed, entries=(replace(self.feed.entries[0], key="new"),))
        feed_id = self.store.subscription(sub)["feed_id"]
        self.store.record_refresh(feed_id, update, 360)
        self.assertEqual(len(self.store.articles(("subscription", sub), "")), 1)
        self.assertEqual(self.store.feeds(), [])
        path = self.folder / "out.opml"
        opml.write_opml(path, self.store.export_subscriptions())
        entries = opml.read_opml(path)
        self.assertEqual(entries[0].keywords, "privacy")
        self.assertEqual(entries[0].interval, 30)
        self.assertTrue(entries[0].paused)
        self.store.update_subscription(sub, "privacy", False, 30)
        self.assertEqual(len(self.store.articles(("subscription", sub), "")), 2)
        self.assertEqual(self.store.feeds()[0]["next_refresh"], 0)

    def test_mark_all_read_respects_subscriptions_and_search(self):
        privacy = self.feed.entries[0]
        second = replace(privacy, key="other", title="Flock policy update")
        first_feed = replace(self.feed, entries=(privacy, second))
        first_sub = self.store.add_feed(first_feed, "", 100)
        filtered_sub = self.store.add_feed(first_feed, "privacy", 100)
        other_feed = replace(
            self.feed, url="https://other.example/rss", site_url="https://other.example/",
        )
        other_sub = self.store.add_feed(other_feed, "", 100)

        self.assertEqual(self.store.mark_all_read(("subscription", first_sub), "!!!"), 0)
        self.assertEqual(self.store.mark_all_read(("subscription", first_sub), "privacy"), 1)
        self.assertTrue(self.store.articles(("subscription", filtered_sub), "")[0]["is_read"])
        self.assertFalse(self.store.articles(("subscription", other_sub), "")[0]["is_read"])
        self.assertEqual(self.store.unread_count(), 2)
        self.assertEqual(self.store.mark_all_read(("all", None), ""), 2)
        self.assertEqual(self.store.mark_all_read(("all", None), ""), 0)
        self.assertEqual(self.store.articles(("unread", None), ""), [])

    def test_archive_names_are_sanitized_and_write_preserves_existing_pdf(self):
        name = filename({"published": 0, "first_seen": 2_000_000, "source": "../A:", "title": "é/" * 200})
        self.assertTrue(name.endswith(".pdf"))
        self.assertNotIn("/", name)
        self.assertLess(len(name.encode()), 230)
        folder = self.folder / "PDF"
        first = write_pdf(folder, name, b"first file")
        second = write_pdf(folder, name, b"second file")
        self.assertEqual(first.read_bytes(), b"first file")
        self.assertEqual(second.read_bytes(), b"second file")
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(folder.iterdir()), sorted((first, second)))
