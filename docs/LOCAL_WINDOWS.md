# Lokale Windows-Entwicklung mit Docker Desktop

Diese optionale Umgebung startet PostgreSQL, Backup und Flask in Linux-Containern.
React/Vite läuft nativ unter Windows. Sie verwendet eigene Volumes und neue lokale
Zugangsdaten. PROD-/TEST-Konfigurationen, bestehende Deployments und alte lokale
PostgreSQL-Verzeichnisse werden nicht eingebunden oder verändert.

## Voraussetzungen und Einrichtung

- Docker Desktop mit laufender WSL2/Linux-Engine, Compose ab 2.24.4.
- Node.js gemäß `frontend/package.json`, pnpm gemäß dessen `packageManager`.
- Für VS Code: Python und Python Debugger (siehe Erweiterungsempfehlungen).

Alle Befehle im Repository-Hauptverzeichnis ausführen. Für einen neuen Checkout:

```powershell
New-Item -ItemType Directory -Force .local-dev | Out-Null
Copy-Item incoming.local.env.example .local-dev/docker.env
pnpm --dir frontend install --frozen-lockfile
```

Vorhandene private Dateien dabei nicht überschreiben. In `.local-dev/docker.env`
beide `REPLACE_WITH_...`-Platzhalter durch unterschiedliche, neu erzeugte lokale
Hex-Geheimnisse ersetzen. Beispielsweise je Wert:

```powershell
node -e "process.stdout.write(require('node:crypto').randomBytes(24).toString('hex'))"
```

Zusätzlich `.local-dev/docker-backup.env` mit genau diesem Eintrag erstellen:

```dotenv
AUTH_PROXY_SECRET=<derselbe lokale Wert wie BACKUP_CONTROL_SECRET in docker.env>
```

Das Backend hat bewusst ein leeres `AUTH_PROXY_SECRET` und verwendet die lokale
Entwicklungsidentität `local-admin`. Der Backup-Service erhält sein eigenes
Steuergeheimnis aus der zweiten Datei. Niemals PROD-/TEST-Geheimnisse übernehmen.
Automatische Backups sind lokal deaktiviert; manuelle Backups bleiben möglich.
Die privaten Dateien stehen ausschließlich unter dem Git-ignorierten `.local-dev/`.

## Starten und stoppen

Nur die lokale Compose-Datei verwenden, nicht mit PROD-/TEST-Overrides kombinieren:

```powershell
docker compose -f docker-compose.local.yml config --quiet
docker compose -f docker-compose.local.yml up -d --build postgres backup backend
```

`config --quiet` prüft die Konfiguration, ohne aufgelöste Geheimnisse auszugeben.
Das Backend führt beim Start weder Migrationen noch einen Restore aus.

Frontend in einem eigenen PowerShell-Terminal starten, oder den VS-Code-Task
`frontend: local dev` verwenden:

```powershell
$env:VITE_BASE_PATH = '/'
$env:VITE_API_URL = '/api'
$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:5000'
pnpm --dir frontend dev --host 127.0.0.1 --strictPort
```

Bei belegtem Port 5173 keinen zweiten Vite-Prozess starten.

| Dienst | Lokaler Zugang |
| --- | --- |
| Frontend | http://127.0.0.1:5173 |
| API / Healthcheck | http://127.0.0.1:5000/health |
| PostgreSQL | `127.0.0.1:55432`, Datenbank/Benutzer `incoming_local` |
| Backup-Healthcheck | http://127.0.0.1:8080/health |
| debugpy | `127.0.0.1:5678` |

Alle veröffentlichten Containerports sind an Loopback gebunden. Die Compose-Volumen
gehören zum separaten Projekt `incoming-local`; das Backend liest das Backup-Volume
nur. Die nativen Frontend-Einstellungen gelten ausschließlich für den jeweiligen
Prozess und ändern keine Env-Dateien oder Docker-Frontend-Builds.

```powershell
docker compose -f docker-compose.local.yml ps
docker compose -f docker-compose.local.yml logs --tail 50 backend backup
docker compose -f docker-compose.local.yml stop
```

Container können auch mit dem VS-Code-Task `local: containers up` gestartet werden.
Vite mit Strg+C im zugehörigen Terminal beenden. Kein `down -v` verwenden, wenn
lokale Daten erhalten bleiben sollen. Änderungen an Python-Abhängigkeiten erfordern
einen erneuten Build; Python-Quellcode wird aus `backend/` eingebunden.

## Debugging

Nach dem Start in VS Code unter „Ausführen und Debuggen“ wählen:

- `Backend: Docker attach` verbindet debugpy mit dem lokalen Port 5678 und ordnet
  Containerpfad `/app` dem Workspace-Ordner `backend/` zu.
- `Frontend: Edge` öffnet das native Frontend mit Source Maps.
- `Local: Backend + Frontend` startet beide Debug-Sitzungen gemeinsam.

Flask lädt geänderte Python-Dateien neu, Vite verwendet Hot Reload. Der interaktive
Werkzeug-Debugger ist deaktiviert; Breakpoints laufen über debugpy. Beim Anhalten
an einem Backend-Breakpoint können Healthchecks vorübergehend fehlschlagen.
Die bisherigen VS-Code-Tasks und Debug-Konfigurationen bleiben verfügbar.

## Datenbank, Restore und private Prüfberichte

Ein neues Volume enthält zunächst eine Datenbank ohne Anwendungstabellen.
Ein erfolgreicher Healthcheck allein bestätigt deshalb keine fachliche Bereitschaft.
Der vorhandene koordinierte Restore prüft auch das Sicherheitsbackup gegen das
Anwendungsschema. Eine schemalose Zieldatenbank muss vor diesem Restore-Weg nach
Freigabe mit den bestehenden Alembic-Migrationen initialisiert werden; die
Ownership-Migration benötigt einen explizit geprüften Plan. Keine Migration oder
Wiederherstellung automatisch starten und keine Schutzprüfungen umgehen.

Nach Freigabe den bestehenden Admin-/Backup-Restore-Workflow verwenden. Er erstellt
ein Sicherheitsbackup, stellt in einer separaten Staging-Datenbank wieder her,
prüft Schema und Modellvertrag und aktiviert erst danach die geprüfte Datenbank.
Ein Schema-Upgrade ist nur erforderlich, wenn das gewählte Backup älter als der
laufende Code ist. Bei `RECOVERY_REQUIRED` die Ursache prüfen und die bestehende
Recovery-Funktion erst nach erfolgreicher Datenbank-/Schemaprüfung verwenden.
Details: [Backup-Betriebshandbuch](DATABASE_BACKUP_OPERATIONS.md).

Nur bereits lokal bereitgestellte Backups verwenden, keine Verbindung zu PROD/TEST
aufbauen. Dumps, Tokens, Prüfsummen, lokale Bestandsberichte und Screenshots unter
`.local-dev/` aufbewahren und nicht committen. Nach einem Restore Browser neu laden,
Restorestatus und Datenbankstatus prüfen sowie Anmeldung, Eventkontext, Dashboard,
Athletenliste, Disposition und Import Center mit echten lokalen Daten kontrollieren.
Dies prüft die lokale Entwicklungsidentität, keine externe SSO-Anmeldung.

## Abgrenzung zu CI/CD und CodeServer

Die Compose-Datei übernimmt Service-Grundlagen aus `docker-compose.yml`, setzt aber
lokale Env-Dateien, Container, Volumes und Ports explizit neu. Die Basisdatei,
Produktions-Dockerfiles und `deploy.sh` werden nicht geändert. Die separate
CodeServer-Umgebung verwendet weiterhin ihre bestehenden TEST-Konfigurationen.

Der vorhandene GitHub-Actions-Workflow reagiert auf Änderungen an `backend/**` und
`docker-compose*.yml`. Ein Push dieser Konfiguration nach `dev` baut und veröffentlicht
deshalb die regulären `dev`-Images in GHCR. Er baut nicht `Dockerfile.dev` und führt
kein Deployment aus. TEST/PROD werden weiterhin ausdrücklich manuell ausgerollt.
