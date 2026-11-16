"""Discover & Subscribe and editable preferences."""

from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .render import format_date
from .store import matches_filter, terms


DATA = Qt.ItemDataRole.UserRole
VERTICAL = Qt.Orientation.Vertical
ROWS = QAbstractItemView.SelectionBehavior.SelectRows


def label(value, name="", wrap=False):
    widget = QLabel(value)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(value, style="", parent=None):
    widget = QPushButton(value, parent)
    if style:
        widget.setProperty("variant", style)
    widget.setAutoDefault(False)
    return widget


def icon_from_bytes(value):
    pixmap = QPixmap()
    if value and pixmap.loadFromData(value):
        return QIcon(pixmap)
    return QIcon()


class DiscoverPanel(QWidget):
    added = Signal(int)
    changed = Signal()
    import_clicked = Signal()
    export_clicked = Signal()

    def __init__(self, store, service, parent=None):
        super().__init__(parent)
        self.setObjectName("discoverPage")
        self.store, self.service = store, service
        self.feeds = []
        self.discovery_id = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 25, 36, 25)
        layout.setSpacing(12)
        layout.addWidget(label("Discover & Subscribe", "pageTitle"))

        self.url = QLineEdit(placeholderText="Paste a website or feed URL, e.g. https://omarchy.org")
        self.url.setAccessibleName("Website or feed URL")
        self.find = button("Find feeds", "primary")
        self.url.returnPressed.connect(self.start_discovery)
        self.find.clicked.connect(self.start_discovery)
        search = QHBoxLayout()
        search.addWidget(self.url, 1)
        search.addWidget(self.find)
        layout.addLayout(search)
        self.message = label("Enter a website or a direct RSS or Atom link.", "muted", wrap=True)
        layout.addWidget(self.message)

        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 3)
        grid.addWidget(label("Feeds found", "sectionTitle"), 0, 0)
        grid.addWidget(label("Recent articles", "sectionTitle"), 0, 1)
        self.candidates = QListWidget(objectName="candidateList")
        self.candidates.setAccessibleName("Discovered feeds")
        self.candidates.currentRowChanged.connect(self.preview_feed)
        self.preview = QListWidget(objectName="previewList")
        self.preview.setAccessibleName("Recent titles and filter matches")
        self.preview.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        grid.addWidget(self.candidates, 1, 0)
        grid.addWidget(self.preview, 1, 1)
        self.keywords = QLineEdit(placeholderText="Optional keywords, e.g. flock OR privacy")
        self.keywords.setAccessibleName("Subscription keyword filter")
        self.keywords.textChanged.connect(self.update_preview)
        self.subscribe = button("Subscribe", "primary")
        self.subscribe.setEnabled(False)
        self.subscribe.clicked.connect(self.subscribe_to_candidate)
        self.keywords.returnPressed.connect(self.subscribe_to_candidate)
        entry = QHBoxLayout()
        entry.setSpacing(8)
        entry.addWidget(label("Filter"))
        entry.addWidget(self.keywords, 1)
        entry.addWidget(self.subscribe)
        grid.addLayout(entry, 2, 1)
        self.match_count = label("", "muted", wrap=True)
        grid.addWidget(self.match_count, 3, 1)
        layout.addLayout(grid, 4)

        subscriptions_header = QHBoxLayout()
        self.subscription_title = label("Subscriptions", "panelTitle")
        subscriptions_header.addWidget(self.subscription_title)
        subscriptions_header.addStretch()
        for name, signal in (("Import OPML", self.import_clicked), ("Export OPML", self.export_clicked)):
            action = button(name)
            action.clicked.connect(signal)
            subscriptions_header.addWidget(action)
        layout.addLayout(subscriptions_header)

        self.table = QTableWidget(0, 5)
        self.table.setAccessibleName("Subscriptions")
        self.table.setHorizontalHeaderLabels(["Feed", "Filter", "Last refresh", "Unread", "Status"])
        self.table.setSelectionBehavior(ROWS)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(33)
        header = self.table.horizontalHeader()
        for column in (0, 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column in (2, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.table.itemDoubleClicked.connect(self.edit_subscription)
        layout.addWidget(self.table, 3)
        actions = QHBoxLayout()
        for name, callback in (
            ("Edit", self.edit_subscription), ("Pause", self.toggle_pause),
            ("Delete", self.delete_subscription),
        ):
            action = button(name, "ghost")
            action.clicked.connect(callback)
            actions.addWidget(action)
            setattr(self, name.lower() + "_action", action)
        actions.addStretch()
        layout.addLayout(actions)
        self.update_subscriptions()

    def start_discovery(self):
        url = self.url.text().strip()
        if not url:
            self.message.setText("Enter a website or feed URL.")
            self.url.setFocus()
            return
        self.discovery_id += 1
        ticket = self.discovery_id
        self.find.setEnabled(False)
        self.feeds = []
        self.candidates.clear()
        self.preview_feed(-1)
        self.message.setText("Looking for RSS and Atom feeds…")

        def done(result, error):
            if ticket != self.discovery_id:
                return
            self.find.setEnabled(True)
            if error:
                self.message.setText(error)
                return
            self.feeds = result
            for feed in self.feeds:
                item = QListWidgetItem(feed.title)
                item.setToolTip(feed.url)
                self.candidates.addItem(item)
            if not self.feeds:
                self.message.setText("No RSS or Atom feeds found. Try the publisher’s direct feed URL.")
            else:
                count = len(self.feeds)
                address = " · " + self.feeds[0].url if count == 1 else ""
                self.message.setText(f"{count} feed{'s' if count != 1 else ''} found{address}")
                self.candidates.setCurrentRow(0)

        self.service.discover(url, done)

    def candidate(self):
        row = self.candidates.currentRow()
        return self.feeds[row] if 0 <= row < len(self.feeds) else None

    def preview_feed(self, _row):
        self.subscribe.setEnabled(self.candidate() is not None)
        self.update_preview()

    def update_preview(self):
        self.preview.clear()
        feed = self.candidate()
        if feed is None:
            self.match_count.clear()
            return
        entries = feed.entries[:16]
        keywords = self.keywords.text()
        matching = 0
        for entry in entries:
            matched = matches_filter(keywords, entry.title, entry.content.text)
            matching += matched
            prefix = ("✓  " if matched else "·  ") if terms(keywords) else ""
            item = QListWidgetItem(prefix + entry.title)
            item.setToolTip(entry.title)
            self.preview.addItem(item)
        if terms(keywords):
            self.match_count.setText(f"{matching} of {len(entries)} preview entries match. Full pages are checked after subscription.")
        else:
            self.match_count.setText("Leave the filter blank to include every article.")

    def subscribe_to_candidate(self):
        feed = self.candidate()
        if feed is None:
            return
        sub_id = self.store.add_feed(feed, self.keywords.text(), self.service.deadline())
        if sub_id is None:
            self.message.setText("This feed already has a subscription with that filter.")
            return
        self.message.setText(f"Subscribed to {feed.title}.")
        self.changed.emit()
        self.added.emit(sub_id)

    def selected_sub(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return self.store.subscription(item.data(DATA)) if item else None

    def update_subscriptions(self):
        previous = self.selected_sub()
        subscriptions = self.store.subscriptions()
        self.subscription_title.setText(f"Subscriptions · {len(subscriptions)}")
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(subscriptions))
            selected = -1
            for row, sub in enumerate(subscriptions):
                refreshed = sub["last_refresh"]
                last_refresh = format_date(refreshed, short=True) if refreshed else "—"
                if refreshed:
                    last_refresh += datetime.fromtimestamp(refreshed).strftime(" %H:%M")
                status = "Paused" if sub["paused"] else ("Refresh failed" if sub["error"] else "Active")
                for col, value in enumerate((sub["title"], sub["filter"] or "All articles",
                                              last_refresh, str(sub["unread"]), status)):
                    item = QTableWidgetItem(value)
                    item.setToolTip(sub["error"] if col == 4 and sub["error"] else value)
                    if col == 0:
                        item.setData(DATA, sub["id"])
                        item.setIcon(icon_from_bytes(sub["icon"]))
                    self.table.setItem(row, col, item)
                if previous and previous["id"] == sub["id"]:
                    selected = row
            if selected >= 0:
                self.table.selectRow(selected)
            else:
                self.table.setCurrentCell(-1, -1)
        self.selection_changed()

    def selection_changed(self):
        sub = self.selected_sub()
        for action in (self.edit_action, self.pause_action, self.delete_action):
            action.setEnabled(sub is not None)
        self.pause_action.setText("Resume" if sub and sub["paused"] else "Pause")

    def edit_subscription(self):
        sub = self.selected_sub()
        if sub is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Edit subscription · {sub['title']}")
        dialog.setMinimumWidth(450)
        form = QFormLayout(dialog)
        keywords = QLineEdit(sub["filter"])
        keywords.setPlaceholderText("All articles")
        interval = QSpinBox(minimum=0, maximum=1440)
        interval.setSpecialValueText("Use default")
        interval.setSuffix(" min")
        interval.setValue(sub["interval_minutes"] or 0)
        paused = QCheckBox("Pause this subscription")
        paused.setChecked(bool(sub["paused"]))
        form.addRow("Keyword filter", keywords)
        form.addRow("Feed refresh", interval)
        form.addRow(label("The refresh interval applies to every subscription using this feed.", "muted", wrap=True))
        form.addRow(paused)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        controls.rejected.connect(dialog.reject)

        def save():
            try:
                self.store.update_subscription(sub["id"], keywords.text(), paused.isChecked(), interval.value() or None)
            except ValueError as error:
                QMessageBox.warning(dialog, "Subscription", str(error))
            else:
                dialog.accept()
                self.changed.emit()

        controls.accepted.connect(save)
        form.addRow(controls)
        dialog.exec()

    def toggle_pause(self):
        sub = self.selected_sub()
        if sub is not None:
            self.store.update_subscription(sub["id"], sub["filter"], not sub["paused"], sub["interval_minutes"])
            self.changed.emit()

    def delete_subscription(self):
        sub = self.selected_sub()
        if sub is None:
            return
        name = f"{sub['title']} · {sub['filter']}" if sub["filter"] else sub["title"]
        choice = QMessageBox.question(
            self, "Delete subscription", f"Delete the subscription for {name}?\nStarred articles and PDF archives are kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        if choice == QMessageBox.StandardButton.Yes:
            self.store.delete_subscription(sub["id"])
            self.changed.emit()


class Preferences(QDialog):
    def __init__(self, settings, default_archive, tray_available, parent):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Feedsmith settings")
        self.setMinimumWidth(510)
        form = QFormLayout(self)
        form.setContentsMargins(24, 24, 24, 20)
        form.setVerticalSpacing(12)

        self.theme = QComboBox()
        for name, value in (("System", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme.addItem(name, value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(settings.value("appearance/theme", "system"))))
        form.addRow("Theme", self.theme)

        self.font_size = QSpinBox(minimum=13, maximum=33, suffix=" px")
        self.font_size.setValue(settings.value("appearance/fontSize", 19, type=int))
        form.addRow("Article text size", self.font_size)

        self.read_rule = QComboBox()
        for name, value in (("On open", "open"), ("On reaching the end", "scroll"), ("Manually", "manual")):
            self.read_rule.addItem(name, value)
        self.read_rule.setCurrentIndex(max(0, self.read_rule.findData(settings.value("reader/readRule", "open"))))
        form.addRow("Mark articles read", self.read_rule)

        self.interval = QSpinBox(minimum=1, maximum=1440, suffix=" min")
        self.interval.setValue(settings.value("network/interval", 15, type=int))
        form.addRow("Default refresh", self.interval)

        self.archive = QLineEdit(settings.value("archive/directory", str(default_archive)))
        browse = button("Browse…")
        browse.clicked.connect(self.browse)
        directory = QHBoxLayout()
        directory.addWidget(self.archive, 1)
        directory.addWidget(browse)
        form.addRow("PDF folder", directory)

        self.tray = QCheckBox("Keep running in the system tray")
        self.tray.setChecked(settings.value("window/tray", False, type=bool))
        self.tray.setEnabled(tray_available)
        if not tray_available:
            self.tray.setToolTip("The current desktop session has no system tray.")
        form.addRow(self.tray)
        self.offline = QCheckBox("Work offline")
        self.offline.setChecked(settings.value("network/offline", False, type=bool))
        form.addRow(self.offline)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        controls.accepted.connect(self.save)
        controls.rejected.connect(self.reject)
        form.addRow(controls)

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "PDF archive folder", self.archive.text())
        if path:
            self.archive.setText(path)

    def save(self):
        folder = self.archive.text().strip()
        if not folder:
            QMessageBox.warning(self, "PDF folder", "Choose an archive folder.")
            return
        for key, value in (
            ("appearance/theme", self.theme.currentData()),
            ("appearance/fontSize", self.font_size.value()),
            ("reader/readRule", self.read_rule.currentData()),
            ("network/interval", self.interval.value()),
            ("archive/directory", folder),
            ("window/tray", self.tray.isChecked()),
            ("network/offline", self.offline.isChecked()),
        ):
            self.settings.setValue(key, value)
        self.accept()
