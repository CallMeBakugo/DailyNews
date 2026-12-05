from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from dailynews import demo, mobile
from dailynews.store import Store


class SyncTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "library.sqlite3")
        self.addCleanup(self.store.close)
        demo.seed(self.store)
        mobile.initialize(self.store.db)
        self.library = mobile.exchange(self.store, {"action": "identify"})["library"]
        self.article = self.store.articles(("all", None), "")[0]["id"]

    def action(self, kind, **values):
        return dict(kind=kind, uid=str(uuid4()), article=self.article, **values)

    def send(self, ops):
        return mobile.exchange(self.store, dict(action="apply", library=self.library, operations=ops))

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
