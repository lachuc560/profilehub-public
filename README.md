# ProfileHub

Hệ thống quản lý & đồng bộ **Anti-Detect Browser** tự host (Control Plane + Desktop Client cho Windows & macOS), hỗ trợ chạy đa nhân trình duyệt, cách ly fingerprint theo từng profile, đồng bộ cookie/phiên làm việc mã hóa AES-GCM lên VPS hoặc **Telegram Cloud Storage**, và phân quyền nhân sự chi tiết.

## Tính năng chính

- **Đa nhân trình duyệt:** Hỗ trợ **Aliasmode Chromium 159**, **Aliasmode Firefox 159**, **Fingerprint Chromium**, **Chromaphore Chromium**, **ShardX Chromium**; app desktop tự tải nhân trình duyệt theo OS/kiến trúc (`Windows x64`, `macOS Apple Silicon`, `macOS Intel`).
- **Mở & đóng nhiều profile cùng lúc:** Mặc định **50 profile đồng thời** (tùy chỉnh `1–200` theo từng máy trong **Cài đặt** và theo từng nhân sự trong **Nhân sự & quyền**), điều phối mở theo đợt để tránh nghẽn CPU/mạng, có nút **Mở** / **Đóng** hàng loạt ngay trên danh sách.
- **Đồng bộ phiên làm việc an toàn:** Tự động lưu cookie, `localStorage`, `IndexedDB` và tab đang mở khi đóng trình duyệt (hoặc bấm dấu `X` cửa sổ trình duyệt), mã hóa theo `master.key` và lưu trên đĩa VPS (`/data/objects`) hoặc **Telegram Cloud Storage** (MTProto QR Login + connection pool).
- **Proxy & Preflight bắt buộc:** Hỗ trợ HTTP / SOCKS5 có xác thực, kiểm tra IP đầu ra trước khi mở trình duyệt (`proxy_preflight`).
- **Phân quyền & bảo mật:** Vai trò `admin` / `staff`, cấp quyền theo thư mục hoặc từng profile, bắt buộc **2FA (TOTP)** cho quản trị viên, nhật ký kiểm toán (`audit_event`).
- **Trang `/download` tích hợp:** Phát hành trực tiếp bộ cài **Windows (`.exe` chọn ổ cài / `.zip`)** và **macOS (`.dmg` arm64 & x86_64)** kèm cơ chế tự cập nhật code client.

---

## 1. Dựng máy chủ (VPS Ubuntu / Linux + Docker)

Yêu cầu: VPS Linux đã cài **Docker** & **Docker Compose plugin** (khuyến nghị tối thiểu 2–4 vCPU, 4–12 GB RAM).

### Bước 1: Clone repo và tạo cấu hình

```bash
git clone https://github.com/lachuc560/profilehub-public.git /opt/antidetect
cd /opt/antidetect

cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

Chỉnh sửa `deploy/.env` với giá trị thật của bạn:

```dotenv
POSTGRES_PASSWORD=thay-bang-mat-khau-postgres-manh

PROFILEHUB_ENV=production
PROFILEHUB_ALLOWED_ORIGINS=https://profilehub.example.com
PROFILEHUB_WORKER_API_URL=https://profilehub.example.com
PROFILEHUB_COOKIE_SECURE=true
PROFILEHUB_ALLOW_EXPERIMENTAL_ENGINES=true
PROFILEHUB_GATEWAY_BIND=127.0.0.1
PROFILEHUB_GATEWAY_PORT=18080
```

> **Lưu ý:** Nếu chạy tạm qua HTTP (chưa gắn SSL), đặt `PROFILEHUB_COOKIE_SECURE=false` và điền `http://<domain-hoac-ip>:<port>` cho `PROFILEHUB_ALLOWED_ORIGINS` và `PROFILEHUB_WORKER_API_URL`.

### Bước 2: Tạo khóa mã hóa `master.key`

```bash
mkdir -p secrets
openssl rand -base64 32 > secrets/master.key
chmod 600 secrets/master.key
```

> **Quan trọng:** Giữ bản sao lưu an toàn của `secrets/master.key` và database Postgres; mất `master.key` sẽ không giải mã được dữ liệu phiên và mật khẩu proxy đã lưu.

### Bước 3: Build & khởi chạy toàn bộ stack

```bash
bash deploy/deploy-vps.sh
```

Lệnh trên sẽ tự build Docker image (Web UI + Backend), chạy toàn bộ migration (`0001`–`0031`), đồng bộ danh sách engine và khởi động 4 container:
- `antidetect-pg` (PostgreSQL 16, chỉ lắng nghe nội bộ)
- `antidetect-api` (Operator API `:8080`)
- `antidetect-worker` (Worker API `:18081`)
- `antidetect-gateway` (Cổng hợp nhất `:18080`)

### Bước 4: Tạo tài khoản Admin đầu tiên

```bash
sudo docker exec -it antidetect-api python -m profilehub.cli create-admin \
  --email admin@example.com \
  --name "Admin"
```

### Bước 5: Gắn domain HTTPS (Nginx hoặc Caddy)

Sử dụng mẫu cấu hình sẵn trong [deploy/Caddyfile.snippet](deploy/Caddyfile.snippet) hoặc [deploy/nginx.conf.snippet](deploy/nginx.conf.snippet) để trỏ domain HTTPS về `http://127.0.0.1:18080` (nhớ mở WebSocket và `client_max_body_size 512M`).

---

## 2. Đóng gói & chạy Desktop Client (Windows / macOS)

App Desktop chạy trực tiếp trên máy nhân sự, tự động ghép nối vào server (`pair-self`), tự tải nhân trình duyệt từ CDN và đồng bộ cookie lên server mỗi lần đóng.

### Đóng gói cho Windows (`.exe` chọn ổ cài & `.zip`)

Chạy trên máy Windows có Python 3.12+ (và Node.js nếu cần build lại `web/dist`):

```powershell
cd web
npm install
npm run build
cd ..

$env:PYTHONUTF8 = "1"
python scripts/build_client_windows.py --server-url https://profilehub.example.com
```

Kết quả nằm trong `build/`:
- `ProfileHub-Setup-Windows-x64.exe` (bộ cài 1-click cho phép chọn ổ đĩa/thư mục cài và lưu dữ liệu profile)
- `ProfileHub-Client-windows-x64.zip` (bản portable)

### Đóng gói cho macOS (`.dmg` Apple Silicon & Intel)

Chạy trên máy Mac (hoặc dùng GitHub Actions workflow `.github/workflows/build-desktop-clients.yml`):

```bash
# Apple Silicon (M1 / M2 / M3 / M4)
python3 scripts/build_client_macos.py --arch arm64 --dmg --server-url https://profilehub.example.com

# Intel (x86_64)
python3 scripts/build_client_macos.py --arch x86_64 --dmg --server-url https://profilehub.example.com
```

### Đưa bộ cài lên trang `/download` trên VPS

Chép các file `.exe`, `.zip`, `.dmg` vào thư mục `/opt/antidetect/data/state/downloads/` trên VPS (`chown 1000:1000`), trang `/download` sẽ tự hiển thị link tải tương ứng theo hệ điều hành của người truy cập.

### Chỉnh giới hạn mở đồng thời

- **Theo máy chạy:** Mở app Desktop → **Cài đặt → Mở cùng lúc tối đa (slot máy này)** (`1–200`, mặc định `50`).
- **Theo từng nhân sự:** Đăng nhập Admin → **Nhân sự & quyền** → chỉnh cột **Mở cùng lúc** (`1–200`, mặc định `50`).

---

## 3. Cấu hình Telegram Cloud Storage (tùy chọn)

Mặc định snapshot được lưu trên ổ đĩa VPS (`/opt/antidetect/data/objects`). Nếu muốn lưu phiên mã hóa lên Telegram:

1. Đăng nhập tài khoản **Admin** trên web/app.
2. Vào **Cài đặt → Lưu trữ đám mây (Telegram Cloud Storage)**.
3. Nhập `API ID` và `API Hash` (tạo tại my.telegram.org), quét mã QR đăng nhập Telegram.
4. Chuyển backend lưu trữ sang **Telegram** (hỗ trợ tự chia chunk > 1.9 GB và giữ N phiên gần nhất).

---

## 4. Cấu trúc thư mục

| Thư mục / File | Mô tả |
| --- | --- |
| `backend/profilehub/` | Control Plane API, Worker API, Desktop Client (`desktop_client.py`), Agent, Engine adapters, Migrations (`0001`–`0031`) |
| `web/` | Giao diện React + TypeScript + Vite |
| `scripts/` | Script đóng gói Windows (`build_client_windows.py`) và macOS (`build_client_macos.py`) |
| `deploy/` | `docker-compose.yml`, `Dockerfile`, `deploy-vps.sh`, `.env.example`, mẫu Caddy/Nginx |
| `docs/` | Tài liệu kiến trúc, ADR (`docs/adr/`), hướng dẫn vận hành |
| `.github/workflows/` | CI build bộ cài Windows/macOS (`build-desktop-clients.yml`) và deploy VPS (`deploy-vps.yml`) |

## Giấy phép bên thứ ba

- Một phần mã nguồn từ FoxProfile (`backend/profilehub/vendor/foxprofile/`): MIT License.
- Các nhân trình duyệt (Aliasmode Chromium, Aliasmode Firefox, Fingerprint Chromium, Chromaphore, ShardX) và Playwright được tải/cấu hình theo phiên bản & SHA-256 ghim sẵn, không đóng gói nhị phân trong git.
- Profile seccomp dựa trên `moby/profiles` (Apache-2.0).
