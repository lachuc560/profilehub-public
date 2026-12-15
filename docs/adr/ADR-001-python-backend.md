# ADR-001 — Backend Python (FastAPI), frontend React + TypeScript

Trạng thái: **Chấp nhận** (09/10/2026, theo task v3 `CLAUDE_CODE_PROFILEHUB_REUSE_TASK.md` §3).

## Bối cảnh

Hiện trạng repo lúc quyết định (xem `docs/CODE_MAP.md`):

- Chưa có control plane, agent hay dashboard. Code thật chỉ có:
  - bản vá nhỏ cho `jo-inc/camofox-browser`, viết bằng Node: P1 managed identity, P3 file mode;
  - image `ph-camofox`;
  - spike S1.1.
- FoxProfile `9f5ac2e` là code Python (MIT) đã có runner theo profile, tích hợp Camoufox qua `AsyncCamoufox` + persistent context, engine fingerprint-chromium (`chrome_engine/`), proxy bridge, cookie parser, probe và **357 test pass** (33 skip vì chưa tải browser). Lệnh tái chạy ở `docs/REUSE_MAP.md`.
- Task v3 yêu cầu:
  - ưu tiên giữ Python cho worker và module lấy từ FoxProfile;
  - không viết lại sang TypeScript;
  - không tạo backend đầy đủ thứ hai chỉ để giữ hai ngôn ngữ.

## Quyết định

| Thành phần | Chọn |
| --- | --- |
| Control plane | Python 3.12, FastAPI, psycopg 3 + SQL thuần, migration SQL đánh số (`backend/profilehub/migrations/`), Postgres 16. Không dùng ORM: schema và ràng buộc nằm trong SQL để review được |
| Hàng đợi việc nền (bulk, kiểm proxy) | Bảng Postgres + `FOR UPDATE SKIP LOCKED`. Không thêm Redis |
| Mật khẩu / MFA / secret | argon2-cffi (argon2id), pyotp (TOTP), `cryptography` AES-256-GCM envelope (khóa chính đọc từ file secret, không nằm trong DB) |
| Worker agent + runner trong container | Python 3.12, tái sử dụng module FoxProfile (REUSE_MAP) |
| Frontend | React 18 + TypeScript + Vite; TanStack Query + TanStack Table; Radix UI primitives cho dialog, menu, tabs (accessibility). Design tokens riêng của ProfileHub. **Không** dùng frontend, CSS, asset hay branding FoxProfile |
| Phase 2 SDK/MCP | Python; đi qua API có scope và audit (backlog) |

## Hệ quả

- Các mục Node/TS trong plan v3 được thay: Fastify, pg-boss, Kysely, node-pg-migrate, `js-sdk-v1`. Bảng §7 và cấu trúc repo trong IMPLEMENTATION_PLAN được sửa theo.
- Fork Node `vendor/camofox-browser` **đóng băng**, không còn trên đường production. Bài học P1/P3 được chuyển sang provider Python (ADR-004):
  - identity pin đầy đủ, fail-closed;
  - không fallback GeoIP;
  - file 0600 và thư mục 0700;
  - tắt telemetry.

  Bằng chứng S1.1 cũ chỉ áp dụng cho wrapper Node. S1.1 phải chạy lại cho provider Python của từng engine.
- Hai ngôn ngữ còn lại có ranh giới rõ: Python cho backend, worker và runner; TypeScript chỉ ở dashboard. Hợp đồng giữa hai bên là OpenAPI do FastAPI sinh.
- Toolchain chính thức là Python 3.12, chạy trong `uv` venv hoặc container. Không dùng Python hệ thống của máy Mac.
