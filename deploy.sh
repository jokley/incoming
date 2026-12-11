#!/usr/bin/env bash
set -Eeuo pipefail

fail() { printf 'Deployment abgebrochen. %s\n' "$*" >&2; exit 1; }

[[ $# -ge 1 && $# -le 2 ]] || fail 'Aufruf: ./deploy.sh test|feature|prod [VERSION]'
environment=$1
case "$environment" in
  test|feature)
    stack=test; prefix=incoming-test; gateway=incoming-test-nginx; env_file=incoming.test.env
    if [[ $environment == feature ]]; then branch=feature/workspace-v2; else branch=dev; fi ;;
  prod) stack=prod; branch=main; prefix=freestyle-wm; gateway=incoming-nginx; env_file=incoming.env ;;
  *) fail 'Umgebung muss test, feature oder prod sein.' ;;
esac
requested=${2-}
if [[ $# -eq 2 && ! $requested =~ ^[0-9a-f]{40}-[1-9][0-9]*-[1-9][0-9]*$ ]]; then
  fail 'VERSION muss aus vollständigem Commit-SHA, Actions-Run-ID und Versuchsnummer bestehen.'
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root=$(pwd -P)
[[ -r $env_file ]] || fail "Runtime-Datei $env_file fehlt."
command -v flock >/dev/null || fail 'flock fehlt.'
lock=$(git rev-parse --git-path "incoming-deploy-$stack.lock")
exec 9>"$lock"
flock -n 9 || fail "Ein Deployment für $stack läuft bereits."

label() {
  docker inspect --type container --format "{{index .Config.Labels \"com.docker.compose.$2\"}}" "$1"
}

postgres="$prefix-postgres"
project=$(label "$postgres" project) || fail "Bestehender PostgreSQL-Container $postgres fehlt."
[[ $project =~ ^[a-z0-9][a-z0-9_-]*$ ]] || fail 'Compose-Projekt konnte nicht ermittelt werden.'
[[ $(label "$postgres" service) == postgres && $(label "$postgres" project.working_dir) == "$root" ]] ||
  fail 'PostgreSQL gehört zu einem anderen Compose-Checkout.'
compose_files=(-f "$root/docker-compose.yml")
if [[ $stack == test ]]; then
  [[ $project == incoming-test ]] || fail 'Der TEST-Container gehört nicht zum Projekt incoming-test.'
  compose_files+=(-f "$root/docker-compose.test.yml")
else
  [[ $project != incoming-test ]] || fail 'Das TEST-Projekt kann nicht für PROD verwendet werden.'
  config_container="$prefix-backend"
  if ! docker inspect --type container "$config_container" >/dev/null 2>&1; then
    config_container=$postgres
  fi
  [[ $(label "$config_container" project) == "$project" && $(label "$config_container" project.working_dir) == "$root" ]] ||
    fail 'Die PROD-Compose-Dateien gehören zu einem anderen Projekt oder Checkout.'
  IFS=, read -r -a files <<< "$(label "$config_container" project.config_files)"
  [[ ${files[0]-} == "$root/docker-compose.yml" ]] || fail 'Die PROD-Compose-Basis stimmt nicht mit diesem Checkout überein.'
  for file in "${files[@]:1}"; do
    [[ -f $file && -r $file && ${file##*/} != docker-compose.test.yml ]] ||
      fail "PROD-Override fehlt oder ist für TEST bestimmt. Datei $file"
    compose_files+=(-f "$file")
  done
fi

compose() { docker compose -p "$project" --env-file "$env_file" "${compose_files[@]}" "$@"; }

release_version=$(python3 - "$branch" "$requested" <<'PY'
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

branch, requested = sys.argv[1:]
repo = "jokley/incoming"
workflow = ".github/workflows/docker-images.yml"
headers = {"Accept": "application/vnd.github+json", "User-Agent": "incoming-deploy"}
if token := os.environ.get("GITHUB_TOKEN"):
    headers["Authorization"] = f"Bearer {token}"


def get(path, **params):
    url = f"https://api.github.com/repos/{repo}/actions/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as response:
        return json.load(response)


def version(run):
    return f"{run['head_sha']}-{run['id']}-{run['run_attempt']}"


def eligible(run):
    return (run["path"] == workflow and run["head_branch"] == branch
            and run["head_repository"]["full_name"] == repo
            and run["event"] in ("push", "workflow_dispatch"))


def successful(run):
    return run["status"] == "completed" and run["conclusion"] == "success"


def resolve():
    if requested:
        _, run_id, attempt = requested.split("-")
        run = get(f"runs/{run_id}/attempts/{attempt}")
        if eligible(run) and successful(run) and version(run) == requested:
            return requested
        return None

    for page in range(1, 11):
        runs = get("workflows/docker-images.yml/runs", branch=branch, per_page=100, page=page)["workflow_runs"]
        for run in runs:
            if not eligible(run):
                continue
            if successful(run):
                return version(run)
            # A later retry does not invalidate a previously published attempt.
            for attempt in range(run["run_attempt"] - 1, 0, -1):
                previous = get(f"runs/{run['id']}/attempts/{attempt}")
                if successful(previous):
                    return version(previous)
        if len(runs) < 100:
            break
    return None


try:
    release = resolve()
except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
    print(f"GitHub Actions konnte nicht geprüft werden ({type(error).__name__}).", file=sys.stderr)
    sys.exit(1)
if not release or not re.fullmatch(r"[0-9a-f]{40}-[1-9][0-9]*-[1-9][0-9]*", release):
    sys.exit(f"Keine vollständig veröffentlichte Version für {branch} gefunden.")
print(release)
PY
) || fail 'Release konnte nicht bestätigt werden.'
image_branch=${branch//\//-}
export INCOMING_IMAGE_VERSION=$release_version
export INCOMING_TEST_IMAGE_BRANCH=$image_branch
printf 'Deployment %s verwendet %s-%s im Projekt %s.\n' "$environment" "$branch" "$release_version" "$project"

backup=$(compose ps --all -q backup)
[[ -n $backup && $backup != *$'\n'* && $(label "$backup" project) == "$project" ]] ||
  fail 'Der bisherige Backup-Container konnte nicht eindeutig zugeordnet werden.'
volume() {
  docker inspect --type container --format "{{range .Mounts}}{{if and (eq .Type \"volume\") (eq .Destination \"$2\")}}{{.Name}}{{end}}{{end}}" "$1"
}
db_volume=$(volume "$postgres" /var/lib/postgresql/data)
backup_volume=$(volume "$backup" /backups)
[[ -n $db_volume && -n $backup_volume ]] || fail 'Die vorhandenen Datenbank- oder Backup-Volumes fehlen.'
if [[ $environment == prod ]]; then
  compose config --format json | python3 scripts/check_production_compose.py
else
  [[ $db_volume == incoming-test-postgres-data && $backup_volume == incoming-test-postgres-backups ]] ||
    fail 'Die eingebundenen TEST-Volumes entsprechen nicht dem TEST-Stack.'
fi

compose config --format json | python3 -c '
import json
import sys
from urllib.parse import unquote, urlsplit

image_branch, version, postgres, db_volume, backup_volume = sys.argv[1:]
try:
    config = json.load(sys.stdin)
    services, volumes = config["services"], config["volumes"]
    for service in ("frontend", "backend", "backup"):
        spec = services[service]
        if spec["image"] != f"ghcr.io/jokley/incoming-{service}:{image_branch}-{version}" or spec.get("build"):
            sys.exit(f"Compose verwendet ein abweichendes Image oder einen lokalen Build für {service}.")
    if services["postgres"]["container_name"] != postgres:
        sys.exit("Compose verweist auf einen anderen PostgreSQL-Container.")
    for service, target, expected, readonly in (
        ("postgres", "/var/lib/postgresql/data", db_volume, False),
        ("backup", "/backups", backup_volume, False),
        ("backend", "/backups", backup_volume, True),
    ):
        mount, = [mount for mount in services[service]["volumes"] if mount["target"] == target]
        if (mount["type"] != "volume" or volumes[mount["source"]]["name"] != expected
                or bool(mount.get("read_only")) != readonly):
            sys.exit(f"Compose würde ein abweichendes Volume für {service} verwenden.")
    if image_branch == "main" and {db_volume, backup_volume} & {"incoming-test-postgres-data", "incoming-test-postgres-backups"}:
        sys.exit("PROD darf keine TEST-Volumes verwenden.")
    db_env = services["postgres"]["environment"]
    backend_env = services["backend"]["environment"]
    backup_env = services["backup"]["environment"]
    database = urlsplit(backend_env["DATABASE_URL"])
    db_names = {"postgres", postgres}
    if (database.hostname not in db_names or backup_env.get("POSTGRES_HOST", "postgres") not in db_names
            or unquote(database.path.lstrip("/")) != db_env["POSTGRES_DB"]
            or backup_env.get("POSTGRES_DB") != db_env["POSTGRES_DB"]):
        sys.exit("Backend und Backup müssen auf die PostgreSQL-Datenbank dieses Projekts zeigen.")
    if image_branch == "main" and any(net.get("name") in {"dev-net", "incoming-test-net"}
                                for net in config["networks"].values()):
        sys.exit("PROD darf keine TEST-Netze verwenden.")
    for service in ("postgres", "backup", "backend", "frontend"):
        if not services[service].get("healthcheck", {}).get("test") or services[service]["healthcheck"].get("disable") or services[service]["healthcheck"]["test"][0] == "NONE":
            sys.exit(f"Compose-Healthcheck für {service} fehlt.")
except (KeyError, ValueError, TypeError):
    sys.exit("Compose-Konfiguration konnte nicht vollständig geprüft werden.")
' "$image_branch" "$release_version" "$postgres" "$db_volume" "$backup_volume"

check_health() {
  [[ $(docker inspect --type container --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$1") == healthy ]] ||
    fail "Container $1 ist nicht gesund."
}
check_health "$postgres"
running_backend=$(compose ps -q backend)
if [[ -n $running_backend &&
      $(docker inspect --type container --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$running_backend") == starting ]]; then
  fail 'Das bisherige Backend startet noch. Laufende Migration erst abschließen lassen.'
fi
compose pull frontend backend backup

if [[ $stack == test ]]; then
  revision=$(compose exec -T postgres sh -eu -c '
    PGOPTIONS="-c default_transaction_read_only=on" psql -XAt -v ON_ERROR_STOP=1 \
      -h /var/run/postgresql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT version_num FROM alembic_version"
  ') || fail 'Der aktuelle Alembic-Stand von TEST konnte nicht gelesen werden.'
  [[ $revision =~ ^[a-zA-Z0-9_]+$ ]] ||
    fail 'TEST hat keinen eindeutigen Alembic-Stand. Schema vor dem Deployment prüfen.'

  # Read only the target image's migration graph. Bypass its normal startup
  # and keep the disposable check container off all networks.
  docker run --rm -i --network none --pull never --entrypoint python \
    "ghcr.io/jokley/incoming-backend:$image_branch-$release_version" - "$revision" <<'PY' ||
import sys
from alembic.config import Config
from alembic.script import ScriptDirectory

current = sys.argv[1]
graph = ScriptDirectory.from_config(Config("/app/alembic.ini"))
target = graph.get_current_head()
if not target or not any(node.revision == current for node in graph.walk_revisions("base", target)):
    sys.exit(f"TEST-Schema {current} ist mit dem Zielstand {target} nicht kompatibel.")
print(f"TEST-Schema geprüft: {current} → {target}")
PY
    fail 'Alembic-Prüfung fehlgeschlagen. Abwärtsmigration und Restore sind separate Vorgänge.'
fi

if [[ $environment == prod ]]; then
  check_health "$backup"
  compose exec -T -e PYTHONPATH=/opt/backend backup python - <<'PY'
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from restore_coordination import read_status, NORMAL

try:
    root = Path(os.environ.get("BACKUP_DIR", "/backups"))
    if read_status(root)["state"] not in NORMAL:
        raise ValueError
    status = json.loads((root / "last-backup.json").read_text())
    created = datetime.fromisoformat(status["created"])
    age = (datetime.now(timezone.utc) - created).total_seconds()
    filename = status["filename"]
    if (status["status"] != "success" or status["database"] != os.environ["POSTGRES_DB"]
            or status["category"] not in {"automatic", "manual"}
            or not 0 <= age <= 48 * 3600 or Path(filename).name != filename):
        raise ValueError
    dump = root / status["category"] / filename
    if not dump.is_file() or not 0 < dump.stat().st_size == status["size"]:
        raise ValueError
    subprocess.run(["pg_restore", "--list", str(dump)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
    sys.exit("PROD-Backup fehlt, ist fehlerhaft oder älter als 48 Stunden, oder ein Restore ist aktiv.")
print(f"PROD-Backup geprüft ({created.isoformat()}).")
PY
fi

history=$(git rev-parse --git-path "incoming-deploy-$stack.log")
umask 077
{
  printf '\n%s %s Ziel %s-%s\n' "$(date -u +%FT%TZ)" "$project" "$branch" "$release_version"
  for service in frontend backend backup; do
    previous=$(compose ps --all -q "$service")
    if [[ -n $previous ]]; then
      docker inspect --type container --format 'Bisher {{.Name}} {{.Config.Image}} {{.Image}}' "$previous"
    else
      printf 'Bisher kein Container für %s\n' "$service"
    fi
  done
} | tee -a "$history"

trap 'printf "Deployment fehlgeschlagen. Prüfe Compose-Status und Backend-/Backup-Logs. Vorherige Images: %s\n" "$history" >&2' ERR
up=(-d --no-deps --no-build --pull never --wait --wait-timeout 180)
compose up "${up[@]}" backup
compose up "${up[@]}" backend
compose exec -T backend python -m alembic -c /app/alembic.ini current
compose up "${up[@]}" frontend
compose up "${up[@]}" --force-recreate "$gateway"
compose ps
for attempt in {1..10}; do
  if compose exec -T "$gateway" wget -Y off -q -O - -T 3 http://127.0.0.1:8080/health; then
    break
  fi
  [[ $attempt -lt 10 ]] || fail 'Der Nginx-Healthcheck ist fehlgeschlagen.'
  sleep 2
done
printf '\n%s %s %s-%s erfolgreich\n' "$(date -u +%FT%TZ)" "$project" "$branch" "$release_version" | tee -a "$history"
