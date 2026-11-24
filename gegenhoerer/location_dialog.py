# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Karte (OpenStreetMap) und Standortdialog."""

import json
import math
import os
import queue
import threading
import time

from PyQt5.QtCore import QObject, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .constants import REVIEW_COLORS, STATUS_REJECTED
from .location import (
    COUNTRY_SUGGESTIONS,
    LOCATION_DETAIL_KEYS,
    elevation_url,
    format_coordinates,
    format_utc_offset,
    parse_coordinates,
    parse_elevation,
    parse_elevation_response,
    parse_reverse_geocode,
    parse_utc_offset,
    read_location_file,
    reverse_geocode_url,
    write_location_file,
)
from .reference import (
    DRAG_THRESHOLD_PIXELS,
    ReferenceLoadError,
    http_get,
    reference_cache_directory,
)
from .system import with_emoji


# ============================================================
# Karte (OpenStreetMap) und Standortdialog
# ============================================================

OSM_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
OSM_ATTRIBUTION = "© OpenStreetMap-Mitwirkende"
OSM_TILE_SIZE = 256
OSM_MIN_ZOOM = 2
OSM_MAX_ZOOM = 19
# Kacheln werden so lange zwischengespeichert (Nutzungsregeln von OSM)
OSM_TILE_MAX_AGE = 30 * 24 * 3600
# Höchstens zwei gleichzeitige Downloads (Nutzungsregeln von OSM)
OSM_DOWNLOAD_THREADS = 2

# Ansicht ohne gespeicherten Standort: Deutschland
DEFAULT_MAP_VIEW = (51.2, 10.4, 5)


def tile_cache_directory():
    """Zwischenspeicher der Kartenkacheln neben dem von xeno-canto."""
    return os.path.join(os.path.dirname(reference_cache_directory()), "osm-tiles")


def fetch_osm_tile(z, x, y, path):
    """Eine Kachel von OpenStreetMap laden. True, wenn sie gespeichert wurde."""

    temporary = path + ".tmp"

    try:
        status, _body = http_get(OSM_TILE_URL.format(z=z, x=x, y=y), temporary, timeout=15)
    except ReferenceLoadError:
        status = 0

    if status == 200 and os.path.exists(temporary) and os.path.getsize(temporary) > 0:
        os.replace(temporary, path)
        return True

    if os.path.exists(temporary):
        os.remove(temporary)

    return False


def world_pixel(lat, lon, zoom):
    """Breite/Länge -> Pixel der Weltkarte (Web-Mercator) bei zoom."""

    size = OSM_TILE_SIZE * 2 ** zoom
    lat = max(min(lat, 85.0511), -85.0511)
    x = (lon + 180) / 360 * size
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size

    return x, y


def world_coordinates(x, y, zoom):
    """Pixel der Weltkarte -> (Breite, Länge)."""

    size = OSM_TILE_SIZE * 2 ** zoom
    lon = x / size * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / size))))

    return lat, (lon + 180) % 360 - 180


class TileSignals(QObject):
    """Meldet eine fertig geladene (oder fehlgeschlagene) Kachel."""
    done = pyqtSignal(int, int, int, bool)


class TileMap(QWidget):
    """
    Einfache Karte aus OpenStreetMap-Kacheln: Ziehen verschiebt, Mausrad und
    +/− zoomen, ein Klick setzt den Standort (Signal clicked).
    """

    clicked = pyqtSignal(float, float)

    def __init__(self, cache_directory, fetcher=None, parent=None):
        super().__init__(parent)

        self.cache_directory = cache_directory
        self.fetcher = fetcher or fetch_osm_tile

        self.lat, self.lon, self.zoom = DEFAULT_MAP_VIEW
        self.marker = None          # (Breite, Länge) des gewählten Recorders
        self.others = []            # [(Breite, Länge, Name)] der übrigen Recorder

        self.tiles = {}             # (z, x, y) -> QPixmap
        self.failed = set()
        self.pending = set()
        self.queue = queue.LifoQueue()
        self.workers = []

        self.signals = TileSignals(self)
        self.signals.done.connect(self.tile_done)

        self.press_position = None
        self.press_center = None
        self.dragging = False

        self.setMinimumSize(420, 300)
        self.setMouseTracking(False)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)

        for text, step, tip in (("+", 1, "Vergrößern"), ("−", -1, "Verkleinern")):
            button = QToolButton(self)
            button.setText(text)
            button.setToolTip(tip)
            button.setFixedSize(26, 26)
            button.clicked.connect(lambda _checked=False, d=step: self.zoom_by(d))
            setattr(self, "zoom_in_button" if step > 0 else "zoom_out_button", button)

        self.zoom_in_button.move(8, 8)
        self.zoom_out_button.move(8, 38)

    # Ansicht

    def set_view(self, lat, lon, zoom=None):
        self.lat, self.lon = lat, lon
        if zoom is not None:
            self.zoom = max(OSM_MIN_ZOOM, min(OSM_MAX_ZOOM, int(zoom)))
        self.update()

    def set_marker(self, position):
        self.marker = position
        self.update()

    def set_others(self, others):
        self.others = list(others)
        self.update()

    def center_pixel(self):
        return world_pixel(self.lat, self.lon, self.zoom)

    def screen_to_coordinates(self, point):
        cx, cy = self.center_pixel()
        x = cx + point.x() - self.width() / 2
        y = cy + point.y() - self.height() / 2
        return world_coordinates(x, y, self.zoom)

    def coordinates_to_screen(self, lat, lon):
        cx, cy = self.center_pixel()
        x, y = world_pixel(lat, lon, self.zoom)
        return x - cx + self.width() / 2, y - cy + self.height() / 2

    def zoom_by(self, step, anchor=None):
        """Zoomen; anchor (Bildschirmpunkt) bleibt an Ort und Stelle."""

        zoom = max(OSM_MIN_ZOOM, min(OSM_MAX_ZOOM, self.zoom + step))

        if zoom == self.zoom:
            return

        if anchor is None:
            self.zoom = zoom
        else:
            lat, lon = self.screen_to_coordinates(anchor)
            self.zoom = zoom
            x, y = world_pixel(lat, lon, zoom)
            cx = x - (anchor.x() - self.width() / 2)
            cy = y - (anchor.y() - self.height() / 2)
            self.lat, self.lon = world_coordinates(cx, cy, zoom)

        self.update()

    # Kacheln

    def tile_path(self, z, x, y):
        return os.path.join(self.cache_directory, str(z), str(x), f"{y}.png")

    def tile(self, z, x, y):
        """Kachel aus Speicher/Zwischenspeicher oder None (dann wird geladen)."""

        key = (z, x, y)

        if key in self.tiles:
            return self.tiles[key]

        path = self.tile_path(z, x, y)

        if os.path.exists(path):
            pixmap = QPixmap(path)
            if not pixmap.isNull():
                self.tiles[key] = pixmap
                # Veraltet: anzeigen und im Hintergrund erneuern
                if time.time() - os.path.getmtime(path) > OSM_TILE_MAX_AGE:
                    self.request(key)
                return pixmap

        if key not in self.failed:
            self.request(key)

        return None

    def request(self, key):

        if key in self.pending:
            return

        self.pending.add(key)
        self.queue.put(key)

        while len(self.workers) < OSM_DOWNLOAD_THREADS:
            worker = threading.Thread(target=self.download_tiles, daemon=True)
            self.workers.append(worker)
            worker.start()

    def download_tiles(self):

        while True:
            z, x, y = self.queue.get()
            path = self.tile_path(z, x, y)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                ok = bool(self.fetcher(z, x, y, path))
            except Exception:
                ok = False
            try:
                self.signals.done.emit(z, x, y, ok)
            except RuntimeError:
                return   # Karte wurde geschlossen

    def tile_done(self, z, x, y, ok):

        key = (z, x, y)
        self.pending.discard(key)

        if ok:
            pixmap = QPixmap(self.tile_path(z, x, y))
            if not pixmap.isNull():
                self.tiles[key] = pixmap
                self.failed.discard(key)
                self.update()
                return

        if key not in self.tiles:
            self.failed.add(key)
            self.update()

    def visible_tiles(self):
        """[(z, x, y, Bildschirm-x, Bildschirm-y)] der sichtbaren Kacheln."""

        cx, cy = self.center_pixel()
        left = cx - self.width() / 2
        top = cy - self.height() / 2
        count = 2 ** self.zoom

        result = []
        first_x = int(math.floor(left / OSM_TILE_SIZE))
        last_x = int(math.floor((left + self.width()) / OSM_TILE_SIZE))
        first_y = max(0, int(math.floor(top / OSM_TILE_SIZE)))
        last_y = min(count - 1, int(math.floor((top + self.height()) / OSM_TILE_SIZE)))

        for ty in range(first_y, last_y + 1):
            for tx in range(first_x, last_x + 1):
                result.append((
                    self.zoom, tx % count, ty,
                    tx * OSM_TILE_SIZE - left, ty * OSM_TILE_SIZE - top,
                ))

        return result

    # Zeichnen

    def paintEvent(self, _event):

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#e8e6e1"))

        shown = 0
        missing = 0

        for z, x, y, sx, sy in self.visible_tiles():
            pixmap = self.tile(z, x, y)
            if pixmap is not None:
                painter.drawPixmap(int(round(sx)), int(round(sy)), pixmap)
                shown += 1
            elif (z, x, y) in self.failed:
                missing += 1

        painter.setRenderHint(QPainter.Antialiasing)

        # Übrige Recorder: graue Punkte mit Namen
        for lat, lon, name in self.others:
            x, y = self.coordinates_to_screen(lat, lon)
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(QColor("#555555"))
            painter.drawEllipse(int(x) - 5, int(y) - 5, 10, 10)
            painter.setPen(QColor("#333333"))
            painter.drawText(int(x) + 8, int(y) + 4, name)

        # Gewählter Recorder: rote Nadel
        if self.marker is not None:
            x, y = self.coordinates_to_screen(*self.marker)
            painter.setPen(QPen(QColor("white"), 2))
            painter.setBrush(QColor("#d62728"))
            painter.drawEllipse(int(x) - 7, int(y) - 7, 14, 14)
            painter.setBrush(QColor("white"))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(int(x) - 2, int(y) - 2, 4, 4)

        # Hinweis, wenn keine Kacheln geladen werden konnten
        if missing and not shown:
            painter.setPen(QColor("#444444"))
            painter.drawText(
                self.rect().adjusted(20, 20, -20, -20),
                Qt.AlignCenter | Qt.TextWordWrap,
                "Karte nicht erreichbar (keine Internetverbindung?).\n"
                "Koordinaten oben eingeben oder einen Link einfügen.",
            )

        # Namensnennung (Pflicht bei OpenStreetMap)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(OSM_ATTRIBUTION) + 8
        height = metrics.height() + 2
        box = self.rect().adjusted(self.width() - width, self.height() - height, 0, 0)
        painter.fillRect(box, QColor(255, 255, 255, 200))
        painter.setPen(QColor("#333333"))
        painter.drawText(box, Qt.AlignCenter, OSM_ATTRIBUTION)

        painter.end()

    # Maus

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press_position = event.pos()
            self.press_center = self.center_pixel()
            self.dragging = False

    def mouseMoveEvent(self, event):

        if self.press_position is None:
            return

        delta = event.pos() - self.press_position

        if not self.dragging and delta.manhattanLength() < DRAG_THRESHOLD_PIXELS:
            return

        self.dragging = True
        self.setCursor(Qt.ClosedHandCursor)
        cx, cy = self.press_center
        self.lat, self.lon = world_coordinates(cx - delta.x(), cy - delta.y(), self.zoom)
        self.update()

    def mouseReleaseEvent(self, event):

        if event.button() != Qt.LeftButton or self.press_position is None:
            return

        if not self.dragging:
            lat, lon = self.screen_to_coordinates(event.pos())
            self.set_marker((lat, lon))
            self.clicked.emit(lat, lon)

        self.press_position = None
        self.dragging = False
        self.setCursor(Qt.CrossCursor)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.zoom_by(1, event.pos())

    def wheelEvent(self, event):

        steps = event.angleDelta().y() / 120

        if abs(steps) < 0.5:   # Trackpad: kleine Schritte sammeln
            self._wheel = getattr(self, "_wheel", 0) + steps
            if abs(self._wheel) < 1:
                return
            steps, self._wheel = self._wheel, 0

        self.zoom_by(1 if steps > 0 else -1, event.pos())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom_by(1)
        elif event.key() == Qt.Key_Minus:
            self.zoom_by(-1)
        else:
            super().keyPressEvent(event)


def fetch_place_details(lat, lon, get=None):
    """
    Land und Ortsname (OpenStreetMap/Nominatim) und Höhe (Open-Meteo) zu
    einem Standort -> {"country", "place", "elevation"} (nur gefundene Werte).
    Fehler: ReferenceLoadError mit Text für die Anzeige.
    """

    get = get or http_get
    details = {}

    def load(url, service):
        status, body = get(url, timeout=15, service=service)
        if status >= 400:
            raise ReferenceLoadError(f"{service} meldet HTTP {status}.")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ReferenceLoadError(f"Unerwartete Antwort von {service}.")

    country, place = parse_reverse_geocode(load(reverse_geocode_url(lat, lon), "OpenStreetMap"))
    if country:
        details["country"] = country
    if place:
        details["place"] = place

    elevation = parse_elevation_response(load(elevation_url(lat, lon), "Open-Meteo"))
    if elevation is not None:
        details["elevation"] = elevation

    return details


class LocationDialog(QDialog):
    """
    Standort je Recorder: Koordinaten eintippen bzw. Link einfügen oder in
    die Karte klicken, dazu die Zeitzone der Uhrzeit in den Dateinamen.
    """

    TIMEZONES = ["UTC", "UTC+1", "UTC+2", "UTC+3", "UTC-1", "UTC-2", "UTC-3",
                 "UTC-4", "UTC-5", "UTC-6", "UTC-7", "UTC-8", "UTC+4", "UTC+5",
                 "UTC+5:30", "UTC+8", "UTC+9", "UTC+10", "UTC+12"]

    def __init__(
        self, recorders, counts, locations, guess_timezone, cache_directory,
        current=None, parent=None, tile_fetcher=None, directory="",
    ):
        super().__init__(parent)

        self.setWindowTitle("Standort der Recorder")
        self.directory = directory   # Startordner für Speichern/Laden
        self.resize(900, 640)

        self.recorders = list(recorders)
        self.counts = counts
        self._locations = {r: dict(v) for r, v in locations.items()}
        self.guess_timezone = guess_timezone
        self._guessed = {}
        self.current = None
        self.updating = False

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Der Standort wird für Sonnenauf- und -untergang gebraucht. "
            "Koordinaten eintippen, einen Link von Google Maps oder OpenStreetMap "
            "einfügen oder in die Karte klicken. Land, Ortsname und Höhe braucht "
            "nur der Export als xeno-canto-Batch."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        body = QHBoxLayout()
        layout.addLayout(body, 1)

        self.recorder_list = QListWidget()
        self.recorder_list.setMaximumWidth(260)
        body.addWidget(self.recorder_list)

        right = QVBoxLayout()
        body.addLayout(right, 1)

        form = QFormLayout()
        right.addLayout(form)

        self.coordinates_edit = QLineEdit()
        self.coordinates_edit.setPlaceholderText(
            "z. B. 48.13743, 11.57549 oder Link von Google Maps / OpenStreetMap"
        )
        self.coordinates_edit.setClearButtonEnabled(True)
        self.coordinates_edit.textEdited.connect(self.coordinates_edited)
        form.addRow("Koordinaten:", self.coordinates_edit)

        self.coordinates_hint = QLabel("")
        self.coordinates_hint.setStyleSheet("color: gray;")
        form.addRow("", self.coordinates_hint)

        self.timezone_combo = QComboBox()
        self.timezone_combo.setEditable(True)
        self.timezone_combo.addItems(self.TIMEZONES)
        self.timezone_combo.setToolTip(
            "Zeitzone der Uhrzeit in den WAV-Dateinamen. AudioMoth schreibt sie\n"
            "in den Kommentar der WAV-Datei und wird von dort übernommen;\n"
            "ohne Einstellung am Gerät ist es UTC."
        )
        self.timezone_combo.currentTextChanged.connect(self.timezone_changed)
        form.addRow("Zeitzone der Dateinamen:", self.timezone_combo)

        # Land, Ortsname und Höhe – nur für den xeno-canto-Export nötig
        self.country_edit = QLineEdit()
        self.country_edit.setPlaceholderText("englisch, z. B. Germany")
        completer = QCompleter(COUNTRY_SUGGESTIONS, self.country_edit)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.country_edit.setCompleter(completer)
        self.place_edit = QLineEdit()
        self.place_edit.setPlaceholderText("z. B. Isarauen bei Freising, Bayern")
        self.elevation_edit = QLineEdit()
        self.elevation_edit.setPlaceholderText("Meter über dem Meer")
        self.elevation_edit.setMaximumWidth(160)

        self.detail_edits = {
            "country": self.country_edit,
            "place": self.place_edit,
            "elevation": self.elevation_edit,
        }
        for key, edit in self.detail_edits.items():
            edit.setClearButtonEnabled(True)
            edit.setToolTip(
                "Nur für den Export als xeno-canto-Batch nötig (Pflichtangabe dort)."
            )
            edit.textEdited.connect(lambda text, key=key: self.detail_edited(key, text))

        self.lookup_button = QPushButton("Ort und Höhe abfragen")
        self.lookup_button.setAutoDefault(False)
        self.lookup_button.setToolTip(
            "Land und Ortsname von OpenStreetMap, Höhe von Open-Meteo abfragen.\n"
            "Dafür werden die Koordinaten an diese Dienste geschickt."
        )
        self.lookup_button.clicked.connect(self.lookup_details)

        elevation_row = QHBoxLayout()
        elevation_row.addWidget(self.elevation_edit)
        elevation_row.addWidget(QLabel("m"))
        elevation_row.addStretch()
        elevation_row.addWidget(self.lookup_button)

        form.addRow("Land:", self.country_edit)
        form.addRow("Ortsname:", self.place_edit)
        form.addRow("Höhe:", elevation_row)

        buttons_row = QHBoxLayout()
        self.copy_button = QPushButton("Für alle Recorder übernehmen")
        self.copy_button.setToolTip("Diesen Standort allen Recordern ohne Standort zuweisen")
        self.copy_button.clicked.connect(self.copy_to_all)
        self.remove_button = QPushButton("Standort entfernen")
        self.remove_button.clicked.connect(self.remove_location)
        self.osm_button = QPushButton("Im Browser zeigen")
        self.osm_button.setToolTip("Standort auf openstreetmap.org öffnen")
        self.osm_button.clicked.connect(self.open_in_browser)
        for button in (self.copy_button, self.remove_button, self.osm_button):
            button.setAutoDefault(False)
            buttons_row.addWidget(button)
        buttons_row.addStretch()
        right.addLayout(buttons_row)

        file_row = QHBoxLayout()
        self.save_file_button = QPushButton("Standorte speichern unter …")
        self.save_file_button.setToolTip(
            "Alle Standorte in eine eigene Datei schreiben, z. B. für ein Projekt –\n"
            "zum Wiederverwenden mit anderen CSVs („Standorte laden …“)"
        )
        self.save_file_button.clicked.connect(self.save_to_file)
        self.load_file_button = QPushButton("Standorte laden …")
        self.load_file_button.setToolTip(
            "Standorte aus einer gespeicherten Datei übernehmen (Zuordnung über\n"
            "den Recorder-Namen, z. B. MOTTE1)"
        )
        self.load_file_button.clicked.connect(self.load_from_file)
        for button in (self.save_file_button, self.load_file_button):
            button.setAutoDefault(False)
            file_row.addWidget(button)
        file_row.addStretch()
        right.addLayout(file_row)

        self.map = TileMap(cache_directory, fetcher=tile_fetcher)
        self.map.clicked.connect(self.map_clicked)
        right.addWidget(self.map, 1)

        hint = QLabel("Klick in die Karte setzt den Standort · Ziehen verschiebt · Mausrad / +/− zoomt")
        hint.setStyleSheet("color: gray;")
        right.addWidget(hint)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        for recorder in self.recorders:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, recorder)
            self.recorder_list.addItem(item)
        self.update_list_texts()

        self.recorder_list.currentRowChanged.connect(self.recorder_changed)

        start = self.recorders.index(current) if current in self.recorders else 0
        self.recorder_list.setCurrentRow(start)
        self.recorder_changed(start)

    def locations(self):
        return {r: v for r, v in self._locations.items()}

    def timezone_for(self, recorder):
        """Gespeicherte Zeitzone oder die aus der WAV-Datei gelesene."""

        if recorder in self._locations:
            return self._locations[recorder]["timezone"]

        if recorder not in self._guessed:
            self._guessed[recorder] = self.guess_timezone(recorder)

        return self._guessed[recorder]

    def update_list_texts(self):

        for i in range(self.recorder_list.count()):
            item = self.recorder_list.item(i)
            recorder = item.data(Qt.UserRole)
            count = self.counts.get(recorder, 0)
            location = self._locations.get(recorder)
            state = (
                with_emoji("📍", format_coordinates(location["lat"], location["lon"]))
                if location else "– kein Standort"
            )
            if location and location.get("place"):
                state += "\n" + location["place"]
            item.setText(f"{recorder or '(ohne Ordner)'}  ({count})\n{state}")

    def recorder_changed(self, row):

        if not 0 <= row < len(self.recorders):
            return

        self.current = self.recorders[row]
        location = self._locations.get(self.current)

        self.updating = True
        try:
            self.coordinates_edit.setText(
                format_coordinates(location["lat"], location["lon"]) if location else ""
            )
            self.timezone_combo.setCurrentText(self.timezone_for(self.current))
            self.update_detail_fields()
        finally:
            self.updating = False

        self.update_hint()
        self.update_map(center=True)

    def update_detail_fields(self):
        """Land, Ort und Höhe des aktuellen Recorders anzeigen."""

        location = self._locations.get(self.current) or {}

        for key, edit in self.detail_edits.items():
            value = location.get(key)
            edit.setText("" if value is None else str(value))
            edit.setEnabled(bool(location))

        self.lookup_button.setEnabled(bool(location))

    def detail_edited(self, key, text):

        location = self._locations.get(self.current)

        if self.updating or location is None:
            return

        if key == "elevation":
            value = parse_elevation(text)
            if text.strip() and value is None:
                self.update_hint("Höhe nicht erkannt – ganze Meter, z. B. 520")
                return
        else:
            value = " ".join(text.split())

        if value in (None, ""):
            location.pop(key, None)
        else:
            location[key] = value

        self.update_list_texts()
        self.update_hint()

    def lookup_details(self):
        """Land, Ortsname und Höhe aus dem Netz holen und eintragen."""

        location = self._locations.get(self.current)

        if not location:
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            details = fetch_place_details(location["lat"], location["lon"])
        except ReferenceLoadError as e:
            self.update_hint(str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()

        location.update(details)

        self.updating = True
        try:
            self.update_detail_fields()
        finally:
            self.updating = False

        self.update_list_texts()
        self.file_hint(
            "Abgefragt: " + (", ".join(
                f"{location[k]} m" if k == "elevation" else str(location[k])
                for k in LOCATION_DETAIL_KEYS if k in details
            ) or "nichts gefunden") + " (bitte prüfen)"
        )

    def update_map(self, center=False):

        location = self._locations.get(self.current)
        self.map.set_marker((location["lat"], location["lon"]) if location else None)
        self.map.set_others(
            (v["lat"], v["lon"], r) for r, v in self._locations.items() if r != self.current
        )

        if not center:
            return

        if location:
            self.map.set_view(location["lat"], location["lon"], max(self.map.zoom, 14))
        elif self._locations:
            other = next(iter(self._locations.values()))
            self.map.set_view(other["lat"], other["lon"], max(self.map.zoom, 12))

    def update_hint(self, error=""):

        location = self._locations.get(self.current)

        if error:
            self.coordinates_hint.setStyleSheet(f"color: {REVIEW_COLORS[STATUS_REJECTED]};")
            self.coordinates_hint.setText(error)
        elif location:
            self.coordinates_hint.setStyleSheet("color: gray;")
            self.coordinates_hint.setText(
                f"Breite {location['lat']:.5f}°, Länge {location['lon']:.5f}°"
            )
        else:
            self.coordinates_hint.setStyleSheet("color: gray;")
            self.coordinates_hint.setText("Noch kein Standort für diesen Recorder.")

        self.remove_button.setEnabled(location is not None)
        self.copy_button.setEnabled(location is not None and len(self.recorders) > 1)
        self.osm_button.setEnabled(location is not None)

    def set_location(self, lat, lon):

        had_location = self.current in self._locations
        timezone = self.timezone_for(self.current)
        location = self._locations.setdefault(self.current, {})
        location.update({"lat": round(lat, 6), "lon": round(lon, 6), "timezone": timezone})

        if not had_location:
            self.updating = True
            try:
                self.update_detail_fields()
            finally:
                self.updating = False

        self.update_list_texts()
        self.update_hint()
        self.update_map()

    def coordinates_edited(self, text):

        if not text.strip():
            self._locations.pop(self.current, None)
            self.updating = True
            try:
                self.update_detail_fields()
            finally:
                self.updating = False
            self.update_list_texts()
            self.update_hint()
            self.update_map()
            return

        position = parse_coordinates(text)

        if position is None:
            self.update_hint("Koordinaten nicht erkannt – z. B. 48.13743, 11.57549")
            return

        self.set_location(*position)
        self.update_map(center=True)

    def map_clicked(self, lat, lon):

        self.set_location(lat, lon)

        self.updating = True
        try:
            self.coordinates_edit.setText(format_coordinates(lat, lon))
        finally:
            self.updating = False

    def timezone_changed(self, text):

        if self.updating or self.current is None:
            return

        if parse_utc_offset(text) is None:
            self.update_hint("Zeitzone nicht erkannt – z. B. UTC, UTC+1, UTC-5")
            return

        # Einheitliche Schreibweise
        text = format_utc_offset(parse_utc_offset(text))
        self._guessed[self.current] = text

        if self.current in self._locations:
            self._locations[self.current]["timezone"] = text

        self.update_hint()

    def copy_to_all(self):

        location = self._locations.get(self.current)

        if not location:
            return

        for recorder in self.recorders:
            if recorder not in self._locations:
                self._locations[recorder] = {
                    "lat": location["lat"],
                    "lon": location["lon"],
                    "timezone": self.timezone_for(recorder),
                    **{k: location[k] for k in LOCATION_DETAIL_KEYS if k in location},
                }

        self.update_list_texts()
        self.update_map()

    def remove_location(self):

        self._locations.pop(self.current, None)

        self.updating = True
        try:
            self.coordinates_edit.clear()
            self.update_detail_fields()
        finally:
            self.updating = False

        self.update_list_texts()
        self.update_hint()
        self.update_map()

    def save_to_file(self):
        """Alle Standorte (auch die anderer Recorder) in eine Datei schreiben."""

        if not self._locations:
            QMessageBox.information(self, "Standorte speichern", "Noch kein Standort festgelegt.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Standorte speichern unter",
            os.path.join(self.directory, "Standorte.json"),
            "Standortdateien (*.json);;Alle Dateien (*)",
        )

        if not path:
            return

        if not os.path.splitext(path)[1]:
            path += ".json"

        try:
            write_location_file(path, self._locations)
        except OSError as e:
            QMessageBox.warning(
                self, "Standorte speichern",
                "Die Datei konnte nicht geschrieben werden:\n\n" + path + "\n\n" + str(e),
            )
            return

        self.directory = os.path.dirname(path)
        self.file_hint(f"{len(self._locations)} Standorte gespeichert: {os.path.basename(path)}")

    def load_from_file(self):
        """Standorte aus einer Datei übernehmen, zugeordnet über den Recorder."""

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Standorte laden",
            self.directory,
            "Standortdateien (*.json);;Alle Dateien (*)",
        )

        if not path:
            return

        try:
            stored = read_location_file(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(
                self, "Standorte laden",
                "Die Datei konnte nicht gelesen werden:\n\n" + path + "\n\n" + str(e),
            )
            return

        self.directory = os.path.dirname(path)

        if not stored:
            QMessageBox.information(
                self, "Standorte laden", "In der Datei steht kein gültiger Standort."
            )
            return

        matching = [r for r in self.recorders if r in stored]

        if not matching:
            names = ", ".join(sorted(stored))

            # Nur ein Standort in der Datei: auf Wunsch für alle Recorder
            if len(stored) == 1:
                answer = QMessageBox.question(
                    self, "Standorte laden",
                    f"Die Datei enthält nur den Standort von „{names}“, keiner der "
                    "geöffneten Recorder heißt so.\n\nDiesen Standort für alle "
                    "Recorder übernehmen?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
                )
                if answer != QMessageBox.Yes:
                    return
                location = next(iter(stored.values()))
                matching = list(self.recorders)
                stored = {r: dict(location) for r in matching}
            else:
                QMessageBox.information(
                    self, "Standorte laden",
                    "Keiner der geöffneten Recorder steht in der Datei.\n\n"
                    f"In der Datei: {names}\nGeöffnet: {', '.join(self.recorders)}",
                )
                return

        for recorder in matching:
            self._locations[recorder] = dict(stored[recorder])

        self.update_list_texts()
        self.recorder_changed(self.recorder_list.currentRow())

        missing = [r for r in self.recorders if r not in stored]
        text = f"{len(matching)} Standorte übernommen aus {os.path.basename(path)}"
        if missing:
            text += " · nicht in der Datei: " + ", ".join(missing)
        self.file_hint(text)

    def file_hint(self, text):
        self.coordinates_hint.setStyleSheet("color: gray;")
        self.coordinates_hint.setText(text)

    def open_in_browser(self):

        location = self._locations.get(self.current)

        if location:
            QDesktopServices.openUrl(QUrl(
                "https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}"
                "#map=16/{lat:.6f}/{lon:.6f}".format(**location)
            ))

    def accept(self):

        text = self.coordinates_edit.text()

        if text.strip() and parse_coordinates(text) is None:
            QMessageBox.warning(
                self, "Standort",
                "Die Koordinaten wurden nicht erkannt:\n\n" + text
                + "\n\nBeispiel: 48.13743, 11.57549",
            )
            return

        if parse_utc_offset(self.timezone_combo.currentText()) is None:
            QMessageBox.warning(
                self, "Standort",
                "Die Zeitzone wurde nicht erkannt. Beispiel: UTC, UTC+1, UTC-5",
            )
            return

        super().accept()
