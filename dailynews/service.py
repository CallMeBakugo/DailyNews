"""Background work coordinated from the Qt event loop."""

from concurrent.futures import ThreadPoolExecutor
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .content import CleanContent, image_urls
from . import network
from .demo import DEMO_URL


class LibraryService(QObject):
    changed = Signal()
    article_ready = Signal(int, str)
    archive_ready = Signal(int)
    status = Signal(str)

    def __init__(self, store, settings, parent=None):
        super().__init__(parent)
        self.store = store
        self.settings = settings
        self.feed_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="feeds")
        self.index_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="index")
        self.reader_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="reader")
        self.discovery_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="discovery")
        self.tasks = {}
        self.feeds_running = set()
        self.icons_running = set()
        self.articles_running = set()
        self.index_running = set()
        self.manual_queue = set()
        self.requested_article = None
        self.reader_pending = False
        self.archives_waiting = set()
        self.next_feed_slot = 0.0
        self.next_index_scan = 0.0
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    @property
    def offline(self):
        return self.settings.value("network/offline", False, type=bool)

    @property
    def interval(self):
        return self.settings.value("network/interval", 15, type=int)

    def deadline(self, feed=None):
        interval = (feed["interval_minutes"] if feed is not None else None) or self.interval
        return int(time.time()) + interval * 60 + ((feed["id"] % 19) if feed is not None else 0)

    def submit(self, pool, work, callback, url):
        self.tasks[pool.submit(work)] = callback, url

    def discover(self, url, callback):
        if self.offline:
            callback(None, "DailyNews is offline. Turn off Work Offline to discover feeds.")
            return
        self.submit(self.discovery_pool, lambda: network.discover(url), callback, url)

    def remote_feeds(self):
        return [feed for feed in self.store.feeds() if feed["url"] != DEMO_URL]

    def refresh_all(self):
        if self.offline:
            self.status.emit("DailyNews is offline. Turn off Work Offline to refresh.")
            return
        feeds = self.remote_feeds()
        self.manual_queue.update(row["id"] for row in feeds if row["id"] not in self.feeds_running)
        self.next_feed_slot = 0
        self.next_index_scan = 0
        if self.requested_article is not None:
            self.load_for_reader(self.requested_article, force=True)
        self.status.emit(f"Refreshing {len(feeds)} active feeds…" if feeds else "There are no active feeds.")
        self.tick()

    def load_for_reader(self, article_id, *, force=False):
        self.requested_article = article_id
        self.reader_pending = self._load_article(article_id, force=force)

    def prepare_archive(self, article_id):
        self.archives_waiting.add(article_id)
        if not self._load_article(article_id):
            self.archives_waiting.discard(article_id)
            self.archive_ready.emit(article_id)

    def _load_article(self, article_id, *, force=False):
        if article_id is None or self.offline:
            return False
        if article_id in self.articles_running or len(self.articles_running - self.index_running) >= 2:
            return True

        article = self.store.article(article_id)
        if article is None:
            return False
        now = int(time.time())
        recent = now - 300
        extract = article["full_html"] is None and bool(article["url"]) and (
            force or article["extract_attempt"] <= recent
        )
        if not extract and not force and article["asset_attempt"] > recent:
            return False
        markup = article["full_html"] or article["feed_html"]
        urls = image_urls(markup)
        cached = set(self.store.asset_keys(urls))
        images = bool(set(urls) - cached) and (force or article["asset_attempt"] <= recent)
        if extract or images:
            fallback = CleanContent(markup, article["full_text"] or article["feed_text"], urls)
            self._article(article, fallback, cached, extract=extract, images=images or extract, index=False)
            return True
        return False

    def is_loading(self, article_id):
        return article_id in self.articles_running

    def tick(self):
        for future in list(self.tasks):
            if not future.done():
                continue
            callback, url = self.tasks.pop(future)
            try:
                result = future.result()
            except Exception as error:
                network.log_failure(url, error)
                callback(None, str(error) or type(error).__name__)
            else:
                callback(result, "")

        for article_id in tuple(self.archives_waiting):
            if not self._load_article(article_id):
                self.archives_waiting.discard(article_id)
                self.archive_ready.emit(article_id)
        if self.reader_pending and not self.is_loading(self.requested_article):
            self.load_for_reader(self.requested_article)
            if not self.reader_pending:
                self.article_ready.emit(self.requested_article, "")
        if self.offline:
            return
        now = time.monotonic()
        clock = int(time.time())
        if len(self.index_running) < 2 and now >= self.next_index_scan:
            self.next_index_scan = now + 1
            for article in self.store.pending_extractions(clock - 3600, limit=8):
                if len(self.index_running) >= 2:
                    break
                if article["id"] not in self.articles_running:
                    fallback = CleanContent(article["feed_html"], article["feed_text"], ())
                    self._article(article, fallback, set(), extract=True, images=False, index=True)

        if now < self.next_feed_slot or len(self.feeds_running) >= 2:
            return
        self.next_feed_slot = now + 0.8
        feeds = self.remote_feeds()
        self.manual_queue.intersection_update(row["id"] for row in feeds)
        for feed in sorted(feeds, key=lambda item: item["id"] not in self.manual_queue):
            feed_id = feed["id"]
            if (feed_id in self.manual_queue or feed["next_refresh"] <= clock) and feed_id not in self.feeds_running:
                self._refresh(feed)
                break
        if not self.icons_running and not self.manual_queue:
            icon_feed = next((
                feed for feed in feeds
                if feed["icon"] is None and feed["icon_attempt"] <= clock - 86400
            ), None)
            if icon_feed is not None:
                self._icon(icon_feed)

    def _refresh(self, feed):
        feed_id = feed["id"]
        self.feeds_running.add(feed_id)
        self.manual_queue.discard(feed_id)

        def finished(result, error):
            self.feeds_running.discard(feed_id)
            current = self.store.feed(feed_id)
            self.store.record_refresh(feed_id, result, self.deadline(current), error)
            self.next_index_scan = 0
            self.changed.emit()
            if error:
                self.status.emit(f"{feed['title']} · {error}")
            elif not self.manual_queue and not self.feeds_running:
                self.status.emit("Feeds are up to date.")

        self.submit(self.feed_pool, lambda: network.refresh(feed["url"], feed["etag"], feed["modified"]),
                    finished, feed["url"])

    def _icon(self, feed):
        feed_id = feed["id"]
        self.icons_running.add(feed_id)

        def finished(asset, error):
            self.icons_running.discard(feed_id)
            self.store.save_icon(feed_id, asset[1] if asset else None)
            if asset:
                self.changed.emit()

        self.submit(self.feed_pool, lambda: network.fetch_icon(feed["site_url"], feed["icon_url"]),
                    finished, feed["site_url"])

    def _article(self, article, fallback, cached, *, extract, images, index):
        article_id, url = article["id"], article["url"]
        self.articles_running.add(article_id)
        if index:
            self.index_running.add(article_id)

        def finished(result, error):
            self.articles_running.discard(article_id)
            self.index_running.discard(article_id)
            if result is None:
                result = network.ArticleFetch(None, (), int(time.time()), error)
            self.store.record_article(article_id, url, result, extracted=extract, images=images)
            if result.content:
                self.changed.emit()
            if self.requested_article == article_id:
                self.load_for_reader(article_id)
                if not self.is_loading(article_id):
                    self.article_ready.emit(article_id, result.error)

        pool = self.index_pool if index else self.reader_pool
        self.submit(pool, lambda: network.fetch_article(
            url, fallback, cached, extract=extract, images=images
        ), finished, url)

    def stop(self):
        self.timer.stop()
        for pool in (self.feed_pool, self.index_pool, self.reader_pool, self.discovery_pool):
            pool.shutdown(wait=False, cancel_futures=True)
