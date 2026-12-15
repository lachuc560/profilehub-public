# ARCHITECTURE.md — Kiến trúc hệ thống ProfileHub

Tài liệu mô tả kiến trúc thực tế của hệ thống **ProfileHub** tại thời điểm kiểm toán (`2026-12-03`), dựa trên việc đọc trực tiếp toàn bộ source code `backend/`, `web/`, `runtime/`, `installer/`, `scripts/` và `backend/profilehub/migrations/0001..0020`.

---

## 1. Tổng quan kiến trúc & Sơ đồ thành phần

ProfileHub được thiết kế theo mô hình **Control Plane (Modular Monolith) + Distributed Execution Workers**:
- **Control Plane (`profilehub.api.app`)**: FastAPI phục vụ giao diện web SPA (`web/dist`) và REST API `/api/v1/*` cho nhân sự (Admin / Staff), quản lý PostgreSQL và Object Store (S3/SeaweedFS/R2 hoặc `LocalObjectStore`).
- **Worker Plane (`profilehub.api.worker_app`)**: FastAPI tách riêng trên listener nội bộ `/worker/v1/*`, chạy kèm luồng nền `ph-scheduler` (tick mỗi 2 giây trong `coordinator/placement.py`) để cấp phát profile, giám sát lease/fencing, và đóng phiên nhàn rỗi.
- **Desktop Agent (`profilehub.agent.worker` + `NativeRuntimeBackend`)** *(kiến trúc chính theo `ADR-006`)*: Chạy trực tiếp trên máy Windows/macOS của nhân sự để mở cửa sổ trình duyệt thật (`fingerprint-chromium` hoặc `shardx_chromium`), giữ font/màn hình/GPU đồng nhất với hệ điều hành máy chạy.
- **Server Worker (`profilehub.agent.worker` + `DockerRuntimeBackend`)**: Chạy trên host Linux (Ubuntu 24.04) với container tách biệt cho từng profile (`ph-vol-<runtime_id>`, non-root uid `10001`, `--cap-drop=ALL`, custom seccomp `browser-userns.json`).

```mermaid
flowchart TD
    User["Nhân sự / Admin (Trình duyệt)"] -->|"HTTPS + Cookie ph_session + X-CSRF-Token"| WebUI["Web Dashboard (React 19 + Vite SPA)"]
    WebUI -->|"HTTP REST /api/v1/*"| OpAPI["Operator API (FastAPI: api/app.py)"]
    OpAPI -->|"psycopg3 pool (max 10)"| PG[("PostgreSQL 16 (20 migrations)")]
    OpAPI -->|"AES-256-GCM Envelope"| Vault["Secret Vault (table: secret)"]
    OpAPI -->|"S3 Presign / ObjectStore"| S3[("S3 / SeaweedFS / R2")]

    WorkerAPI["Worker API (FastAPI: api/worker_app.py)"] -->|"psycopg3 pool + ph-scheduler (2s)"| PG
    WorkerAPI -->|"Presigned HEAD/PUT/GET"| S3

    DesktopAgent["Desktop Agent (agent/worker.py + NativeRuntimeBackend)"] -->|"Bearer Token + HTTP Long-Poll /worker/v1/poll"| WorkerAPI
    DesktopAgent -->|"Direct Presigned Upload/Download"| S3
    DesktopAgent -->|"Spawn + stdin JSON + loopback /ph/*"| Runner["Browser Runner (runtime/runner.py)"]
    Runner -->|"Playwright CDP Pipe + WebRTC Prefs"| Browser["Chromium (fingerprint-chromium / ShardX)"]
    Browser -->|"HTTP Proxy (127.0.0.1:ephemeral)"| Bridge["ProxyBridge (127.0.0.1)"]
    Bridge -->|"HTTP / HTTPS / SOCKS5 + Auth"| Upstream["Upstream Proxy"]

    ServerAgent["Linux Docker Agent (RuntimeBackend)"] -->|"HTTP Long-Poll /worker/v1/poll"| WorkerAPI
    ServerAgent -->|"docker create/start (non-root, seccomp)"| Container["Container + Xvfb + Runner"]
```

---

## 2. Vòng đời Profile & Luồng dữ liệu Mở / Checkpoint / Đóng

```mermaid
sequenceDiagram
    participant UI as Web UI
    participant API as Operator API
    participant DB as PostgreSQL
    participant Sch as Scheduler (2s tick)
    participant Ag as Desktop/Docker Agent
    participant Run as runtime/runner.py
    participant S3 as Object Store (S3)

    UI->>API: POST /api/v1/profiles/{id}/open
    API->>DB: placement.request_open() -> runtime + profile_lease(starting) + worker_command(start)
    Ag->>API: POST /worker/v1/poll (long-poll <= 20s)
    API-->>Ag: command: start (runtime_id, fencing_token)
    Ag->>API: POST /worker/v1/runtimes/{id}/launch
    API-->>Ag: material (identity, proxy, restore plan, presigned GET)
    Ag->>S3: GET full snapshot + overlay (.enc)
    Ag->>Ag: verify SHA-256 + decrypt AES-256-GCM + staged_restore()
    Ag->>Run: spawn runner + JSON spec qua stdin (127.0.0.1 control API)
    Run->>Run: apply_overlay (pre-network, service_workers=block, verify)
    Run-->>Ag: PH:STARTED -> POST /ph/network
    Run->>Run: _preflight() qua ProxyBridge (retry 1x neu probe_error)
    Run-->>Ag: PH:READY (egress_ip)
    Ag->>API: POST /worker/v1/runtimes/{id}/activate
    API->>DB: lease -> active, runtime -> running (data_state=dirty)

    loop Moi 10s (Renew) & Moi 300s (Checkpoint)
        Ag->>API: POST /worker/v1/runtimes/{id}/renew
        Ag->>Run: POST /ph/grant (cap nhat deadline dong ho boot)
        Ag->>Run: POST /ph/overlay (checkpoint) -> PUT S3 -> commit
    end

    UI->>API: POST /api/v1/profiles/{id}/close
    API->>DB: worker_command(stop)
    Ag->>Run: POST /ph/close (save tabs, portable cookies, wait exit, clean receipt)
    Ag->>Ag: snapshot.pack() + quarantine + PUT S3 + read-back verify
    Ag->>API: POST /worker/v1/operations/{op}/commit + stop-proof
    API->>DB: lifecycle_state -> ready, head_session_rev + 1
```

---

## 3. Kiến trúc Cơ sở dữ liệu (`migrations/0001..0020`)

PostgreSQL 16 là nguồn chân lý duy nhất (không dùng ORM, không dùng Redis; hàng đợi chạy trên `FOR UPDATE SKIP LOCKED`).

```mermaid
erDiagram
    WORKSPACE ||--o{ OPERATOR : has
    WORKSPACE ||--o{ BROWSER_PROFILE : owns
    WORKSPACE ||--o{ PROXY : owns
    WORKSPACE ||--o{ SECRET : encrypts
    PROFILE_GROUP ||--o{ BROWSER_PROFILE : groups
    PROXY ||--o| BROWSER_PROFILE : "1-1 partial unique"
    PROXY ||--o{ PROXY_CHECK : probed_by
    BROWSER_PROFILE ||--o{ IDENTITY_VERSION : has
    BROWSER_PROFILE ||--o{ RUNTIME : runs
    BROWSER_PROFILE ||--o| PROFILE_LEASE : locked_by
    BROWSER_PROFILE ||--o{ CHECKPOINT_OPERATION : snapshots
    CHECKPOINT_OPERATION ||--|| SESSION_SNAPSHOT : produces
    SESSION_SNAPSHOT ||--o| SESSION_REVISION : commits
    WORKER ||--o{ RUNTIME : executes
    WORKER ||--o{ WORKER_COMMAND : polls
    BROWSER_PROFILE ||--o{ ACCOUNT_REF : binds
    ACCOUNT_REF ||--o| ACCOUNT_CREDENTIAL : stores
```

### Bất biến dữ liệu được bảo vệ ở tầng DB (Triggers & Partial Indexes)
- **Immutable triggers**:
  - `browser_profile_engine_fixed`: cấm đổi `engine` sau khi tạo (`0001_m1_core.sql:193`).
  - `identity_version_immutable`: khóa sửa `payload/checksum/engine/version` (`0001:243` — *lỗ hổng*: chưa khóa `canonical`, `identity_hash`, `target_os`, `locale`, `timezone` và chưa chặn `DELETE`).
  - `audit_event_no_update` & `audit_event_no_truncate`: khóa sửa/xóa/truncate nhật ký (`0001:273`).
  - `account_ref_no_rotation`: cấm tái sử dụng/xoay handle cũ trên cùng `(profile_id, platform)` (`0002:23`).
  - `checkpoint_operation_guard` & `session_snapshot_guard`: chặn `UPDATE` khi bản ghi không còn `pending`/`uploading` (`0004:31,52`).
  - `operation_artifact_immutable`: chặn mọi `UPDATE`/`DELETE` trên `operation_artifact` (`0007:45`).
- **Khoảng trống ràng buộc & Index (Scale Risk)**:
  - Thiếu `CHECK (NOT (allow_direct_egress AND proxy_id IS NOT NULL))` trên `browser_profile` (`0017`).
  - Thiếu `CHECK` cho `roaming` (`0018`) và `allow_host_drift` (`0020`).
  - Thiếu index nóng cho tải lớn (nghìn profile): `runtime(profile_id, data_state)`, `runtime(worker_id) WHERE stop_confirmed_at IS NULL`, `runtime(requested_by) WHERE stop_confirmed_at IS NULL`, `checkpoint_operation(profile_id, state)`, `session_snapshot(object_key)`, `profile_lease(expires_at)`, `worker_command((payload->>'profile_id')) WHERE kind = 'identity'`, `audit_event(workspace_id, action text_pattern_ops, at DESC)`.

---

## 4. Kiến trúc Giao tiếp (Local API, WebSocket, SignalR)

| Kênh giao tiếp | Công nghệ hiện tại | Ghi chú |
|---|---|---|
| Frontend ↔ Operator API | HTTP REST (`/api/v1/*`) + React Query polling (5s cho `/runtimes/mine`, `/profiles`) | Không có WebSocket, SSE, hoặc SignalR |
| Agent ↔ Worker API | HTTP Long-Poll `POST /worker/v1/poll` (tối đa 20s, DB poll 0.5s/lần) | Không có `LISTEN/NOTIFY` hay gRPC/WS — gây ~50 write TPS ở 25 worker nhàn rỗi |
| Agent ↔ Browser Runner | Private loopback HTTP (`http://127.0.0.1:<port>/ph/*`, header `X-PH-Token`) + stdout `PH:*` | Không mở CDP port công khai (`--remote-debugging-pipe`); `--page-control` cấm ngoài `dev` |
| Local Automation API | **Chưa có** | Không có API cho tool ngoài gắn vào mở/điều khiển tab qua CDP |

---

## 5. Kiến trúc Đóng gói, Sao lưu & Phục hồi

- **Desktop packaging (`desktop.py`, `local_mode.py`, `installer/ProfileHub.iss`, `scripts/build_app_*.py`)**:
  - Chế độ `--local` chỉ khởi chạy `api.app` (Operator API) + PostgreSQL nhúng + `LocalObjectStore`. **Chưa nhúng** `worker_app`, scheduler, `agent.worker`, `LocalObjectStore.presign()`, hay các wheel `playwright`, `aiohttp`, `httpx` trong `windows-wheels.lock` → bản cài đặt độc lập chưa tự mở được trình duyệt.
- **Backup / Recovery / GC**:
  - Có staged restore, SHA-256 read-back verification và quarantine cục bộ (`coordinator/store.py`).
  - **Chưa có**: cơ chế đọc/khôi phục `state_dir/kept-volumes/` sau crash, script backup DB + `master.key` + S3/R2, cơ chế GC dọn snapshot mồ côi (`status = 'orphan'`), và xoay khóa chủ (`KEY_VERSION = 1` đang hardcode).
