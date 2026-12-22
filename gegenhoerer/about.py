# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Gregor Baumert
"""Fußzeile und Dialog „Über den Gegenhörer“: wer dahintersteckt, Kontakt, Lizenz."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

AUTHOR = "Gregor Baumert"
AUTHOR_WEBSITE = "https://gbaumert.de"
AUTHOR_EMAIL = "servus@gbaumert.de"
PROJECT_URL = "https://github.com/geb42/gegenhoerer"

# Absätze „Über mich“ (steht ähnlich auch in der README)
ABOUT_AUTHOR = [
    "Seit 2018 habe ich meine Leidenschaft für die Natur zum Beruf gemacht: "
    "als Bildungsreferent in der Umweltbildung und seit 2025 auch als "
    "Gutachter im Artenschutz, mit Kartierungen (z.\u00a0B. Vögel und "
    "Fledermäuse), Gutachten und Nisthilfen-Konzepten. Dazu kommen "
    "Führungen, Workshops und Seminare. Ehrenamtlich engagiere ich mich als "
    "Biberberater und bei der NAJU Bayern.",
    "Ich habe ein Werkzeug gesucht, mit dem ich BirdNET-Erkennungen bequem "
    "verifizieren kann. Daraus ist der Gegenhörer entstanden, und ich teile "
    "ihn gern mit allen.",
]

# Breite des Texts im Dialog in Pixeln
TEXT_WIDTH = 520

FOOTER_TEXT = (
    f'Gegenhörer von <a href="{AUTHOR_WEBSITE}">{AUTHOR}</a>'
    ' · <a href="about">Über …</a>'
)


def about_html():
    """Inhalt des Dialogs."""

    paragraphs = "".join(f"<p>{text}</p>" for text in ABOUT_AUTHOR)

    return (
        "<h2>Gegenhörer</h2>"
        "<p>Erkennungen aus akustischen Aufnahmen gegenhören und prüfen.</p>"
        f"<h3>Über mich</h3><p><b>{AUTHOR}</b></p>{paragraphs}"
        f'<p>Website: <a href="{AUTHOR_WEBSITE}">gbaumert.de</a><br>'
        f'E-Mail: <a href="mailto:{AUTHOR_EMAIL}">{AUTHOR_EMAIL}</a></p>'
        "<h3>Programm</h3>"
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
