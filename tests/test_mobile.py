from ipaddress import ip_network
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from dailynews import demo, mobile, opml
from dailynews.store import Store


class SyncTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "library.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        demo.seed(self.store)
        mobile.initialize(self.store.db)
        self.library = mobile.exchange(self.store, {"action": "identify"})["library"]
        self.article = self.store.articles(("all", None), "")[0]["id"]

    def action(self, kind, **values):
        return dict(kind=kind, uid=str(uuid4()), article=self.article, **values)

    def send(self, ops):
        return mobile.exchange(self.store, dict(action="apply", library=self.library, operations=ops))

    def test_pairing_codes_are_temporary_single_use_and_separate_from_sync(self):
        server = mobile.LanServer("127.0.0.1", ip_network("127.0.0.0/8"), self.path, port=0)
        self.addCleanup(server.stop)

        def issue():
            link = server.pairing_link()
            self.assertNotIn(server.token, link)
            params = parse_qs(urlsplit(link).query)
            self.assertNotIn("key", params)
            self.assertEqual(params["pin"], [server.pin])
            return ("Bearer " + params["code"][0]).encode()

        code = issue()
        self.assertFalse(server.consume_code(b"Bearer invalid"))
        self.assertTrue(server.consume_code(code))
        self.assertFalse(server.consume_code(code))
        code = issue()
        server.expires = 0
        self.assertFalse(server.consume_code(code))
        code = issue()
        server.cancel_pairing()
        self.assertFalse(server.consume_code(code))

    def test_feeds_require_https_and_only_origins_return_to_phone(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            self.send([self.action("feed", url="http://example.org/rss")])
        url = "https://example.org:8443/private/rss?token=secret"
        self.send([self.action("feed", url=url)])
        # Imported subscriptions can use the feed URL itself as the title.
        with self.store.db:
            self.store.db.execute("UPDATE feeds SET title=url WHERE url=?", (url,))
        page = mobile.exchange(self.store, dict(action="page", library=self.library, after=0))
        self.assertIn("https://example.org:8443", [feed["url"] for feed in page["feeds"]])
        self.assertNotIn("private", str(page))
        self.assertNotIn("secret", str(page))
        self.assertIn(url, [row["url"] for row in self.store.feeds()])

    def test_private_links_in_feed_and_article_labels_stay_on_desktop(self):
        path = self.path.with_suffix(".opml")
        link = "https://NEWS.example:443/private?token=secret"
        path.write_text(f'<opml><body><outline xmlUrl="{link}" text="{link}"/></body></opml>')
        self.store.import_subscriptions(opml.read_opml(path))
        with self.store.db:
            self.store.db.execute("UPDATE feeds SET title=? WHERE url=?", ("News " + link, demo.DEMO_URL))
        page = mobile.exchange(self.store, dict(action="page", library=self.library, after=0))
        self.assertIn("news.example", [feed["title"] for feed in page["feeds"]])
        self.assertEqual(page["articles"][0]["source"], "feedsmith.invalid")
        self.assertNotIn("secret", str(page))
        self.assertIn(link, [row["title"] for row in self.store.feeds()])

    def test_unicode_url_expansion_does_not_block_other_edits(self):
        url = "https://example.org/" + "語" * 500
        ops = [self.action("feed", url=url), self.action("star", value=True)]
        self.assertEqual(self.send(ops)["accepted"], 2)
        self.assertTrue(self.store.article(self.article)["starred"])
        with self.assertRaisesRegex(ValueError, "Invalid feed"):
            self.send([self.action("feed", url="https://example.org/" + "a" * 4096)])

    def test_retry_does_not_overwrite_later_desktop_edit(self):
        ops = [self.action("read", value=True), self.action("star", value=True),
               self.action("save"), self.action("feed", url="https://example.org/rss", filter="science")]
        self.send(ops)
        self.store.mark_read(self.article, False)
        self.send(ops)
        self.assertFalse(self.store.article(self.article)["is_read"])
        self.assertTrue(self.store.article(self.article)["starred"])
        self.assertEqual(1, self.store.db.execute("SELECT count(*) FROM mobile_saves").fetchone()[0])
        self.assertEqual([s["filter"] for s in self.store.export_subscriptions() if s["url"]=="https://example.org/rss"], ["science"])

    def test_invalid_batch_rolls_back_and_library_identity_is_required(self):
        op = self.action("star", value=True)
        with self.assertRaises(ValueError):
            self.send([op, self.action("unknown")])
        self.assertFalse(self.store.article(self.article)["starred"])
        with self.assertRaises(ValueError):
            mobile.exchange(self.store, dict(action="apply", library=str(uuid4()), operations=[op]))
        self.send([op])
        self.assertTrue(self.store.article(self.article)["starred"])

    def test_pages_include_filters_text_and_archive_status_only(self):
        self.send([self.action("save")])
        request = dict(action="page", after=0, library=self.library)
        page = mobile.exchange(self.store, request)
        item = next(i for i in page["articles"] if i["id"] == self.article)
        self.assertEqual(item["save"], "queued")
        self.assertIn("\n\n", item["body"])
        self.assertEqual(str(page["feeds"][0]["id"]), item["subscriptions"])
        self.store.mark_saved(self.article, Path("/private/archive.pdf"))
        self.assertNotIn("/private", str(mobile.exchange(self.store, request)))
        self.assertEqual(mobile.exchange(self.store, {**request, "after": max(i["id"] for i in page["articles"])})["articles"], [])
