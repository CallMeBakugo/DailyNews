"""Authenticated, opt-in LAN transport for the Android reader."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import IPv4Network, ip_address
import gzip
import json
import os
from pathlib import Path
import secrets
from socketserver import ThreadingMixIn
import sqlite3
import ssl
import threading
import time
from urllib.parse import urlencode
from uuid import UUID, uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .content import parse_html
from .network import normalized_url, origin
from .store import Store, site_key

PORT = 48736
PRIVATE = [IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
SCHEMA = """
CREATE TABLE IF NOT EXISTS mobile_library (singleton INTEGER PRIMARY KEY CHECK(singleton=1), uid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mobile_applied (uid TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS mobile_saves (
    article INTEGER PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
    retry_after INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT ''
);
"""


def initialize(db):
    db.executescript(SCHEMA)
    with db:
        db.execute("INSERT OR IGNORE INTO mobile_library VALUES(1,?)", (str(uuid4()),))


def apply(store, operation):
    db = store.db
    uid = str(UUID(operation["uid"]))
    if not db.execute("INSERT OR IGNORE INTO mobile_applied VALUES(?)", (uid,)).rowcount:
        return
    kind = operation["kind"]
    if kind == "feed":
        # Match the phone's input limit before Unicode expands into percent escapes.
        raw = operation["url"]
        keywords = operation.get("filter", "")
        if not isinstance(raw, str) or len(raw) > 4096 or not isinstance(keywords, str) or len(keywords) > 512:
            raise ValueError("Invalid feed")
        url = normalized_url(raw)
        db.execute("INSERT OR IGNORE INTO feeds(url,title,site_url,site_key) VALUES(?,?,?,?)",
                   (url, site_key(url), url, site_key(url)))
        feed = db.execute("SELECT id FROM feeds WHERE url=?", (url,)).fetchone()[0]
        store.subscribe_in_transaction(feed, keywords)
    elif kind in ("read", "star", "save"):
        article = operation["article"]
        if type(article) is not int or article <= 0:
            raise ValueError("Invalid article")
        if kind == "save":
            db.execute("""INSERT OR IGNORE INTO mobile_saves(article)
                          SELECT id FROM articles WHERE id=? AND saved_path IS NULL""", (article,))
        else:
            value = operation["value"]
            if type(value) is not bool:
                raise ValueError("Invalid state")
            column = "is_read" if kind == "read" else "starred"
            db.execute(f"UPDATE articles SET {column}=? WHERE id=?", (value, article))
    else:
        raise ValueError("Unknown action")


def reading_text(markup):
    root = parse_html(markup)
    blocks = {"p", "br", "div", "li", "blockquote", "pre", "h1", "h2", "h3", "h4", "h5", "figcaption", "tr"}
    for node in root.iter():
        if node.tag in blocks:
            node.tail = "\n\n" + (node.tail or "")
    paragraphs = (" ".join(part.split()) for part in root.text_content().split("\n\n"))
    return "\n\n".join(part for part in paragraphs if part)[:100000]


def mobile_title(row):
    # An OPML title may contain the original link before URL normalization.
    site = row.pop("site_key")
    title = row.pop("feed_title")
    lower = title.lower()
    return site if "https://" in lower or "http://" in lower else title


def exchange(store, request):
    db = store.db
    library = db.execute("SELECT uid FROM mobile_library").fetchone()[0]
    mode = request["action"]
    if mode == "identify":
        return {"library": library, "version": 1}
    if request.get("library") != library:
        raise ValueError("Different desktop library")
    if mode == "apply":
        actions = request["operations"]
        if not isinstance(actions, list) or len(actions) > 100:
            raise ValueError("Invalid batch")
        with db:
            for operation in actions:
                apply(store, operation)
        return {"accepted": len(actions)}
    if mode != "page" or type(request.get("after")) is not int or request["after"] < 0:
        raise ValueError("Invalid page")
    after = request["after"]
    items = [dict(row) for row in db.execute("""
        SELECT a.id, a.title, a.url, f.title feed_title, f.site_key,
               COALESCE(a.published,a.first_seen) published,
               substr(COALESCE(NULLIF(a.full_html,''),a.feed_html),1,500000) markup,
               a.is_read, a.starred, CASE WHEN a.saved_path IS NOT NULL THEN 'archived'
                 WHEN q.error<>'' THEN 'retrying' WHEN q.article IS NOT NULL THEN 'queued' ELSE '' END save,
               (SELECT group_concat(subscription_id) FROM matches WHERE article_id=a.id) subscriptions
        FROM articles a JOIN feeds f ON f.id=a.feed_id LEFT JOIN mobile_saves q ON q.article=a.id
        WHERE a.id>? AND (EXISTS (SELECT 1 FROM matches m WHERE m.article_id=a.id)
              OR a.starred OR a.saved_path IS NOT NULL OR q.article IS NOT NULL)
        ORDER BY a.id LIMIT 16""", (after,))]
    for item in items:
        item["source"] = mobile_title(item)
        item["body"] = reading_text(item.pop("markup"))
    result = {"articles": items, "more": len(items) == 16}
    if after == 0:
        result["feeds"] = [dict(row) for row in db.execute("""
            SELECT s.id, f.title feed_title, f.site_key, f.url, s.filter, s.paused
            FROM subscriptions s
            JOIN feeds f ON f.id=s.feed_id ORDER BY f.title COLLATE NOCASE,s.id""")]
        for feed in result["feeds"]:
            feed["title"] = mobile_title(feed)
            feed["url"] = origin(feed["url"])
    return result


def private_file(path, data):
    temp = path.with_suffix(".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    os.replace(temp, path)


def identity(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    pem = folder / "server.pem"
    if not pem.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DailyNews Desktop")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
                .sign(key, hashes.SHA256()))
        private_file(pem, cert.public_bytes(serialization.Encoding.PEM) +
                     key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    cert = x509.load_pem_x509_certificate(pem.read_bytes())
    token_path = folder / "access"
    if not token_path.exists():
        private_file(token_path, secrets.token_urlsafe(32).encode())
    return pem, cert.fingerprint(hashes.SHA256()).hex(), token_path.read_text()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        auth = self.headers.get("Authorization", "").encode()
        if self.path == "/pair":
            if not self.server.consume_code(auth):
                self.send_error(403)
                return
            self.send_json({"key": self.server.token})
            return
        if self.path != "/sync" or not secrets.compare_digest(auth, ("Bearer " + self.server.token).encode()):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 1_000_000:
                raise ValueError("Invalid request size")
            request = json.loads(self.rfile.read(length))
            with closing(Store(self.server.db_path)) as store:
                response = exchange(store, request)
            if request["action"] == "identify":
                response["revision"] = self.server.revision()
            if request["action"] == "apply":
                self.server.changed.set()
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            self.send_error(400)
            return
        except sqlite3.Error:
            self.send_error(503)
            return
        self.send_json(response)

    def send_json(self, response):
        body = json.dumps(response, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        if len(body) > 2048 and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, compresslevel=2)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LanServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

    def __init__(self, address, subnet, path, *, port=PORT):
        self.subnet = subnet
        self.db_path = path
        self.slots = threading.BoundedSemaphore(6)
        self.changed = threading.Event()
        pem, self.pin, self.token = identity(Path(path).parent / "phone-sync")
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(pem)
        super().__init__((address, port), Handler)
        self.epoch = uuid4().hex
        self.revision_lock = threading.Lock()
        self.pairing_lock = threading.Lock()
        self.code = None
        self.monitor = sqlite3.connect(path, check_same_thread=False)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def verify_request(self, sock, address):
        return ip_address(address[0]) in self.subnet and self.slots.acquire(blocking=False)

    def process_request_thread(self, sock, address):
        try:
            sock.settimeout(12)
            with self.context.wrap_socket(sock, server_side=True) as secure:
                self.finish_request(secure, address)
        except (OSError, TimeoutError):
            pass
        finally:
            sock.close()
            self.slots.release()

    def revision(self):
        with self.revision_lock:
            return f"{self.epoch}-{self.monitor.execute('PRAGMA data_version').fetchone()[0]}"

    def pairing_link(self):
        host, port = self.server_address
        with self.pairing_lock:
            self.code = secrets.token_urlsafe(32)
            self.expires = time.monotonic() + 300
            return "dailynews://pair?" + urlencode(dict(host=host, port=port, pin=self.pin, code=self.code))

    def consume_code(self, auth):
        with self.pairing_lock:
            if (not self.code or time.monotonic() >= self.expires
                    or not secrets.compare_digest(auth, ("Bearer " + self.code).encode())):
                return False
            self.code = None
            return True

    def cancel_pairing(self):
        with self.pairing_lock:
            self.code = None

    def stop(self):
        self.cancel_pairing()
        self.shutdown()
        self.server_close()
        with self.revision_lock:
            self.monitor.close()
