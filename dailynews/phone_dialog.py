"""Choose the desktop LAN interface and pair a phone."""

from ipaddress import IPv4Network, ip_address
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkInterface
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout)

from .mobile import LanServer, PRIVATE


def interfaces():
    result = {}
    for nic in QNetworkInterface.allInterfaces():
        if not nic.flags() & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        for entry in nic.addressEntries():
            address = entry.ip().toString()
            if ":" in address or not any(ip_address(address) in block for block in PRIVATE):
                continue
            result[address] = (nic.humanReadableName(), IPv4Network((address, entry.prefixLength()), strict=False))
    return result


def enable(window, address):
    choices = interfaces()
    if address not in choices:
        raise ValueError("Select an active home LAN address.")
    window.phone_server = LanServer(address, choices[address][1], window.db_path)
    window.settings.setValue("mobile/address", address)
    window.settings.sync()


def phone_dialog(window):
    dialog = QDialog(window)
    dialog.setWindowTitle("Phone sync")
    layout = QVBoxLayout(dialog)
    help_text = QLabel("In DailyNews on your phone, scan the QR code or paste the link. "
                       "Keep this window open. The code works once for five minutes. "
                       "Reopen Phone sync for a new code.")
    help_text.setWordWrap(True)
    layout.addWidget(help_text)
    addresses = QComboBox()
    for ip, (name, _) in interfaces().items():
        addresses.addItem(f"{name} · {ip}", ip)
    layout.addWidget(addresses)
    toggle = QPushButton()
    layout.addWidget(toggle)
    qr = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(qr)
    link = QLineEdit(readOnly=True)
    layout.addWidget(link)
    def refresh():
        server = window.phone_server
        addresses.setEnabled(server is None)
        toggle.setEnabled(bool(server or addresses.count()))
        toggle.setText("Disable sync and revoke pairing" if server else "Enable phone sync")
        link.setVisible(bool(server))
        qr.clear()
        if server:
            addresses.setCurrentIndex(addresses.findData(server.server_address[0]))
            text = server.pairing_link()
            link.setText(text)
            try:
                result = subprocess.run(["qrencode", "-o", "-", "-t", "PNG", "-s", "4"],
                                        input=text.encode(), capture_output=True, check=True, timeout=5)
                image = QPixmap()
                image.loadFromData(result.stdout)
                qr.setPixmap(image)
            except (OSError, subprocess.SubprocessError):
                qr.setText("Copy the pairing link below.")
    def toggle_sync():
        if window.phone_server:
            window.phone_server.stop()
            window.phone_server = None
            (window.db_path.parent / "phone-sync" / "access").unlink(missing_ok=True)
            window.settings.remove("mobile/address")
            window.settings.sync()
        else:
            try:
                enable(window, addresses.currentData())
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, "Phone sync", str(error))
        refresh()
    toggle.clicked.connect(toggle_sync)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    refresh()
    dialog.resize(460, dialog.sizeHint().height())
    dialog.exec()
    if window.phone_server:
        window.phone_server.cancel_pairing()
