package app.dailynews;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import java.util.*;
import org.json.*;

final class Library extends SQLiteOpenHelper {
    private static Library instance;
    static synchronized Library get(Context ctx) {
        if (instance == null)
            instance = new Library(ctx.getApplicationContext());
        return instance;
    }
    private Library(Context ctx) {
        super(ctx, "library.db", null, 1);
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
        throw new IllegalStateException("Unexpected library version");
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
        SQLiteDatabase db = getWritableDatabase();
        op.put("uid", UUID.randomUUID().toString());
        db.beginTransaction();
        try {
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
                db.execSQL("INSERT INTO stage_feeds VALUES(?,?,?,?,?)",
                    new Object[] {f.getLong("id"), f.getString("title"), f.getString("url"),
                        f.getString("filter"), f.getInt("paused")});
            }
            JSONArray items = page.getJSONArray("articles");
            for (int i = 0; i < items.length(); i++) {
                JSONObject a = items.getJSONObject(i);
                long id = a.getLong("id");
                db.execSQL("INSERT INTO stage_articles VALUES(?,?,?,?,?,?,?,?,?)",
                    new Object[] {id, a.getString("title"), a.getString("source"), a.getString("url"),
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
    void finish(List<JSONObject> sent, String library, String pairing, String revision) throws JSONException {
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
            setMeta("pairing", pairing);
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
