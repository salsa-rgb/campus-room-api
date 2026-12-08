#!/usr/bin/env bash
set -euo pipefail

apt-get update
apt-get install -y nginx

# Upstream awal: kontainer produksi yang sekarang berjalan di port 8080
cat > /etc/nginx/conf.d/upstream.conf <<'EOF'
upstream campus_backend {
    server 127.0.0.1:8080;
}
EOF
chown deployer:deployer /etc/nginx/conf.d/upstream.conf

# Server block port 80 yang meneruskan ke upstream
cat > /etc/nginx/sites-available/default <<'EOF'
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    location / {
        proxy_pass http://campus_backend;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF

# Izinkan user deployer menjalankan test dan reload Nginx tanpa password
cat > /etc/sudoers.d/deployer-nginx <<'EOF'
deployer ALL=(root) NOPASSWD: /usr/sbin/nginx -t, /usr/sbin/nginx -s reload
EOF
chmod 440 /etc/sudoers.d/deployer-nginx
visudo -cf /etc/sudoers.d/deployer-nginx

ufw allow 80/tcp
nginx -t
systemctl enable --now nginx
systemctl reload nginx
echo "[OK] Nginx aktif di port 80"