# AGENTS.md — luật cho AI agent làm tiếp ProfileHub

Đọc file này trước, rồi đọc `docs/HANDOFF.md`. Hai file này thắng mọi suy đoán.

Chủ dự án là Sabo (người Việt; xưng "anh", agent xưng "em"):
- Muốn agent tự quyết và làm tới nơi.
- Báo cáo ngắn, bằng tiếng Việt.
- Danh sách việc cần anh làm thì giữ ngắn.

## Đọc theo thứ tự

1. `docs/HANDOFF_2026-11-20.md` (mới nhất): trạng thái, đã làm/chưa làm, cách chạy, bẫy đã gặp.
   `docs/HANDOFF.md` là bản cũ hơn, giữ để tra lịch sử.
2. `docs/adr/ADR-006-desktop-mode.md` và `docs/plan/DESKTOP_PLAN.md`: kiến trúc hiện hành.
3. `docs/CODE_MAP.md`: file nào làm gì.
4. ADR-003 (snapshot) và ADR-005 (kênh worker) trước khi đụng lease, fencing, snapshot hay khóa.

## Luật cứng (không ngoại lệ)

**Bí mật**
- Không bao giờ in, log, commit hay dán vào chat: mật khẩu, token, cookie, master key, khóa S3, mã TOTP.
- Bí mật DEV nằm ở `.dev/` và `spikes/**/dev-stack/secrets/` (mode 600, đã gitignore). Bí mật thật nằm ở `~/.secrets/profilehub.env`.
- Không bao giờ yêu cầu chủ dự án gửi mật khẩu, cookie hay proxy qua chat. Họ tự ghi vào file env.
- Giá trị bí mật chỉ nằm trong vault (`services/common.store_secret`). Audit chỉ ghi số lượng hoặc id, không ghi giá trị.

**An toàn runtime**
- Không tắt kiểm TLS.
- Không dùng `--no-sandbox`, container privileged, `SYS_ADMIN`, hay tắt AppArmor/seccomp.
- Telemetry tắt.
- Identity, preflight egress và restore đều fail-closed: thiếu hay sai thì từ chối mở, không đoán.
- Không tự chuyển engine này sang engine kia.
- Mỗi lần mở có quản lý phải có proxy và qua preflight; không đi thẳng ra mạng. (Ngoại lệ duy nhất:
  profile có cờ `allow_direct_egress`, xem ADR-007.)

**Nền tảng**
- Không dùng dịch vụ giải CAPTCHA.
- Không đổi tài khoản hay proxy để né khóa, hạn chế hay kiểm tra của nền tảng.
- Không làm bot giả hành vi người, tự động like, comment, xem, kết bạn hay "nuôi" tài khoản, cũng không tạo cookie hành vi giả. Đây là quyết định của dự án (ghi trong `docs/plan/M2_PLAN.md` và `docs/HANDOFF.md` §7).
- Đăng bài tự động chỉ qua API chính thức (Meta Graph API, TikTok Content Posting API). Không điều khiển trình duyệt trong profile để đăng.
- Trong lúc phát triển, không đăng gì lên trang hay tài khoản thật. Dùng trang test, sandbox, hoặc chế độ riêng tư.
- Không tạo tài khoản trên nền tảng thật.

**Quy trình**
- Chỉ commit hoặc push khi chủ dự án yêu cầu.
- Không giao diện giả thành công: nút chưa có backend thì ghi rõ "chưa làm".
- Không sao chép giao diện FoxProfile. Multilogin chỉ được dùng làm cảm hứng bố cục.
- Bất biến đã review không đổi lặng lẽ: lease, fencing token, death proof, receipt đóng sạch, staged restore, DEK theo operation. Muốn đổi thì viết ADR hoặc diff ngắn trước.

## Quy ước code

- **Backend:** Python 3.12, FastAPI, psycopg 3, Postgres.
  - Service ném `ServiceError` / `Conflict` / `NotFound` / `rbac.Forbidden`, kèm `code` tiếng Anh và message tiếng Việt cho người dùng.
  - Migration chỉ thêm mới, đánh số tiếp theo (hiện tới `0020`), không sửa migration cũ. Kèm test nâng cấp nếu đổi ý nghĩa cột cũ.
- **Web:** React, TypeScript, Vite. UI tiếng Việt, nhãn engine giữ nguyên tên. Màu và khoảng cách dùng token trong `web/src/styles`.
- **Test:** mỗi tính năng có test pytest. Đổi luồng mở/đóng thì chạy lại E2E desktop (`spikes/desktop_d2/e2e.py`, `spikes/desktop_d3/e2e.py`).
- Comment và docstring viết bằng tiếng Anh, giải thích vì sao. Tài liệu trong `docs/` viết bằng tiếng Việt.

## Lệnh hay dùng (trên Mac của chủ dự án)

```bash
# Docker Desktop phải đang chạy: Postgres ph-pg-dev (127.0.0.1:55432) và S3 SeaweedFS ph-s3-dev (127.0.0.1:58333)
python3 scripts/dev_setup.py                                               # máy mới: Docker, .dev/, venv, pnpm
cd profilehub/backend && PYTHONPATH=. .venv/bin/python -m pytest -q          # 710 test
cd profilehub/web && pnpm tsc --noEmit -p . && pnpm build
cd profilehub && FPC_MAC_APP="$PWD/.dev/engines/fpc-148-macos/Chromium.app" PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d3/e2e.py
cd profilehub && PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d2/dev_stack.py   # API :18080, worker :18081
cd profilehub/web && pnpm dev --mode m2 --port 5174                                           # UI
```
