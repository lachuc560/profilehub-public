# Chế độ desktop: kế hoạch và trạng thái

Quyết định: [ADR-006](../adr/ADR-006-desktop-mode.md), chốt 11/10/2026.

**Mô hình:**
- Trình duyệt chạy trên máy Mac/Windows của nhân sự.
- Mỗi profile có một máy nhà.
- Cookie và dữ liệu được mã hóa, đẩy lên VPS mỗi lần đóng (và theo checkpoint định kỳ), rồi tải lại mỗi lần mở.

| Mốc | Nội dung | Trạng thái |
| --- | --- | --- |
| D1 | Đo nhân macOS 148 chạy trực tiếp (`spikes/desktop_d1/mac_native.py`) | **Xong 11/10**. arm64, 19/19 giá trị giữ nguyên khi mở lại, tên GPU theo seed; persona Windows trên Mac lộ font, thanh cuộn và Retina; chuyển thư mục và nạp storage_state đều còn đăng nhập |
| D2 | Agent desktop, máy nhà, giao diện "Chạy trên" | **Xong DEV 11/10**. Chi tiết dưới bảng |
| D3 | Chuyển máy (admin), xuất/nhập cookie, dấu phần cứng, đo trên Windows thật | **Xong DEV 11/10** (trừ dấu phần cứng và phần đo Windows). Chi tiết dưới bảng |
| D4 | Gói cài Mac (.app) và Windows: agent, nhân trình duyệt kèm kiểm sha256, ghép máy bằng mã từ giao diện, tự chạy khi mở máy | Chưa làm |
| D5 | VPS nhỏ: API, Postgres, kho object, Cloudflare Tunnel, probe HTTPS | Chưa làm. Cần VPS từ anh Sabo |

**Chi tiết D2:**
- **Mã nguồn:**
  - migration 0014;
  - `agent/native_backend.py`;
  - runner `host=desktop`;
  - placement theo máy nhà;
  - identity sinh trên máy nhà;
  - `GET /machines`;
  - form "Chạy trên".
- **Kiểm thử:**
  - E2E `spikes/desktop_d2/e2e.py` đạt 17/17;
  - `tests/test_desktop.py` có 10 test;
  - toàn bộ backend: 560 đạt;
  - đã bấm thử trọn vòng trên giao diện.

**Chi tiết D3:**
- **Mã nguồn:**
  - migration 0015 `cookie_import` (giá trị nằm trong vault);
  - `services/cookies.py`;
  - `runtime/portable.py`;
  - API `/cookies/export`, `/cookies/import`, `/cookies/imports`, `/transfer`;
  - UI: "Chuyển máy" và mục Cookie.
- **Kiểm thử:**
  - E2E `spikes/desktop_d3/e2e.py` đạt 18/18, hai lần liên tiếp;
  - `tests/test_cookies.py` có 14 test;
  - toàn bộ backend: 574 đạt;
  - bấm thử trên giao diện: nhập → mở → áp dụng → đóng → xuất.

**Cách dữ liệu đi theo profile khi chuyển máy:**
- Mỗi lần đóng sạch, runner ghi `ph-cookies.json`: cookie đã giải mã, kèm id máy ghi. File nằm trong thư mục profile, nên được snapshot mã hóa cùng.
- Máy mới restore bản full; agent thấy id máy ghi khác với mình, nên runner:
  - xóa kho cookie của máy cũ và khóa `os_crypt` trong Local State (Windows DPAPI gắn với máy cũ);
  - nạp cookie từ bản đã lưu, trước khi mở mạng.
- localStorage và IndexedDB không mã hóa nên đi nguyên theo thư mục.
- Không nạp được bản đã lưu thì từ chối mở. Mở trong tình trạng mất đăng nhập rồi đóng lại sẽ ghi đè phiên tốt.

**Hai thay đổi cần reviewer biết:**
- **Agent thả grant của runner sau khi runner trả lời CLOSED, không thả trước khi đóng như trước** (`agent/worker.py`).
  - Lý do: Chromium trên Mac mất 2–11 giây để tắt (có lúc vượt 20 giây khi đi qua proxy). Nếu grant hết hạn giữa chừng, deadman giết runner và phiên bị coi là đóng không sạch.
  - Lease phía coordinator vẫn là hàng rào cuối, như cũ.
- **Chủ của máy nhà được xem và mở profile trên máy mình** (`services/rbac.py`), như người phụ trách. Quyền xem mật khẩu, xuất phiên và sửa cấu hình vẫn phải được cấp riêng.

## Chưa có / giới hạn đã biết

- **Windows chưa chạy thử.** Code đã tính tới, nhưng chưa đo:
  - DPAPI: dữ liệu phải đi qua overlay;
  - `kernel_boot_id` trên Windows hiện trả `no-boot-id`, nên agent từ chối chạy;
  - đồng hồ khi máy ngủ;
  - Job Object để tắt cả cây tiến trình;
  - phiên bản nằm ở thư mục cạnh `chrome.exe`.
- **Nhân viên (staff) chưa tự tạo profile được.** Tạo profile vẫn chỉ dành cho admin như trước; admin chọn máy của nhân viên.
- **Proxy thật cần probe HTTPS**, scope `production`. DEV chỉ có proxy test, IP thoát là IP của chính máy Mac.
- **Khi agent dừng lúc profile đang mở,** lần khởi động sau agent dọn tiến trình và profile đi đường khôi phục. Chưa có thao tác "đóng tất cả trước khi tắt app".
- **Dấu phần cứng** (cảnh báo màn hình/font khác khi chuyển máy) chưa làm. Hộp thoại chuyển máy mới chỉ nhắc bằng chữ.
- **Mật khẩu lưu trong trình duyệt** ("Login Data") mã hóa theo máy, nên không đi theo khi chuyển máy. Mật khẩu tài khoản nằm trong vault của ProfileHub, không phụ thuộc phần này.
- **Image runtime Docker (đường server) cần build lại** trước khi chạy E2E server. Lý do: runner và `grant.py` đã đổi, nên nhãn digest không còn khớp.
