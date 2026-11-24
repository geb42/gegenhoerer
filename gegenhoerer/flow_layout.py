# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""
Umbrechende Bedienzeilen: Passt eine Zeile nicht in die Fensterbreite,
rutschen ganze Gruppen in die nächste Zeile, statt abgeschnitten zu werden.
"""

from PyQt5.QtCore import QPoint, QRect, QSize, Qt
from PyQt5.QtWidgets import QHBoxLayout, QLayout, QSizePolicy, QSpacerItem, QWidget


class _StretchMarker(QSpacerItem):
    """Platzhalter: was danach in derselben Zeile steht, rückt nach rechts."""

    def __init__(self):
        super().__init__(0, 0)


class FlowLayout(QLayout):
    """
    Ordnet Elemente nebeneinander an und bricht bei Platzmangel um
    (wie Wörter in einem Absatz). Mit add_stretch() stehen die folgenden
    Elemente rechtsbündig, solange sie in dieselbe Zeile passen.
    """

    def __init__(self, parent=None, spacing=12, line_spacing=4):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self._line_spacing = line_spacing
        self.setContentsMargins(0, 0, 0, 0)

    # QLayout-Schnittstelle

    def addItem(self, item):
        self._items.append(item)

    def add_stretch(self):
        self.addItem(_StretchMarker())

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, apply=True)

    def sizeHint(self):
        # Bevorzugt alles in einer Zeile
        items = [
            item for item in self._visible_items()
            if not isinstance(item, _StretchMarker)
        ]
        width = sum(item.sizeHint().width() for item in items)
        width += self._spacing * max(0, len(items) - 1)
        height = max((item.sizeHint().height() for item in items), default=0)
        margins = self.contentsMargins()
        return QSize(width + margins.left() + margins.right(),
                     height + margins.top() + margins.bottom())

    def minimumSize(self):
        # Mindestens so breit wie das breiteste Element
        size = QSize()
        for item in self._visible_items():
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(),
                            margins.top() + margins.bottom())

    # Anordnung

    def _visible_items(self):
        # Ausgeblendete oder leere Elemente (z. B. eine Gruppe, deren
        # Widgets alle verborgen sind) bekommen keinen Platz und keinen Abstand
        return [
            item for item in self._items
            if isinstance(item, _StretchMarker)
            or (not item.isEmpty() and item.sizeHint().width() > 0)
        ]

    def _lines(self, width):
        """Elemente zeilenweise: [[(item, size, rechtsbündig), …], …]."""

        lines = [[]]
        used = 0
        right = False

        for item in self._visible_items():
            if isinstance(item, _StretchMarker):
                right = True
                continue

            size = item.sizeHint().expandedTo(item.minimumSize())
            needed = size.width() + (self._spacing if lines[-1] else 0)

            if lines[-1] and used + needed > width:
                lines.append([])
                used = 0
                needed = size.width()

            lines[-1].append((item, size, right))
            used += needed

        return [line for line in lines if line]

    def _do_layout(self, rect, apply):
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        y = area.y()

        for line_index, line in enumerate(self._lines(area.width())):
            line_height = max(size.height() for _item, size, _right in line)

            if apply:
                left_items = [entry for entry in line if not entry[2]]
                right_items = [entry for entry in line if entry[2]]

                x = area.x()
                for item, size, _right in left_items:
                    self._place(item, x, y, size, line_height)
                    x += size.width() + self._spacing

                x = area.x() + area.width()
                for item, size, _right in reversed(right_items):
                    x -= size.width()
                    self._place(item, x, y, size, line_height)
                    x -= self._spacing

            y += line_height
            if line_index:
                y += self._line_spacing

        return y - rect.y() + margins.bottom()

    @staticmethod
    def _place(item, x, y, size, line_height):
        # Senkrecht in der Zeile mittig
        offset = (line_height - size.height()) // 2
        item.setGeometry(QRect(QPoint(x, y + offset), size))


def widget_group(*parts, spacing=6):
    """
    Mehrere Widgets zu einer Gruppe, die beim Umbrechen zusammenbleibt.
    Eine Zahl in parts fügt so viel Abstand ein.
    """

    group = QWidget()
    group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    layout = QHBoxLayout(group)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)

    for part in parts:
        if isinstance(part, int):
            layout.addSpacing(part)
        else:
            layout.addWidget(part)

    return group


def flow_row(main_layout, *groups):
    """
    Umbrechende Zeile ans Hauptlayout anhängen. groups: Widgets (meist aus
    widget_group); None setzt die Grenze, ab der rechtsbündig angeordnet wird.
    """

    holder = QWidget()
    flow = FlowLayout(holder)

    for group in groups:
        if group is None:
            flow.add_stretch()
        else:
            flow.addWidget(group)

    main_layout.addWidget(holder)
    return flow
