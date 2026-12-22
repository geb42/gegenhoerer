# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Fußzeile und Dialog „Über den Gegenhörer“: wer dahintersteckt, Kontakt, Lizenz."""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from .system import ICON_PNG

# Zum Release gehört ein gleichnamiges Tag: v1.0.1
VERSION = "1.0.1"

AUTHOR = "Gregor Baumert"
AUTHOR_WEBSITE = "https://gbaumert.de"
AUTHOR_EMAIL = "servus@gbaumert.de"
PROJECT_URL = "https://github.com/geb42/gegenhoerer"

# Absätze „Über mich“ (steht ähnlich auch in der README)
ABOUT_AUTHOR = [
    "Ich bin auf vielfältige Weise im Artenschutz tätig.",
]

# Absätze zum Programm
ABOUT_PROGRAM = [
    "Der Gegenhörer liest die Ergebnisse von BirdNET, der BTO Acoustic "
    "Pipeline und Raven-Selection-Tables, spielt die Originalaufnahmen ab "
    "und hilft, jede Erkennung als bestätigt, unsicher oder falsch zu "
    "prüfen. Dazu kommen Plausibilität über eine Artenliste, Referenzrufe "
    "von xeno-canto, Artenübersicht, Diagramme und Exporte für Berichte.",
    "Ich habe ein Werkzeug gesucht, mit dem ich BirdNET-Erkennungen bequem "
    "verifizieren kann. Daraus ist der Gegenhörer entstanden, und ich teile "
    "ihn gern mit allen.",
]

# Breite des Texts im Dialog in Pixeln
TEXT_WIDTH = 520

# Kantenlänge des Programmsymbols im Dialog in Pixeln
ICON_SIZE = 128

FOOTER_TEXT = (
    f'Gegenhörer von <a href="{AUTHOR_WEBSITE}">{AUTHOR}</a>'
    ' · <a href="about">Über …</a>'
)


def about_html():
    """Inhalt des Dialogs."""

    author = "".join(f"<p>{text}</p>" for text in ABOUT_AUTHOR)
    program = "".join(f"<p>{text}</p>" for text in ABOUT_PROGRAM)

    return (
        f"<h2>Gegenhörer {VERSION}</h2>"
        "<p>Erkennungen aus akustischen Aufnahmen gegenhören und prüfen.</p>"
        f"<h3>Über mich</h3><p><b>{AUTHOR}</b></p>{author}"
        f'<p>Website: <a href="{AUTHOR_WEBSITE}">gbaumert.de</a><br>'
        f'E-Mail: <a href="mailto:{AUTHOR_EMAIL}">{AUTHOR_EMAIL}</a></p>'
        f"<h3>Zum Programm</h3>{program}"
        f'<p>Quellcode, Anleitung und neue Versionen: <a href="{PROJECT_URL}">'
        "github.com/geb42/gegenhoerer</a></p>"
        f"<p>Copyright © 2026 {AUTHOR}. Freie Software unter der GNU General "
        "Public License, Version 3 oder neuer (GPL-3.0-or-later), ohne jede "
        "Gewährleistung.</p>"
    )


class AboutDialog(QDialog):
    """Über den Gegenhörer und seinen Autor."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Über den Gegenhörer")

        layout = QVBoxLayout(self)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(QIcon(ICON_PNG).pixmap(ICON_SIZE, ICON_SIZE))
        self.icon_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon_label)

        self.text_label = QLabel(about_html())
        self.text_label.setTextFormat(Qt.RichText)
        self.text_label.setWordWrap(True)
        self.text_label.setOpenExternalLinks(True)
        self.text_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        # Feste Breite: Sonst schätzt Qt die Höhe des umbrochenen Texts zu klein
        self.text_label.setFixedWidth(TEXT_WIDTH)
        self.text_label.setMinimumHeight(self.text_label.heightForWidth(TEXT_WIDTH))
        layout.addWidget(self.text_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("Schließen")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
