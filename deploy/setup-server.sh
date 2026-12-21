#!/usr/bin/env bash
# Prepares a fresh Ubuntu 24.04 server (e.g. AWS EC2) to run Grove. Safe to run again.
# Usage, on the server:  sudo bash deploy/setup-server.sh
# Steps: security updates, swap, Docker, Tailscale, nightly backup and cleanup jobs.
# See docs/deploy.md for the whole walkthrough.
set -euo pipefail

# The normal login user on AWS Ubuntu images; it runs Docker and owns the Grove folder.
GROVE_USER="${SUDO_USER:-ubuntu}"
GROVE_DIR="/home/${GROVE_USER}/grove"
# Extra memory on disk, so a 2 GB server survives Chromium and image builds.
SWAP_SIZE="4G"
SWAP_FILE="/swapfile"
CRON_FILE="/etc/cron.d/grove"

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "Run this with sudo: sudo bash deploy/setup-server.sh" >&2
    exit 1
  fi
}

install_security_updates() {
  echo "==> Installing updates and turning on automatic security updates"
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get upgrade -y
  DEBIAN_FRONTEND=noninteractive apt-get install -y unattended-upgrades ca-certificates curl git
  # Writes the two settings that make Ubuntu install security fixes every day by itself.
  cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
}

add_swap() {
  if grep -q "^${SWAP_FILE} " /proc/swaps; then
    echo "==> Swap already on"
    return
  fi
  echo "==> Adding ${SWAP_SIZE} of swap"
  fallocate -l "${SWAP_SIZE}" "${SWAP_FILE}"
  chmod 600 "${SWAP_FILE}"
  mkswap "${SWAP_FILE}"
  swapon "${SWAP_FILE}"
  echo "${SWAP_FILE} none swap sw 0 0" >> /etc/fstab
  # Use swap only when memory is really short; swapping early makes everything slow.
  echo "vm.swappiness=10" > /etc/sysctl.d/90-grove-swap.conf
  sysctl --system > /dev/null
}

install_docker() {
  if command -v docker > /dev/null; then
    echo "==> Docker already installed"
  else
    echo "==> Installing Docker from Docker's own apt repository"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    local codename
    # shellcheck source=/dev/null
    codename="$(. /etc/os-release && echo "${VERSION_CODENAME}")"
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc]" \
      "https://download.docker.com/linux/ubuntu ${codename} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  # Lets the login user run docker without sudo (takes effect at the next login).
  usermod -aG docker "${GROVE_USER}"
  systemctl enable --now docker
}

install_tailscale() {
  if command -v tailscale > /dev/null; then
    echo "==> Tailscale already installed"
    return
  fi
  echo "==> Installing Tailscale"
  curl -fsSL https://tailscale.com/install.sh | sh
}

add_scheduled_jobs() {
  echo "==> Adding the nightly backup (03:00) and weekly Docker cleanup"
  # Server time is UTC. Backups go to ${GROVE_DIR}/backups; copy them off the server too.
  cat > "${CRON_FILE}" <<EOF
0 3 * * * ${GROVE_USER} cd ${GROVE_DIR} && mkdir -p backups && docker compose run --rm backup >> ${GROVE_DIR}/backups/backup.log 2>&1
30 3 * * 0 root docker image prune -f > /dev/null 2>&1
EOF
  chmod 644 "${CRON_FILE}"
}

main() {
  require_root
  install_security_updates
  add_swap
  install_docker
  install_tailscale
  add_scheduled_jobs
  echo
  echo "Done. Next (see docs/deploy.md):"
  echo "  1. sudo tailscale up        (opens a login link; sign in with your Tailscale account)"
  echo "  2. log out and back in      (so 'docker' works without sudo)"
}

main "$@"
