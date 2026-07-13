#!/bin/bash
# ─────────────────────────────────────────────────────────────
# NirovaAI — Hostinger VPS Provisioning Script
# Run this script on your fresh Ubuntu 22.04+ VPS as root.
# ─────────────────────────────────────────────────────────────

set -e

echo "=========================================="
echo "  NirovaAI Hostinger VPS Setup Script"
echo "=========================================="

# 1. Update system
echo "[1/6] Updating system..."
apt-get update && apt-get upgrade -y

# 2. Install dependencies
echo "[2/6] Installing dependencies..."
apt-get install -y apt-transport-https ca-certificates curl software-properties-common ufw git

# 3. Setup Swap Space (Important for ML models on low-RAM VPS)
echo "[3/6] Setting up 4GB swap space..."
if [ ! -f /swapfile ]; then
    fallocate -l 4G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    echo '/swapfile none swap sw 0 0' | tee -a /etc/fstab
    echo "Swap space created."
else
    echo "Swap space already exists."
fi

# 4. Install Docker & Docker Compose
echo "[4/6] Installing Docker..."
if ! command -v docker &> /dev/null; then
    curl -fsSL https://get.docker.com -o get-docker.sh
    sh get-docker.sh
    rm get-docker.sh
    usermod -aG docker $USER
    echo "Docker installed."
else
    echo "Docker already installed."
fi

# 5. Configure Firewall (UFW)
echo "[5/6] Configuring Firewall..."
ufw allow ssh
ufw allow http
ufw allow https
ufw --force enable

echo "[6/6] Setup complete!"
echo ""
echo "Next steps:"
echo "1. Clone your repository: git clone <your-repo-url>"
echo "2. Create your .env file based on .env.example"
echo "3. Update DOMAIN_NAME in deploy/nginx-hostinger.conf"
echo "4. Deploy: docker compose -f deploy/docker-compose.prod.yml up -d --build"
echo "=========================================="
