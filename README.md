# DailyNews

DailyNews is a native RSS and Atom reader for CachyOS and Arch Linux. It keeps a local library of articles and turns the article you are reading into a PDF with one click.

## Install on CachyOS or Arch Linux

The reader keeps articles available after their feed changes and lets you archive selected articles as PDFs. From the repository root, install the bundled pacman package.

```sh
sudo pacman -U ./release/dailynews-0.3.1-1-any.pkg.tar.zst
```

If you downloaded the package on its own, pass its absolute path to `pacman -U`. Then open **DailyNews** from the application menu or run `dailynews`.

When upgrading from Feedsmith, quit the reader and accept the package replacement when pacman prompts. DailyNews opens your existing Feedsmith library, settings, and PDF archive in place. The old `feedsmith` command also launches DailyNews.

To build from source, place the bundled `dailynews-0.3.1.tar.gz` alongside `PKGBUILD`, then run:

```sh
sudo pacman -S --needed base-devel
makepkg -si
```

Qt selects the display backend for the current session. Use `QT_QPA_PLATFORM=wayland dailynews` to select Wayland explicitly or `QT_QPA_PLATFORM=xcb dailynews` to select X11. The Wayland Qt platform plugin must be present. The article pane uses software rendering by default for consistent behavior across both backends. The package uses the native Qt and Python packages from the distribution.

The recipe and `.SRCINFO` are included for AUR publication. The package is distributed locally with this release. To make `paru -S dailynews` available publicly, publish the source archive at a stable HTTPS URL, update the recipe's `url` and `source`, regenerate `.SRCINFO` using `makepkg --printsrcinfo`, and publish the recipe to the AUR.

For Python development outside the distro package, use Python 3.12 or newer and a virtual environment:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
dailynews
```

## Subscribe and read

1. Open **Discover & Subscribe** and paste a website or direct feed link. Try `https://omarchy.org`. DailyNews checks the supplied URL, publisher links, and common feed paths.
2. Choose a feed, preview its titles, and click **Subscribe**. Add the same feed with another filter to get another view. Use commas, pipes, or `OR` between case-insensitive terms. Spaces within a term form a phrase. A blank filter includes every entry.
3. Open **Reader**. Click a source to merge its subscriptions or click a filter to see just its matches. **All** shows one copy of each matched article per feed, with combined filter labels. **Unread**, **Starred**, and **Saved** are views of the same library.

The preview evaluates the content supplied by the feed. Filtered subscriptions check publisher pages in the background for additional matches. Article search uses SQLite FTS5 and searches titles and cached article text within the current view. Publisher pages are read through a local article renderer. On retrieval or extraction failure, the reader shows the feed copy. Publications can limit the content available through either route.

Use **Mark all as read** below the search box to clear unread articles in the current view. If a search is active, the button applies to those results. Choose **All** with an empty search box to mark the entire library as read.

Use **Edit** in Discover & Subscribe to change a filter or the feed's refresh interval. The interval applies to subscriptions sharing the feed. A paused subscription keeps its matches and stops receiving updates until resumed. Active feeds refresh on a staggered schedule, every 15 minutes by default, using conditional requests where supported.

The first launch includes three offline help articles in **DailyNews Journal**. You can delete this subscription after reading it. Use **Import OPML** to add the bundled `sample.opml`, which includes Omarchy and three filtered 404 Media subscriptions. OPML export preserves feed addresses and DailyNews's optional filter, pause, and interval settings.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `j` / `k` or `↓` / `↑` | Move through the article list |
| `o` or `Enter` in the article list | Open the selected article |
| `m` | Toggle read or unread |
| `s` | Toggle the star |
| `p` | Save the open article as a PDF |
| `Ctrl+L` | Open Discover & Subscribe |
| `Ctrl+F` | Focus article search |
| `Ctrl+R` | Refresh active feeds |
| `Ctrl++` / `Ctrl+-` | Adjust article text size |
| `Ctrl+,` | Open Preferences |
| `Ctrl+Q` | Quit DailyNews |

## PDF archives and offline reading

**Save as PDF** opens a separate print layout with text, cached pictures, and linked video thumbnails or video cards. Every page includes the retrieval date and a clickable source URL when available. Files use `YYYY-MM-DD — Source — Title.pdf`, with a suffix if a file already has that name. **Saved** lists archived articles. Use **Open PDF** to open their copies in the system PDF viewer.

Cached articles and downloaded images remain available offline. Supported direct video files play in the article while online. Hosted embeds open from a thumbnail or link in the default browser. **Work offline** in Preferences suspends new discovery, refresh, extraction, and video playback requests.

Preferences also control the archive folder, article font size, theme, and mark-read behavior. Enable the tray to keep refreshing after closing the window on a desktop that supports system trays. **Quit** exits from the tray.

New installations use the following locations.

| Location | Contents |
| --- | --- |
| `~/.config/dailynews/settings.ini` | Settings, active view, selected article, sidebar expansion, and column sizes |
| `~/.local/share/dailynews/library.sqlite3` | Feeds, subscriptions, cached articles and images, read/star state, PDF paths, and article scroll positions |
| `~/Documents/DailyNews/` | Default archive, under the desktop's configured Documents directory |

DailyNews honors `XDG_CONFIG_HOME` and `XDG_DATA_HOME`. To back up the library, quit DailyNews and copy the settings and data directories along with any archived PDFs.

## Tests

Run `python -m unittest discover -s tests -v` from the source directory. The core tests use fixtures and in-memory HTTP responses.

## Android companion

Install the signed DailyNews APK on Android 11 or newer. For automatic updates, open **Obtainium → Add app**, paste `https://github.com/CallMeBakugo/DailyNews`, and choose **Add**. You can also download the APK from the [DailyNews releases](https://github.com/CallMeBakugo/DailyNews/releases).

1. For new pairings, install desktop DailyNews 0.3.1 or newer. Earlier bundled desktop packages produce incompatible links. Existing pairings continue to work. Open **Settings → Phone sync**, choose the computer's home LAN address and select **Enable phone sync**.
2. With both devices on the same home network, open **Menu → Pair desktop → Scan QR code** on Android. Allow camera access and point it at the desktop QR, or paste the pairing link into the same dialog. Keep the desktop dialog open. Its code works once and expires after five minutes. Tap **Pair and sync**.
3. Open a story to read its cached text. **Star**, **Mark unread**, and **Save for desktop** work offline. Under **Feeds → Add feed**, enter a direct RSS or Atom URL and an optional keyword filter. You can also share a feed URL to DailyNews from your browser.
4. Leave the desktop app running, including in the tray. **Menu → Sync now** transfers changes immediately on home Wi-Fi. The phone also checks on launch, on Wi-Fi reconnect while open, and periodically when Android allows background work. The desktop processes the Save list using its existing PDF archive folder. The phone shows pending, queued, retrying, or archived status.

Phone sync is off by default. It uses certificate-pinned HTTPS on port 48736, binds to your selected private IPv4 address, and accepts connections from that subnet. The phone checks that the desktop is on the local Wi-Fi subnet and uses Android’s default route, including any VPN policy. A VPN must allow access to the home LAN. If your desktop firewall filters inbound connections, allow this port from your home subnet. Select **Disable sync and revoke pairing** to invalidate the link. If the desktop address changes, enable sync on the new address and scan the new code.

The desktop supplies subscription filters and matching stories, with up to 100,000 characters of cached text per story. Opening the original is optional. Read and star changes use the last edit applied to the desktop. The phone retains its outgoing changes until a successful sync, and a retry cannot apply the same action twice.

### Build the APK

Set `ANDROID_HOME` to an Android SDK with platform 36 and build-tools 36.0.0, or set `DAILYNEWS_BUILD_TOOLS` to the build-tools directory. Use JDK 17 or newer. The build fetches and verifies ZXing Core 3.5.4 for offline QR scanning. Set `ZXING_JAR` to a local copy to build offline. Run `android/build.sh --unsigned /absolute/path/DailyNews.apk` for an unsigned build. For a signed build, set `DAILYNEWS_KEYSTORE` to the release keystore with alias `dailynews`, then omit `--unsigned`.
