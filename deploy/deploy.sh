#!/usr/bin/env bash
# One-shot installer / upgrader for kylin-cloudflare-helper, deployed with docker compose.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/FairylandTech/kylin-cloudflare-helper/main/deploy/deploy.sh)
#
# Re-running it upgrades to the latest image and keeps the existing config and data.
# Every setting can be preset through environment variables to run non-interactively, e.g.:
#   CF_ACCOUNT_ID=xxx CF_API_TOKEN=yyy PORT=8080 bash <(curl -fsSL .../deploy.sh)
# The image comes from GitHub Container Registry by default. To pull from Docker Hub instead:
#   IMAGE=fairylandfuture/kylin-cloudflare-helper:latest bash <(curl -fsSL .../deploy.sh)
#
# IMAGE, PORT and BIND given on the command line are saved to .env and win over saved values.
# After installing, manage the service from the install directory with plain docker compose:
#   cd /opt/kylin-cloudflare-helper && docker compose logs -f
set -euo pipefail

DEFAULT_IMAGE="ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper:latest"
# Former default saved by older installs (a Docker Hub name that was never published); moved to DEFAULT_IMAGE on upgrade.
OLD_DEFAULT_IMAGE="fairylandtech/kylin-cloudflare-helper:latest"
CONTAINER_NAME="kylin-cloudflare-helper"
INSTALL_DIR="${INSTALL_DIR:-/opt/kylin-cloudflare-helper}"
ARG_IMAGE="${IMAGE:-}"
ARG_PORT="${PORT:-}"
ARG_BIND="${BIND:-}"
APP_UID=10001

info() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  command -v sudo >/dev/null 2>&1 || die "Run as root or install sudo."
  SUDO="sudo"
fi

# Prompts read from the terminal so the script also works when piped into bash.
ask() { # ask VAR "prompt" [secret]
  local var="$1" prompt="$2" secret="${3:-}" value=""
  [ -n "${!var:-}" ] && return 0
  [ -r /dev/tty ] || die "$var is required (no terminal to prompt on; pass it as an environment variable)."
  while [ -z "$value" ]; do
    if [ -n "$secret" ]; then read -rsp "$prompt: " value </dev/tty; echo >/dev/tty
    else read -rp "$prompt: " value </dev/tty; fi
  done
  printf -v "$var" '%s' "$value"
}

gen_token() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 32
  else head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}

# ---- docker + compose -----------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  warn "Docker is not installed."
  answer="${INSTALL_DOCKER:-}"
  if [ -z "$answer" ] && [ -r /dev/tty ]; then read -rp "Install Docker now via get.docker.com? [y/N] " answer </dev/tty; fi
  case "$answer" in
    y|Y|yes|YES) curl -fsSL https://get.docker.com | $SUDO sh ;;
    *) die "Install Docker first: https://docs.docker.com/engine/install/" ;;
  esac
fi
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then DOCKER="$SUDO docker"; fi
$DOCKER info >/dev/null 2>&1 || die "Cannot talk to the Docker daemon. Is it running?"

# .env is root-only (600), so compose runs with sudo when we are not root.
if $SUDO docker compose version >/dev/null 2>&1; then
  COMPOSE_BIN="$SUDO docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_BIN="$SUDO docker-compose"
else
  die "docker compose is not available. Install the plugin (e.g. apt install docker-compose-plugin): https://docs.docker.com/compose/install/linux/"
fi
COMPOSE_FILE="$INSTALL_DIR/docker-compose.yml"
compose() { $COMPOSE_BIN -f "$COMPOSE_FILE" "$@"; }

# ---- config ---------------------------------------------------------------
ENV_FILE="$INSTALL_DIR/.env"
$SUDO mkdir -p "$INSTALL_DIR/data"
$SUDO chown "$APP_UID:$APP_UID" "$INSTALL_DIR/data"

get_env() { $SUDO sed -n "s/^$1=//p" "$ENV_FILE" | tail -1; }
set_env() { # set_env KEY VALUE — replace the line or append it, keeping the file 600
  local tmp; tmp="$(mktemp)"
  $SUDO awk -v k="$1" -v v="$2" \
    'index($0, k "=") == 1 { if (!done) print k "=" v; done = 1; next } { print } END { if (!done) print k "=" v }' \
    "$ENV_FILE" >"$tmp"
  $SUDO install -m 600 "$tmp" "$ENV_FILE"
  rm -f "$tmp"
}

if $SUDO test -f "$ENV_FILE"; then
  info "Keeping existing config at $ENV_FILE"
else
  info "First install — collecting configuration"
  ask CF_ACCOUNT_ID "Cloudflare Account ID"
  ask CF_API_TOKEN  "Cloudflare master API token (Account API Tokens:Edit, Zone:Edit, DNS:Edit)" secret
  ACCESS_TOKENS="${ACCESS_TOKENS:-$(gen_token)}"
  tmp="$(mktemp)"
  cat >"$tmp" <<EOF
ACCESS_TOKENS=${ACCESS_TOKENS}
CF_ACCOUNT_ID=${CF_ACCOUNT_ID}
CF_API_TOKEN=${CF_API_TOKEN}
CF_TOKEN_PERMISSIONS=${CF_TOKEN_PERMISSIONS:-Zone Read,DNS Read,DNS Write}
CF_TOKEN_NAME_PREFIX=${CF_TOKEN_NAME_PREFIX:-kylin}
ALLOW_ADOPT_EXISTING_ZONE=${ALLOW_ADOPT_EXISTING_ZONE:-false}
DELETE_ZONE_ON_REMOVE=${DELETE_ZONE_ON_REMOVE:-true}
LOG_LEVEL=${LOG_LEVEL:-info}
EOF
  $SUDO install -m 600 "$tmp" "$ENV_FILE"
  rm -f "$tmp"
  NEW_ACCESS_TOKEN="$ACCESS_TOKENS"
fi

# Command line > value saved by a previous install > default. Saved to .env for compose to interpolate.
IMAGE="${ARG_IMAGE:-$(get_env IMAGE)}";     IMAGE="${IMAGE:-$DEFAULT_IMAGE}"
if [ -z "$ARG_IMAGE" ] && [ "$IMAGE" = "$OLD_DEFAULT_IMAGE" ]; then
  info "Switching image from Docker Hub to GHCR: $DEFAULT_IMAGE"
  IMAGE="$DEFAULT_IMAGE"
fi
PORT="${ARG_PORT:-$(get_env HOST_PORT)}";   PORT="${PORT:-8000}"
BIND="${ARG_BIND:-$(get_env HOST_BIND)}";   BIND="${BIND:-0.0.0.0}"
set_env IMAGE "$IMAGE"
set_env HOST_PORT "$PORT"
set_env HOST_BIND "$BIND"

# Keep in sync with deploy/docker-compose.yml in the repository.
tmp="$(mktemp)"
cat >"$tmp" <<'EOF'
# Generated by deploy.sh — re-running deploy.sh overwrites this file.
# Settings live in .env next to it (IMAGE, HOST_BIND, HOST_PORT and the app config).
name: kylin-cloudflare-helper

services:
  kylin-cloudflare-helper:
    image: ${IMAGE:-ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper:latest}
    container_name: kylin-cloudflare-helper
    restart: unless-stopped
    env_file: .env
    ports:
      - "${HOST_BIND:-0.0.0.0}:${HOST_PORT:-8000}:8000"
    volumes:
      - ./data:/app/data
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
EOF
$SUDO install -m 644 "$tmp" "$COMPOSE_FILE"
rm -f "$tmp"

# ---- run ------------------------------------------------------------------
# Installs from before the compose switch ran a plain `docker run` container with the same name.
if $DOCKER container inspect "$CONTAINER_NAME" >/dev/null 2>&1 \
   && [ -z "$($DOCKER container inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$CONTAINER_NAME")" ]; then
  info "Removing legacy container $CONTAINER_NAME (now managed by docker compose)"
  $DOCKER rm -f "$CONTAINER_NAME" >/dev/null
fi

info "Pulling $IMAGE"
compose pull

info "Starting $CONTAINER_NAME on $BIND:$PORT"
compose up -d --remove-orphans

info "Waiting for the service to become healthy..."
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    info "kylin-cloudflare-helper is up: http://<server-ip>:$PORT  (API docs: /docs)"
    info "Manage it with: cd $INSTALL_DIR && ${SUDO:+sudo }docker compose ps|logs -f|restart|down"
    if [ -n "${NEW_ACCESS_TOKEN:-}" ]; then
      echo
      echo "  Access Token (give this to calling platforms; also stored in $ENV_FILE):"
      echo "    $NEW_ACCESS_TOKEN"
      echo
    fi
    exit 0
  fi
  sleep 2
done
warn "Service did not answer on /healthz yet. Check logs with: cd $INSTALL_DIR && ${SUDO:+sudo }docker compose logs"
exit 1
