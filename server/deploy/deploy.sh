#!/usr/bin/env bash
# Builds the MusicHub server image on the Unraid server and (re)starts its three containers.
# Run from the repo root on the desktop PC (Git Bash):  bash server/deploy/deploy.sh
#
#   musichub-server   this repo's server              host port 8486 (Cloudflare tunnel -> here)
#   musichub-ncm      NetEase API (api-enhanced)      172.17.0.1:8798, Docker's bridge only
#   musichub-pot      YouTube token helper (bgutil)   172.17.0.1:4416, Docker's bridge only
#
# Settings and secrets stay on the server, in /mnt/user/appdata/musichub/musichub.env (root-only;
# template: musichub.env.example). The first run creates nothing else and stops until it exists.
# Data in /mnt/user/appdata/musichub/data; the library in /mnt/user/media/Music.
set -euo pipefail

HOST=root@192.168.50.10
APPDATA=/mnt/user/appdata/musichub
MUSIC=/mnt/user/media/Music
NAME=musichub-server
PORT=8486
NCM_IMAGE=moefurina/ncm-api:4.42.0
POT_IMAGE=brainicism/bgutil-ytdlp-pot-provider:2.0.2
ICONS=https://raw.githubusercontent.com/Fettucciny/MusicHub/main/server/icons

cd "$(dirname "$0")/.."     # server/
version=$(git rev-parse --short HEAD 2>/dev/null || echo dev)
if ! git diff --quiet -- . 2>/dev/null; then version="$version-dirty"; fi

ssh -o BatchMode=yes "$HOST" "test -f $APPDATA/musichub.env" || {
  echo "No settings yet: create $APPDATA/musichub.env on the server (see server/deploy/musichub.env.example)."
  exit 3
}

echo "building $NAME:$version on the server…"
tar --exclude=.venv --exclude=data --exclude=music --exclude=__pycache__ --exclude=tests -czf - . \
  | ssh -o BatchMode=yes "$HOST" "docker build -q -t $NAME:$version -" >/dev/null

# Unraid's Docker tab shows the icons from this cache and only fetches a label's URL when one is missing
# there. Put ours in directly, so a new icon shows at once. (Drawn by tools/make_docker_icons.py.)
tar -czf - -C icons . | ssh -o BatchMode=yes "$HOST" '
  set -e; tmp=$(mktemp -d); trap "rm -rf $tmp" EXIT; tar -xzf - -C "$tmp"
  for dir in /var/lib/docker/unraid/images /usr/local/emhttp/state/plugins/dynamix.docker.manager/images; do
    mkdir -p "$dir"
    for f in "$tmp"/*.png; do install -m 644 "$f" "$dir/$(basename "$f" .png)-icon.png"; done
  done' || echo "could not install the Docker tab icons (carrying on)"

ssh -o BatchMode=yes "$HOST" bash -s -- "$APPDATA" "$MUSIC" "$NAME" "$PORT" "$version" "$NCM_IMAGE" "$POT_IMAGE" "$ICONS" <<'REMOTE'
set -euo pipefail
APPDATA=$1 MUSIC=$2 NAME=$3 PORT=$4 VERSION=$5 NCM_IMAGE=$6 POT_IMAGE=$7 ICONS=$8
mkdir -p "$APPDATA/data" "$MUSIC"
chown 99:100 "$APPDATA/data" "$MUSIC"
chmod 600 "$APPDATA/musichub.env"

helper() {   # name image host-port container-port
  local icon="$ICONS/$1.png"
  if [ "$(docker inspect --format '{{.Config.Image}} {{index .Config.Labels "net.unraid.docker.icon"}}' "$1" 2>/dev/null)" != "$2 $icon" ]; then
    docker rm -f "$1" >/dev/null 2>&1 || true
    docker run -d --name "$1" --restart unless-stopped -p "172.17.0.1:$3:$4" \
      --memory 512m --pids-limit 256 --security-opt no-new-privileges \
      --label net.unraid.docker.managed=musichub --label net.unraid.docker.icon="$icon" "$2" >/dev/null
    echo "started $1 ($2)"
  fi
}
helper musichub-ncm "$NCM_IMAGE" 8798 3000
helper musichub-pot "$POT_IMAGE" 4416 4416

start() {   # start the server from image $1
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run -d --name "$NAME" \
    --restart unless-stopped \
    -p "$PORT:8080" \
    -v "$APPDATA/data:/data" \
    -v "$MUSIC:/music" \
    -e MUSICHUB_NETEASE_API=http://172.17.0.1:8798 \
    -e MUSICHUB_POT_PROVIDER=http://172.17.0.1:4416 \
    --env-file "$APPDATA/musichub.env" \
    -e MUSICHUB_VERSION="$VERSION" \
    --read-only --tmpfs /tmp:size=512m \
    --cap-drop ALL --security-opt no-new-privileges \
    --memory 2g --pids-limit 256 \
    --label net.unraid.docker.webui="http://[IP]:[PORT:$PORT]/health" \
    --label net.unraid.docker.icon="$ICONS/$NAME.png" \
    "$1" >/dev/null
}
healthy() {
  for i in $(seq 1 30); do
    curl -fs "http://127.0.0.1:$PORT/health" >/dev/null && return 0
    sleep 1
  done
  return 1
}
previous=$(docker inspect --format '{{.Image}}' "$NAME" 2>/dev/null || true)
start "$NAME:$VERSION"
if ! healthy; then
  echo "NEW VERSION FAILED its health check; its log:"
  docker logs --tail 30 "$NAME" 2>&1
  if [ -n "$previous" ]; then
    start "$previous" && healthy && echo "rolled back: the previous version is running again"
  fi
  exit 1
fi
docker tag "$NAME:$VERSION" "$NAME:latest"
echo "running $NAME:$VERSION on port $PORT"
docker images "$NAME" --format '{{.Tag}} {{.ID}}' | grep -v '^latest ' | tail -n +4 | awk '{print $2}' \
  | xargs -r docker rmi >/dev/null 2>&1 || true
REMOTE
