package app.dailynews;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.*;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import org.json.*;

final class Library extends SQLiteOpenHelper {
    private static Library instance;
    static synchronized Library get(Context ctx) {
        if (instance == null)
            instance = new Library(ctx.getApplicationContext());
        return instance;
    }
    private Library(Context ctx) {
        super(ctx, "library.db", null, 3);
    }
    @Override
    public void onConfigure(SQLiteDatabase db) {
        try (Cursor c = db.rawQuery("PRAGMA secure_delete=ON", null)) {
            c.moveToFirst();
        }
    }
    @Override
    public void onCreate(SQLiteDatabase db) {
        for (String prefix : new String[] {"", "stage_"}) {
            db.execSQL("CREATE TABLE " + prefix
                + ("articles(id INTEGER PRIMARY KEY,title TEXT,source TEXT,url TEXT,body TEXT,published "
                   + "INTEGER,is_read INTEGER,starred INTEGER,save TEXT)"));
            db.execSQL("CREATE TABLE " + prefix
                + "feeds(id INTEGER PRIMARY KEY,title TEXT,url TEXT,filter TEXT,paused INTEGER)");
            db.execSQL(
                "CREATE TABLE " + prefix + "members(feed INTEGER,article INTEGER,PRIMARY KEY(feed,article))");
        }
        db.execSQL("CREATE TABLE pending(uid TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)");
        db.execSQL("CREATE TABLE meta(name TEXT PRIMARY KEY, value TEXT)");
    }
    @Override
    public void onUpgrade(SQLiteDatabase db, int from, int to) {
        // Discard incomplete pages and request a fresh snapshot after migration.
        for (String table : new String[] {"stage_articles", "stage_feeds", "stage_members"})
            db.delete(table, null, null);
        db.delete("meta", "name='revision'", null);
        db.execSQL("UPDATE articles SET source='Subscription' "
            + "WHERE source LIKE '%https://%' OR source LIKE '%http://%'");
        try (Cursor c = db.rawQuery("SELECT id,url FROM feeds", null)) {
            while (c.moveToNext()) {
                String origin = origin(c.getString(1));
                db.execSQL("UPDATE feeds SET title=CASE WHEN title=url OR title LIKE '%https://%' "
                    + "OR title LIKE '%http://%' THEN ? ELSE title END,url=? WHERE id=?",
                    new Object[] {origin, origin, c.getLong(0)});
            }
        }
    }
    private static String label(String title, String fallback) {
        String lower = title.toLowerCase(Locale.ROOT);
        return lower.contains("https://") || lower.contains("http://") ? fallback : title;
    }
    static String origin(String url) {
        try {
            URI uri = URI.create(url);
            if (uri.getHost() != null && ("https".equalsIgnoreCase(uri.getScheme())
                    || "http".equalsIgnoreCase(uri.getScheme())))
                return uri.getScheme().toLowerCase(Locale.ROOT) + "://" + uri.getHost()
                    + (uri.getPort() < 0 ? "" : ":" + uri.getPort());
        } catch (IllegalArgumentException ignored) {
        }
        return "";
    }
    String meta(String key) {
        try (Cursor c =
                 getReadableDatabase().rawQuery("SELECT value FROM meta WHERE name=?", new String[] {key})) {
            return c.moveToFirst() ? c.getString(0) : "";
        }
    }
    void setMeta(String key, String value) {
        getWritableDatabase().execSQL("INSERT OR REPLACE INTO meta VALUES(?,?)", new Object[] {key, value});
    }
    private static final String PAIRING_ALIAS = "dailynews.pairing";
    private SecretKey pairingKey(boolean create) throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(PAIRING_ALIAS, null);
        if (key != null || !create)
            return key;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(PAIRING_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }
    private String encryptPairing(String link) throws GeneralSecurityException, IOException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, pairingKey(true));
        byte[] encrypted = cipher.doFinal(link.getBytes(StandardCharsets.UTF_8));
        return "v1:" + Base64.getEncoder().encodeToString(cipher.getIV()) + ":"
            + Base64.getEncoder().encodeToString(encrypted);
    }
    synchronized String pairing() {
        String value = meta("pairing");
        if (value.isEmpty())
            return "";
        try {
            if (value.startsWith("dailynews://pair?")) {
                setMeta("pairing", encryptPairing(value));
                return value;
            }
            String[] parts = value.split(":");
            if (parts.length != 3 || !parts[0].equals("v1"))
                return "";
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, pairingKey(false),
                new GCMParameterSpec(128, Base64.getDecoder().decode(parts[1])));
            return new String(cipher.doFinal(Base64.getDecoder().decode(parts[2])), StandardCharsets.UTF_8);
        } catch (GeneralSecurityException | IOException | IllegalArgumentException e) {
            // Never use plaintext if the Keystore is unavailable. Allow re-pairing.
            return "";
        }
    }
    synchronized void savePairing(String library, String link) throws GeneralSecurityException, IOException {
        String encrypted = encryptPairing(link);
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            setMeta("pairing", encrypted);
            setMeta("library", library);
            setMeta("revision", "");
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
    int pendingCount() {
        try (Cursor c = getReadableDatabase().rawQuery("SELECT count(*) FROM pending", null)) {
            c.moveToFirst();
            return c.getInt(0);
        }
    }
    List<JSONObject> pending() throws JSONException {
        List<JSONObject> result = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT payload FROM pending ORDER BY rowid", null)) {
            while (c.moveToNext()) result.add(new JSONObject(c.getString(0)));
        }
        return result;
    }
    void enqueue(JSONObject op) throws JSONException {
        enqueue(op, null);
    }
    void enqueue(JSONObject op, String replace) throws JSONException {
        SQLiteDatabase db = getWritableDatabase();
        op.put("uid", UUID.randomUUID().toString());
        db.beginTransaction();
        try {
            if (replace != null)
                db.delete("pending", "uid=?", new String[] {replace});
            db.execSQL("INSERT INTO pending VALUES(?,?)", new Object[] {op.getString("uid"), op.toString()});
            overlay(db, op);
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
    private void overlay(SQLiteDatabase db, JSONObject op) throws JSONException {
        String kind = op.getString("kind");
        if (kind.equals("feed"))
            return;
        long id = op.getLong("article");
        if (kind.equals("save"))
            db.execSQL("UPDATE articles SET save='pending' WHERE id=? AND save=''", new Object[] {id});
        else {
            String field = kind.equals("star") ? "starred" : "is_read";
            db.execSQL("UPDATE articles SET " + field + "=? WHERE id=?",
                new Object[] {op.getBoolean("value") ? 1 : 0, id});
        }
    }
    void acknowledgeFeeds(JSONArray batch) throws JSONException {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (int i = 0; i < batch.length(); i++) {
                JSONObject op = batch.getJSONObject(i);
                if ("feed".equals(op.getString("kind"))) {
                    db.delete("pending", "uid=?", new String[] {op.getString("uid")});
                    setMeta("revision", "");
                }
            }
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
    void startStage() {
        SQLiteDatabase db = getWritableDatabase();
        for (String name : new String[] {"articles", "feeds", "members"})
            db.delete("stage_" + name, null, null);
    }
    void stage(JSONObject page) throws JSONException {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            JSONArray feeds = page.optJSONArray("feeds");
            for (int i = 0; feeds != null && i < feeds.length(); i++) {
                JSONObject f = feeds.getJSONObject(i);
                String url = f.getString("url"), title = f.getString("title"), origin = origin(url);
                db.execSQL("INSERT INTO stage_feeds VALUES(?,?,?,?,?)",
                    new Object[] {f.getLong("id"), label(title, origin), origin,
                        f.getString("filter"), f.getInt("paused")});
            }
            JSONArray items = page.getJSONArray("articles");
            for (int i = 0; i < items.length(); i++) {
                JSONObject a = items.getJSONObject(i);
                long id = a.getLong("id");
                db.execSQL("INSERT INTO stage_articles VALUES(?,?,?,?,?,?,?,?,?)",
                    new Object[] {id, a.getString("title"), label(a.getString("source"), "Subscription"),
                        a.getString("url"),
                        a.getString("body"), a.getLong("published"), a.getInt("is_read"), a.getInt("starred"),
                        a.getString("save")});
                if (!a.isNull("subscriptions"))
                    for (String feed : a.getString("subscriptions").split(","))
                        db.execSQL(
                            "INSERT INTO stage_members VALUES(?,?)", new Object[] {Long.parseLong(feed), id});
            }
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
    void finish(List<JSONObject> sent, String library, String revision) throws JSONException {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (String table : new String[] {"articles", "feeds", "members"}) {
                db.delete(table, null, null);
                db.execSQL("INSERT INTO " + table + " SELECT * FROM stage_" + table);
                db.delete("stage_" + table, null, null);
            }
            for (JSONObject op : sent) db.delete("pending", "uid=?", new String[] {op.getString("uid")});
            for (JSONObject op : pending()) overlay(db, op);
            setMeta("revision", revision);
            setMeta("library", library);
            setMeta("last", Long.toString(System.currentTimeMillis()));
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }
    Cursor articles(String scope, long feed) {
        String condition = "1";
        String[] args = null;
        switch (scope) {
            case "Unread":
                condition = "is_read=0";
                break;
            case "Stars":
                condition = "starred=1";
                break;
            case "Save list":
                condition = "save<>''";
                break;
            case "Feed":
                condition = "id IN (SELECT article FROM members WHERE feed=?)";
                args = new String[] {Long.toString(feed)};
                break;
        }
        return getReadableDatabase().rawQuery(
            "SELECT id AS _id,title,source,published,is_read,starred,save FROM articles WHERE " + condition
                + " ORDER BY published DESC,id DESC",
            args);
    }
    Cursor article(long id) {
        return getReadableDatabase().rawQuery(
            "SELECT * FROM articles WHERE id=?", new String[] {Long.toString(id)});
    }
    Cursor feeds() {
        return getReadableDatabase().rawQuery(
            "SELECT * FROM feeds ORDER BY title COLLATE NOCASE,filter", null);
    }
}
