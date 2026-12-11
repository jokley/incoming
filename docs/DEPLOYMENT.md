# Incoming auf Hetzner mit GHCR betreiben

## Build und Image-Versionen

Der Workflow **Docker images** (`.github/workflows/docker-images.yml`) baut
Frontend, Backend und Backup für `linux/amd64` und `linux/arm64`. Docker wählt
beim Pull die Variante für den Host. Auf ARM64 einen erfolgreichen Lauf mit
dieser Multiarch-Version verwenden. Der Backup-Dienst benötigt die Migrationen
für Restore-Vorgänge aus demselben Quellstand.

PRs gegen `dev` oder `main` validieren die Builds mit lesendem Repository-Token.
Pushes auf `dev`, `feature/workspace-v2` und `main` in `jokley/incoming` veröffentlichen jedes Image
nach erfolgreichem Build beider Architekturen. Erst nach allen drei Publikationen
erscheint die gemeinsame Release-Version in der Zusammenfassung. Der Workflow kann auf diesen
Branches auch manuell gestartet werden, sobald er auf dem Default-Branch
verfügbar ist. Dokumentationsänderungen ohne Build-/Compose-Bezug überspringen
die automatischen Builds. Für eine Veröffentlichung eines solchen Stands
den manuellen Lauf wählen. Buildx speichert die Layer getrennt je Dienst im
GitHub-Actions-Cache. Beim Frontend liegt `pnpm install --frozen-lockfile` vor
dem Kopieren der Quellen und wird bei unverändertem Manifest und Lockfile
wiederverwendet.

| Image | TEST (`test`) | TEST (`feature`) | PROD |
| --- | --- | --- | --- |
| `ghcr.io/jokley/incoming-frontend` | `dev-<VERSION>` | `feature-workspace-v2-<VERSION>` | `main-<VERSION>` |
| `ghcr.io/jokley/incoming-backend` | `dev-<VERSION>` | `feature-workspace-v2-<VERSION>` | `main-<VERSION>` |
| `ghcr.io/jokley/incoming-backup` | `dev-<VERSION>` | `feature-workspace-v2-<VERSION>` | `main-<VERSION>` |

`VERSION` besteht aus vollständigem Git-Commit-SHA, Actions-Run-ID und
Versuchsnummer. Den Wert für `INCOMING_IMAGE_VERSION` aus der Zusammenfassung
eines **erfolgreichen** Publish-Laufs übernehmen. Automatische Läufe verwenden
keine veränderlichen Branch- oder `latest`-Tags. Jeder erneute Versuch bekommt
einen eigenen Tag. Falls ein Build oder Registry-Push fehlschlägt, kann ein
unvollständiger Satz neuer Tags übrig bleiben. Nur einen erfolgreichen Lauf
mit allen drei Images deployen. Für Rollbacks die vorherigen Tags und Digests
in GHCR behalten.

## GitHub und Registry-Anmeldung

- GitHub Actions für das Repository aktivieren und Checkout sowie die
  verwendeten offiziellen Docker-Actions in der Actions-Richtlinie erlauben.
  Der Publish-Job nutzt den eingebauten `GITHUB_TOKEN` mit `contents: read`
  und `packages: write`. Die globale Token-Voreinstellung kann lesend bleiben.
- Die drei GHCR-Packages privat halten. Falls ein Package bereits existiert,
  in den Package-Einstellungen unter **Manage Actions access** dem Repository
  `jokley/incoming` Schreibzugriff erteilen. Der Operator für den Server-Pull
  benötigt Leserechte an den Packages.
- Auf Hetzner einmalig unter demselben Betriebskonto anmelden, das Compose
  ausführt. Einen PAT (classic) mit `read:packages` verwenden. Den Token
  aus einem Passwortmanager abrufen und dessen Ausgabe an
  `docker login ghcr.io --username "$GHCR_USER" --password-stdin` leiten.
  Interaktiv in Bash geht es auch so:

```bash
read -r -p 'GitHub-Benutzer: ' GHCR_USER
read -rs -p 'GHCR-Lesetoken: ' GHCR_TOKEN
printf '\n'
printf '%s' "$GHCR_TOKEN" | docker login ghcr.io --username "$GHCR_USER" --password-stdin
unset GHCR_TOKEN
```

Docker-Credential-Store verwenden oder die Docker-Konfiguration des
Betriebskontos vor fremdem Zugriff schützen. Token und Runtime-Env-Dateien
bleiben auf dem Server bzw. im Passwortmanager.

## Deployment per Skript

Das Skript wird im bestehenden Deployment-Checkout des jeweiligen Stacks
ausgeführt. Es braucht Bash, Git, Python 3, `flock`, Docker Compose ab 2.24.4
und Zugriff auf GitHub Actions sowie GHCR. Die einmalige GHCR-Anmeldung steht oben.
Für die öffentliche Actions-API genügt normalerweise der anonyme Zugriff.
Bei einem API-Limit kann optional ein GitHub-Token mit lesendem Actions-Zugriff
über `GITHUB_TOKEN` bereitgestellt werden. Die GHCR-Anmeldung bleibt davon getrennt.

```bash
./deploy.sh test
./deploy.sh feature
./deploy.sh test "$PREVIOUS_TEST_VERSION"
./deploy.sh feature "$PREVIOUS_FEATURE_VERSION"
./deploy.sh prod
./deploy.sh prod "$PREVIOUS_PROD_VERSION"
```

Der jeweilige Checkout muss das Skript und die passende Compose-Konfiguration
bereits enthalten. Der Aufruf wählt ohne Versionsangabe die neueste erfolgreiche
Veröffentlichung auf `dev` für `test`, `feature/workspace-v2` für `feature`
oder `main` für `prod`. Er lädt alle drei
Images genau dieses Builds, bevor er Container ändert. Eine explizite Version
muss ebenfalls zu einem erfolgreichen Lauf des passenden Branches gehören.
Für Rollbacks den Wert im Format `SHA-RUN_ID-RUN_ATTEMPT` ohne Präfix übergeben.

PROD leitet Projektname und Reihenfolge der Compose-Dateien aus den
Container-Labels des bestehenden Stacks ab. Bei einem fehlenden Backend dienen
die Labels von PostgreSQL als Quelle. Vorhandene Overrides müssen an den
hinterlegten Pfaden lesbar sein. Abweichende Images, Datenbankziele oder
Volume-Zuordnungen führen zum Abbruch. TEST bleibt an das Projekt
`incoming-test` und die beiden TEST-/Basisdateien gebunden.

Beide TEST-Modi laufen in `/home/Projects/incoming-test` und verwenden dasselbe
Projekt, dieselben Volumes, denselben Nginx-Zugang, dieselbe Sperre und dasselbe
Protokoll. Die Workflow-Erweiterung muss auch auf `feature/workspace-v2`
enthalten sein, bevor dieser Branch einen passenden Image-Satz veröffentlicht.
GitHub Actions veröffentlicht Images. TEST wird mit dem Skript manuell umgeschaltet.

Vor dem Containerwechsel liest das Skript die aktuelle TEST-Revision und prüft
den Migrationsgraphen des Zielimages. Derselbe Stand und ein Upgrade-Pfad zum
Ziel sind zulässig. Bei unbekannter, uneindeutiger oder neuerer Revision endet
der Rollout vor dem ersten Containerwechsel. Eine erforderliche
Vorwärtsmigration läuft wie bisher beim Start des Backends.

### Release-Test für Workspace 2.0

1. Workspace 2.0 nach `dev` integrieren.
2. TEST bewusst aus einem aktuellen PROD-Backup wiederherstellen.
3. Den neuen `dev`-Stand mit `./deploy.sh test` deployen und die Migration prüfen.
4. Fachfunktionen, Quoten und Buchungen auf TEST kontrollieren.
5. Erst danach über `main` für PROD freigeben.

Vor PROD muss ein erfolgreiches Backup der letzten 48 Stunden vorliegen.
Das Skript prüft den Restore-Status, die tatsächliche Dump-Datei und ihre
Lesbarkeit mit `pg_restore --list`. Den Rollout im Wartungsfenster starten
und laufende Imports oder Restores vorher abschließen. Ein Merge nach
`main` gibt das Release frei. Der manuelle Skriptaufruf startet das Deployment
ohne weitere Bestätigungsabfrage. Das Skript verwendet den vorhandenen
Backend-Entrypoint für Migrationen und prüft die Gesundheit der Dienste.
PostgreSQL bleibt gestartet. Bei einem Fehler endet die Befehlsfolge.

Die vorherigen Image-Referenzen und Image-IDs stehen im Deploy-Protokoll
unter `git rev-parse --git-path incoming-deploy-test.log` bzw.
`git rev-parse --git-path incoming-deploy-prod.log`. Vor dem Start einer
älteren Version die Kompatibilität zum aktuellen Datenbankschema prüfen.
Ein Image-Rollback setzt keine Migration zurück. Das Skript startet keine
Datenbank-Restores.

## Manuelle Einzelbefehle

### Vor dem Update

Maßgeblich für PROD ist die vorhandene `docker-compose.yml` aus dem
Betriebscheckout. Das [bisherige VPS-Runbook](go-live-infrastructure-restore.md#rollout-auf-dem-bestehenden-vps--ausschließlich-durch-operator)
nennt `/home/Projects/incoming` und einen möglichen lokalen Compose-Override.
Die Konfiguration des laufenden Hosts lässt sich vor der Umstellung über die
Compose-Labels des Containers feststellen:

```bash
docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.project.working_dir"}} {{index .Config.Labels "com.docker.compose.project.config_files"}}' freestyle-wm-backend
docker inspect --format '{{range .Mounts}}{{println .Destination .Type .Name}}{{end}}' freestyle-wm-postgres freestyle-wm-backup
```

Alle Befehle im jeweiligen bestehenden Deployment-Verzeichnis mit seinem
bisherigen Projektnamen und seinen vorhandenen Runtime-Dateien ausführen.
Bei einem lokalen PROD-Override dessen Optionen prüfen und die benötigten
Betriebseinstellungen in der unten definierten `prod`-Funktion mit der
bisherigen Dateireihenfolge übernehmen. Alte `build:`-, `image:`- und
Backend-Mount-Overrides unter `/app` entfernen. Den bisherigen Compose-Stand
und die laufenden Images vor der ersten Umstellung sichern. Solange das alte
Backend seinen Code per Bind-Mount lädt, vor einem Git-Checkout in dessen
Deployment-Verzeichnis das Backend im Wartungsfenster stoppen.

Compose ab 2.24.4 verwenden und die Compose-/Nginx-Dateien aus dem gewählten
Release-Commit übernehmen. `incoming.env` und `incoming.test.env` getrennt
beibehalten. PostgreSQL und Backup behalten ihre bestehenden Volumes. PROD
nutzt `edge-net` über `incoming-nginx`. TEST nutzt seine vorhandenen
`incoming-test-net`, `dev-net` und `edge-net` mit `incoming-test-nginx`.
Beide Varianten behalten den relativen Frontend-API-Pfad `/api`.

## TEST

Aus einem erfolgreichen `dev`-Lauf den Wert ohne `dev-` übernehmen.
Die folgenden Bash-Befehle aktualisieren den bestehenden TEST-Stack.
Während der Backend-Migration keine parallelen lokalen TEST-Schreiber laufen lassen.

```bash
export INCOMING_IMAGE_VERSION='<VERSION aus dev>'
test_compose() {
  docker compose -p incoming-test --env-file incoming.test.env \
    -f docker-compose.yml -f docker-compose.test.yml "$@"
}
(
  set -e
  test_compose config --quiet
  test_compose pull frontend backend backup
  test_compose up -d --no-deps --no-build --pull never --wait --wait-timeout 180 backup
  test_compose up -d --no-deps --no-build --pull never --wait --wait-timeout 180 backend frontend
  test_compose up -d --no-deps --no-build --pull never --force-recreate incoming-test-nginx
  test_compose ps
  test_compose exec -T incoming-test-nginx wget -q --spider http://127.0.0.1:8080/health
)
```

Die gezielte Aktualisierung übernimmt PostgreSQL aus dem laufenden Stack.
Die Neuerstellung von Nginx lädt die Release-Konfiguration und löst die
internen Upstream-Adressen nach dem Containerwechsel neu auf. Abschließend
im TEST-Webzugang Anmeldung und einen lesenden API-Aufruf prüfen.

## PROD

Nur ein freigegebenes `main`-Release im Wartungsfenster verwenden. Vorher
den aktuellen Tag, Digests, Git-Stand, Alembic-Stand und die bisherigen
Compose-Dateien für den Rollback festhalten. Laufende Imports oder Restores
abschließen. In der Backup-Verwaltung ein frisches Backup erstellen und
Erfolg, Zeitstempel und Größe prüfen. Das bestehende
[Backup-Betriebshandbuch](DATABASE_BACKUP_OPERATIONS.md) beschreibt die
isolierte Restore-Prüfung. Bei einem fehlgeschlagenen Backup oder offenen
Restore-Status den Rollout anhalten.

```bash
export PROD_PROJECT='<bisheriger PROD-Projektname aus docker inspect>'
export INCOMING_IMAGE_VERSION='<freigegebene VERSION aus main>'
prod() {
  docker compose -p "$PROD_PROJECT" --env-file incoming.env -f docker-compose.yml "$@"
}
(
  set -eo pipefail
  prod config --format json | python3 scripts/check_production_compose.py
  prod config --images
)
```

Die Bildliste vor dem Pull prüfen. Frontend, Backend und Backup müssen alle
auf exakt `main-$INCOMING_IMAGE_VERSION` zeigen. Die vorhandenen Netzwerke,
Volumes und der Name des Compose-Projekts bleiben bestehen. Erst danach starten:

```bash
(
  set -e
  prod pull frontend backend backup
  prod up -d --no-deps --no-build --pull never --wait --wait-timeout 180 backup
  prod up -d --no-deps --no-build --pull never --wait --wait-timeout 180 backend
  prod exec -T backend python -m alembic -c /app/alembic.ini current
  prod up -d --no-deps --no-build --pull never --wait --wait-timeout 180 frontend
  prod up -d --no-deps --no-build --pull never --force-recreate incoming-nginx
  prod ps
  prod exec -T incoming-nginx wget -q --spider http://127.0.0.1:8080/health
)
```

Der vorhandene Backend-Entrypoint führt `alembic upgrade head` unter dem
Restore-Schutz vor Gunicorn aus. Bei einem fehlgeschlagenen Start den
nächsten Schritt auslassen und `prod logs --tail=100 backend backup` prüfen.
Den von `alembic current` gemeldeten Stand mit dem Release abgleichen.
Danach Backup-Status, Anmeldung und einen lesenden API-Aufruf am externen
PROD-Endpunkt prüfen.

## Rollback

Den letzten funktionierenden `main`-Build bzw. in TEST den letzten
funktionierenden `dev`-Build auswählen. Die dazugehörigen Compose-/Nginx-Dateien
beibehalten bzw. wiederherstellen und `INCOMING_IMAGE_VERSION` auf dessen
konkrete Version setzen. Mit derselben Compose-Funktion und demselben Projekt
erneut den Pull-, Start- und Healthcheck-Ablauf ausführen. Für den allerersten
GHCR-Rollout dienen die zuvor gesicherten lokalen Images und die damalige
Betriebskonfiguration als Rückfallstand.

Vor dem Start älterer Images prüfen, dass Backend und Backup mit dem
aktuellen Datenbankschema kompatibel sind. Ein Image-Wechsel setzt keine
Migration zurück. Bei inkompatiblem Schema Backend gestoppt lassen und
den freigegebenen Restore-Ablauf im
[Backup-Betriebshandbuch](DATABASE_BACKUP_OPERATIONS.md#wiederherstellung-niemals-automatisch)
verwenden. Daten- und Backupvolumes bleiben beim Image-Wechsel erhalten.
