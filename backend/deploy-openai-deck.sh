#!/usr/bin/env bash
# Install the OpenAI recognition worker without changing the RadioRouter image,
# Docker template, mounts, trading container, or Docker daemon configuration.
set -euo pipefail
umask 077
root=/mnt/user/radiorouter
data="$root/data"
app="$root/app"
src="$(cd "$(dirname "$0")" && pwd)/deck_recognition.py"
src_main="$(cd "$(dirname "$0")" && pwd)/main.py"
container=radiorouter
trading=rrrtrading-engine
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup="$root/deck-openai-backup-$stamp"
mkdir -m 700 "$backup"
test -s "$src"
test -s "$src_main"
test -d "$data"
test -d "$app"
test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$container")" = "$data"
test "$(docker inspect -f '{{.State.Running}}' "$container")" = true
docker exec "$trading" python -I -B -c 'import os,sys; sys.exit(0 if os.getenv("OPENAI_API_KEY") else 1)' || { echo 'No OpenAI key found in RRR.Trading. No deployment made.' >&2; exit 1; }

# Back up persistent database using SQLite's online backup API.
docker exec "$container" python -B -c 'import sqlite3,sys; src=sqlite3.connect("/data/deck.sqlite"); dst=sqlite3.connect(sys.argv[1]); src.backup(dst); dst.close(); src.close()' "/data/deck.sqlite.bak.$stamp"
cp -p "$app/deck_recognition.py" "$backup/app-module.py"
cp -p "$app/main.py" "$backup/app-main.py"
docker cp "$container:/app/deck_recognition.py" "$backup/container-module.py"
docker cp "$container:/app/main.py" "$backup/container-main.py"
if [ -e "$data/deck-mode" ]; then cp -p "$data/deck-mode" "$backup/deck-mode"; else : > "$backup/deck-mode-absent"; fi

# Copy the existing trading API credential into the private persistent data
# mount without printing it or placing it in arguments or shell history.
secret_tmp="$data/.openai_api_key.$stamp"
docker exec "$trading" sh -c 'printf %s "$OPENAI_API_KEY"' > "$secret_tmp"
test -s "$secret_tmp"
chmod 600 "$secret_tmp"
mv "$secret_tmp" "$data/openai_api_key"

rollback() {
  status=$?
  trap - ERR
  echo "Deployment failed. Restoring RadioRouter module and mode." >&2
  cp -p "$backup/app-module.py" "$app/deck_recognition.py"
  cp -p "$backup/app-main.py" "$app/main.py"
  docker cp "$backup/container-module.py" "$container:/app/deck_recognition.py" >/dev/null 2>&1 || true
  docker cp "$backup/container-main.py" "$container:/app/main.py" >/dev/null 2>&1 || true
  if [ -f "$backup/deck-mode" ]; then cp -p "$backup/deck-mode" "$data/deck-mode"; else rm -f "$data/deck-mode"; fi
  docker restart "$container" >/dev/null 2>&1 || true
  exit "$status"
}
trap rollback ERR
cp -p "$src" "$app/deck_recognition.py"
cp -p "$src_main" "$app/main.py"
docker cp "$src" "$container:/app/deck_recognition.py"
docker cp "$src_main" "$container:/app/main.py"
docker exec "$container" python -B -c 'import sys; sys.path.insert(0,"/app"); import deck_recognition; assert deck_recognition.DEFAULT_MODEL == "gpt-5.4-mini"; compile(open("/app/main.py").read(),"/app/main.py","exec")'
printf 'auto\n' > "$data/deck-mode.tmp"
chmod 600 "$data/deck-mode.tmp"
mv "$data/deck-mode.tmp" "$data/deck-mode"
docker restart "$container" >/dev/null
healthy=0
for _ in $(seq 1 45); do
  if curl -fsS --max-time 3 http://127.0.0.1:8000/health >/dev/null; then healthy=1; break; fi
  sleep 2
done
test "$healthy" = 1
trap - ERR
echo "RadioRouter healthy with OpenAI recognition enabled."
echo "Backup: $backup"
echo "Database backup: $data/deck.sqlite.bak.$stamp"
echo "Rollback: cp '$backup/app-module.py' '$app/deck_recognition.py'; cp '$backup/app-main.py' '$app/main.py'; docker cp '$backup/container-module.py' '$container:/app/deck_recognition.py'; docker cp '$backup/container-main.py' '$container:/app/main.py'; if [ -f '$backup/deck-mode' ]; then cp '$backup/deck-mode' '$data/deck-mode'; else rm -f '$data/deck-mode'; fi; docker restart '$container'"
echo 'The API key is stored with mode 600 in the persistent /data mount. RRR.Trading was not restarted or modified.'
