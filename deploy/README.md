# Triển khai ProfileHub lên VPS (`/opt/antidetect`, stack `antidetect`)

## 1. Cấu trúc tách biệt hoàn toàn
- Toàn bộ code, dữ liệu và bí mật nằm trong `/opt/antidetect`:
  - `/opt/antidetect/data/pgdata`: Postgres 16 riêng (`antidetect-pg`, không mở cổng 5432 ngoài host).
  - `/opt/antidetect/data/objects`, `/opt/antidetect/data/state`: dữ liệu local store & state.
  - `/opt/antidetect/secrets/master.key`: khóa mã hóa (mode `0600`, UID `1000`).
  - `/opt/antidetect/deploy/.env`: cấu hình môi trường (`0600`).
- Gateway chỉ lắng nghe nội bộ tại `172.18.0.1:18080` (không đụng cổng `80`/`443` của Caddy).

## 2. Gắn domain qua Caddy-in-Docker
1. Cho phép bridge Docker `172.18.0.0/16` vào cổng `18080`:
   ```bash
   sudo ufw allow in from 172.18.0.0/16 to 172.18.0.1 port 18080 proto tcp
   ```
2. Thêm route vào Caddy (xem `deploy/Caddyfile.snippet`) trỏ domain về `http://172.18.0.1:18080`.
3. Cập nhật `PROFILEHUB_ALLOWED_ORIGINS` và `PROFILEHUB_WORKER_API_URL` trong `/opt/antidetect/deploy/.env` thành domain HTTPS thật rồi chạy:
   ```bash
   cd /opt/antidetect && bash deploy/deploy-vps.sh
   ```

## 3. Tự động deploy từ GitHub Actions (`.github/workflows/deploy-vps.yml`)
Trong GitHub Repo → **Settings → Secrets and variables → Actions**, tạo 4 secrets:
- `VPS_HOST`: `<your-vps-ip>`
- `VPS_USER`: `<your-ssh-user>`
- `VPS_SSH_KEY`: private key SSH deploy
- `VPS_APP_DIR`: `/opt/antidetect`
