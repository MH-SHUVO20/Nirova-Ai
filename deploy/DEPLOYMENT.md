# NirovaAI — Hostinger VPS Deployment Guide

This guide will walk you through deploying the NirovaAI monolith architecture to a Hostinger VPS.

## Prerequisites

1. **Hostinger VPS**: We recommend at least the **KVM 2** plan (2 vCPU, 8GB RAM).
2. **Domain Name**: Pointed to your VPS IP address (A record).
3. **MongoDB Atlas**: A cloud MongoDB instance (the free tier works fine).
4. **Upstash Redis**: A cloud Redis instance for caching/rate-limiting (free tier works fine).

## Step 1: Server Provisioning

SSH into your Hostinger VPS as `root`:

```bash
ssh root@<your-vps-ip>
```

Copy and run the setup script to install Docker, configure the firewall, and add swap space (crucial for ML models):

```bash
curl -O https://raw.githubusercontent.com/<your-repo>/deploy/hostinger-setup.sh
chmod +x hostinger-setup.sh
./hostinger-setup.sh
```

## Step 2: Clone the Repository

Clone your NirovaAI code onto the VPS:

```bash
git clone <your-repo-url> nirova-ai
cd nirova-ai
```

## Step 3: Configure Environment Variables

Create your production `.env` file:

```bash
cp .env.example .env
nano .env
```

Fill in all the required keys (MongoDB URI, Gemini API Key, JWT secrets, etc.).

## Step 4: Configure Domain and SSL

1. Edit `deploy/nginx-hostinger.conf`:
   Replace `${DOMAIN_NAME}` with your actual domain (e.g., `nirovaai.com`).

2. **First-time SSL Generation**:
   Before starting the main services, you need to generate the Let's Encrypt certificate.
   Run this command, replacing `<your-domain>` and `<your-email>`:

   ```bash
   docker compose -f deploy/docker-compose.prod.yml run --rm --entrypoint "\
     certbot certonly --webroot -w /var/www/certbot \
     -d <your-domain> \
     --email <your-email> \
     --rsa-key-size 4096 \
     --agree-tos \
     --force-renewal" certbot
   ```

## Step 5: Start the Services

Start the application using Docker Compose:

```bash
docker compose -f deploy/docker-compose.prod.yml up --build -d
```

Your app is now live!

## Updating the Application

When you push new code to your repository, you can update the VPS easily:

```bash
cd nirova-ai
git pull
docker compose -f deploy/docker-compose.prod.yml up --build -d
```
