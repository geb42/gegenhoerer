"""Prüfung der Erkennungen: Prüfdatei, Tasten, Sammelbewertung, Rückgängig."""

import os

import pandas as pd
from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QShortcut,
)

from .constants import (
    CORRECTED_COLUMN,
    REDO_KEYS,
    REDO_KEYS_TEXT,
    REVIEW_COLUMN,
    REVIEW_FILE_COLUMNS,
    STATUS_CONFIRMED,
    STATUS_LABELS,
    STATUS_NONE,
    STATUS_REJECTED,
    STATUS_UNCERTAIN,
    UNDO_KEYS,
    UNDO_KEYS_TEXT,
    changes_text,
)
from .review import (
    apply_reviews,
    build_review_table,
    read_review_file,
    review_progress,
    write_review_file,
)


class ReviewMixin:
    """
    Prüfung der Erkennungen: Prüfdatei, Tasten, Sammelbewertung, Rückgängig.

    Teil von BirdNETPlayer (main_window.py); nutzt dessen Widgets und
    Methoden über self.
    """

    def build_review_row(self, main_layout):
        """Zeile mit den Prüf-Buttons, Sammelbewertung und Rückgängig."""

        # Prüfung – Buttons in derselben Reihenfolge wie die Tasten S, D, F
        review_layout = QHBoxLayout()
        review_layout.addWidget(QLabel("Prüfung:"))

        for label, status, tooltip in (
            (
                "✔ Bestätigt (S)",
                STATUS_CONFIRMED,
                "Die von BirdNET angegebene Art ist im Ausschnitt zu hören.",
            ),
            (
                "? Unsicher (D)",
                STATUS_UNCERTAIN,
                "Nicht eindeutig zuzuordnen.",
            ),
            (
                "✘ Falsch (F)",
                STATUS_REJECTED,
                "Die angegebene Art ist nicht zu hören (Fehlbestimmung).\n"
                "Die tatsächliche Art kann unter „Korrigierte Art“ eingetragen werden.",
            ),
            (
                "Zurücksetzen (⌫)",
                STATUS_NONE,
                "Prüfstatus entfernen. Korrigierte Art und Notiz bleiben erhalten.",
            ),
        ):
            button = QPushButton(label)
            button.setToolTip(tooltip)
            # Fokus bleibt in der Tabelle, damit Pfeiltasten weiter funktionieren
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(
                lambda _checked=False, s=status: self.set_review_status(s)
            )
            review_layout.addWidget(button)

        self.advance_checkbox = QCheckBox("Danach nächste Erkennung")
        self.advance_checkbox.setToolTip(
            "Nach dem Bewerten zur nächsten Zeile springen und sie abspielen"
        )
        self.advance_checkbox.setFocusPolicy(Qt.NoFocus)
        self.advance_checkbox.setChecked(
            self.settings.value("review_advance", True, type=bool)
        )
        self.advance_checkbox.toggled.connect(
            lambda checked: self.settings.setValue("review_advance", checked)
        )
        review_layout.addWidget(self.advance_checkbox)

        # Sammelbewertung: alle angezeigten ungeprüften Erkennungen
        self.bulk_button = QPushButton("Alle angezeigten ungeprüften …")
        self.bulk_button.setToolTip(
            "Alle ungeprüften Erkennungen, die gerade angezeigt werden (Filter),\n"
            "auf einmal bewerten – z. B. nach ein paar Stichproben alle\n"
            "Virginiauhus als falsch. Mit Rückfrage, lässt sich rückgängig machen."
        )
        self.bulk_button.setFocusPolicy(Qt.NoFocus)
        bulk_menu = QMenu(self.bulk_button)
        for label, status in (
            ("✘ als falsch markieren", STATUS_REJECTED),
            ("? als unsicher markieren", STATUS_UNCERTAIN),
            ("✔ als bestätigt markieren", STATUS_CONFIRMED),
        ):
            bulk_menu.addAction(label).triggered.connect(
                lambda _checked=False, s=status: self.bulk_review(s)
            )
        self.bulk_button.setMenu(bulk_menu)
        review_layout.addWidget(self.bulk_button)

        self.undo_button = QPushButton("↶ Rückgängig")
        self.undo_button.setFocusPolicy(Qt.NoFocus)
        self.undo_button.clicked.connect(self.undo_review)
        review_layout.addWidget(self.undo_button)

        self.redo_button = QPushButton("↷ Wiederherstellen")
        self.redo_button.setFocusPolicy(Qt.NoFocus)
        self.redo_button.clicked.connect(self.redo_review)
        review_layout.addWidget(self.redo_button)

        for keys, slot in (
            (UNDO_KEYS, self.undo_review),
            (REDO_KEYS, self.redo_review),
        ):
            for key in keys:
                shortcut = QShortcut(key, self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.activated.connect(slot)
        self.update_undo_button()

        review_layout.addStretch()

        self.review_summary_label = QLabel("")
        review_layout.addWidget(self.review_summary_label)

        # Fortschritt der Prüfung (alle geöffneten Erkennungen)
        self.review_progress_bar = QProgressBar()
        self.review_progress_bar.setRange(0, 100)
        self.review_progress_bar.setTextVisible(False)
        self.review_progress_bar.setFixedWidth(100)
        self.review_progress_bar.setFixedHeight(10)
        self.review_progress_bar.setVisible(False)
        review_layout.addWidget(self.review_progress_bar)

        main_layout.addLayout(review_layout)

        # Angezeigte Zeilen geändert (Filter, Sortierung): Stand neu
        # berechnen, gebündelt – beim Filtern kommen viele Signale
        self._summary_timer = QTimer(self)
        self._summary_timer.setSingleShot(True)
        self._summary_timer.setInterval(0)
        self._summary_timer.timeout.connect(self.update_review_summary)

        self._shown_rows = None  # Zwischenspeicher: angezeigte Zeilen (Quelle)

        for signal in (
            self.proxy_model.rowsInserted,
            self.proxy_model.rowsRemoved,
            self.proxy_model.modelReset,
            self.proxy_model.layoutChanged,
        ):
            signal.connect(self._shown_rows_changed)

    def _shown_rows_changed(self, *_args):
        self._shown_rows = None
        self._summary_timer.start()

    # --------------------------------------------------------
    # Prüfung: laden / speichern
    # --------------------------------------------------------

    def load_reviews(self, df, keys, path):
        """
        Prüfungen aus der Prüfdatei übernehmen.
        Rückgabe: (Anzahl, nicht zuordenbare Zeilen, Speichern erlaubt).
        """

        empty = pd.DataFrame(columns=REVIEW_FILE_COLUMNS)

        if not os.path.exists(path):
            return 0, empty, True

        try:
            review = read_review_file(path)
        except Exception as e:
            QMessageBox.warning(
                self,
                "Prüfdatei nicht lesbar",
                "Die gespeicherten Prüfungen konnten nicht gelesen werden:\n\n"
                + path + "\n\n" + str(e) + "\n\n"
                "Neue Prüfungen werden nicht gespeichert, damit die Datei "
                "nicht überschrieben wird.",
            )
            return 0, empty, False

        matched, unmatched = apply_reviews(df, keys, review)

        return matched, unmatched, True

    def save_reviews(self, rows=None):
        """Prüfungen speichern – nur in die Prüfdateien der CSVs dieser Zeilen."""

        if self.df.empty:
            return

        if rows is None:
            sources = self.sources
        else:
            rows = set(rows)
            sources = [
                source for source in self.sources
                if any(source.start <= row < source.stop for row in rows)
            ]

        for source in sources:

            if not source.review_path:
                continue

            table = build_review_table(
                self.df.iloc[source.start:source.stop],
                [key[0] for key in source.keys],
                source.unmatched,
            )

            # Noch nichts geprüft -> keine leere Datei anlegen
            if table.empty and not os.path.exists(source.review_path):
                continue

            try:
                write_review_file(source.review_path, table)
            except Exception as e:
                source.save_failed = True

                if not self.review_save_error_shown:
                    self.review_save_error_shown = True
                    QMessageBox.warning(
                        self,
                        "Prüfung nicht gespeichert",
                        "Die Prüfungen konnten nicht gespeichert werden:\n\n"
                        + source.review_path + "\n\n" + str(e),
                    )
                continue

            source.save_failed = False

    @property
    def review_path(self):
        """Prüfdatei der ersten CSV (None, wenn sie nicht gespeichert wird)."""
        return self.sources[0].review_path if self.sources else None

    @property
    def review_save_failed(self):
        return any(source.save_failed for source in self.sources)

    def shown_review_statuses(self):
        """
        Prüfstatus der angezeigten Zeilen und deren Art, falls es nur eine
        ist (korrigierte Art, sonst BirdNET-Art); (None, None), wenn die
        Tabelle zu einer anderen Datenbasis gehört.
        """

        model = self.proxy_model.sourceModel()

        if model is None or model.rowCount() != len(self.df):
            return None, None

        # Alles angezeigt: kein Zusatz (und nichts umzurechnen)
        if self.proxy_model.rowCount() == len(self.df):
            return None, None

        # Nach jeder Prüfung gebraucht: die Zuordnung der angezeigten Zeilen
        # nur neu bestimmen, wenn sich Filter oder Sortierung geändert haben
        if self._shown_rows is None or len(self._shown_rows) != self.proxy_model.rowCount():
            self._shown_rows = [
                self.proxy_model.mapToSource(self.proxy_model.index(row, 0)).row()
                for row in range(self.proxy_model.rowCount())
            ]

        rows = self._shown_rows
        shown = self.df[REVIEW_COLUMN].iloc[rows]

        species = (
            self.df[CORRECTED_COLUMN].iloc[rows].fillna("").astype(str).str.strip()
        )
        species = species.where(
            species != "", self.df["Common name"].iloc[rows].fillna("").astype(str)
        )
        names = set(species) - {""}

        return shown, (names.pop() if len(names) == 1 else None)

    def update_review_summary(self):

        if self.df.empty:
            self.review_summary_label.setText("")
            self.review_summary_label.setToolTip("")
            self.review_progress_bar.setVisible(False)
            return

        status = self.df[REVIEW_COLUMN]
        shown, species = self.shown_review_statuses()
        text, percent = review_progress(status, shown, species)

        self.review_progress_bar.setValue(percent)
        self.review_progress_bar.setVisible(True)
        self.review_progress_bar.setToolTip(f"{percent} % geprüft")

        unreadable = [source for source in self.sources if not source.review_path]
        failed = [source for source in self.sources if source.save_failed]
        paths = "\n".join(
            source.review_path for source in self.sources if source.review_path
        )

        if unreadable:
            text += "   ⚠ wird nicht gespeichert"
            tooltip = "Die Prüfdatei konnte nicht gelesen werden: " + ", ".join(
                source.name for source in unreadable
            )
        elif failed:
            text += "   ⚠ Speichern fehlgeschlagen"
            tooltip = "Prüfdatei: " + "\n".join(source.review_path for source in failed)
        else:
            tooltip = "Gespeichert in:\n" + paths

        self.review_summary_label.setText(text)
        self.review_summary_label.setToolTip(tooltip)

    # --------------------------------------------------------
    # Prüfung: bewerten
    # --------------------------------------------------------

    def set_review_status(self, status):
        """Prüfstatus der aktuellen Zeile setzen, danach ggf. weiter."""

        model = self.proxy_model.sourceModel()
        current = self.table.currentIndex()

        if model is None or not current.isValid():
            return

        current_row = current.row()
        source_row = self.proxy_model.mapToSource(current).row()

        # Nächste Zeile vor der Änderung merken: Filter oder Sortierung nach
        # Prüfung können die aktuelle Zeile danach verschieben oder ausblenden.
        next_source_row = None

        if status and self.advance_checkbox.isChecked():
            next_index = self.proxy_model.index(current_row + 1, 0)
            if next_index.isValid():
                next_source_row = self.proxy_model.mapToSource(next_index).row()

        model.setData(
            model.index(source_row, self.df.columns.get_loc(REVIEW_COLUMN)), status
        )

        target_row = source_row if next_source_row is None else next_source_row
        target = self.proxy_model.mapFromSource(model.index(target_row, 0))

        if target.isValid():
            self.table.select_row(target.row())
            if target_row != source_row:
                self.play_proxy_row(target.row())
        elif self.proxy_model.rowCount():
            # Zeile wurde ausgeblendet und es gibt keine nächste
            self.table.select_row(min(current_row, self.proxy_model.rowCount() - 1))

    def review_value_changed(self, row, column, value):
        """Änderung aus dem Tabellenmodell übernehmen und speichern."""

        old = self.df.iat[row, column]
        self.df.iat[row, column] = value

        if not self.undoing and old != value:
            self.push_undo([(row, column, old, value)])

        self.save_reviews([row])
        self.update_review_summary()

        if self.summary_window is not None:
            self.summary_timer.start()

        # Korrigierte Art eingetragen -> eine noch ungeprüfte Erkennung ist falsch.
        # Verzögert, damit der Editor erst sauber geschlossen wird.
        if (
            self.df.columns[column] == CORRECTED_COLUMN
            and value
            and value.casefold() != str(self.df.at[row, "Common name"]).casefold()
            and self.df.at[row, REVIEW_COLUMN] == STATUS_NONE
        ):
            model = self.proxy_model.sourceModel()
            QTimer.singleShot(0, lambda: self.mark_rejected_if_unreviewed(model, row))

    # --------------------------------------------------------
    # Sammelbewertung und Rückgängig
    # --------------------------------------------------------

    UNDO_LIMIT = 200

    def push_undo(self, group):
        """Neuen Bearbeitungsschritt merken; Wiederherstellen ist danach leer."""

        if self.merge_next_undo and self.undo_stack:
            self.undo_stack[-1] = self.undo_stack[-1] + group
        else:
            self.undo_stack.append(group)
            del self.undo_stack[: -self.UNDO_LIMIT]

        self.merge_next_undo = False
        self.redo_stack = []
        self.update_undo_button()

    def update_undo_button(self):

        if not hasattr(self, "undo_button"):
            return

        for button, stack, action, empty, keys in (
            (self.undo_button, self.undo_stack, "Letzte Bearbeitung zurücknehmen",
             "Nichts rückgängig zu machen", UNDO_KEYS_TEXT),
            (self.redo_button, self.redo_stack, "Zurückgenommene Bearbeitung wiederherstellen",
             "Nichts wiederherzustellen", REDO_KEYS_TEXT),
        ):
            button.setEnabled(bool(stack))
            if stack:
                button.setToolTip(f"{action} ({changes_text(len(stack[-1]))}) – {keys}")
            else:
                button.setToolTip(empty)

    def apply_review_changes(self, changes):
        """
        Mehrere Prüfwerte auf einmal setzen und einmal speichern.
        changes: [(Zeile, Spalte, Wert)]. Rückgabe: [(Zeile, Spalte, alt, neu)].
        """

        model = self.proxy_model.sourceModel()

        if model is None:
            return []

        applied = []

        for row, column, value in changes:
            old = self.df.iat[row, column]
            if old != value:
                self.df.iat[row, column] = value
                applied.append((row, column, old, value))

        if not applied:
            return []

        model.set_values([(row, column, new) for row, column, _old, new in applied])

        self.save_reviews([row for row, _column, _old, _new in applied])
        self.update_review_summary()

        if self.summary_window is not None:
            self.summary_timer.start()

        return applied

    def bulk_review(self, status):
        """Alle angezeigten ungeprüften Erkennungen mit status bewerten."""

        model = self.proxy_model.sourceModel()

        if model is None or self.df.empty:
            return

        column = self.df.columns.get_loc(REVIEW_COLUMN)
        rows = [
            self.proxy_model.mapToSource(self.proxy_model.index(i, 0)).row()
            for i in range(self.proxy_model.rowCount())
        ]
        rows = [row for row in rows if self.df.iat[row, column] == STATUS_NONE]

        if not rows:
            QMessageBox.information(
                self, "Sammelbewertung",
                "Unter den angezeigten Erkennungen ist keine ungeprüfte.",
            )
            return

        species = self.df.loc[rows, "Common name"].value_counts()
        lines = [f"{count} × {name}" for name, count in species.head(8).items()]
        if len(species) > 8:
            lines.append(f"… und {len(species) - 8} weitere Arten")

        answer = QMessageBox.question(
            self,
            "Sammelbewertung",
            f"{len(rows)} ungeprüfte Erkennungen als „{STATUS_LABELS[status]}“ "
            "markieren?\n\n" + "\n".join(lines)
            + "\n\nBereits geprüfte Erkennungen bleiben unverändert. "
            "„↶ Rückgängig“ nimmt die Sammelbewertung als Ganzes zurück.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if answer != QMessageBox.Yes:
            return

        applied = self.apply_review_changes([(row, column, status) for row in rows])

        if applied:
            self.push_undo(applied)
            self.status_label.setText(
                f"{len(applied)} Erkennungen als „{STATUS_LABELS[status]}“ markiert."
            )

    def undo_review(self):
        """Letzte Bearbeitung (Prüfung, Sammelbewertung, Art, Notiz) zurücknehmen."""

        if not self.undo_stack:
            return

        group = self.undo_stack.pop()
        self.redo_stack.append(group)

        changed = self.replay_undo_group(
            [(row, column, old) for row, column, old, _new in reversed(group)]
        )
        self.status_label.setText(f"Rückgängig: {changes_text(changed)} zurückgenommen.")

    def redo_review(self):
        """Zuletzt zurückgenommene Bearbeitung wiederherstellen."""

        if not self.redo_stack:
            return

        group = self.redo_stack.pop()
        self.undo_stack.append(group)

        changed = self.replay_undo_group(
            [(row, column, new) for row, column, _old, new in group]
        )
        self.status_label.setText(f"Wiederhergestellt: {changes_text(changed)}.")

    def replay_undo_group(self, changes):
        """Werte aus Rückgängig/Wiederherstellen setzen, zur Zeile springen."""

        # Ein offener Editor würde sonst beim Schließen den alten Text zurückschreiben
        self.table.setFocus()
        self.merge_next_undo = False

        self.undoing = True
        try:
            applied = self.apply_review_changes(changes)
        finally:
            self.undoing = False

        self.update_undo_button()

        # Zur (ersten) betroffenen Zeile springen, falls sie angezeigt wird
        model = self.proxy_model.sourceModel()
        if model is not None and changes:
            target = self.proxy_model.mapFromSource(model.index(changes[0][0], 0))
            if target.isValid():
                self.table.select_row(target.row())

        return len(applied)

    def score_label(self, row=None):
        """„BirdNET-Confidence“ bzw. „BTO-Score“ für Beschriftungen."""

        label = self.source_label

        if row is not None:
            source = self.source_of_row(row)
            if source is not None:
                label = source.label

        if label == "BTO":
            return "BTO-Score"
        if label == "BirdNET":
            return "BirdNET-Confidence"
        return "Confidence"

    def mark_rejected_if_unreviewed(self, model, row):

        # Inzwischen eine andere CSV geladen?
        if model is not self.proxy_model.sourceModel():
            return

        if self.df.at[row, REVIEW_COLUMN] == STATUS_NONE:
            # Gehört zur Eingabe der Art: ein Schritt für Rückgängig
            self.merge_next_undo = True
            model.setData(
                model.index(row, self.df.columns.get_loc(REVIEW_COLUMN)),
                STATUS_REJECTED,
            )
