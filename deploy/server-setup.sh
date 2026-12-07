#!/usr/bin/env bash
# Run on Ubuntu 24.04 as root: bash /opt/finance-agent/deploy/server-setup.sh
# Postgres + Redis are installed natively (Docker Hub is often unreachable in CN).
# Persistent data: /var/lib/postgresql, /var/lib/redis
set -euo pipefail

APP=/opt/finance-agent
cd "$APP"
export DEBIAN_FRONTEND=noninteractive

PIP_INDEX=https://mirrors.aliyun.com/pypi/simple/
NPM_REGISTRY=https://registry.npmmirror.com

# --- swap ---
if ! swapon --show | grep -q swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# --- packages ---
apt-get update -y
# Node 20 is preinstalled on this image (nodejs/npm from apt conflict with it, so skipped).
command -v node >/dev/null || { echo "Node 20 required"; exit 1; }
apt-get install -y nginx postgresql postgresql-contrib redis-server \
  python3-venv python3-pip python3-dev build-essential libpq-dev curl ca-certificates

systemctl enable --now postgresql redis-server nginx

# Redis: AOF for durability
sed -i 's/^appendonly .*/appendonly yes/' /etc/redis/redis.conf || true
systemctl restart redis-server

# --- postgres role/db ---
sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='fa'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE USER fa WITH PASSWORD 'fa';"
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='finance_agent'" | grep -q 1 || \
  sudo -u postgres psql -c "CREATE DATABASE finance_agent OWNER fa;"

# --- env ---
if [ ! -f "$APP/.env" ]; then
  JWT=$(openssl rand -hex 32)
  cat > "$APP/.env" <<EOF
DATABASE_URL=postgresql+asyncpg://fa:fa@127.0.0.1:5432/finance_agent
REDIS_URL=redis://127.0.0.1:6379/0
JWT_SECRET=${JWT}
DATA_PROVIDER_MARKET=baostock
DATA_PROVIDER_FUNDAMENTALS=akshare
CORS_ORIGINS=http://8.134.181.101

LLM_LITE_BASE_URL=https://api.deepseek.com
LLM_LITE_MODEL=deepseek-flash
LLM_LITE_API_KEY=

LLM_CODER_BASE_URL=https://api.deepseek.com
LLM_CODER_MODEL=deepseek-flash
LLM_CODER_API_KEY=

LLM_REASONER_BASE_URL=https://api.deepseek.com
LLM_REASONER_MODEL=deepseek-v4-pro
LLM_REASONER_API_KEY=
EOF
  chmod 600 "$APP/.env"
fi

# --- python ---
python3 -m venv .venv
.venv/bin/pip install -U pip wheel -i "$PIP_INDEX"
.venv/bin/pip install -e . -i "$PIP_INDEX"

# --- migrate ---
set -a; source "$APP/.env"; set +a
.venv/bin/alembic upgrade head

# --- web ---
cd "$APP/web"
npm config set registry "$NPM_REGISTRY"
npm install --no-audit --no-fund
VITE_API_BASE= npm run build
cd "$APP"

# --- systemd ---
cat > /etc/systemd/system/finance-api.service <<'EOF'
[Unit]
Description=Finance Agent API
After=network.target postgresql.service redis-server.service
Requires=postgresql.service redis-server.service

[Service]
WorkingDirectory=/opt/finance-agent
EnvironmentFile=/opt/finance-agent/.env
ExecStart=/opt/finance-agent/.venv/bin/uvicorn finance_agent.api.main:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/finance-worker.service <<'EOF'
[Unit]
Description=Finance Agent ARQ Worker
After=network.target postgresql.service redis-server.service finance-api.service
Requires=postgresql.service redis-server.service

[Service]
WorkingDirectory=/opt/finance-agent
EnvironmentFile=/opt/finance-agent/.env
ExecStart=/opt/finance-agent/.venv/bin/arq finance_agent.worker.settings.WorkerSettings
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cp deploy/nginx.conf /etc/nginx/sites-available/finance-agent
ln -sf /etc/nginx/sites-available/finance-agent /etc/nginx/sites-enabled/finance-agent
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

systemctl daemon-reload
systemctl enable --now finance-api finance-worker

echo "DONE"
