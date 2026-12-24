package app.dailynews;

import android.content.Context;
import android.net.*;
import android.os.Handler;
import android.os.Looper;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.cert.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.net.ssl.*;
import org.json.*;

final class Sync {
    interface Callback {
        void done(boolean ok, String message);
    }
    static final AtomicBoolean busy = new AtomicBoolean();
    static final class Peer {
        final String host, pin, key;
        final int port;
        final boolean pairing;

        static void checkCode(String link) throws IOException {
            if (!new Peer(link).pairing)
                throw new IOException("Use a one-time code from the updated desktop.");
        }

        Peer(String link) throws IOException {
            Uri u = Uri.parse(link.trim());
            if (!"dailynews".equals(u.getScheme()) || !"pair".equals(u.getHost()))
                throw new IOException("Paste the pairing link from the desktop.");
            host = u.getQueryParameter("host");
            pin = u.getQueryParameter("pin");
            pairing = u.getQueryParameter("code") != null;
            if (pairing && u.getQueryParameter("key") != null)
                throw new IOException("Invalid pairing code.");
            key = u.getQueryParameter(pairing ? "code" : "key");
            try {
                port = Integer.parseInt(u.getQueryParameter("port"));
            } catch (RuntimeException e) {
                throw new IOException("Invalid pairing port.");
            }
            if (host == null || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")
                || !InetAddress.getByName(host).isSiteLocalAddress() || port < 1 || port > 65535
                || pin == null || !pin.matches("[a-f0-9]{64}") || key == null
                || !key.matches("[A-Za-z0-9_-]{43}"))
                throw new IOException("Invalid home network pairing link.");
        }
    }
    static void requireHomeWifi(Context ctx, Peer peer) throws IOException {
        ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
        InetAddress target = InetAddress.getByName(peer.host);
        Network active = cm.getActiveNetwork();
        NetworkCapabilities current = cm.getNetworkCapabilities(active);
        if (current == null || !(current.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                                 || current.hasTransport(NetworkCapabilities.TRANSPORT_VPN)))
            throw new IOException("Connect to your home Wi-Fi before syncing.");
        for (Network net : cm.getAllNetworks()) {
            if (!current.hasTransport(NetworkCapabilities.TRANSPORT_VPN) && !net.equals(active))
                continue;
            NetworkCapabilities caps = cm.getNetworkCapabilities(net);
            LinkProperties props = cm.getLinkProperties(net);
            if (caps == null || props == null || !caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                || !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN))
                continue;
            for (RouteInfo route : props.getRoutes())
                if (!route.hasGateway() && !route.isDefaultRoute() && route.matches(target))
                    return;
        }
        throw new IOException("Connect to the same Wi-Fi as your desktop.");
    }
    static String hex(byte[] data) {
        StringBuilder s = new StringBuilder();
        for (byte b : data) s.append(String.format(Locale.ROOT, "%02x", b & 255));
        return s.toString();
    }
    static SSLContext tls(Peer peer) throws Exception {
        X509TrustManager trust = new X509TrustManager() {
            public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
            public void checkClientTrusted(X509Certificate[] c, String auth) throws CertificateException {
                throw new CertificateException();
            }
            public void checkServerTrusted(X509Certificate[] chain, String auth) throws CertificateException {
                try {
                    if (chain == null || chain.length == 0
                        || !peer.pin.equals(
                            hex(MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded()))))
                        throw new CertificateException("Desktop certificate changed. Pair again.");
                    chain[0].checkValidity();
                } catch (java.security.NoSuchAlgorithmException e) {
                    throw new CertificateException(e);
                }
            }
        };
        SSLContext ssl = SSLContext.getInstance("TLS");
        ssl.init(null, new TrustManager[] {trust}, null);
        return ssl;
    }
    static JSONObject post(Context ctx, Peer peer, SSLContext tls, JSONObject data) throws Exception {
        requireHomeWifi(ctx, peer);
        URL url = new URL("https", peer.host, peer.port, peer.pairing ? "/pair" : "/sync");
        HttpsURLConnection conn = (HttpsURLConnection) url.openConnection(java.net.Proxy.NO_PROXY);
        try {
            conn.setSSLSocketFactory(tls.getSocketFactory());
            // The custom trust manager pins the exact leaf certificate from the QR.
            conn.setHostnameVerifier((host, session) -> host.equals(peer.host));
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(5000);
            conn.setReadTimeout(20000);
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json");
            conn.setRequestProperty("Authorization", "Bearer " + peer.key);
            byte[] bytes = peer.pairing ? new byte[0] : data.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(bytes);
            }
            int status = conn.getResponseCode();
            if (status == 403)
                throw new IOException("Reopen Phone sync on the desktop and scan a new code.");
            if (status != 200)
                throw new IOException("Desktop returned HTTP " + status + ". Changes are retained.");
            try (InputStream in = conn.getInputStream();
                ByteArrayOutputStream buffer = new ByteArrayOutputStream()) {
                byte[] block = new byte[16384];
                int n;
                while ((n = in.read(block)) != -1) {
                    if (buffer.size() + n > 16 * 1024 * 1024)
                        throw new IOException("Sync page too large.");
                    buffer.write(block, 0, n);
                }
                return new JSONObject(buffer.toString("UTF-8"));
            }
        } catch (SSLException e) {
            throw e;
        } catch (SocketException | SocketTimeoutException e) {
            throw new IOException("Cannot reach " + peer.host + ":" + peer.port
                + ". Check desktop Phone sync, the LAN address, and local-network access in your VPN or firewall.", e);
        } finally {
            conn.disconnect();
        }
    }
    static void start(Context ctx, String link, Callback callback) {
        Handler main = new Handler(Looper.getMainLooper());
        if (!busy.compareAndSet(false, true)) {
            main.post(() -> callback.done(false, "A sync is already running."));
            return;
        }
        Context app = ctx.getApplicationContext();
        new Thread(() -> {
            String msg;
            boolean ok = false;
            try {
                synchronize(app, link);
                msg = "Synced with desktop";
                ok = true;
            } catch (Exception e) {
                msg = e.getMessage() == null ? "Desktop unavailable" : e.getMessage();
            } finally {
                busy.set(false);
            }
            final String result = msg;
            final boolean success = ok;
            main.post(() -> callback.done(success, result));
        }, "dailynews-sync").start();
    }
    static void synchronize(Context ctx, String link) throws Exception {
        Library storage = Library.get(ctx);
        Peer peer = new Peer(link);
        SSLContext ssl = tls(peer);
        boolean pairing = peer.pairing;
        if (pairing) {
            String key = post(ctx, peer, ssl, new JSONObject()).getString("key");
            link = new Uri.Builder().scheme("dailynews").authority("pair")
                .appendQueryParameter("host", peer.host).appendQueryParameter("port", Integer.toString(peer.port))
                .appendQueryParameter("pin", peer.pin).appendQueryParameter("key", key).build().toString();
            peer = new Peer(link);
        }
        JSONObject info = post(ctx, peer, ssl, new JSONObject().put("action", "identify"));
        if (info.getInt("version") != 1)
            throw new IOException("Update DailyNews to sync.");
        String library = info.getString("library");
        String previous = storage.meta("library");
        if (!previous.isEmpty() && !previous.equals(library))
            throw new IOException("This phone is paired with a different library.");
        if (pairing)
            storage.savePairing(library, link);
        List<JSONObject> pending = storage.pending();
        // Keep legacy HTTP entries for review without blocking unrelated edits.
        pending.removeIf(op -> "feed".equals(op.optString("kind"))
            && !"https".equalsIgnoreCase(Uri.parse(op.optString("url")).getScheme()));
        String revision = info.optString("revision", "");
        if (!pairing && pending.isEmpty() && !revision.isEmpty() && revision.equals(storage.meta("revision"))) {
            storage.setMeta("last", Long.toString(System.currentTimeMillis()));
            return;
        }
        for (int offset = 0; offset < pending.size(); offset += 60) {
            JSONArray batch = new JSONArray();
            for (int i = offset; i < Math.min(offset + 60, pending.size()); i++) batch.put(pending.get(i));
            JSONObject ack = post(ctx, peer, ssl,
                new JSONObject().put("action", "apply").put("library", library).put("operations", batch));
            if (ack.getInt("accepted") != batch.length())
                throw new IOException("Desktop did not confirm all changes.");
            storage.acknowledgeFeeds(batch);
        }
        storage.startStage();
        long after = 0;
        while (true) {
            JSONObject page = post(ctx, peer, ssl,
                new JSONObject().put("action", "page").put("library", library).put("after", after));
            storage.stage(page);
            if (!page.getBoolean("more"))
                break;
            JSONArray items = page.getJSONArray("articles");
            long next = items.getJSONObject(items.length() - 1).getLong("id");
            if (next <= after)
                throw new IOException("Invalid desktop page.");
            after = next;
        }
        storage.finish(pending, library, revision);
    }
}
