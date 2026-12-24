"""DailyNews's desktop entry point."""

import argparse
import logging
import os
from pathlib import Path
import sqlite3
import sys

from PySide6.QtCore import QCoreApplication, QEvent, QLockFile, QSettings, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .demo import seed
from .render import register_scheme
from .store import Store
from .window import MainWindow


def xdg_path(variable, fallback):
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else Path.home() / fallback


def storage_directory(parent, new_name, legacy_name):
    legacy = parent / legacy_name
    current = parent / new_name
    return legacy if legacy.is_dir() and not current.exists() else current


def main():
    parser = argparse.ArgumentParser(description="DailyNews RSS and Atom reader")
    parser.add_argument("--version", action="version", version=f"DailyNews {__version__}")
    parser.add_argument("--debug", action="store_true", help="Log background operations to the terminal")
    options = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("dailynews").setLevel(logging.DEBUG if options.debug else logging.WARNING)
    for client in ("httpx", "httpcore"):
        logging.getLogger(client).setLevel(logging.WARNING)
    # A reading pane needs no GPU compositing. Software rendering also avoids
    # sharing Chromium textures across Qt's Wayland and X11 backends.
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-gpu-compositing")
    register_scheme()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("DailyNews")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("dailynews")
    config = storage_directory(xdg_path("XDG_CONFIG_HOME", ".config"), "dailynews", "feedsmith")
    data = storage_directory(xdg_path("XDG_DATA_HOME", ".local/share"), "dailynews", "feedsmith")
    db_path = data / "library.sqlite3"
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    archive = storage_directory(Path(documents) if documents else Path.home() / "Documents", "DailyNews", "Feedsmith")
    try:
        data.mkdir(parents=True, exist_ok=True)
        config.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(data / f"{data.name}.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.warning(None, "DailyNews", "DailyNews is already open or the library folder is unavailable.")
            return 1
        store = Store(db_path)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        QMessageBox.critical(None, "DailyNews", f"Could not open the library.\n{error}")
        return 1
    try:
        settings = QSettings(str(config / "settings.ini"), QSettings.Format.IniFormat)
        if not settings.value("library/initialized", False, type=bool):
            if not store.export_subscriptions():
                seed(store)
            settings.setValue("library/initialized", True)
            settings.sync()
        window = MainWindow(store, db_path, settings, archive)
        window.show()
        result = app.exec()
        if window.phone_server:
            window.phone_server.stop()
        window.service.stop()
        profile = window.profile
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        profile.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return result
    finally:
        store.close()
        lock.unlock()
