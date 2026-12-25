package app.dailynews;

import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.*;
import android.os.*;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import java.text.DateFormat;
import java.util.*;
import org.json.*;

public final class MainActivity extends Activity {
    Palette palette;
    Library library;
    LinearLayout root;
    CursorAdapter adapter;
    ListView list;
    String scope = "Latest", feedName = "", message = "";
    long article = -1, feed = -1, lastAttempt = 0;
    int listPosition = 0, listTop = 0, readerY = 0;
    ScrollView readerScroll, feedScroll;
    boolean pairingDialog;
    final Handler handler = new Handler(Looper.getMainLooper());
    final Runnable onWifi = () -> {
        String link = library.pairing();
        if (!link.isEmpty() && !pairingDialog && !Sync.busy.get()
            && (library.pendingCount() > 0 || System.currentTimeMillis() - lastSync() > 60000)) {
            try {
                Sync.requireHomeWifi(this, new Sync.Peer(link));
                sync(link, false);
            } catch (java.io.IOException ignored) {
            }
        }
    };
    final ConnectivityManager.NetworkCallback wifiChanges = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onLinkPropertiesChanged(Network network, LinkProperties properties) {
            handler.removeCallbacks(onWifi);
            handler.postDelayed(onWifi, 1500);
        }
    };
    @Override
    protected void onStart() {
        super.onStart();
        NetworkRequest request =
            new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build();
        getSystemService(ConnectivityManager.class).registerNetworkCallback(request, wifiChanges, handler);
    }
    @Override
    protected void onStop() {
        getSystemService(ConnectivityManager.class).unregisterNetworkCallback(wifiChanges);
        handler.removeCallbacks(onWifi);
        super.onStop();
    }
    @Override
    public void onCreate(Bundle state) {
        palette = Palette.load(this);
        super.onCreate(state);
        library = Library.get(this);
        if (state != null) {
            article = state.getLong("article", -1);
            scope = state.getString("scope", "Latest");
            feed = state.getLong("feed", -1);
            feedName = state.getString("feedName", "");
            listPosition = state.getInt("position");
            listTop = state.getInt("top");
            readerY = state.getInt("readerY");
        }
        draw();
        if (state == null)
            handleIntent(getIntent());
    }
    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
    }
    void handleIntent(Intent intent) {
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            String value = intent.getStringExtra(Intent.EXTRA_TEXT);
            if (value != null)
                addFeed(value);
        }
    }
    @Override
    protected void onResume() {
        super.onResume();
        String link = library.pairing();
        if (!link.isEmpty()) {
            SyncJob.schedule(this);
            long now = System.currentTimeMillis();
            if (!pairingDialog && !Sync.busy.get() && now - lastAttempt > 60000 && now - lastSync() > 60000)
                sync(link, false);
        }
    }
    long lastSync() {
        String s = library.meta("last");
        return s.isEmpty() ? 0 : Long.parseLong(s);
    }
    void remember() {
        if (list != null) {
            listPosition = list.getFirstVisiblePosition();
            View top = list.getChildAt(0);
            listTop = top == null ? 0 : top.getTop();
        }
        if (readerScroll != null)
            readerY = readerScroll.getScrollY();
    }
    @Override
    protected void onSaveInstanceState(Bundle b) {
        super.onSaveInstanceState(b);
        remember();
        b.putLong("article", article);
        b.putString("scope", scope);
        b.putLong("feed", feed);
        b.putString("feedName", feedName);
        b.putInt("position", listPosition);
        b.putInt("top", listTop);
        b.putInt("readerY", readerY);
    }
    @Override
    protected void onDestroy() {
        if (adapter != null)
            adapter.changeCursor(null);
        super.onDestroy();
    }
    @Override
    public void onBackPressed() {
        if (article != -1) {
            article = -1;
            readerY = 0;
            draw();
        } else if (scope.equals("Feed"))
            section("Feeds");
        else if (!scope.equals("Latest"))
            section("Latest");
        else
            super.onBackPressed();
    }
    int dp(float value) {
        return Math.round(getResources().getDisplayMetrics().density * value);
    }
    LinearLayout column() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }
    LinearLayout row() {
        LinearLayout l = new LinearLayout(this);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }
    void pad(View v, int x, int y) {
        v.setPadding(dp(x), dp(y), dp(x), dp(y));
    }
    TextView text(String s, int size, int color, boolean serif) {
        TextView v = new TextView(this);
        v.setText(s);
        v.setTextSize(size);
        v.setTextColor(color);
        v.setTypeface(serif ? Typeface.SERIF : Typeface.create("sans-serif", Typeface.NORMAL));
        return v;
    }
    void grow(LinearLayout parent, View child) {
        parent.addView(child, new LinearLayout.LayoutParams(0, -2, 1));
    }
    void fill(LinearLayout parent, View child) {
        parent.addView(child, new LinearLayout.LayoutParams(-1, 0, 1));
    }
    void rule(LinearLayout parent) {
        View line = new View(this);
        line.setBackgroundColor(palette.divider);
        parent.addView(line, -1, dp(1));
    }
    TextView action(String title, Runnable click) {
        TextView t = text(title, 14, palette.accent, false);
        t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        t.setGravity(Gravity.CENTER);
        t.setMinHeight(dp(48));
        pad(t, 10, 0);
        android.util.TypedValue value = new android.util.TypedValue();
        getTheme().resolveAttribute(android.R.attr.selectableItemBackground, value, true);
        t.setBackgroundResource(value.resourceId);
        t.setFocusable(true);
        t.setOnClickListener(v -> click.run());
        return t;
    }
    void section(String target) {
        scope = target;
        article = -1;
        listPosition = listTop = readerY = 0;
        draw();
    }
    void draw() {
        if (adapter != null) {
            adapter.changeCursor(null);
            adapter = null;
        }
        list = null;
        readerScroll = null;
        feedScroll = null;
        root = column();
        root.setBackgroundColor(palette.background);
        root.setOnApplyWindowInsetsListener((v, i) -> {
            android.graphics.Insets inset =
                i.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(inset.left, inset.top, inset.right, inset.bottom);
            return i;
        });
        getWindow().setDecorFitsSystemWindows(false);
        setContentView(root);
        LinearLayout header = row();
        pad(header, 12, 2);
        root.addView(header);
        if (article != -1 || scope.equals("Feed"))
            header.addView(action("‹ Back", this::onBackPressed));
        TextView brand = text("DailyNews", 32, palette.foreground, true);
        pad(brand, 6, 4);
        grow(header, brand);
        TextView menu = action("Menu", () -> {});
        menu.setOnClickListener(v -> menu(v));
        header.addView(menu);
        rule(root);
        if (article != -1) {
            reader();
            return;
        }
        HorizontalScrollView strip = new HorizontalScrollView(this);
        strip.setHorizontalScrollBarEnabled(false);
        LinearLayout tabs = row();
        pad(tabs, 6, 0);
        strip.addView(tabs);
        root.addView(strip);
        for (String name : new String[] {"Latest", "Unread", "Stars", "Save list", "Feeds"}) {
            TextView tab = action(name, () -> section(name));
            tabs.addView(tab);
            if (scope.equals(name) || (name.equals("Feeds") && scope.equals("Feed"))) {
                tab.setTextColor(palette.background);
                GradientDrawable shape = new GradientDrawable();
                shape.setColor(palette.accent);
                shape.setCornerRadius(dp(6));
                tab.setMinHeight(dp(40));
                tab.setBackground(shape);
                strip.post(() -> strip.smoothScrollTo(Math.max(0, tab.getLeft() - dp(80)), 0));
            }
        }
        rule(root);
        LinearLayout titleRow = row();
        pad(titleRow, 16, 7);
        root.addView(titleRow);
        TextView title = text(scope.equals("Feed") ? feedName
                : scope.equals("Latest")           ? "Latest stories"
                                                   : scope,
            24, palette.foreground, true);
        grow(titleRow, title);
        if (scope.equals("Feeds"))
            titleRow.addView(action("Add feed", () -> addFeed("")));
        if (scope.equals("Feeds"))
            feedList();
        else
            storyList();
        rule(root);
        footer();
    }
    void menu(View anchor) {
        PopupMenu menu = new PopupMenu(this, anchor);
        for (String s : new String[] {"Sync now", "Pair desktop", "Add feed", "Theme"}) menu.getMenu().add(s);
        menu.setOnMenuItemClickListener(i -> {
            switch (i.getTitle().toString()) {
                case "Sync now":
                    String link = library.pairing();
                    if (link.isEmpty())
                        pair("");
                    else
                        sync(link, true);
                    break;
                case "Pair desktop":
                    pair("");
                    break;
                case "Theme":
                    chooseTheme();
                    break;
                default:
                    addFeed("");
            }
            return true;
        });
        menu.show();
    }
    void chooseTheme() {
        Palette.Choice[] choices = Palette.Choice.values();
        String[] labels = new String[choices.length];
        for (int i = 0; i < choices.length; i++)
            labels[i] = choices[i].label;
        new AlertDialog.Builder(this)
            .setTitle("Theme")
            .setSingleChoiceItems(labels, palette.choice.ordinal(), (dialog, index) -> {
                dialog.dismiss();
                if (choices[index] != palette.choice) {
                    remember();
                    int feedY = feedScroll == null ? 0 : feedScroll.getScrollY();
                    palette = Palette.select(this, choices[index]);
                    draw();
                    if (feedScroll != null && feedY > 0) {
                        ScrollView scroll = feedScroll;
                        scroll.post(() -> scroll.scrollTo(0, feedY));
                    }
                }
            })
            .setNegativeButton("Cancel", null)
            .show();
    }
    void empty(String title, String detail, String button, Runnable fn) {
        LinearLayout box = column();
        box.setGravity(Gravity.CENTER);
        pad(box, 32, 12);
        TextView head = text(title, 24, palette.foreground, true);
        head.setGravity(Gravity.CENTER);
        box.addView(head);
        TextView hint = text(detail, 15, palette.secondary, false);
        hint.setGravity(Gravity.CENTER);
        pad(hint, 0, 10);
        box.addView(hint);
        if (button != null)
            box.addView(action(button, fn));
        fill(root, box);
    }
    void footer() {
        long last = lastSync();
        int pending = library.pendingCount();
        String summary = message.isEmpty()
            ? (last == 0 ? "Offline library"
                         : ("Synced "
                               + DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT)
                                   .format(new Date(last))))
            : message;
        if (pending > 0)
            summary += " · " + pending + " pending";
        TextView t = text(summary, 12, palette.secondary, false);
        pad(t, 18, 8);
        root.addView(t);
    }
    static String s(Cursor c, String field) {
        return c.getString(c.getColumnIndexOrThrow(field));
    }
    static long n(Cursor c, String field) {
        return c.getLong(c.getColumnIndexOrThrow(field));
    }
    String saveLabel(String status) {
        switch (status) {
            case "pending":
                return "On Save list";
            case "queued":
                return "Queued on desktop";
            case "archived":
                return "Archived on desktop";
            case "retrying":
                return "Desktop will retry";
            default:
                return "";
        }
    }
    void storyList() {
        Cursor stories = library.articles(scope, feed);
        if (stories.getCount() == 0) {
            stories.close();
            if (library.pairing().isEmpty())
                empty("Read your desktop library",
                    "Pair once on home Wi-Fi to bring articles here for offline reading.", "Pair desktop",
                    () -> pair(""));
            else if (scope.equals("Save list"))
                empty("Your Save list is empty", "Open an article and tap Save for desktop to queue its PDF.",
                    null, null);
            else
                empty("No stories here",
                    scope.equals("Stars") ? "Star an article to find it here."
                                          : "Stories appear here after they match this view.",
                    null, null);
            return;
        }
        list = new ListView(this);
        list.setDivider(null);
        list.setCacheColorHint(Palette.LIST_CACHE_HINT);
        adapter = new CursorAdapter(this, stories, 0) {
            public View newView(Context ctx, Cursor c, ViewGroup p) {
                LinearLayout wrap = column(), box = column();
                pad(box, 18, 12);
                wrap.addView(box);
                box.addView(text("", 12, palette.accent, false));
                box.addView(text("", 22, palette.foreground, true));
                rule(wrap);
                return wrap;
            }
            public void bindView(View view, Context ctx, Cursor c) {
                LinearLayout box = (LinearLayout) ((LinearLayout) view).getChildAt(0);
                String meta = s(c, "source") + "  ·  "
                    + DateFormat.getDateInstance(DateFormat.SHORT)
                          .format(new Date(n(c, "published") * 1000L));
                if (n(c, "starred") != 0)
                    meta += "  ★";
                if (n(c, "is_read") == 0)
                    meta += "  ·  Unread";
                if (scope.equals("Save list"))
                    meta += "  ·  " + saveLabel(s(c, "save"));
                TextView detail = (TextView) box.getChildAt(0);
                detail.setText(meta);
                detail.setTextColor(n(c, "is_read") == 0 ? palette.accent : palette.secondary);
                TextView title = (TextView) box.getChildAt(1);
                title.setText(s(c, "title"));
                title.setTypeface(Typeface.SERIF, n(c, "is_read") == 0 ? Typeface.BOLD : Typeface.NORMAL);
            }
        };
        list.setAdapter(adapter);
        fill(root, list);
        list.setSelectionFromTop(listPosition, listTop);
        list.setOnItemClickListener((p, v, pos, id) -> {
            remember();
            article = id;
            readerY = 0;
            try (Cursor c = library.article(id)) {
                if (c.moveToFirst() && n(c, "is_read") == 0)
                    change("read", true);
            }
            draw();
        });
    }
    void feedList() {
        feedScroll = new ScrollView(this);
        LinearLayout content = column();
        feedScroll.addView(content);
        fill(root, feedScroll);
        try {
            for (JSONObject op : library.pending())
                if (op.getString("kind").equals("feed")) {
                    String origin = Library.origin(op.getString("url"));
                    boolean review = !origin.startsWith("https://");
                    TextView queued = text((review ? "Tap to enter an HTTPS URL · " : "Pending · ") + origin,
                        15, palette.accent, false);
                    if (review)
                        queued.setOnClickListener(v -> addFeed("", op));
                    pad(queued, 18, 10);
                    content.addView(queued);
                }
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        try (Cursor c = library.feeds()) {
            while (c.moveToNext()) {
                long id = n(c, "id");
                String filter = s(c, "filter");
                String name = s(c, "title") + (filter.isEmpty() ? "" : " · " + filter);
                LinearLayout block = column();
                pad(block, 18, 11);
                block.addView(text(name + (n(c, "paused") == 0 ? "" : " · Paused"), 19, palette.foreground, true));
                block.addView(text(s(c, "url"), 13, palette.secondary, false));
                block.setOnClickListener(v -> {
                    feed = id;
                    feedName = name;
                    section("Feed");
                });
                content.addView(block);
                rule(content);
            }
        }
        if (content.getChildCount() == 0) {
            TextView hint =
                text("Add a feed URL or pair your desktop to see your subscriptions.", 16, palette.secondary, false);
            pad(hint, 18, 16);
            content.addView(hint);
        }
    }
    void change(String kind, boolean value) {
        try {
            library.enqueue(new JSONObject().put("kind", kind).put("article", article).put("value", value));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }
    void reader() {
        try (Cursor c = library.article(article)) {
            if (!c.moveToFirst()) {
                article = -1;
                draw();
                return;
            }
            boolean starred = n(c, "starred") != 0, read = n(c, "is_read") != 0;
            String state = s(c, "save");
            readerScroll = new ScrollView(this);
            LinearLayout page = column();
            pad(page, 22, 16);
            readerScroll.addView(page);
            fill(root, readerScroll);
            page.addView(text(s(c, "source") + "  ·  "
                    + DateFormat.getDateInstance().format(new Date(n(c, "published") * 1000L)),
                14, palette.accent, false));
            TextView title = text(s(c, "title"), 32, palette.foreground, true);
            pad(title, 0, 12);
            page.addView(title);
            rule(page);
            String body = s(c, "body");
            TextView story =
                text(body.isEmpty() ? "This feed supplied a headline only." : body, 20, palette.foreground, true);
            story.setLineSpacing(dp(4), 1f);
            story.setTextIsSelectable(true);
            pad(story, 0, 15);
            page.addView(story);
            String url = s(c, "url");
            if (url.startsWith("https://") || url.startsWith("http://"))
                page.addView(action("Open original", () -> {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                    } catch (ActivityNotFoundException e) {
                        toast("No browser available.");
                    }
                }));
            final ScrollView reading = readerScroll;
            int y = readerY;
            reading.post(() -> reading.scrollTo(0, y));
            rule(root);
            LinearLayout actions = row();
            root.addView(actions);
            grow(actions, action(starred ? "Unstar" : "Star", () -> {
                remember();
                change("star", !starred);
                draw();
            }));
            grow(actions, action(read ? "Mark unread" : "Mark read", () -> {
                remember();
                change("read", !read);
                draw();
            }));
            TextView save = action(state.isEmpty() ? "Save for desktop" : saveLabel(state), () -> {
                remember();
                change("save", true);
                draw();
            });
            save.setEnabled(state.isEmpty());
            grow(actions, save);
        }
    }
    void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }
    void sync(String link, boolean announce) {
        lastAttempt = System.currentTimeMillis();
        message = "Syncing…";
        remember();
        draw();
        Sync.start(this, link, (ok, msg) -> {
            if (ok)
                SyncJob.schedule(getApplicationContext());
            if (isFinishing() || isDestroyed())
                return;
            message = ok ? "" : msg;
            remember();
            draw();
            if (announce)
                toast(msg);
        });
    }
    private static final int SCAN_PAIRING_QR = 451;
    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == SCAN_PAIRING_QR) {
            String link = result == RESULT_OK && data != null ? data.getStringExtra("pair") : null;
            pair(link == null ? "" : link);
        }
    }
    void pair(String suggested) {
        if (pairingDialog)
            return;
        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        input.setHint("Pairing link");
        input.setText(suggested);
        LinearLayout box = column();
        pad(box, 20, 4);
        Button scan = new Button(this);
        scan.setText("Scan QR code");
        box.addView(scan);
        box.addView(input);
        AlertDialog dlg =
            new AlertDialog.Builder(this)
                .setTitle("Pair desktop")
                .setMessage("In DailyNews on your computer, open Settings → Phone sync. Enable sync on your "
                            + "home network. Scan the QR code below that setting, or paste the pairing link here.")
                .setView(box)
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Pair and sync", null)
                .create();
        pairingDialog = true;
        dlg.setOnDismissListener(d -> pairingDialog = false);
        dlg.show();
        scan.setOnClickListener(v -> {
            dlg.dismiss();
            startActivityForResult(new Intent(this, ScanActivity.class), SCAN_PAIRING_QR);
        });
        dlg.getButton(-1).setOnClickListener(v -> {
            String value = input.getText().toString().trim();
            try {
                Sync.Peer.checkCode(value);
            } catch (Exception e) {
                input.setError(e.getMessage());
                return;
            }
            dlg.dismiss();
            sync(value, true);
        });
    }
    void addFeed(String initial) {
        addFeed(initial, null);
    }
    void addFeed(String initial, JSONObject replace) {
        LinearLayout box = column();
        pad(box, 20, 5);
        EditText url = new EditText(this);
        url.setSingleLine();
        url.setHint("RSS or Atom feed URL");
        url.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        url.setText(initial);
        box.addView(url);
        EditText filter = new EditText(this);
        filter.setSingleLine();
        filter.setHint("Keyword filter (optional)");
        if (replace != null)
            filter.setText(replace.optString("filter"));
        box.addView(filter);
        AlertDialog dlg = new AlertDialog.Builder(this)
                              .setTitle("Add feed")
                              .setView(box)
                              .setNegativeButton("Cancel", null)
                              .setPositiveButton("Add", null)
                              .create();
        dlg.show();
        url.requestFocus();
        dlg.getButton(-1).setOnClickListener(v -> {
            String raw = url.getText().toString().trim(), terms = filter.getText().toString().trim();
            try {
                java.net.URI uri = new java.net.URI(raw);
                if (!"https".equalsIgnoreCase(uri.getScheme())
                    || uri.getHost() == null || uri.getUserInfo() != null || uri.getPort() > 65535
                    || raw.length() > 4096)
                    throw new Exception();
            } catch (Exception e) {
                url.setError("Enter a full HTTPS feed URL.");
                return;
            }
            if (terms.length() > 512) {
                filter.setError("Use 512 characters or fewer.");
                return;
            }
            try {
                library.enqueue(new JSONObject().put("kind", "feed").put("url", raw).put("filter", terms),
                    replace == null ? null : replace.getString("uid"));
            } catch (JSONException e) {
                throw new IllegalStateException(e);
            }
            dlg.dismiss();
            section("Feeds");
            toast("Feed queued for your desktop.");
        });
    }
}
