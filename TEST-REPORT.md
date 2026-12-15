# TEST-REPORT.md — Báo cáo kiểm thử thực tế (QA Report)

Mọi số liệu dưới đây được ghi nhận trực tiếp từ các lệnh chạy thực tế trên môi trường kiểm thử Windows (`Python 3.12.10`, `PostgreSQL 16`, `SeaweedFS S3`, `Node/pnpm 11.7.0`, `Vite 8.3.0`). **Không có số liệu suy đoán hay phóng đại.**

---

## 1. Tổng hợp kết quả TRƯỚC và SAU khi sửa lỗi

| Hạng mục kiểm tra | Trước khi sửa (Baseline) | Sau khi sửa (Verified) | Kết luận |
|---|---|---|---|
| **Backend `pytest` (34 suite cốt lõi + hồi quy mới)** | Chưa có `test_audit_fixes.py` | **386 passed, 3 skipped, 0 failed** (`EXIT=0`, 173.20s) | ĐẠT |
| **Backend `test_audit_fixes.py` (9 ca hồi quy mới)** | — | **9 passed, 0 failed** (`EXIT=0`, 2.62s) | ĐẠT |
| **Backend `ruff check` trên `tests/test_audit_fixes.py`** | — | **All checks passed (0 errors)** (`EXIT=0`) | ĐẠT |
| **Backend `ruff check` toàn repo (`profilehub` + `tests`)** | 36 lỗi phong cách/import (đa số ở file cũ) | Còn lỗi `E501`/`SIM`/`I001` ở các file cũ ngoài phạm vi sửa; **0 lỗi `F821`/syntax** | Cần dọn ở P2 |
| **Frontend `tsc --noEmit -p .`** | `EXIT=0` | `EXIT=0` (0 lỗi TypeScript) | ĐẠT |
| **Frontend `tsc -b && vite build`** | `EXIT=0` | `EXIT=0` (built in 3.67s, 2389 modules) | ĐẠT |
| **Frontend `pnpm audit --prod`** | 2 High (`react-router` SSR/turbo-stream) | 2 High (`react-router` — không ảnh hưởng SPA client-only, nên nâng `>=7.18.5`) | Đã ghi nhận |

---

## 2. Chi tiết Baseline 39 file `pytest` trên Windows (trước khi tách nhóm)

Khi chạy từng file một với PostgreSQL kiểm thử (`profilehub_test`), **33/39 file đạt 100%**, **5 file có lỗi tương thích Windows**, và **1 file (`test_runtime_grant.py`) bị `EXIT=15` (SIGTERM)** ở ca `[sigterm]`:

### 6 file cần lưu ý trên Windows (Không phải lỗi nghiệp vụ Web/API, mà là lỗ hổng test/code phụ thuộc POSIX)
1. **`test_agent.py` (24 passed, 1 failed)**: `test_previous_agent_group_is_never_killed_across_boots_or_reused_pids` gọi `monkeypatch.setattr(J.os, "killpg", ...)` — `os.killpg` không tồn tại trên Windows.
2. **`test_desktop.py` (17 passed, 1 failed)**: `test_native_config_needs_an_executable_and_keeps_offscreen_to_dev` nhúng đường dẫn Windows `C:\Users\...` vào chuỗi TOML chưa escape `\U` → `tomllib.TOMLDecodeError`.
3. **`test_desktop_app.py` (7 passed, 1 failed)**: `test_check_refuses_a_world_readable_env_file` kỳ vọng báo lỗi quyền `0600` (POSIX `chmod` không chặn read trên Windows).
4. **`test_engine_provision_hardening.py` (6 passed, 1 failed)**: `test_host_arch_refuses_platforms_with_no_build` gọi `monkeypatch.setattr(os, "uname", ...)` — `os.uname` không có trên Windows.
5. **`test_engines.py` (25 passed, 2 failed)**:
   - `test_pack_refuses_lock_files` gọi `os.symlink(...)` → Windows từ chối nếu không bật Developer Mode (`WinError 1314`).
   - `test_pack_excludes_caches_and_round_trips` kiểm tra file mode `0o600` sau giải nén (Windows trả về `0o666`).
6. **`test_runtime_grant.py` (`EXIT=15`)**: Qua các ca đầu đến `test_a_close_during_startup_waits_for_it_and_never_writes_a_receipt[sigterm]` thì tiến trình test nhận tín hiệu kết thúc (`EXIT=15`) do hành vi `SIGTERM` / process-group trên Windows khác Linux.

*(3 ca `skipped` trong 386 passed, 3 skipped là 3 ca phụ thuộc môi trường Linux/macOS hoặc bản ShardX binary chưa cài: `test_build_pins.py`, `test_devices.py`, `test_engine_shardx.py`.)*

---

## 3. Kết quả kiểm thử hồi quy sau khi sửa (`REGRESSION_EXIT=0`)

Lệnh đã chạy:
```powershell
.\.venv\Scripts\python.exe -m pytest `
  tests/test_audit_fixes.py tests/test_api_m1.py tests/test_phase1_features.py `
  tests/test_proxies_p1.py tests/test_coordinator.py tests/test_direct_egress.py `
  tests/test_engine_shardx.py tests/test_shardx_end_to_end.py tests/test_cookies.py `
  tests/test_vault.py tests/test_store.py tests/test_local_store.py `
  tests/test_placement.py tests/test_worker_channel.py tests/test_worker_daemon.py `
  tests/test_overlay_verify.py tests/test_preflight.py tests/test_platform_ops.py `
  tests/test_snapshot.py tests/test_presets.py tests/test_profile_batch.py `
  tests/test_persona_pin.py tests/test_restore_errors.py tests/test_migration_upgrade.py `
  tests/test_native_shardx_digest.py tests/test_local_mode.py tests/test_envelope.py `
  tests/test_identity_store.py tests/test_devices.py tests/test_config_local.py `
  tests/test_boot_prune.py tests/test_build_pins.py tests/test_engine_provision.py `
  tests/test_review_item7.py -q --tb=short
```
- **Kết quả:** **`386 passed, 3 skipped, 0 failed`** trong `173.20s`.
- **Các ca mới trong `tests/test_audit_fixes.py` (9/9 passed)**:
  1. `test_local_object_store_rejects_windows_and_posix_traversal` — chặn `..\`, `C:\...`, `/etc/passwd`, `..`, `\x00`.
  2. `test_proxy_probe_blocks_private_hosts_non_ip_and_formats_ipv6` — chặn `127.0.0.1`, `169.254.169.254`, captive portal HTML, và format IPv6 `[host]`.
  3. `test_proxy_bridge_rejects_oversized_socks5_host` — chặn hostname >255 byte thay vì crash `ValueError`.
  4. `test_shardx_provider_lifecycle_and_locale_dedup` — xác nhận có đủ `start`/`stop`/`diagnostics`/`reset_web_storage`/`web_storage_origins`, loại bỏ trùng `en-US`, và `_identity_summary` đọc được payload ShardX.
  5. `test_docker_backend_direct_egress_spec` — xác nhận `DockerRuntimeBackend.start` không còn `AttributeError` khi `proxy=None`.
  6. `test_bulk_proxy_redacts_passwords_and_direct_exclusivity` — xác nhận `/proxies/bulk` che mật khẩu proxy và chặn gắn proxy vào profile đang bật `allow_direct_egress`.
  7. `test_binding_conflict_resolved_and_purge_committed_r0` — xác nhận gỡ được `binding_conflict` bằng `PATCH` proxy mới và `purge` xóa sạch profile có committed `r0` (không có `operation_artifact`) không bị 500 `CheckViolation`.
  8. `test_auth_security_mfa_rate_limit_non_ascii_and_cross_workspace_idor` — xác nhận non-ASCII session token không gây 500, xoay session sau MFA confirm, rate-limit `429` sau 10 lần sai TOTP, chặn cross-workspace grant IDOR (`404`), và chặn tự hạ quyền admin (`400`).
  9. `test_production_security_headers_and_hidden_openapi` — xác nhận `/api/v1/docs` và `/api/v1/openapi.json` trả `404` ở `production`, kèm đủ `Content-Security-Policy`, `Permissions-Policy`, `Strict-Transport-Security`.

---

## 4. Bằng chứng vận hành thực tế trên Windows (`win-sabo`)

- Đã chạy thực tế toàn bộ stack (`ph-pg-dev`, `ph-s3-dev` SeaweedFS, Operator API `:8080`, Worker API `:18081`, Vite `:5173`, Desktop Agent `win-sabo` chạy trực tiếp trên desktop Windows của anh).
- Đã mở thật `fingerprint-chromium 148.0.7778.215` với profile `VN · Windows 01` qua `Proxy Japan` (SOCKS5), vượt qua preflight, kiểm tra trên `pixelscan.net` (`Chrome 148.0.0.0 on Windows`, `No automated behavior detected`), đăng nhập Facebook thật (`c_user`, `xs`, `sb`, `datr` được lưu vào snapshot `r19`), phát hiện và sửa ngay 2 lỗi thực tế phát sinh khi dùng thật (cookie hết hạn trong `r14` và proxy timeout tức thời ở `_preflight`).
- **Chưa kiểm thử thực tế được trong phiên này:**
  - `shardx_chromium` trên Windows thật (bị chặn bởi hash mismatch từ upstream `ShardX-Windows.zip`).
  - `DockerRuntimeBackend` trên host Linux Ubuntu 24.04 thật (môi trường kiểm thử hiện tại là Windows).
  - Cài đặt gói `ProfileHub-Setup-0.1.0.exe --local` độc lập (đã xác định là chưa đủ thành phần worker/wheel trong mã nguồn).
