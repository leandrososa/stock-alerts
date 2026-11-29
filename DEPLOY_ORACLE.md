# Oracle Cloud Deployment Guide

Complete guide to deploy the Price Alert Bot on Oracle Cloud Always Free tier.

## Why Oracle Cloud?

The Always Free tier runs 24/7, never sleeps and includes persistent block storage, which is all this bot needs. Since mid-2026 the free ARM allowance is 2 OCPUs and 12 GB of RAM in total (it used to be 4 OCPUs and 24 GB). One OCPU with 6 GB is plenty for this bot.

> **Idle reclamation:** Oracle may reclaim Always Free instances that stay almost idle for 7 days. Upgrading your account to Pay As You Go removes this risk; you are still not charged as long as you stay within the Always Free limits.

---

## Part 1: Create Oracle Cloud Account

1. Go to [cloud.oracle.com](https://cloud.oracle.com)
2. Click **"Start for free"**
3. Fill in your details:
   - Name, email, password
   - **Credit card required** (for verification only - won't be charged)
   - Choose your home region (pick closest to you)
4. Verify your email and phone
5. Wait for account provisioning (can take a few minutes to hours)

---

## Part 2: Create a Compute Instance

### Step 2.1: Create VCN (Virtual Cloud Network)

1. Go to **Menu** → **Networking** → **Virtual Cloud Networks**
2. Click **Create VCN**
3. Configure:
   ```
   Name: alert-bot-vcn
   CIDR Block: 10.0.0.0/16
   ```
4. Click **Create VCN**

### Step 2.2: Create Public Subnet

1. In your VCN, go to **Subnets** tab
2. Click **Create Subnet**:
   ```
   Name: public-subnet
   CIDR Block: 10.0.0.0/24
   Access: Public Subnet
   ```
3. Click **Create**

### Step 2.3: Add Security List (Firewall Rules)

1. Go to **Security Lists** in your VCN
2. Click on the default security list
3. Click **Add Ingress Rules**:
   ```
   Source CIDR: 0.0.0.0/0
   IP Protocol: TCP
   Destination Port: 22 (SSH)
   ```
4. Click **Add Ingress Rules**

### Step 2.4: Create the Instance

1. Go to **Menu** → **Compute** → **Instances**
2. Click **Create Instance**
3. Configure:

   **Name:**
   ```
   alert-bot
   ```

   **Image:**
   ```
   Canonical Ubuntu 22.04 (or Ubuntu 24.04 if available)
   ```

   **Shape (IMPORTANT - use ARM for free tier):**
   ```
   VM.Standard.A1.Flex
   OCPUs: 1      (Always Free max: 2)
   Memory: 6 GB  (Always Free max: 12 GB)
   ```

   **SSH Key:**
   - Click "Generate SSH key pair"
   - **Download both private and public keys**
   - Save them securely (you'll need the private key to connect)

   **Boot Volume:**
   ```
   Size: 50 GB (Always Free includes 200 GB total; minimum is 47 GB)
   ```

4. Click **Create**

> **Note:** If you get "Out of capacity" error:
> - Try a different region (change in top right corner)
> - Try at off-peak hours (early morning/late night)
> - Try multiple times - capacity opens up

---

## Part 3: Connect to Your Instance

### Step 3.1: Get Instance Public IP

1. Go to your instance details page
2. Copy the **Public IP Address**

### Step 3.2: Connect via SSH

**On Linux/Mac:**
```bash
# Set permissions on your private key
chmod 400 ~/Downloads/ssh-key-2025-02-20.key

# Connect (replace with your IP)
ssh -i ~/Downloads/ssh-key-2025-02-20.key ubuntu@YOUR_INSTANCE_PUBLIC_IP
```

**On Windows (PowerShell):**
```powershell
# Connect using your downloaded key
ssh -i C:\Users\YourName\Downloads\ssh-key-2025-02-20.key ubuntu@YOUR_INSTANCE_PUBLIC_IP
```

**On Windows (using PuTTY):**
1. Convert `.key` to `.ppk` using PuTTYgen
2. Open PuTTY
3. Enter Host: `ubuntu@YOUR_INSTANCE_PUBLIC_IP`
4. Connection → SSH → Auth → Browse for your `.ppk` file
5. Click Open

---

## Part 4: Install Dependencies

Once connected via SSH, run these commands:

### Step 4.1: Update System

```bash
sudo apt update && sudo apt upgrade -y
```

### Step 4.2: Install Docker

```bash
# Install Docker
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh

# Add ubuntu user to docker group (so you don't need sudo)
sudo usermod -aG docker ubuntu

# Apply the group change
newgrp docker

# Verify Docker works
docker --version
```

### Step 4.3: Install Git

```bash
sudo apt install -y git
```

---

## Part 5: Deploy the Bot

### Option A: Using Git (Recommended)

```bash
# Clone your repository (replace with your GitHub repo)
cd /home/ubuntu
git clone https://github.com/YOUR_USERNAME/stock-alerts.git
cd stock-alerts
```

### Option B: Manual Upload

If you don't have a GitHub repo, upload files directly:

```bash
# On your LOCAL machine, create a tarball. git archive packs only the
# committed files, so your .env, the database and .git stay out of it.
cd ~/Repos/stock-alerts
git archive --format=tar.gz -o ../stock-alerts.tar.gz HEAD
cd ..

# Upload to the server (run locally)
scp -i ~/Downloads/ssh-key-2025-02-20.key stock-alerts.tar.gz ubuntu@YOUR_INSTANCE_PUBLIC_IP:/home/ubuntu/

# Back on the server
cd /home/ubuntu
mkdir stock-alerts
tar -xzvf stock-alerts.tar.gz -C stock-alerts
cd stock-alerts
```

---

## Part 6: Configure and Run

### Step 6.1: Create Environment File

```bash
nano .env
```

Paste the following (replace with your bot token and your Telegram user ID):
```
TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrsTUVwxyz
ALLOWED_USER_IDS=123456789
CHECK_INTERVAL_SECONDS=120
DATABASE_PATH=/app/storage/alerts.db
LOG_LEVEL=INFO
# Optional:
# COINGECKO_API_KEY=YOUR_COINGECKO_API_KEY
# COINGECKO_API_BASE_URL=https://api.coingecko.com/api/v3
# COINGECKO_API_KEY_TYPE=demo
```

Press `Ctrl+O` to save, `Ctrl+X` to exit. Then make the file readable only by you:

```bash
chmod 600 .env
```

Docker reads the secrets from this file. Don't pass them with `-e` on the command line: other users on the machine can see command-line arguments in `ps`.

If you don't know your Telegram user ID, set `ALLOWED_USER_IDS=0` for now, start the bot and send it `/start`: it answers with your ID. Put it in `.env` and restart the bot.

### Step 6.2: Build Docker Image

```bash
docker build -t price-alert-bot .
```

### Step 6.3: Run with Docker (Test)

```bash
docker run -d \
  --name alert-bot \
  --restart unless-stopped \
  --env-file /home/ubuntu/stock-alerts/.env \
  -v /home/ubuntu/bot-data:/app/storage \
  price-alert-bot
```

### Step 6.4: Check It's Running

```bash
# View logs
docker logs -f alert-bot

# Press Ctrl+C to exit log view
```

---

## Part 7: Set Up Auto-Restart with Systemd

For even more reliability, use systemd to manage Docker:

### Step 7.1: Create Systemd Service

```bash
sudo nano /etc/systemd/system/alert-bot.service
```

Paste:
```ini
[Unit]
Description=Price Alert Telegram Bot
After=docker.service
Requires=docker.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/stock-alerts
# Remove a container left over from Step 6.3 or a crash; the name must be free.
ExecStartPre=-/usr/bin/docker rm -f alert-bot
ExecStart=/usr/bin/docker run --rm --name alert-bot \
  --env-file /home/ubuntu/stock-alerts/.env \
  -v /home/ubuntu/bot-data:/app/storage \
  price-alert-bot
ExecStop=/usr/bin/docker stop alert-bot
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Step 7.2: Enable and Start

```bash
# Reload systemd
sudo systemctl daemon-reload

# Enable auto-start on boot
sudo systemctl enable alert-bot

# Start the service
sudo systemctl start alert-bot

# Check status
sudo systemctl status alert-bot
```

---

## Part 8: Useful Commands

### View Logs
```bash
# Docker logs
docker logs -f alert-bot

# Systemd logs
sudo journalctl -u alert-bot -f
```

### Restart Bot
```bash
sudo systemctl restart alert-bot
```

### Stop Bot
```bash
sudo systemctl stop alert-bot
```

### Update Bot
```bash
cd /home/ubuntu/stock-alerts
git pull  # or re-upload files
docker build -t price-alert-bot .
sudo systemctl restart alert-bot
```

If your systemd service still passes the secrets with `-e`, switch it to `--env-file` as shown in Step 7.1, then run `sudo systemctl daemon-reload` before the restart.

### Check Disk Usage
```bash
df -h
```

### Check Memory Usage
```bash
free -h
```

---

## Part 9: Keeping Your Instance Safe

### Step 9.1: Set Up Firewall (Optional but Recommended)

Oracle's Ubuntu images already accept SSH from anywhere near the top of the `INPUT` chain, so rules added at the end with `-A` never take effect. Insert them at the top instead. Keep your current SSH session open until you've checked that a new one still connects. Restricting port 22 in the instance's VCN security list does the same job from the Oracle console.

```bash
# Only allow SSH from your IP (replace YOUR_IP)
sudo iptables -I INPUT 1 -p tcp -s YOUR_IP --dport 22 -j ACCEPT
sudo iptables -I INPUT 2 -p tcp --dport 22 -j DROP

# Save rules
sudo apt install iptables-persistent
sudo netfilter-persistent save
```

### Step 9.2: Disable Password Authentication (SSH Keys Only)

```bash
sudo nano /etc/ssh/sshd_config
```

Find and change:
```
PasswordAuthentication no
PubkeyAuthentication yes
```

Restart SSH:
```bash
sudo systemctl restart ssh
```

---

## Troubleshooting

### "Out of capacity" when creating instance

Try these regions (often have more ARM capacity):
- Frankfurt (eu-frankfurt-1)
- London (uk-london-1)
- Amsterdam (eu-amsterdam-1)
- Phoenix (us-phoenix-1)

Or try at different times of day.

### Bot not starting

Check logs:
```bash
docker logs alert-bot
```

Common issues:
- Wrong bot token
- Missing environment variables
- Docker not running

### Can't connect via SSH

1. Check security list allows port 22
2. Check instance is running
3. Check you're using the correct key file

### Instance stopped/won't start

Oracle sometimes stops free tier instances if they use too much CPU continuously. To fix:
1. Go to instance details
2. Click "Start"
3. Consider reducing CPU usage (increase CHECK_INTERVAL_SECONDS)

---

## Summary

After completing this guide, you'll have:

```
┌─────────────────────────────────────────────────────────┐
│  Oracle Cloud VM (ARM)                                  │
│  ├─ Ubuntu 22.04                                        │
│  ├─ Docker running price-alert-bot                      │
│  ├─ Systemd managing auto-restart                       │
│  └─ Persistent storage at /home/ubuntu/bot-data        │
│                                                         │
│  Cost: $0/month forever                                 │
│  Uptime: 24/7 always on                                 │
│  Resources: 1 OCPU, 6 GB RAM (ARM, Always Free)         │
└─────────────────────────────────────────────────────────┘
```

Your bot will:
- Start automatically on boot
- Restart automatically if it crashes
- Save alerts to persistent storage
- Run 24/7 for free
