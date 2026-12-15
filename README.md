# ProfileHub

Công cụ nội bộ quản lý browser profile cho 10–20 nhân sự, vài nghìn profile. Hỗ trợ **hai engine**: Camoufox và fingerprint-chromium. Mỗi profile gắn một engine cố định, một identity, một proxy. Cloud sync, phân quyền và điều khiển từ xa dùng chung một hệ thống.

Trạng thái (20/10/2026):
- **Hướng chính là chế độ desktop** (ADR-006): trình duyệt fingerprint-chromium chạy trên máy Mac/Windows của nhân sự, mỗi profile có một máy nhà. Cookie và dữ liệu được mã hóa và đồng bộ lên máy chủ (VPS nhỏ) mỗi lần đóng.
- Đã chạy ở DEV trên macOS: M1, M2, D1–D3.
- Chưa có gate production; chưa chạy thử trên Windows.

| Đọc trước | |
| --- | --- |
| `AGENTS.md` | Luật cho AI agent làm tiếp dự án (bắt buộc) |
| `docs/HANDOFF.md` | Bàn giao: trạng thái, cách chạy, việc còn lại |
| `docs/plan/DESKTOP_PLAN.md`, `docs/adr/ADR-006-desktop-mode.md` | Chế độ desktop: quyết định, mốc D1–D5 |
| `docs/CODE_MAP.md` | Repo có gì, nằm ở đâu |
| `docs/ENGINE_STATUS.md` | Engine, phiên bản ghim, kết quả đo |
| `docs/adr/`, `docs/plan/` | ADR-001…006, đặc tả, review |

## Giấy phép bên thứ ba

- Code lấy từ FoxProfile (`backend/profilehub/vendor/foxprofile/`): MIT, copyright chienbm98. Xem `LICENSE` và `UPSTREAM.md` trong thư mục đó.
- Camoufox (MPL-2.0), fingerprint-chromium (BSD-3, bản Chromium do bên thứ ba sửa) và Playwright (Apache-2.0) được tải theo phiên bản và sha256 đã ghim, không phân phối lại trong repo.
- Profile seccomp sinh từ `moby/profiles` (Apache-2.0).
