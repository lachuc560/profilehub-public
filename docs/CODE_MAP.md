# CODE_MAP — hiện trạng repo `profilehub/` (10/10/2026)

Chưa commit git: repo chưa có commit nào, và chủ dự án chưa yêu cầu commit.

## Đã có, dùng tiếp

| Thư mục | Nội dung | Trạng thái |
| --- | --- | --- |
| `backend/profilehub/api/` | `app.py` FastAPI cho nhân sự: auth (session cookie, CSRF, MFA TOTP), profiles, proxies, operators/grants, groups, audit, meta. `worker_app.py`: **API riêng cho worker** (ADR-005), listener nội bộ, token Bearer, mỗi route gọi một hàm coordinator | M1; M2-1 |
| `backend/profilehub/services/` | `proxy_probe.py`: kiểm egress thật qua proxy (IP thoát, quốc gia, múi giờ, độ trễ; SOCKS5 dùng `socks5h`). `fingerprints.py`: seed persona duy nhất theo workspace, hash + summary fingerprint, báo trùng cấu hình thô. Logic nghiệp vụ: auth, rbac, profiles (vòng đời `maintenance`/r0), proxies (mật khẩu mã hóa), operators, vault (§4.1), audit (lần bị từ chối ghi ở transaction riêng) + secret envelope; `runtimes.py` mở/đóng/trạng thái runtime cho nhân sự (quyền, audit, thông báo tiếng Việt) | M1 / M2 |
| `backend/profilehub/security/` | AES-256-GCM envelope, argon2id, TOTP | M1 |
| `backend/profilehub/migrations/` | `0001_m1_core.sql`: engine cố định bằng trigger, identity bất biến, audit chỉ insert, proxy 1-1. `0002_vault.sql`: account ref (một tài khoản một profile, chặn xoay vòng tài khoản), credential mã hóa, nhãn đăng nhập. `0003_lifecycle.sql`: worker, runtime (tối đa một runtime chưa có stop proof), operation, snapshot, revision, lease. `0004_review_v4_followup.sql`: `runtime.data_state`, `worker.agent_instance`, một snapshot mỗi operation + trigger bất biến, receipt, lineage overlay (FK giữ base). `0005_review_v5.sql`: `runtime.first_granted_at`. `0006_review_v6.sql`: `runtime.grant_tracked` (NULL của `first_granted_at` chỉ nghĩa "chưa từng grant" với runtime được theo dõi từ lúc tạo; row cũ = chưa biết; V6-01). `0007_worker_channel.sql`: `worker_credential` (chỉ lưu SHA-256 token), `worker_command` (long-poll), `operation_artifact` (snapshot id + key + DEK bọc, bất biến), `worker.image_digests`. `0008_placement.sql`: `runtime.requested_by`, `engine_qualification`, `runtime_request` (hàng chờ). `0009_identity_canonical.sql`: identity lưu văn bản JSON canonical. `0010_identity_jobs.sql`: lệnh `identity`. `0011_idle_close.sql`: `runtime.last_heartbeat_at` | M1 / M2 |
| `backend/profilehub/coordinator/` | Lease, fencing, revision/operation idempotent, stop proof, Ready theo `data_state`, receipt + lineage overlay, maintenance tiếp tục có fencing; object store S3 (tạo có điều kiện, đọc lại sha256); quarantine (publish nguyên tử, đọc có kiểm manifest, cô lập bản hỏng); pipeline resolve-trước/seal-một-lần. `client.py`: `CoordinatorClient` (`DbCoordinator` cho DEV/test, `HttpCoordinator` cho worker). `worker_ops.py`: phía coordinator của kênh worker (xác thực, chỉ đụng runtime/operation/object của chính worker, cấp artifact + DEK theo operation, URL ký sẵn, dữ liệu restore, lệnh). `store.py` thêm `presign` và `PresignedStore` (worker không giữ credential store). `placement.py`: xếp chỗ (tương thích engine/build/worker class, slot, hạn mức theo nhân sự, hàng chờ FIFO theo engine), lệnh start/stop, scheduler tick (hết hạn lease + xếp hàng chờ). `identity.py`: lưu/đọc identity đúng từng byte, kiểm checksum. `initial.py`: profile mới, worker sinh identity offline trong image, coordinator kiểm và commit r0 | M2 (đang code) |
| `backend/profilehub/agent/` | `fencing.py`: grant đầu tiên trước khi tạo container, cổng create/start, stop chờ launch xong + xóa + chứng minh, renew một request đang bay, push grant ngoài lock, chặn khi grant không tới runner, reconcile. `journal.py`: journal bền, một agent mỗi worker. `docker.py`: ba trạng thái + unknown. `clock.py`: deadline tuyệt đối, map cận dưới host→VM. `restore.py`: staged restore có kiểm (lineage, digest, AAD, build, identity, receipt); restore bằng DEK được cấp. `config.py`: cấu hình worker (TOML 0600, preflight bắt buộc HTTPS + IP trực tiếp ở production). `runtime_backend.py`: backend Docker sản phẩm (restore vào volume mới, mạng cô lập → cổng, preflight, close barrier, pack read-only bound receipt). `worker.py`: daemon (đăng ký, reconcile, quét quarantine, long-poll lệnh, mở/đóng/checkpoint). `native_backend.py` (ADR-006): backend desktop trên Mac/Windows, gồm:
  - runner là tiến trình con, cửa sổ thật;
  - restore vào thư mục mới;
  - control API chỉ nghe 127.0.0.1;
  - proof dừng dựa trên PID cộng thời điểm khởi tạo và dòng lệnh chứa thư mục profile;
  - đo IP đi thẳng của máy mỗi lần mở;
  - xóa thư mục sau khi commit bản full. | M2, desktop D2 |
| `backend/profilehub/engines/` | Hợp đồng `BrowserEngineProvider` + provider `camoufox`, `fingerprint_chromium`; `devices.py`: mẫu cấu hình máy (loại máy, màn hình, số nhân, GPU, phiên bản HĐH), kiểm identity khớp mẫu | Bước C, M2-7 |
| `backend/profilehub/runtime/` | Runner trong container (dựa trên runner FoxProfile): grant bắt buộc (`grant.py`), close barrier, deadman từ lúc khởi động + watchdog cứng, cổng mạng (STARTED → READY) + preflight proxy bắt buộc (`preflight.py`: HTTPS ở production, egress kỳ vọng, thiếu probe thì từ chối trước khi có browser), receipt nguyên tử, áp overlay ở launch riêng có đọc lại, chẩn đoán `/ph/sandbox`; probe loopback, snapshot pack/unpack, sinh identity, ctl | Bước C / M2 |
| `backend/profilehub/vendor/foxprofile/` | Code FoxProfile tái sử dụng (MIT), xem `UPSTREAM.md` | Bước A/C |
| `backend/tests/` | `test_api_m1.py`, `test_vault.py`, `test_engines.py`, `test_coordinator.py` (S1.3 + hồi quy V4), `test_store.py`, `test_agent.py`, `test_runtime_grant.py`, `test_snapshot.py`, `test_preflight.py`, `test_migration_upgrade.py` (nâng DB thật từ schema cũ, V6-01) + test FoxProfile vendored | |
| `runtime/` | Dockerfile hai target, `engines.lock`, `requirements-runtime.txt` (hash), `seccomp/` (profile mặc định Docker ghim + profile cho sandbox browser), `source_digest.py` (nhãn `ph.source_sha256` trên image) | Bước C |
| `spikes/s1_eng_slice/` | Harness chuỗi dọc theo engine + proxy/site test + renderer báo cáo | Bước C |
| `spikes/s1_6_fencing/`, `spikes/s1_3e_lifecycle/`, `spikes/s1_3_session/` | Fencing với container + tiến trình agent thật (16 kịch bản); vòng đời phiên đầu-cuối từng engine (S1.3E); kết quả pytest | S1.3/S1.3E/S1.6 |
| `web/` | Dashboard React + TypeScript, UI v2 (13.300 dòng, bố cục tham khảo Multilogin, không dùng thương hiệu/asset của họ): sidebar chế độ xem nhanh + thư mục + nền tảng + engine có đếm; dải thống kê; chip lọc; lưu chế độ xem; bảng có Mở/kebab/chuột phải; bảng nhanh sửa tại chỗ; thanh hàng loạt (`/profiles/bulk`, kết quả từng dòng); form tạo một trang gợi ý vị trí theo quốc gia proxy; dán nhiều proxy có xem trước; bảng lệnh ⌘K; phím tắt; sáng/tối. Ảnh: `docs/screenshots/2026-10-10-ui-v2/` (v1: `2026-10-10-m1-ui/`) | Bước B |
| `web/src/features/runtime/` | M2-6: `RuntimeProvider` (mở/đóng, toast theo trạng thái thật, heartbeat), `runState` (nút nào, vì sao bị tắt), `RunControl`, `MyRuntimes` ("Profile tôi đang mở", hạn mức, slot trống), `RecoveryBlock` (admin: xác nhận máy đã tắt, chấp nhận bản đã lưu) | M2 |
| `docs/` | ADR-001…004, REUSE_MAP, ENGINE_STATUS, plan/ (đặc tả + review), evidence/ | Bước A |

## Lịch sử, không còn trên đường production

| Thư mục | Ghi chú |
| --- | --- |
| `vendor/camofox-browser/`, `patches/`, `runtime/ph-camofox/`, `spikes/s1_1_identity/` | Đường Node (camofox-browser fork) trước task v3. Đóng băng; evidence S1.1 cũ ở `docs/evidence/legacy-node-camofox/` |
| `vendor/foxprofile-upstream/` | Checkout FoxProfile ghim tại `9f5ac2e` để diff; không ship |

## Còn thiếu (chặn phần phụ thuộc, không chặn phần độc lập)

| Thiếu | Chặn | Ai cung cấp |
| --- | --- | --- |
| VPS Linux x86_64 (Ubuntu 24.04, Singapore) | S1b, qualify production cho cả hai engine, kiểm AppArmor/userns | Chủ dự án |
| 2 proxy thật (đặt vào `~/.secrets/profilehub.env`, mode 600, không gửi qua chat) | S1.2 (egress thật, probe) | Chủ dự án |
| Domain trên Cloudflare (probe Worker, Access/Tunnel) | S1.2, S1.4, M3 | Chủ dự án |
| R2 bucket + token | Snapshot thật trên R2 (DEV đang dùng SeaweedFS) | Chủ dự án |
| Review V5 (xác nhận đóng V4-01…03) | Nghiệm thu M2 (code M2 không bị chặn) | Reviewer |

## Lệnh

```bash
# Backend: test (cần Postgres dev: docker ph-pg-dev; URL trong .dev/profilehub.env)
cd backend && PYTHONPATH=. .venv/bin/python -m pytest -q
# API dev ở http://127.0.0.1:8080
./scripts/dev-api.sh
# Image runtime
./runtime/build.sh camoufox linux/arm64     # hoặc linux/amd64
./runtime/build.sh fpchromium linux/amd64
# Chuỗi dọc S1-ENG cho cả hai engine
PYTHONPATH=backend backend/.venv/bin/python spikes/s1_eng_slice/slice.py && python3 spikes/s1_eng_slice/render_report.py
```

Venv nằm trong `~/Documents` (macOS có thể gắn cờ hidden cho file `.pth`), nên lệnh dùng `PYTHONPATH=backend` để không phụ thuộc editable install.
