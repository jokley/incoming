# Incoming: PROD und gemeinsames TEST / LOCAL/DEV

## Dateien und gemeinsame Compose-Basis

| Zweck | Compose | Environment | Vorlage |
| --- | --- | --- | --- |
| PROD | `docker-compose.yml` | `incoming.env` | `incoming.env.example` |
| TEST | Basis + `docker-compose.test.yml` | `incoming.test.env` | `incoming.test.env.example` |
| CodeServer LOCAL/DEV | direkte Prozesse | **dieselbe** `incoming.test.env` | dieselbe Vorlage |

LOCAL und DEV sind dieselbe Umgebung. Keine `.env.local`, keine separate lokale
Runtime-Datenbank und kein lokaler Backup-Service. **Änderungen aus CodeServer
verändern bewusst die TEST-Daten**, auch wenn der TEST-Webstack gleichzeitig läuft.
PROD und TEST verwenden getrennte Image-Tags, Container, Daten, Volumes, Auth und Routing.
Die echten Environment-Dateien sind gitignored und nicht Bestandteil der Images.

Voraussetzung: Compose >= 2.24.4; statisch geprüft mit 2.40.3. Die Plattform besitzt
`dev-net` und `edge-net` (beide external). Incoming besitzt nur `incoming-test-net`.
Keine Hostports, Docker-Socket-Mounts oder Infra-Änderungen in diesem PR.

## Runtime-Konfiguration

Für eine neue Konfiguration `incoming.test.env.example` nach `incoming.test.env`
kopieren. Für einen bestehenden Stack **die bestehenden TEST-Werte übernehmen**,
insbesondere Passwort, Proxy-Secret, Datenbank und Benutzer. Ein geänderter
`POSTGRES_PASSWORD`-Wert ändert nicht das Passwort im bestehenden Datenvolume.
Keine PROD-Credentials kopieren. Zwei verschiedene URL-sichere Hex-Secrets für
Passwort und Auth nur bei einer neuen Installation erzeugen, nicht ungeplant rotieren.

Die Datei enthält vollständige Runtime-Werte: PostgreSQL-Verbindung, Proxy-Auth,
Superadmin, Betriebsmodus, Logging, Wartungsmodus, optionalen Event-Pin, CORS,
Backup-Verbindung/-Pfad/-Zeitplan und Vite-Proxy. `DATABASE_URL` wird **in dieser
Datei** aus DB/User/Passwort zusammengesetzt, nicht im Compose-YAML umgeschrieben.
Für abweichende Legacy-Passwörter auf URL-Encoding achten; nicht ungeprüft rotieren.
`DATABASE_BACKEND` wird vom aktuellen Code nicht ausgewertet.

`FLASK_ENV=production` erhält den normalen geschützten App-Betrieb auch bei
TEST-Daten. Kein `AUTH_DEV_USER` und keine automatische Admin-Identität.
`AUTH_PROXY_SECRET` muss zum vertrauenswürdigen TEST-Auth-Gateway passen.
`SUPERADMIN_USERNAME` und `OPERATIONAL_EVENT_ID` nur bewusst setzen; ein Event-Pin
vergibt keine Zugriffsrechte. Der Backend-Start migriert wie bisher automatisch;
neue leere Datenbanken benötigen weiterhin den Ownership-Preflight/Plan aus
[event-ownership-pr1.md](event-ownership-pr1.md). Kein Init/Reset/Stamp in diesem PR.

Compose lädt `incoming.test.env` mit **ersetzendem** servicebezogenem `env_file`;
`incoming.env` wird nicht übernommen. `--env-file incoming.test.env` liefert die
Compose-Interpolation und verhindert den impliziten Rückgriff auf eine alte `.env`.
Es bleiben keine Runtime-Werte parallel in YAML gepflegt. Eine versehentlich
exportierte Shellvariable kann die `${...}`-Interpolation beeinflussen: in einem
sauberen Terminal arbeiten und vor dem Start mit `config --quiet` prüfen.
`config` ohne `--quiet` kann Secrets ausgeben; nicht veröffentlichen.

## Dienste, DNS und Speicher

Die TEST-Service-Keys sind `backend`, `frontend`, `postgres`, `backup` und
`incoming-test-nginx`. Die Datenservices behalten ihre qualifizierten
Containernamen. ETL bleibt opt-in (`etl`-Profil), ohne Snapshot-/Host-Mounts.

PostgreSQL und Backup haben auf **incoming-test-net und dev-net** explizit die
Namen `incoming-test-postgres` und `incoming-test-backup`. Alle Verbraucher nutzen
sie unverändert: Port 5432 bzw. 8080. Keine generischen DB-/Backup-Aliase auf dev-net.
Backend hat beide internen/DEV-Netze, Frontend nur incoming-test-net. Nur
`incoming-test-nginx` hängt zusätzlich an edge-net; kein `incoming-nginx`-Alias.
Nginx-Konfiguration und bestehende Healthchecks werden beibehalten.

Bestehende physische Volumes bleiben **exakt**:

- `incoming-test-postgres-data` für PostgreSQL.
- `incoming-test-postgres-backups` für Backup/Restore, Backend read-only.

Kein Source-Bindmount des Backends, keine PROD-Mounts. Einziger Host-Mount im
Webstack: `./nginx/nginx.conf` read-only. `!override` für Env-Dateien, Abhängigkeiten,
Mounts und Netze und `!reset` für alte Services/Ports bleiben nötig: normale
Compose-Merges würden PROD-Einträge ergänzen, statt sie sicher zu entfernen.
## TEST-Deployment

Die [Deployment-Anleitung](DEPLOYMENT.md#test) beschreibt Laden, Start und
Healthchecks für die GHCR-Images. TEST immer mit Projekt `incoming-test`, beiden
Compose-Dateien und seiner eigenen Env-Datei starten.

## CodeServer LOCAL/DEV

Den pnpm-Store außerhalb des Workspace ablegen, damit Paketdateien die
CodeServer-Dateiüberwachung und Suche nicht belasten. Vor der Installation
der Frontend-Abhängigkeiten einmal im CodeServer ausführen:

```sh
pnpm config set store-dir /home/coder/.local/share/pnpm/store
```

CodeServer muss bereits an dev-net hängen. **DNS/HTTP allein reicht nicht:** Der
bestehende Restore-Schutz benötigt dasselbe lokale POSIX-Volume
`incoming-test-postgres-backups` auch im CodeServer, read-only unter `/backups`.
Eine Kopie, ein eigenes Verzeichnis oder ein Remote-Filesystem ersetzt die
geteilten Lock-Inodes nicht. Dies ist eine externe Voraussetzung; keine Änderung
am CodeServer-/Infra-Repository hier. Ohne diesen Mount den lokalen Backend-
Betrieb nicht aufnehmen und den Restore-Schutz nicht deaktivieren.

Weiterhin erforderlich: Python-/Frontend-Abhängigkeiten und gleicher Schema-/Code-
Stand wie TEST. Die lokale Identität wird ausschließlich beim Prozessstart gesetzt,
nie in der gemeinsamen Env-Datei. Der Vite-Dev-Proxy entfernt externe Auth-Header,
damit Flask den ausdrücklich gesetzten lokalen Benutzer verwendet.

```sh
backend/.venv/bin/python scripts/dev-start.py backend --check
backend/.venv/bin/python scripts/dev-start.py backend
# Zweites Terminal:
backend/.venv/bin/python scripts/dev-start.py frontend
```

Details zu Zielschutz, Hot Reload, getrenntem ausgehendem Backup-Control-Secret,
Browserpfaden und Uploadgrenze: [LOCAL_DEV_RUNTIME.md](LOCAL_DEV_RUNTIME.md).
Keine Docker-Steuerung, automatische Migration oder Restore durch diese Helfer.

## Automatisierte Tests sind keine LOCAL/DEV-Runtime

Destruktive Migrationstests dürfen **nie** auf die gemeinsame TEST-Datenbank.
`scripts/test_backend.py` liest keine Env-Dateien mehr und erzwingt weiterhin
seine separate, wegwerfbare Loopback-Instanz auf 55432 mit den bestehenden Test-
Guards. Die bisherige `compose.test.yaml` liegt nur noch als unveränderte Fixture
unter `backend/tests/fixtures/postgres.compose.yml`; sie gehört nicht zum Webstack
und ist kein zusätzlicher CodeServer-Dienst. `scripts/dev_local.py` bleibt nur
für historische isolierte Restore-Prüfungen mit explizitem `--env-file` erhalten;
es erzeugt keine `.env.local` und ist nicht der normale CodeServer-Startweg.

## Bereits eingerichteten TEST-Stack separat bedienen

Im TEST-Checkout mit den bestehenden Image-Variablen und derselben Projekt-ID:

```sh
test_stack() {
  docker compose -p incoming-test --env-file incoming.test.env \
    -f docker-compose.yml -f docker-compose.test.yml "$@"
}
test_stack start
# Bei Bedarf später
test_stack stop
```

Für die erstmalige Übernahme der geänderten Konfiguration den bisherigen
[TEST-Deploymentweg](DEPLOYMENT.md#test) verwenden. Start allein übernimmt
keine neuen Variablen. Nur TEST setzt PYTHONFAULTHANDLER=1 für Backend,
Backup und optionalen ETL. ETL bleibt im Profil. Die regulären Dienste
starten mit unless-stopped nach einem Reboot, sofern zuvor nicht gestoppt.
