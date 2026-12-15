# New Server Runbook (Ubuntu 26.04)

Step-by-step guide for standing up a fresh MitoCube production server, based on a
real migration from an Ubuntu 20.04 VM. Covers SSH access, security groups, service
user and permissions, Docker databases, data migration, secrets handling, and the
nginx/TLS front end.

> Tested flow. Commands assume the instance IP is `<instance-ip>`, the SSH user is
> `cloud`, and the domain is `mitocube.age.mpg.de` — adjust to your values.

---

## 1. Instance & network (cloud dashboard)

1. Create the Ubuntu 26.04 instance (nginx 1.28+, OpenSSL 3.5+ — gives
   `X25519MLKEM768` post-quantum TLS without backports).
2. Attach a security group with **only**:
   | Port | Protocol | Remote | Purpose |
   |---|---|---|---|
   | 22 | TCP | `<your-ip>/32` | SSH, single IP only (`/32` = exactly one host) |
   | 80 | TCP | `0.0.0.0/0` | HTTP → HTTPS redirect |
   | 443 | TCP | `0.0.0.0/0` | HTTPS (nginx) |
   Changes apply immediately — no reboot needed. Never open 5000/27017/7474/7687 publicly.
3. Point DNS `mitocube.age.mpg.de` → instance IP (needed for certbot later).

## 2. SSH access (from your Mac)

```bash
# generate a dedicated key (ed25519 preferred over RSA)
ssh-keygen -t ed25519 -C "mitocube-2604" -f ~/.ssh/mitocube_ed25519
chmod 600 ~/.ssh/mitocube_ed25519          # private key: owner-only, or ssh refuses it

# if the dashboard injected its own key pair, download the PRIVATE key once,
# store it locally, never on the server:
chmod 600 ~/.ssh/mitocubev2

# connect
ssh -i ~/.ssh/mitocube_ed25519 cloud@<instance-ip>
```

Rules of thumb:
- **Private key stays on your Mac only** (`~/.ssh/...`, mode 600). Only the `.pub`
  goes to the server (`~/.ssh/authorized_keys`).
- `~/.ssh/known_hosts` holds the *server's public host keys*. If the instance is
  recreated, its host key changes and you get "REMOTE HOST IDENTIFICATION HAS
  CHANGED" — fix with `ssh-keygen -R <instance-ip>` and reconnect (expected after
  a rebuild, not an attack).
- If the web console can't paste, inject the key at instance creation (dashboard
  key pair or cloud-init `ssh_authorized_keys`) or fetch it with
  `curl -s <url> -o /home/cloud/.ssh/authorized_keys`.
- Optional: add a passphrase (`ssh-keygen -p -f ~/.ssh/mitocube_ed25519`) and cache
  it in the macOS Keychain: `ssh-add --apple-use-keychain ~/.ssh/mitocube_ed25519`.
- Convenience `~/.ssh/config`:
  ```
  Host mitocube
      HostName <instance-ip>
      User cloud
      IdentityFile ~/.ssh/mitocube_ed25519
  ```

## 3. Host hardening (on the server)

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y fail2ban unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades   # automatic security updates

# sshd drop-in (survives package upgrades; key-only, no root login)
sudo tee /etc/ssh/sshd_config.d/99-hardening.conf > /dev/null <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
MaxAuthTries 3
LoginGraceTime 30
EOF
sudo systemctl restart ssh

# host firewall (second layer behind the security group)
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

## 4. Base software

```bash
# Python 3.11 EXACTLY (SETUP.md: newer versions break the backend) via deadsnakes PPA
# (26.04's default python3 is newer; the PPA provides 3.11):
sudo apt install -y software-properties-common
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt update
sudo apt install -y python3.11 python3.11-venv python3.11-dev build-essential

sudo apt install -y nginx certbot python3-certbot-nginx
sudo apt install -y ca-certificates curl gnupg
# Docker (official repo):
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo usermod -aG docker cloud
newgrp docker            # or log out/in
sudo systemctl enable --now nginx docker
```

## 5. Service user, folders & permissions

Layout: app code in `/opt` owned by a dedicated non-login user; secrets in `/etc/mitocube`.
Home directories are avoided for services (world-readable by default, swept into
snapshots, and sshd strict modes can misbehave under them).

```bash
sudo useradd -r -s /usr/sbin/nologin mitocube        # service user, no login shell

sudo mkdir -p /opt/mitocube
sudo chown mitocube:mitocube /opt/mitocube
sudo chmod 750 /opt/mitocube          # owner rwx, group rx, no world access

sudo -u mitocube git clone -b neo https://github.com/hnolCol/mitocube-backend.git /opt/mitocube/backend
sudo -u mitocube bash -c "cd /opt/mitocube/backend && python3.11 -m venv venv && ./venv/bin/pip install -r requirements.txt"
sudo chmod -R o-rwx /opt/mitocube     # strip all world permissions from the code tree

# secrets: root-owned dir, readable by the mitocube group only
sudo mkdir -p /etc/mitocube
sudo chown root:mitocube /etc/mitocube
sudo chmod 750 /etc/mitocube          # 7=rwx root, 5=group may traverse+list, 0=world none
sudo chown root:mitocube /etc/mitocube/.env
sudo chmod 640 /etc/mitocube/.env    # 6=rw root, 4=group read, 0=world none
# (if using encrypted .env.enc later: encryption key file is root:root 600)
```

chmod cheat sheet used here: `7`=rwx, `6`=rw, `5`=r-x, `4`=r, `0`=none. Directory needs `x`
to be traversable; files need `r` to be read. sshd refuses world-writable key files,
which is why the private key is `600`.

## 6. Secrets migration from the old server

Carry over the **same** secret values — especially `MFA_ENCRYPTION_KEY`: it is the
Fernet key encrypting every user's TOTP secret in Neo4j, so a new key locks out all
MFA users. `JWT_KEY`/`JWT_SHARE_KEY` may be rotated (only invalidates sessions).

```bash
# old server -> Mac -> new server (sudo cat because /etc/mitocube/.env is root-only):
ssh -i ~/.ssh/mitocubev2 cloud@<old-ip> "sudo cat /etc/mitocube/.env" > ~/old-.env
chmod 600 ~/old-.env
scp -i ~/.ssh/mitocubev2 ~/old-.env cloud@<instance-ip>:/tmp/new-.env
# new server:
sudo mv /tmp/new-.env /etc/mitocube/.env
sudo chown root:mitocube /etc/mitocube/.env && sudo chmod 640 /etc/mitocube/.env
shred -u ~/old-.env                  # delete the Mac copy once verified
```

Fix absolute paths in `.env` for the new layout (quote style must stay intact —
a sed path-replace can double the quotes):
```
mail_template_dir = "/opt/mitocube/backend/resources/templates/email"
FRONTEND_BUILD="/opt/mitocube/frontend/build"
FRONTEND_BUILD_ASSETS="/opt/mitocube/frontend/build/assets"
UVICORN_HOST=127.0.0.1
MFA_MONGO_DB_NAME=mfa_db
MONGO_USER=ai
MONGO_HOST=127.0.0.1
MONGO_PORT=27017
MONGO_AUTH_DB=admin
```
Check for leftovers: `grep -n "/home/cloud" /etc/mitocube/.env` and `grep -n '""' /etc/mitocube/.env`.

## 7. Databases in Docker (localhost only)

Data lives in `/opt/neo4j` and `/opt/mongo` (root-owned `750`), never inside the
repo or a home dir. Ports bind to `127.0.0.1` only.

```bash
sudo mkdir -p /opt/neo4j/{data,plugins,logs,import,backup} /opt/mongo/data
sudo chmod 750 /opt/neo4j /opt/mongo

# MongoDB 7 (fresh is fine; used for AI-agent db + mfa_db)
sudo docker run -d --name mongo-server \
    -p 127.0.0.1:27017:27017 -v /opt/mongo/data:/data/db \
    --env MONGO_INITDB_ROOT_USERNAME=root --env MONGO_INITDB_ROOT_PASSWORD=<root-pw> \
    --restart unless-stopped mongo:7
# create the app user (root pw is for admin only — keep in password manager, NOT in .env):
sudo docker exec mongo-server mongosh -u root -p <root-pw> --authenticationDatabase admin --eval \
  'db.getSiblingDB("admin").createUser({user:"ai", pwd:"<MONGO_PASSWORD>", roles:[{role:"readWrite",db:"mongodb"},{role:"readWrite",db:"mfa_db"}]})'

# Neo4j 5.26.26 (MUST match the dump's version) with APOC + GDS (backend calls apoc.util.md5)
sudo docker run -d --name neo4j-server \
    -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
    -v /opt/neo4j/data:/data -v /opt/neo4j/plugins:/plugins -v /opt/neo4j/logs:/logs \
    -v /opt/neo4j/import:/import -v /opt/neo4j/backup:/backup \
    --env NEO4J_AUTH=neo4j/<NEO4J_PASSWORD from .env> \
    --env NEO4J_PLUGINS='["apoc", "graph-data-science"]' \
    --env NEO4J_dbms_security_procedures_unrestricted='apoc.*,gds.*' \
    --env NEO4J_dbms_security_procedures_allowlist='apoc.*,gds.*' \
    --restart unless-stopped neo4j:5.26.26
```

## 8. Neo4j data migration (dump from old server)

Dumps contain **data only** — not users/passwords (those live in the system db, set
via `NEO4J_AUTH`) and not plugins (the image installs APOC/GDS on first boot).

```bash
# OLD server — stop container for a consistent dump, dump, restart:
sudo docker stop neo4j-server
sudo docker run --rm -v <old-data>:/data -v <old-backup>:/backup \
    --entrypoint neo4j-admin neo4j:5.26.26 \
    database dump neo4j --to-path=/backup --overwrite-destination=true
sudo docker start neo4j-server

# transfer: old server -> Mac -> new server
scp -i ~/.ssh/mitocubev2 cloud@<old-ip>:<old-backup>/neo4j.dump ~/neo4j-dump-from-old
scp -i ~/.ssh/mitocubev2 ~/neo4j-dump-from-old cloud@<instance-ip>:/tmp/neo4j.dump
ssh cloud@<instance-ip> "sudo mv /tmp/neo4j.dump /opt/neo4j/backup/ && sudo chmod 640 /opt/neo4j/backup/neo4j.dump"

# NEW server — load BEFORE first start of the server container:
sudo docker run --rm -v /opt/neo4j/data:/data -v /opt/neo4j/backup:/backup \
    --entrypoint neo4j-admin neo4j:5.26.26 \
    database load neo4j --from-path=/backup --overwrite-destination=true
# then start the neo4j-server container (command in section 7)

# verify:
sudo docker exec -it neo4j-server cypher-shell -u neo4j -p <pw> -a 127.0.0.1:7687 "MATCH (n) RETURN count(n);"
```

### Neo4j memory sizing (important for large proteomics uploads)

Docs recommend 16 GB+ RAM for production (heap 4–8g, pagecache 2g). On a smaller
shared VM, cap Neo4j via env vars (they override `neo4j.conf`; editing the config
inside the container is NOT persistent). Docker cannot change env vars on a running
container — recreate it with the same volumes (data persists in `/opt/neo4j/data`):

```bash
sudo docker rm -f neo4j-server
sudo docker run -d --name neo4j-server \
    -p 127.0.0.1:7474:7474 -p 127.0.0.1:7687:7687 \
    -v /opt/neo4j/data:/data -v /opt/neo4j/plugins:/plugins -v /opt/neo4j/logs:/logs \
    -v /opt/neo4j/import:/import -v /opt/neo4j/backup:/backup \
    --env NEO4J_AUTH=neo4j/<pw-from-.env> \
    --env NEO4J_PLUGINS='["apoc", "graph-data-science"]' \
    --env NEO4J_dbms_security_procedures_unrestricted='apoc.*,gds.*' \
    --env NEO4J_dbms_security_procedures_allowlist='apoc.*,gds.*' \
    --env NEO4J_server_memory_heap_initial__size=2g \
    --env NEO4J_server_memory_heap_max__size=2g \
    --env NEO4J_server_memory_pagecache_size=1g \
    --restart unless-stopped \
    neo4j:5.26.26
# tip: save this docker run as /usr/local/bin/start-neo4j.sh for reuse
```

Verify: `sudo docker logs neo4j-server | grep -i heap` and a cypher-shell `MATCH (n) RETURN count(n);`.
Also keep disk headroom: with ~4.6 GB of DB data, cap backup retention (e.g. keep 7 dumps).

### Backup routine (nightly dump + offsite copy)

```bash
sudo tee /usr/local/bin/neo4j-backup.sh > /dev/null <<'EOF'
#!/bin/bash
set -e
DATE=$(date +%F_%H%M)
sudo docker stop neo4j-server
sudo docker run --rm \
    -v /opt/neo4j/data:/data -v /opt/neo4j/backup:/backup \
    --entrypoint neo4j-admin neo4j:5.26.26 \
    database dump neo4j --to-path=/backup/neo4j-$DATE.dump --overwrite-destination=true
sudo docker start neo4j-server
ls -t /opt/neo4j/backup/neo4j-*.dump | tail -n +8 | xargs -r rm -f   # keep 7
EOF
sudo chmod 750 /usr/local/bin/neo4j-backup.sh
printf '0 2 * * * root /usr/local/bin/neo4j-backup.sh >> /var/log/neo4j-backup.log 2>&1\n' | sudo tee /etc/cron.d/neo4j-backup
# offsite: from your Mac, pull the newest dump weekly:
#   ssh -i ~/.ssh/mitocubev2 cloud@<instance-ip> "sudo cp \$(ls -t /opt/neo4j/backup/neo4j-*.dump | head -1) /tmp/latest.dump && sudo chmod 644 /tmp/latest.dump"
#   scp -i ~/.ssh/mitocubev2 cloud@<instance-ip>:/tmp/latest.dump ~/backups/
```

> Never commit real IPs, hostnames with internal meaning, or credentials to docs —
> use placeholders like `<instance-ip>` in anything pushed to GitHub.

## 9. Backend systemd service

`deploy.py` reads `UVICORN_*` env vars and execs uvicorn; the app imports expect
`src/` on `PYTHONPATH`. `EnvironmentFile` is applied *after* `Environment=`, so keep
`UVICORN_HOST=127.0.0.1` in the `.env` (or drop it from the unit) to avoid 0.0.0.0.

```bash
sudo tee /etc/systemd/system/mitocube.service > /dev/null <<'EOF'
[Unit]
Description=MitoCube Backend
After=network.target docker.service
Wants=docker.service

[Service]
User=mitocube
Group=mitocube
WorkingDirectory=/opt/mitocube/backend
Environment="PATH=/opt/mitocube/backend/venv/bin:/usr/local/bin:/usr/bin:/bin"
Environment="PYTHONPATH=/opt/mitocube/backend/src"
Environment=PYTHONUNBUFFERED=1
Environment=UVICORN_HOST=127.0.0.1
Environment=UVICORN_PORT=5002
Environment=UVICORN_WORKERS=4
EnvironmentFile=/etc/mitocube/.env
ExecStart=/opt/mitocube/backend/venv/bin/python /opt/mitocube/backend/deploy.py
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=/opt/mitocube

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now mitocube
sudo journalctl -u mitocube -n 30 --no-pager
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5002/     # expect 200 (serves frontend)
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5002/docs  # expect 200 (Swagger)
```

Note: there is no `/api/health` endpoint; use `/` and `/docs` for smoke tests.
Backend runs directly under systemd (only the DBs are containerized) — that is the
documented production setup.

### Updating the backend (git pull)

```bash
sudo -u mitocube bash -c "cd /opt/mitocube/backend && git pull"   # repo is owned by mitocube
sudo systemctl restart mitocube
sudo journalctl -u mitocube -n 20 --no-pager
```

## 10. Frontend build

Build on your Mac or in CI (not on the prod VM — node/yarn add attack surface and
the build is heavy); copy only the static output:

```bash
# Mac: cd mitocube-frontend && yarn install && yarn build   (outputs dist/)
scp -i ~/.ssh/mitocube_ed25519 -r dist cloud@<instance-ip>:/tmp/frontend-build
# server:
sudo mkdir -p /opt/mitocube/frontend
sudo mv /tmp/frontend-build /opt/mitocube/frontend/build
sudo chown -R root:root /opt/mitocube/frontend && sudo chmod -R 755 /opt/mitocube/frontend/build
```

`@mitocube/api-hooks` and `@mitocube/viz` are libraries bundled into the frontend at
build time — nothing of theirs runs on the server.

## 11. nginx + TLS (after DNS is live)

1. `sudo certbot certonly --standalone -d mitocube.age.mpg.de`
2. Install `docs/nginx-site.conf.example` as `/etc/nginx/sites-available/mitocube`,
   remove the default site, `sudo nginx -t && sudo systemctl reload nginx`
3. Verify from your Mac:
   `openssl s_client -connect mitocube.age.mpg.de:443 -groups X25519MLKEM768 </dev/null 2>/dev/null | grep -iE "kem|group"`

## 12. Post-migration checklist

- [ ] `ss -tlnp` shows only 22/80/443 public and 5002/27017/7687 on 127.0.0.1
- [ ] `grep -n "/home/cloud" /etc/mitocube/.env` returns nothing
- [ ] MFA login works for an existing user (proves `MFA_ENCRYPTION_KEY` carried over)
- [ ] Dump copy deleted from the Mac (`shred -u`)
- [ ] Old server decommissioned
- [ ] Backups of `/etc/mitocube` + Neo4j dumps scheduled offsite
