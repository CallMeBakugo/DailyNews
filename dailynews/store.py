"""SQLite library, subscription membership, and full-text search."""

from contextlib import closing
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit

from .content import CleanContent
from .network import ArticleFetch, Feed, normalized_url


SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL, site_url TEXT NOT NULL, site_key TEXT NOT NULL,
    icon_url TEXT NOT NULL DEFAULT '', icon BLOB, icon_attempt INTEGER NOT NULL DEFAULT 0,
    etag TEXT NOT NULL DEFAULT '', modified TEXT NOT NULL DEFAULT '',
    interval_minutes INTEGER, last_refresh INTEGER, next_refresh INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    filter TEXT NOT NULL, filter_key TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
    UNIQUE(feed_id, filter_key)
);
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    entry_key TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
    published INTEGER, first_seen INTEGER NOT NULL,
    feed_html TEXT NOT NULL, feed_text TEXT NOT NULL,
    full_html TEXT, full_text TEXT NOT NULL DEFAULT '', retrieved INTEGER,
    extract_attempt INTEGER NOT NULL DEFAULT 0, asset_attempt INTEGER NOT NULL DEFAULT 0,
    is_read INTEGER NOT NULL DEFAULT 0, starred INTEGER NOT NULL DEFAULT 0,
    saved_path TEXT, saved_at INTEGER, scroll_x REAL NOT NULL DEFAULT 0,
    scroll_y REAL NOT NULL DEFAULT 0,
    UNIQUE(feed_id, entry_key)
);
CREATE TABLE IF NOT EXISTS matches (
    subscription_id INTEGER NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    PRIMARY KEY(subscription_id, article_id)
);
CREATE INDEX IF NOT EXISTS matches_article ON matches(article_id);
CREATE INDEX IF NOT EXISTS feeds_site ON feeds(site_key);
CREATE TABLE IF NOT EXISTS assets (
    url TEXT PRIMARY KEY, asset_key TEXT UNIQUE NOT NULL, payload BLOB NOT NULL, mime TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS article_text USING fts5(
    title, body, tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS articles_insert AFTER INSERT ON articles BEGIN
    INSERT INTO article_text(rowid,title,body)
    VALUES (new.id,new.title,new.feed_text || ' ' || new.full_text);
END;
CREATE TRIGGER IF NOT EXISTS articles_update AFTER UPDATE OF title,feed_text,full_text ON articles BEGIN
    UPDATE article_text SET title=new.title, body=new.feed_text || ' ' || new.full_text
    WHERE rowid=new.id;
END;
CREATE TRIGGER IF NOT EXISTS articles_delete AFTER DELETE ON articles BEGIN
    DELETE FROM article_text WHERE rowid=old.id;
END;
"""


def terms(value: str) -> tuple[str, ...]:
    parts = re.split(r'[,\n|]+|\s+\bOR\b\s+|^OR\s+|\s+OR$', value, flags=re.IGNORECASE)
    return tuple(dict.fromkeys(" ".join(part.strip().strip('"').split()) for part in parts
                               if part.strip().strip('"').strip()))


def filter_key(value: str) -> str:
    return "|".join(sorted(set(term.casefold() for term in terms(value))))


def matches_filter(value: str, title: str, *bodies: str) -> bool:
    needles = tuple(term.casefold() for term in terms(value))
    haystacks = tuple(part.casefold() for part in (title, *bodies))
    return not needles or any(needle in text for needle in needles for text in haystacks)


def site_key(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    try:
        port = parsed.port
    except ValueError:
        port = None
    return f"{host}:{port}" if port and port not in (80, 443) else host


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version < 2:
            with self.db:
                self.db.execute("UPDATE feeds SET error='Refresh failed. Try again.' "
                                "WHERE error LIKE '%https://%' OR error LIKE '%http://%'")
                if version == 0:
                    # Older validators may belong to an unrelated redirect target.
                    self.db.execute("UPDATE feeds SET etag='', modified=''")
                    self.db.execute("UPDATE feeds SET error='HTTPS required. Review the feed URL.' "
                                    "WHERE url LIKE 'http://%'")
                self.db.execute("PRAGMA user_version = 2")

    def close(self):
        self.db.close()

    def _save_feed(self, feed_id: int, feed: Feed, next_refresh: int, now: int):
        self.db.execute(
            """UPDATE feeds SET title=?,site_url=?,site_key=?,icon_url=?,
               etag=?,modified=?,last_refresh=?,next_refresh=?,error='' WHERE id=?""",
            (
                feed.title, feed.site_url, site_key(feed.site_url), feed.icon_url,
                feed.etag, feed.modified, now, next_refresh, feed_id,
            ),
        )
        subscriptions = self.db.execute(
            "SELECT * FROM subscriptions WHERE feed_id=? AND paused=0", (feed_id,)
        ).fetchall()
        for item in reversed(feed.entries):
            article = self.db.execute(
                """INSERT INTO articles(
                     feed_id,entry_key,title,url,published,first_seen,feed_html,feed_text
                   ) VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(feed_id,entry_key) DO UPDATE SET
                     title=excluded.title, url=excluded.url,
                     published=COALESCE(excluded.published,articles.published),
                     feed_html=excluded.feed_html, feed_text=excluded.feed_text,
                     full_html=CASE WHEN excluded.url<>articles.url THEN NULL ELSE articles.full_html END,
                     full_text=CASE WHEN excluded.url<>articles.url THEN '' ELSE articles.full_text END,
                     retrieved=CASE WHEN excluded.url<>articles.url THEN NULL ELSE articles.retrieved END,
                     extract_attempt=CASE WHEN excluded.url<>articles.url THEN 0 ELSE articles.extract_attempt END,
                     asset_attempt=CASE WHEN excluded.feed_html<>articles.feed_html THEN 0 ELSE articles.asset_attempt END
                   RETURNING id,title,feed_text,full_text""",
                (feed_id, item.key, item.title, item.url, item.published, now, item.content.html, item.content.text),
            ).fetchone()
            for sub in subscriptions:
                self._match(sub, article)

    def _match(self, sub, article):
        pair = sub["id"], article["id"]
        if matches_filter(sub["filter"], article["title"], article["feed_text"], article["full_text"]):
            self.db.execute("INSERT OR IGNORE INTO matches VALUES(?,?)", pair)
        else:
            self.db.execute("DELETE FROM matches WHERE subscription_id=? AND article_id=?", pair)

    def _rebuild_subscription(self, sub_id: int):
        sub = self.subscription(sub_id)
        articles = self.db.execute(
            "SELECT id,title,feed_text,full_text FROM articles WHERE feed_id=?", (sub["feed_id"],)
        )
        for article in articles:
            self._match(sub, article)

    def add_feed(self, feed: Feed, keyword_filter: str, next_refresh: int) -> int | None:
        now = int(time.time())
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO feeds(url,title,site_url,site_key) VALUES(?,?,?,?)",
                (normalized_url(feed.url), feed.title, feed.site_url, site_key(feed.site_url)),
            )
            feed_id = self.db.execute("SELECT id FROM feeds WHERE url=?", (normalized_url(feed.url),)).fetchone()[0]
            sub_id = self._add_subscription(feed_id, keyword_filter)
            self._save_feed(feed_id, feed, next_refresh, now)
            if sub_id:
                self._rebuild_subscription(sub_id)
            return sub_id

    def _add_subscription(self, feed_id: int, keyword_filter: str):
        row = self.db.execute(
            """INSERT OR IGNORE INTO subscriptions(feed_id,filter,filter_key) VALUES(?,?,?)
               RETURNING id""",
            (feed_id, ", ".join(terms(keyword_filter)), filter_key(keyword_filter)),
        ).fetchone()
        return row[0] if row else None

    def subscribe_in_transaction(self, feed_id, keywords):
        sub_id = self._add_subscription(feed_id, keywords)
        if sub_id:
            self._rebuild_subscription(sub_id)
        return sub_id

    def import_subscriptions(self, entries) -> int:
        total = 0
        with self.db:
            for entry in entries:
                self.db.execute(
                    """INSERT OR IGNORE INTO feeds(url,title,site_url,site_key,interval_minutes)
                       VALUES(?,?,?,?,?)""",
                    (entry.url, entry.title, entry.site_url, site_key(entry.site_url), entry.interval),
                )
                feed_id = self.db.execute("SELECT id FROM feeds WHERE url=?", (entry.url,)).fetchone()[0]
                sub_id = self._add_subscription(feed_id, entry.keywords)
                if sub_id:
                    self.db.execute("UPDATE subscriptions SET paused=? WHERE id=?", (entry.paused, sub_id))
                    self._rebuild_subscription(sub_id)
                    total += 1
        return total

    def feeds(self):
        return self.db.execute(
            """SELECT f.* FROM feeds f WHERE EXISTS (
                SELECT 1 FROM subscriptions s WHERE s.feed_id=f.id AND s.paused=0
            ) ORDER BY f.next_refresh,f.id"""
        ).fetchall()

    def feed(self, feed_id: int):
        return self.db.execute("SELECT * FROM feeds WHERE id=?", (feed_id,)).fetchone()

    def subscription(self, sub_id: int):
        return self.db.execute(
            """SELECT s.*,f.title,f.url,f.site_url,f.interval_minutes,f.last_refresh,f.error
               FROM subscriptions s JOIN feeds f ON f.id=s.feed_id WHERE s.id=?""", (sub_id,)
        ).fetchone()

    def subscriptions(self):
        return self.db.execute(
            """SELECT s.*,f.title,f.site_key,f.icon,f.last_refresh,f.error,f.interval_minutes,
                     count(CASE WHEN a.is_read=0 THEN 1 END) AS unread
               FROM subscriptions s JOIN feeds f ON f.id=s.feed_id
               LEFT JOIN matches m ON m.subscription_id=s.id
               LEFT JOIN articles a ON a.id=m.article_id
               GROUP BY s.id ORDER BY f.title COLLATE NOCASE, f.id, s.id"""
        ).fetchall()

    def export_subscriptions(self):
        return self.db.execute(
            """SELECT s.*,f.title,f.url,f.site_url,f.interval_minutes FROM subscriptions s
               JOIN feeds f ON f.id=s.feed_id ORDER BY f.title COLLATE NOCASE,s.id"""
        ).fetchall()

    def update_subscription(self, sub_id: int, keywords: str, paused: bool, interval: int | None):
        sub = self.subscription(sub_id)
        if sub is None:
            return
        try:
            with self.db:
                self.db.execute(
                    "UPDATE subscriptions SET filter=?,filter_key=?,paused=? WHERE id=?",
                    (", ".join(terms(keywords)), filter_key(keywords), paused, sub_id),
                )
                self.db.execute("UPDATE feeds SET interval_minutes=? WHERE id=?", (interval, sub["feed_id"]))
                if interval != sub["interval_minutes"] or (sub["paused"] and not paused):
                    self.db.execute("UPDATE feeds SET next_refresh=0 WHERE id=?", (sub["feed_id"],))
                self._rebuild_subscription(sub_id)
        except sqlite3.IntegrityError as error:
            raise ValueError("This feed already has a subscription with that filter.") from error

    def delete_subscription(self, sub_id: int):
        with self.db:
            self.db.execute("DELETE FROM subscriptions WHERE id=?", (sub_id,))

    def record_refresh(self, feed_id: int, feed: Feed | None, next_refresh: int, error=""):
        now = int(time.time())
        with self.db:
            if error:
                self.db.execute("UPDATE feeds SET next_refresh=?,error=? WHERE id=?", (next_refresh, error, feed_id))
            elif feed is None:
                self.db.execute(
                    "UPDATE feeds SET next_refresh=?,last_refresh=?,error='' WHERE id=?",
                    (next_refresh, now, feed_id),
                )
            else:
                self._save_feed(feed_id, feed, next_refresh, now)

    def reset_refresh_intervals(self, default: int):
        with self.db:
            self.db.execute(
                """UPDATE feeds SET next_refresh=COALESCE(last_refresh,0)+?+(id % 19)
                   WHERE interval_minutes IS NULL""", (default * 60,)
            )

    def pending_extractions(self, retry_after: int, limit: int):
        return self.db.execute(
            """SELECT a.* FROM articles a WHERE a.full_html IS NULL AND a.url<>''
               AND a.extract_attempt<=? AND EXISTS (
                 SELECT 1 FROM subscriptions s
                 WHERE s.feed_id=a.feed_id AND s.paused=0 AND s.filter_key<>''
               )
               ORDER BY a.extract_attempt,COALESCE(a.published,a.first_seen) DESC,a.id DESC
               LIMIT ?""",
            (retry_after, limit),
        ).fetchall()

    def article(self, article_id: int):
        return self.db.execute(
            """SELECT a.*,f.title AS source,f.site_key FROM articles a
               JOIN feeds f ON f.id=a.feed_id WHERE a.id=?""", (article_id,)
        ).fetchone()

    def record_article(self, article_id: int, url: str, result: ArticleFetch, *, extracted: bool, images: bool):
        from hashlib import sha256

        with self.db:
            article = self.article(article_id)
            if article is None or article["url"] != url:
                return
            self.db.executemany(
                "INSERT OR IGNORE INTO assets(url,asset_key,payload,mime) VALUES(?,?,?,?)",
                ((image, sha256(image.encode()).hexdigest(), data, mime) for image, data, mime in result.assets),
            )
            if images:
                self.db.execute("UPDATE articles SET asset_attempt=? WHERE id=?", (result.attempted_at, article_id))
            if extracted:
                self.db.execute(
                    "UPDATE articles SET extract_attempt=? WHERE id=?", (result.attempted_at, article_id)
                )
            if result.content is not None:
                self.db.execute(
                    "UPDATE articles SET full_html=?,full_text=?,retrieved=? WHERE id=?",
                    (result.content.html, result.content.text, result.attempted_at, article_id),
                )
                article = self.article(article_id)
                subscriptions = self.db.execute(
                    "SELECT * FROM subscriptions WHERE feed_id=? AND paused=0", (article["feed_id"],)
                )
                for sub in subscriptions:
                    self._match(sub, article)

    def asset_keys(self, urls: tuple[str, ...]) -> dict[str, str]:
        if not urls:
            return {}
        found = {}
        for offset in range(0, len(urls), 500):
            section = urls[offset:offset + 500]
            placeholders = ",".join("?" for _ in section)
            found.update(self.db.execute(
                f"SELECT url,asset_key FROM assets WHERE url IN ({placeholders})", section
            ).fetchall())
        return found

    def save_icon(self, feed_id: int, icon: bytes | None):
        with self.db:
            self.db.execute(
                "UPDATE feeds SET icon=COALESCE(?,icon),icon_attempt=? WHERE id=?",
                (icon, int(time.time()), feed_id),
            )

    def _article_filter(self, scope: tuple[str, int | str | None], search: str):
        kind, key = scope
        membership = "EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id)"
        clauses = {
            "all": membership,
            "unread": f"({membership}) AND a.is_read=0",
            "starred": "a.starred=1",
            "saved": "a.saved_path IS NOT NULL",
            "site": f"f.site_key=? AND ({membership})",
            "subscription": "EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id AND m.subscription_id=?)",
        }
        clause = clauses[kind]
        params = [key] if kind in ("site", "subscription") else []
        if search:
            words = re.findall(r"[^\W_]+", search, re.UNICODE)
            if not words:
                return "0", []
            params.append(" ".join(f'"{word}"*' for word in words))
            clause += " AND a.id IN (SELECT rowid FROM article_text WHERE article_text MATCH ?)"
        return clause, params

    def articles(self, scope: tuple[str, int | str | None], search: str):
        clause, params = self._article_filter(scope, search)
        return self.db.execute(
            f"""SELECT a.id,a.title,a.published,a.first_seen,a.is_read,a.starred,a.saved_path,
                       f.title AS source FROM articles a JOIN feeds f ON f.id=a.feed_id
                WHERE {clause} ORDER BY COALESCE(a.published,a.first_seen) DESC,a.id DESC""", params
        ).fetchall()

    def badges(self, article_id: int) -> list[str]:
        return [
            row[0] or "Unfiltered" for row in self.db.execute(
                """SELECT s.filter FROM matches m JOIN subscriptions s ON s.id=m.subscription_id
                   WHERE m.article_id=? ORDER BY s.id""", (article_id,)
            )
        ]

    def unread_count(self) -> int:
        return self.db.execute(
            """SELECT count(*) FROM articles a WHERE a.is_read=0
               AND EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id)"""
        ).fetchone()[0]

    def mark_read(self, article_id: int, read: bool):
        with self.db:
            self.db.execute("UPDATE articles SET is_read=? WHERE id=?", (read, article_id))

    def mark_all_read(self, scope: tuple[str, int | str | None], search: str) -> int:
        clause, params = self._article_filter(scope, search)
        with self.db:
            return self.db.execute(
                f"""UPDATE articles SET is_read=1 WHERE id IN (
                    SELECT a.id FROM articles a JOIN feeds f ON f.id=a.feed_id
                    WHERE a.is_read=0 AND ({clause})
                )""", params,
            ).rowcount

    def toggle_star(self, article_id: int):
        with self.db:
            self.db.execute("UPDATE articles SET starred=1-starred WHERE id=?", (article_id,))

    def mark_saved(self, article_id: int, path: Path):
        with self.db:
            self.db.execute(
                "UPDATE articles SET saved_path=?,saved_at=? WHERE id=?", (str(path), int(time.time()), article_id)
            )

    def set_scroll(self, article_id: int, x: float, y: float):
        with self.db:
            self.db.execute("UPDATE articles SET scroll_x=?,scroll_y=? WHERE id=?", (x, y, article_id))

    def counts(self):
        return self.db.execute(
            """SELECT count(*) AS all_count,
               count(CASE WHEN a.is_read=0 THEN 1 END) AS unread,
               (SELECT count(*) FROM articles WHERE starred=1) AS starred,
               (SELECT count(*) FROM articles WHERE saved_path IS NOT NULL) AS saved
               FROM articles a WHERE EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id)"""
        ).fetchone()

    def site_counts(self):
        return dict(self.db.execute(
            """SELECT f.site_key,count(*) FROM articles a JOIN feeds f ON f.id=a.feed_id
               WHERE a.is_read=0 AND EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id)
               GROUP BY f.site_key"""
        ).fetchall())


def read_asset(path: Path, key: str):
    # WebEngine's scheme handler owns a separate, read-only connection.
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        return db.execute("SELECT payload,mime FROM assets WHERE asset_key=?", (key,)).fetchone()
