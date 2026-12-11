#!/usr/bin/env bash
# One-time preparation of a fresh Ubuntu 22.04/24.04 server for CodeLens staging.
# Run as the normal admin user (it uses sudo):   bash deploy/setup-server.sh
#
# * installs Docker Engine + the Compose plugin from Docker's official apt repository
#   (Ubuntu's own packages can be older than the Compose 2.24 this project needs);
# * lets the current user run docker without sudo (takes effect after re-login);
# * adds 2 GB of swap so indexing peaks do not get the containers killed;
# * turns on the ufw firewall: only SSH, HTTP and HTTPS are allowed in.
# Safe to run again.
set -euo pipefail

if ! grep -qi ubuntu /etc/os-release; then
  echo "This script supports Ubuntu only." >&2
  exit 1
fi

echo "==> Installing Docker Engine and the Compose plugin"
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl git
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck disable=SC1091
  codename="$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${codename} stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
  echo "    Docker already installed: $(docker --version)"
fi
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

echo "==> Adding 2 GB swap (if none exists)"
if ! swapon --show | grep -q .; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
else
  echo "    Swap already present"
fi

echo "==> Firewall: allow SSH, HTTP, HTTPS only"
sudo ufw allow OpenSSH >/dev/null
sudo ufw allow 80/tcp >/dev/null
sudo ufw allow 443/tcp >/dev/null
sudo ufw allow 443/udp >/dev/null
sudo ufw --force enable >/dev/null
sudo ufw status | sed 's/^/    /'

echo
echo "Done. Docker Compose: $(docker compose version --short 2>/dev/null || echo 'installed')"
echo "Log out and back in (exit, then ssh again) so 'docker' works without sudo."
echo "Next: follow docs/DEPLOY_AZURE.md from 'Get the code'."
