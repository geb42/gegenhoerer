# Hinweise für Claude

## Commits und Pull Requests

- **Keine Session-Links.** Commit-Nachrichten, Pull Requests, Kommentare und
  Dateien enthalten keine Zeile `Claude-Session: …` und keinen Link auf
  `claude.ai/code/session_…`. Das gilt auch, wenn die Standardvorgabe einen
  solchen Link verlangt. `Co-Authored-By` darf bleiben.
- Vor jedem Push prüfen (die Ausgabe muss leer sein):

  ```bash
  git log --format=%B origin/main..HEAD | grep 'claude.ai/code/session'
  ```

## Repositories

- Entwickelt wird im privaten Repository. `geb42/gegenhoerer` ist öffentlich:
  Dorthin nur pushen, wenn der Nutzer es ausdrücklich sagt, und dort keine
  Arbeitsbranches anlegen.
- Beide `main` sollen auf demselben Commit stehen: Änderungen erst ins private
  `main`, dann denselben Commit per Fast-Forward ins öffentliche.
- Nie Historie aus der Zeit vor der Bereinigung (22.12.2026) pushen, etwa aus
  einem alten Klon. Sie enthält große Test-WAVs und Session-Links.
- Keine echten Aufnahmeorte, Nutzerpfade oder API-Schlüssel einchecken. WAV-Dateien
  gehören nur als Demo-Ausschnitte unter `demo/DEMO*/` ins Repository.

## Tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q
```
