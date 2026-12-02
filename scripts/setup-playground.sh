#!/usr/bin/env bash
# Idempotent setup of a test host (Ubuntu 24.04) for the TAQ benchmark.
# Run as the ubuntu user: bash setup-playground.sh
set -euo pipefail

NYSE_COMMIT="a85f6de0963f2ae2afe283e44f81eb54f9614ae3"   # matches vendor/NYSETAQBenchmarks
WORK=/data/work
QDB_ROOT=/data/questdb

echo "== packages"
sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq \
  docker.io gawk git curl sysstat numactl time unzip jq python3-venv
sudo usermod -aG docker ubuntu

echo "== directories"
sudo mkdir -p /data
sudo chown ubuntu:ubuntu /data
mkdir -p "$WORK" /data/taq
# QuestDB's data dir is owned by the container's questdb user (uid 10001); do not
# pre-create subdirectories in it.

echo "== uv"
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "== NYSETAQBenchmarks @ $NYSE_COMMIT"
if [ ! -d "$WORK/NYSETAQBenchmarks/.git" ]; then
  git clone https://github.com/KxSystems/NYSETAQBenchmarks.git "$WORK/NYSETAQBenchmarks"
fi
git -C "$WORK/NYSETAQBenchmarks" fetch -q origin
git -C "$WORK/NYSETAQBenchmarks" checkout -q "$NYSE_COMMIT"
git -C "$WORK/NYSETAQBenchmarks" submodule update --init --recursive

echo "== QuestDB (docker, default credentials, data on /data/questdb)"
if ! sudo docker ps -a --format '{{.Names}}' | grep -qx questdb; then
  sudo docker run -d --name questdb --restart unless-stopped \
    -p 9000:9000 \
    -v "$QDB_ROOT":/var/lib/questdb \
    -v /data/taq:/taq:ro \
    -e QDB_CAIRO_SQL_COPY_ROOT=/taq \
    questdb/questdb:latest
fi
sudo docker ps --filter name=questdb --format '{{.Names}} {{.Image}} {{.Status}}'
echo "== done"
