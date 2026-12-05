"""The three-pane reader and its application actions."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QSplitter,
    QStackedWidget, QSystemTrayIcon, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from . import mobile, opml, phone_dialog
from .archive import ArchiveJob
from .demo import DEMO_URL
from .dialogs import DiscoverPanel, Preferences, button, icon_from_bytes, label
from .render import ReaderPage, ReaderProfile, article_document, document
from .service import LibraryService
from .theme import DARK, LIGHT, app_icon, stylesheet
from .widgets import ARTICLE_DATA, ArticleDelegate


DATA = Qt.ItemDataRole.UserRole
SMART_VIEWS = {"all": "All", "unread": "Unread", "starred": "Starred", "saved": "Saved"}
SMART_ICONS = {"all": "▤", "unread": "●", "starred": "☆", "saved": "▣"}
SCOPE_COUNT = {"all": "all_count", "unread": "unread", "starred": "starred", "saved": "saved"}


def pane(name, margins=(0, 0, 0, 0)):
    widget = QWidget(objectName=name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(0)
    return widget, layout


class MainWindow(QMainWindow):
    def __init__(self, store, db_path, settings, default_archive):
        super().__init__()
        self.store, self.settings, self.default_archive = store, settings, default_archive
        self.service = LibraryService(store, settings, self)
        self.profile = ReaderProfile(db_path, QApplication.instance())
        self.archive_jobs = {}
        self.db_path = db_path
        self.phone_server = None
        mobile.initialize(store.db)
        self.quit_requested = False
        self.close_when_saved = False
        self.expanded = set(settings.value("ui/expanded", [], type=list))
        self.collapsed = set(settings.value("ui/collapsed", [], type=list))
        value = settings.value("ui/scope", ["all", None])
        self.scope = tuple(value) if isinstance(value, list) and len(value) == 2 else ("all", None)
        if self.scope[0] not in {*SMART_VIEWS, "subscription", "site"}:
            self.scope = ("all", None)
        if self.scope[0] == "subscription":
            try:
                self.scope = ("subscription", int(self.scope[1]))
            except (TypeError, ValueError):
                self.scope = ("all", None)
        self.article_id = None
        self.render_signature = None
        self.reader_message = ""
        self.page_document = QUrl()
        self.page_loaded = False
        self.restoring_scroll = False
        self.scroll_write = None
        self.sidebar_signature = None
        self.list_signature = None
        self.dark = False

        self.setWindowTitle("DailyNews")
        self.setWindowIcon(app_icon())
        self.resize(1260, 790)
        self.setMinimumSize(830, 615)
        root, layout = pane("shell")
        self.setCentralWidget(root)
        layout.addWidget(self.build_chrome())
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.reader = self.build_reader()
        self.stack.addWidget(self.reader)
        self.discovery = DiscoverPanel(store, self.service)
        self.stack.addWidget(self.discovery)
        self.discovery.changed.connect(self.library_changed)
        self.discovery.added.connect(self.subscription_added)
        self.discovery.import_clicked.connect(self.import_opml)
        self.discovery.export_clicked.connect(self.export_opml)

        status_bar, status_layout = pane("status", (20, 6, 20, 6))
        status_row = QHBoxLayout()
        self.status_label = label("", "muted")
        status_row.addWidget(self.status_label, 1)
        self.offline_label = label("", "warning")
        status_row.addWidget(self.offline_label)
        status_layout.addLayout(status_row)
        layout.addWidget(status_bar)
        self.status_bar = status_bar

        self.scroll_timer = QTimer(self, singleShot=True, interval=280)
        self.scroll_timer.timeout.connect(self.commit_scroll)
        self.search_timer = QTimer(self, singleShot=True, interval=160)
        self.search_timer.timeout.connect(self.update_list)
        self.search.textChanged.connect(lambda: self.search_timer.start())
        self.service.changed.connect(self.library_changed)
        self.service.article_ready.connect(self.article_ready)
        self.service.archive_ready.connect(self.begin_pdf)
        self.service.status.connect(self.show_status)
        self.tray = QSystemTrayIcon(self)
        self.tray_menu = QMenu(self)
        self.tray_menu.addAction("Open DailyNews", self.show_window)
        self.tray_menu.addAction("Refresh feeds", self.service.refresh_all)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)

        geometry = settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        splitter_state = settings.value("window/columns")
        if splitter_state:
            self.splitter.restoreState(splitter_state)
        else:
            self.splitter.setSizes([214, 326, 720])

        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _value: self.update_theme())
        self.apply_preferences()
        self.library_changed()
        selection = settings.value("ui/article", 0, type=int)
        if selection and self.store.article(selection):
            self.open_article(selection, mark=False)
        else:
            self.render_article()
        self.install_actions()
        self.phone_timer = QTimer(self, interval=2000)
        self.phone_timer.timeout.connect(self.process_phone)
        self.phone_timer.start()
        if address := settings.value("mobile/address", ""):
            try:
                phone_dialog.enable(self, address)
            except (OSError, ValueError) as error:
                self.show_status(f"Phone sync · {error}")

    def build_chrome(self):
        chrome = QWidget(objectName="chrome")
        bar = QHBoxLayout(chrome)
        bar.setContentsMargins(19, 9, 17, 9)
        bar.setSpacing(8)
        logo = label("")
        logo.setPixmap(app_icon().pixmap(29, 29))
        bar.addWidget(logo)
        bar.addWidget(label("DailyNews", "brand"))
        bar.addSpacing(22)
        self.reader_nav = button("Reader", "ghost")
        self.reader_nav.clicked.connect(self.show_reader)
        bar.addWidget(self.reader_nav)
        self.discover_nav = button("Discover && Subscribe", "ghost")
        self.discover_nav.clicked.connect(self.show_discover)
        self.discover_nav.setToolTip("Discover & Subscribe (Ctrl+L)")
        bar.addWidget(self.discover_nav)
        bar.addStretch()
        refresh = button("↻  Refresh")
        refresh.setToolTip("Refresh active feeds (Ctrl+R)")
        refresh.clicked.connect(self.service.refresh_all)
        bar.addWidget(refresh)
        menu_button = QToolButton(text="Settings")
        menu_button.setToolTip("Settings and library actions")
        menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(menu_button)
        menu.addAction("Preferences…", self.show_preferences)
        menu.addAction("Phone sync…", lambda: phone_dialog.phone_dialog(self))
        menu.addSeparator()
        menu.addAction("Import OPML…", self.import_opml)
        menu.addAction("Export OPML…", self.export_opml)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        menu_button.setMenu(menu)
        bar.addWidget(menu_button)
        self.set_navigation(discover=False)
        return chrome

    def set_navigation(self, *, discover):
        for control, active in ((self.reader_nav, not discover), (self.discover_nav, discover)):
            control.setProperty("variant", "primary" if active else "ghost")
            control.style().unpolish(control)
            control.style().polish(control)

    def build_reader(self):
        container, wrapper = pane("readerPage")
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        wrapper.addWidget(self.splitter)

        sidebar, side_layout = pane("sidebar", (12, 12, 12, 12))
        sidebar.setMinimumWidth(158)
        bar = QHBoxLayout()
        bar.setContentsMargins(5, 0, 0, 8)
        bar.addWidget(label("Library", "panelTitle"))
        bar.addStretch()
        add = button("+", "ghost")
        add.setToolTip("Discover & Subscribe")
        add.setAccessibleName("Add subscription")
        add.clicked.connect(self.show_discover)
        bar.addWidget(add)
        side_layout.addLayout(bar)
        self.tree = QTreeWidget(columnCount=2, headerHidden=True)
        self.tree.setAccessibleName("Library views and subscriptions")
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(self.select_scope)
        self.tree.itemExpanded.connect(lambda item: self.remember_expansion(item, True))
        self.tree.itemCollapsed.connect(lambda item: self.remember_expansion(item, False))
        side_layout.addWidget(self.tree, 1)
        self.splitter.addWidget(sidebar)

        list_pane, list_layout = pane("listPane")
        list_pane.setMinimumWidth(208)
        list_header = QVBoxLayout()
        list_header.setContentsMargins(17, 14, 17, 11)
        list_header.setSpacing(8)
        list_title_row = QHBoxLayout()
        list_title_row.setSpacing(8)
        self.list_title = label("All", "panelTitle")
        self.list_title.setMinimumWidth(0)
        list_title_row.addWidget(self.list_title, 1)
        self.article_count = label("", "muted")
        list_title_row.addWidget(self.article_count)
        list_header.addLayout(list_title_row)
        self.search = QLineEdit(placeholderText="Search articles", clearButtonEnabled=True)
        self.search.setAccessibleName("Search articles in this view")
        self.search.returnPressed.connect(self.open_first_match)
        list_header.addWidget(self.search)
        self.mark_all_button = button("Mark all as read")
        self.mark_all_button.setToolTip("Mark all articles in this view or search result as read")
        self.mark_all_button.clicked.connect(self.mark_all_read)
        list_header.addWidget(self.mark_all_button, alignment=Qt.AlignmentFlag.AlignRight)
        list_layout.addLayout(list_header)
        self.article_stack = QStackedWidget()
        self.article_list = QListWidget(objectName="articleList")
        self.article_list.setAccessibleName("Article list")
        self.article_list.setUniformItemSizes(True)
        self.article_list.setMouseTracking(True)
        self.article_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.article_list.setItemDelegate(ArticleDelegate(self.article_list, lambda: self.dark))
        self.article_list.itemClicked.connect(lambda item: self.open_article(item.data(DATA)))
        self.article_list.itemActivated.connect(lambda item: self.open_article(item.data(DATA)))
        self.article_stack.addWidget(self.article_list)
        self.list_empty = label("No articles", "muted", wrap=True)
        self.list_empty.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.list_empty.setContentsMargins(16, 38, 16, 14)
        self.article_stack.addWidget(self.list_empty)
        list_layout.addWidget(self.article_stack, 1)
        self.splitter.addWidget(list_pane)

        reader_pane, reader_layout = pane("readerPane")
        reader_pane.setMinimumWidth(440)
        toolbar = QWidget(objectName="readerHeader")
        controls = QHBoxLayout(toolbar)
        controls.setContentsMargins(13, 9, 13, 9)
        controls.setSpacing(6)
        self.read_mode = label("", "muted")
        controls.addWidget(self.read_mode, 1)
        self.read_button = button("✓", "ghost")
        self.read_button.clicked.connect(self.toggle_read)
        controls.addWidget(self.read_button)
        self.star_button = button("☆", "ghost")
        self.star_button.clicked.connect(self.toggle_star)
        controls.addWidget(self.star_button)
        self.text_button = QToolButton(text="Aa")
        self.text_button.setAccessibleName("Article appearance")
        self.text_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        text_menu = QMenu(self.text_button)
        text_menu.addAction("Increase text size", lambda: self.adjust_font(1))
        text_menu.addAction("Decrease text size", lambda: self.adjust_font(-1))
        text_menu.addSeparator()
        for theme in ("System", "Light", "Dark"):
            text_menu.addAction(f"{theme} theme", lambda name=theme: self.set_theme(name.lower()))
        self.text_button.setMenu(text_menu)
        controls.addWidget(self.text_button)

        self.open_pdf_button = button("Open PDF")
        self.open_pdf_button.clicked.connect(self.open_pdf)
        controls.addWidget(self.open_pdf_button)
        self.save_button = button("Save as PDF", "primary")
        self.save_button.setToolTip("Archive the current article (P)")
        self.save_button.clicked.connect(self.save_pdf)
        controls.addWidget(self.save_button)
        reader_layout.addWidget(toolbar)

        self.web = QWebEngineView()
        self.web.setAccessibleName("Article content")
        self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.web_page = ReaderPage(self.profile, self.web)
        self.web.setPage(self.web_page)
        self.web_page.loadFinished.connect(self.page_ready)
        self.web_page.scrollPositionChanged.connect(self.scroll_changed)
        reader_layout.addWidget(self.web, 1)
        self.splitter.addWidget(reader_pane)
        for column, factor in enumerate((0, 0, 1)):
            self.splitter.setStretchFactor(column, factor)
        return container

    def install_actions(self):
        for key, callback in (
            ("Ctrl+L", self.show_discover), ("Ctrl+R", self.service.refresh_all),
            ("Ctrl+F", self.focus_search), ("Ctrl+,", self.show_preferences),
            ("Ctrl+Q", self.quit), ("Ctrl++", lambda: self.adjust_font(1)),
            ("Ctrl+-", lambda: self.adjust_font(-1)),
        ):
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(callback)
            self.addAction(action)

        self.reader_shortcuts = []
        for key, callback in (
            ("J", lambda: self.move_selection(1)), ("Down", lambda: self.move_selection(1)),
            ("K", lambda: self.move_selection(-1)), ("Up", lambda: self.move_selection(-1)),
            ("O", self.open_selection), ("M", self.toggle_read),
            ("S", self.toggle_star), ("P", self.save_pdf),
        ):
            shortcut = QShortcut(QKeySequence(key), self.reader)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self.reader_shortcuts.append(shortcut)
        QApplication.instance().focusChanged.connect(self.update_shortcuts)

    def update_shortcuts(self, _old, focused):
        for shortcut in self.reader_shortcuts:
            shortcut.setEnabled(not isinstance(focused, QLineEdit))

    def focus_search(self):
        self.show_reader()
        self.search.setFocus()
        self.search.selectAll()

    def show_discover(self):
        self.stack.setCurrentWidget(self.discovery)
        self.set_navigation(discover=True)
        self.discovery.update_subscriptions()
        self.discovery.url.setFocus()
        self.discovery.url.selectAll()

    def show_reader(self):
        self.stack.setCurrentWidget(self.reader)
        self.set_navigation(discover=False)
        self.article_list.setFocus()

    def subscription_added(self, sub_id):
        if self.store.subscription(sub_id):
            self.set_scope(("subscription", sub_id))

    def library_changed(self):
        self.update_sidebar()
        self.update_list()
        self.discovery.update_subscriptions()
        self.update_tray()
        self.render_article()

    def update_sidebar(self):
        subs = self.store.subscriptions()
        counts = self.store.counts()
        site_counts = self.store.site_counts()
        signature = tuple(tuple(sub) for sub in subs), tuple(counts), tuple(site_counts.items())
        if signature == self.sidebar_signature:
            return
        self.sidebar_signature = signature
        scroll = self.tree.verticalScrollBar().value()
        with QSignalBlocker(self.tree):
            self.tree.clear()
            self.scope_items = {}
            for kind, name in SMART_VIEWS.items():
                count = counts[SCOPE_COUNT[kind]]
                self.add_scope((" " + SMART_ICONS[kind] + "  " + name, str(count)), (kind, None), name)
            if subs:
                sources = QTreeWidgetItem(["Sources"])
                sources.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = QFont()
                font.setWeight(QFont.Weight.DemiBold)
                sources.setFont(0, font)
                self.tree.addTopLevelItem(sources)
                groups = {}
                for sub in subs:
                    key = sub["site_key"]
                    outer = groups.setdefault(key, [])
                    outer.append(sub)
                for key, members in groups.items():
                    first = members[0]
                    title = first["title"]
                    group = self.add_scope((title, str(site_counts.get(key, 0))), ("site", key), title)
                    icon = icon_from_bytes(first["icon"])
                    group.setIcon(0, icon if not icon.isNull() else app_icon())
                    for sub in members:
                        text = sub["filter"] or "All articles"
                        if sub["feed_id"] != first["feed_id"]:
                            text = sub["title"] + " · " + text
                        caption = text + (" · Paused" if sub["paused"] else "")
                        item = self.add_scope(
                            (caption, str(sub["unread"])), ("subscription", sub["id"]), text, group
                        )
                        item.setToolTip(0, sub["error"] or caption)
                    group.setExpanded(key in self.expanded or key not in self.collapsed)
            if self.scope not in self.scope_items:
                self.scope = ("all", None)
            self.tree.setCurrentItem(self.scope_items[self.scope])
            self.tree.verticalScrollBar().setValue(scroll)

    def add_scope(self, texts, key, name, parent=None):
        item = QTreeWidgetItem(list(texts))
        item.setData(0, DATA, key)
        item.setData(0, DATA + 1, name)
        item.setToolTip(0, name)
        item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self.scope_items[key] = item
        return item

    def remember_expansion(self, item, expanded):
        scope = item.data(0, DATA)
        if not scope or scope[0] != "site":
            return
        if expanded:
            self.expanded.add(scope[1])
            self.collapsed.discard(scope[1])
        else:
            self.collapsed.add(scope[1])
            self.expanded.discard(scope[1])

    def select_scope(self, item, _previous):
        key = item.data(0, DATA) if item else None
        if key:
            self.set_scope(tuple(key))

    def set_scope(self, scope):
        if self.scope == scope or scope not in self.scope_items:
            return
        self.commit_scroll()
        self.scope = scope
        with QSignalBlocker(self.tree):
            self.tree.setCurrentItem(self.scope_items[scope])
        self.article_id = None
        self.reader_message = ""
        self.service.load_for_reader(None)
        self.list_signature = None
        self.update_list(reset=True)
        self.render_article()

    def update_list(self, *, reset=False):
        search = self.search.text().strip()
        articles = [dict(row) for row in self.store.articles(self.scope, search)]
        count = len(articles)
        self.mark_all_button.setEnabled(any(not article["is_read"] for article in articles))
        if self.scope[0] == "unread" and self.article_id and not search and not (
            any(article["id"] == self.article_id for article in articles)
        ):
            current = self.store.article(self.article_id)
            if current is not None and self.store.badges(self.article_id):
                articles.append(dict(current))
                articles.sort(key=lambda article: (article["published"] or article["first_seen"], article["id"]), reverse=True)
        active_scope = self.scope_items.get(self.scope)
        name = active_scope.data(0, DATA + 1) if active_scope else "All"
        shown = self.list_title.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, max(110, self.article_list.width() - 110))
        self.list_title.setText(shown)
        self.list_title.setToolTip(name)
        self.article_count.setText(f"{count} article{'s' if count != 1 else ''}")
        self.list_empty.setText(
            "No matching articles." if search else {
                "unread": "You’re all caught up.",
                "starred": "Star articles to find them here.",
                "saved": "Save an article as a PDF to find it here.",
                "subscription": "No articles match this subscription yet.",
            }.get(self.scope[0], "No articles yet. Discover a feed to get started.")
        )
        signature = (self.scope, search, tuple(
            tuple(article[key] for key in ("id", "title", "published", "first_seen", "is_read", "starred", "saved_path", "source"))
            for article in articles
        ))
        if signature == self.list_signature and not reset:
            return
        self.list_signature = signature
        selection = self.article_list.currentItem()
        selected_id = selection.data(DATA) if selection and not reset else self.article_id
        scroll = self.article_list.verticalScrollBar().value() if not reset else 0
        with QSignalBlocker(self.article_list):
            self.article_list.clear()
            selected_row = -1
            for row, article in enumerate(articles):
                item = QListWidgetItem(article["title"])
                item.setData(DATA, article["id"])
                item.setData(ARTICLE_DATA, article)
                item.setToolTip(article["title"])
                self.article_list.addItem(item)
                if article["id"] == selected_id:
                    selected_row = row
            if articles:
                self.article_list.setCurrentRow(max(0, selected_row))
                self.article_list.verticalScrollBar().setValue(scroll)
            self.article_stack.setCurrentWidget(self.article_list if articles else self.list_empty)

    def move_selection(self, direction):
        if self.article_list.count():
            next_row = min(self.article_list.count() - 1, max(0, self.article_list.currentRow() + direction))
            self.article_list.setCurrentRow(next_row)
            self.article_list.setFocus()
            self.article_list.scrollToItem(self.article_list.currentItem())

    def open_selection(self):
        item = self.article_list.currentItem()
        if item:
            self.open_article(item.data(DATA))

    def open_first_match(self):
        self.update_list()
        if self.article_list.count():
            self.show_reader()
            self.open_selection()

    @property
    def read_rule(self):
        return self.settings.value("reader/readRule", "open")

    def open_article(self, article_id, *, mark=True):
        article = self.store.article(article_id)
        if article is None:
            return
        self.commit_scroll()
        if self.article_id != article_id:
            self.reader_message = ""
        self.article_id = article_id
        if mark and self.read_rule == "open" and not article["is_read"]:
            self.store.mark_read(article_id, True)
            self.update_sidebar()
            self.update_tray()
        self.service.load_for_reader(article_id)
        self.update_list()
        for index in range(self.article_list.count()):
            if self.article_list.item(index).data(DATA) == article_id:
                self.article_list.setCurrentRow(index)
                break
        self.render_article()

    def render_article(self):
        article = self.store.article(self.article_id) if self.article_id else None
        theme = (self.dark, self.settings.value("appearance/fontSize", 19, type=int), not self.service.offline)
        self.star_button.setEnabled(article is not None)
        self.read_button.setEnabled(article is not None)
        self.save_button.setEnabled(article is not None and self.article_id not in self.archive_jobs)
        self.open_pdf_button.setVisible(bool(article and article["saved_path"]))
        if article:
            self.open_pdf_button.setToolTip(article["saved_path"] or "")
            self.star_button.setText("★" if article["starred"] else "☆")
            self.star_button.setToolTip("Remove star (S)" if article["starred"] else "Star article (S)")
            self.star_button.setAccessibleName(self.star_button.toolTip())
            read_label = "Mark unread (M)" if article["is_read"] else "Mark read (M)"
            self.read_button.setToolTip(read_label)
            self.read_button.setAccessibleName(read_label)
            self.read_button.setText("✓" if article["is_read"] else "○")
            loading = self.service.is_loading(self.article_id) or self.service.reader_pending
            mode = "Fetching article…" if loading else ("Full article" if article["full_html"] else "Feed copy")
            self.read_mode.setText(mode)
            self.read_mode.setToolTip(self.reader_message)
            self.save_button.setText("Saving…" if self.article_id in self.archive_jobs else "Save as PDF")
            signature = (
                self.article_id, theme, article["title"], article["source"], article["url"],
                article["published"], article["full_html"], article["feed_html"], article["saved_path"],
                tuple(self.store.badges(self.article_id)),
            )
            if signature == self.render_signature:
                return
            page = article_document(self.store, article, dark=theme[0], font_size=theme[1], online=theme[2])
        else:
            self.read_mode.clear()
            self.save_button.setText("Save as PDF")
            signature = (None, theme)
            if signature == self.render_signature:
                return
            page = document("DailyNews", '<main class="empty"><h1>Choose an article</h1>'
                            '<p>Select a title from the list to start reading.</p></main>',
                            dark=theme[0], font_size=theme[1], online=False)

        self.commit_scroll()
        self.render_signature = signature
        self.page_loaded = False
        self.restoring_scroll = False
        self.profile.library.discard(self.page_document)
        self.page_document = self.profile.library.add(page)
        self.web_page.load(self.page_document)

    def article_ready(self, article_id, error):
        if article_id == self.article_id:
            self.reader_message = error
            # Images may have become available while the HTML remained the same.
            self.render_signature = None
            self.render_article()

    def page_ready(self, success):
        if not success or self.web_page.url() != self.page_document:
            return
        self.page_loaded = True
        if self.article_id:
            article = self.store.article(self.article_id)
            if article and (article["scroll_x"] or article["scroll_y"]):
                self.restoring_scroll = True
                url = self.page_document

                def restored(_value):
                    if url == self.page_document:
                        self.restoring_scroll = False

                self.web_page.runJavaScript(
                    f"window.scrollTo({float(article['scroll_x'])}, {float(article['scroll_y'])})", 1, restored
                )

    def scroll_changed(self, point):
        if not self.article_id or not self.page_loaded or self.restoring_scroll:
            return
        self.scroll_write = self.article_id, point.x(), point.y()
        self.scroll_timer.start()
        bottom = self.web_page.contentsSize().height() - self.web.height()
        if self.read_rule == "scroll" and self.read_mode.text() != "Fetching article…" and (
            point.y() > 0 and bottom - point.y() <= 14
        ):
            article = self.store.article(self.article_id)
            if article and not article["is_read"]:
                self.store.mark_read(self.article_id, True)
                self.library_changed()

    def commit_scroll(self):
        if self.scroll_write is not None:
            self.store.set_scroll(*self.scroll_write)
            self.scroll_write = None

    def toggle_read(self):
        article = self.store.article(self.article_id) if self.article_id else None
        if article is not None:
            self.store.mark_read(self.article_id, not article["is_read"])
            self.library_changed()

    def mark_all_read(self):
        count = self.store.mark_all_read(self.scope, self.search.text().strip())
        self.library_changed()
        if count:
            self.show_status(f"Marked {count} article{'s' if count != 1 else ''} as read.")

    def toggle_star(self):
        if self.article_id:
            self.store.toggle_star(self.article_id)
            self.library_changed()

    def save_pdf(self):
        if self.article_id and self.article_id not in self.archive_jobs:
            self.archive_jobs[self.article_id] = None
            self.render_article()
            self.show_status("Preparing the article for PDF…")
            self.service.prepare_archive(self.article_id)

    def process_phone(self):
        if self.phone_server and self.phone_server.changed.is_set():
            self.phone_server.changed.clear()
            self.library_changed()
        if self.archive_jobs or self.close_when_saved or self.quit_requested:
            return
        row = self.store.db.execute("""
            SELECT q.article FROM mobile_saves q JOIN articles a ON a.id=q.article
            WHERE q.retry_after<=unixepoch() AND a.saved_path IS NULL
            ORDER BY q.retry_after,q.article LIMIT 1""").fetchone()
        if row:
            self.archive_jobs[row[0]] = None
            self.service.prepare_archive(row[0])

    def begin_pdf(self, article_id):
        article = self.store.article(article_id)
        folder = self.settings.value("archive/directory", str(self.default_archive))
        try:
            job = ArchiveJob(self.store, self.profile, article, Path(folder).expanduser().absolute(), self)
        except (OSError, ValueError, RuntimeError) as error:
            self.pdf_done(article_id, "", str(error))
            return
        self.archive_jobs[article_id] = job
        job.finished.connect(self.pdf_done)
        job.start()

    def pdf_done(self, article_id, path, error):
        self.archive_jobs.pop(article_id, None)
        if error:
            with self.store.db:
                self.store.db.execute("UPDATE mobile_saves SET retry_after=unixepoch()+300,error=? WHERE article=?",
                                      (error, article_id))
            self.show_status(f"PDF save failed · {error}")
        else:
            self.store.mark_saved(article_id, Path(path))
            with self.store.db:
                self.store.db.execute("DELETE FROM mobile_saves WHERE article=?", (article_id,))
            self.show_status(f"Saved to {path}")
        self.library_changed()
        if self.close_when_saved and not self.archive_jobs:
            QTimer.singleShot(0, self, self.close)

    def open_pdf(self):
        article = self.store.article(self.article_id) if self.article_id else None
        if article and article["saved_path"]:
            path = Path(article["saved_path"])
            if not path.is_file():
                self.show_status(f"PDF moved or deleted · {path}")
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_status(self, message):
        self.status_label.setToolTip(message)
        self.status_label.setText(
            self.status_label.fontMetrics().elidedText(message, Qt.TextElideMode.ElideRight, max(300, self.width() - 150))
        )

    def apply_preferences(self):
        self.offline_label.setText("Offline" if self.service.offline else "")
        self.update_theme()
        self.update_tray()
        self.service.load_for_reader(self.article_id)
        self.render_article()

    def update_theme(self):
        value = self.settings.value("appearance/theme", "system")
        dark = value == "dark" or (value == "system" and (
            QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        ))
        self.dark = dark
        self.setStyleSheet(stylesheet(dark))
        self.web_page.setBackgroundColor(QColor((DARK if dark else LIGHT)["paper"]))
        self.render_article()

    def set_theme(self, name):
        self.settings.setValue("appearance/theme", name)
        self.update_theme()

    def adjust_font(self, amount):
        size = self.settings.value("appearance/fontSize", 19, type=int)
        self.settings.setValue("appearance/fontSize", max(13, min(33, size + amount)))
        self.render_article()

    def show_preferences(self):
        current_interval = self.service.interval
        dialog = Preferences(self.settings, self.default_archive, QSystemTrayIcon.isSystemTrayAvailable(), self)
        if dialog.exec():
            if self.service.interval != current_interval:
                self.store.reset_refresh_intervals(self.service.interval)
            self.apply_preferences()
            self.service.tick()

    def import_opml(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import subscriptions", "", "OPML files (*.opml *.xml);;All files (*)")
        if not path:
            return
        try:
            num = self.store.import_subscriptions(opml.read_opml(Path(path)))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "OPML import", str(error))
        else:
            self.library_changed()
            self.show_status(f"Imported {num} subscription{'s' if num != 1 else ''}.")

    def export_opml(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export subscriptions", "dailynews.opml", "OPML files (*.opml)")
        if not path:
            return
        try:
            opml.write_opml(Path(path), (sub for sub in self.store.export_subscriptions()
                                          if sub["url"] != DEMO_URL))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "OPML export", str(error))
        else:
            self.show_status(f"Exported subscriptions to {path}")

    def update_tray(self):
        if not self.settings.value("window/tray", False, type=bool) or not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.hide()
            return
        count = self.store.unread_count()
        self.tray.setIcon(app_icon("99+" if count > 99 else str(count) if count else ""))
        self.tray.setToolTip(f"DailyNews · {count} unread")
        if not self.tray.isVisible():
            self.tray.show()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def quit(self):
        self.quit_requested = True
        self.close()

    def persist(self):
        self.commit_scroll()
        for key, value in (
            ("ui/scope", list(self.scope)), ("ui/article", self.article_id or 0),
            ("ui/expanded", sorted(self.expanded)), ("ui/collapsed", sorted(self.collapsed)),
            ("window/geometry", self.saveGeometry()), ("window/columns", self.splitter.saveState()),
        ):
            self.settings.setValue(key, value)
        self.settings.sync()

    def closeEvent(self, event):
        self.persist()
        if self.tray.isVisible() and not self.quit_requested:
            event.ignore()
            self.hide()
        elif self.archive_jobs:
            self.close_when_saved = True
            self.show_status("Waiting for the PDF archive to finish…")
            event.ignore()
        else:
            super().closeEvent(event)
            if self.quit_requested:
                # A window hidden in the tray cannot trigger Qt's last-window quit.
                QTimer.singleShot(0, QApplication.instance().quit)
