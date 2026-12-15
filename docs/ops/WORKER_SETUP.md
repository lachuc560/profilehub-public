# Dựng coordinator và worker (M2, chuẩn bị S1b)

Ba tiến trình, theo ADR-005:

| Tiến trình | Chạy ở đâu | Giữ bí mật gì |
| --- | --- | --- |
| API nhân sự `profilehub.api.app:create_app` | Máy control plane, sau Cloudflare Access | Master key, DB |
| API worker `profilehub.api.worker_app:create_worker_app` (kèm scheduler) | Máy control plane, **listener nội bộ** (mạng riêng/tunnel, HTTPS) | Master key, credential object store, DB |
| Daemon worker `profilehub.agent.worker` | Mỗi máy worker (Linux x86_64) | Chỉ token của chính nó |

Worker không bao giờ có master key hay credential của object store. Mỗi operation, nó nhận một khóa dữ liệu riêng và URL ký sẵn.

## 1. Control plane

1. File bí mật `~/.secrets/profilehub.env` (mode 600):
   - `PROFILEHUB_DATABASE_URL`, `PROFILEHUB_MASTER_KEY_FILE`;
   - `PROFILEHUB_S3_ENDPOINT`, `PROFILEHUB_S3_ACCESS_KEY`, `PROFILEHUB_S3_SECRET_KEY`, `PROFILEHUB_S3_BUCKET` (R2);
   - `PROFILEHUB_ENV=production`, `PROFILEHUB_STATE_DIR`, `PROFILEHUB_IDLE_CLOSE_MINUTES` (mặc định 30).
2. `python -m profilehub.cli migrate`
3. API nhân sự:
   ```bash
   uvicorn --factory profilehub.api.app:create_app --host 127.0.0.1 --port 8080
   ```
4. API worker, chỉ trên địa chỉ nội bộ:
   ```bash
   uvicorn --factory profilehub.api.worker_app:create_worker_app --host <ip-nội-bộ> --port 8081 --ssl-certfile ... --ssl-keyfile ...
   ```
   Không publish qua Cloudflare Access hay Internet.
5. Token cho mỗi worker (ghi file 600, không in ra màn hình):
   ```bash
   python -m profilehub.cli create-worker-token --worker-id w-1 --out ~/.secrets/ph-worker-w-1.token
   ```
   Chép file sang worker qua kênh an toàn. Thu hồi bằng `revoke-worker-tokens --worker-id w-1`.
6. Production chỉ xếp profile lên worker class mà build của engine đã `qualified`. Bảng `engine_qualification` chỉ được ghi sau khi gate S1b đạt.

## 2. Máy worker (Ubuntu 24.04 x86_64)

1. Cài Docker, bật AppArmor. Build hai image runtime từ source đã định danh (`runtime/build.sh camoufox linux/amd64`, `runtime/build.sh fpchromium linux/amd64`), giữ build log.
2. Tạo mạng đi ra proxy (`proxy_network`): chỉ có đường tới proxy, không đi thẳng Internet.
3. File cấu hình `~/.config/profilehub/worker.toml` (mode 600), mẫu ở `backend/profilehub/agent/config.py`:
   - `deployment = "production"`;
   - `[preflight] url` là probe HTTPS (trả `{"ip"}` trực tiếp, không redirect, CORS `*`);
   - `direct_egress_ips` gồm IPv4 **và** IPv6 của chính worker.
   Thiếu những mục này thì daemon từ chối khởi động.
4. Chạy daemon (systemd, `Restart=always`):
   ```bash
   python -m profilehub.agent.worker --config ~/.config/profilehub/worker.toml
   ```
   Khi khởi động, daemon:
   - đăng ký và báo image digest + số slot;
   - reconcile: xóa mọi container cũ của nó và gửi stop proof;
   - đẩy nốt snapshot còn trong quarantine;
   - sau đó mới nhận lệnh.

### Số CPU của worker

Mỗi profile khai báo một số nhân CPU theo mẫu máy, và container của nó được ghim đúng số CPU đó. Worker báo số CPU của Docker host khi khởi động; xếp chỗ chỉ dùng worker đủ CPU, và form tạo profile khóa các lựa chọn vượt quá worker lớn nhất đang online. Muốn dùng mẫu "PC cấu hình cao" (12–24 nhân) thì worker cần ít nhất 12 vCPU; worker 8 vCPU chỉ tạo được laptop/PC văn phòng tới 8 nhân. Nhiều profile chạy cùng lúc dùng chung các CPU đó.

## 3. DEV trên Mac

`spikes/m2_e2e/e2e.py` dựng đủ ba tiến trình với DB riêng, SeaweedFS, site và proxy test (`PH_M2_ENGINE=camoufox|fingerprint_chromium`). Đồng hồ runner lấy theo VM Docker (`--docker-vm-clock`). Hai cờ `--page-control` và `--dev-control-dir` chỉ dùng cho E2E và chỉ được nhận khi `deployment = "dev"`.
