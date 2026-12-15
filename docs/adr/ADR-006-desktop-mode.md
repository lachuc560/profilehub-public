# ADR-006: Chế độ desktop — trình duyệt chạy trên máy nhân sự (macOS, Windows)

Trạng thái: **Đã chốt, đang làm** (11/10/2026).

Lịch sử cùng ngày:
- Chốt desktop.
- Tạm dừng, vì tài khoản dùng chung cần cùng một thiết bị.
- Sabo chốt lại: "tạo trên máy nhân viên... nuôi cố định... lúc nào cần thì xuất cookies rồi chuyển qua bên khác... cookies dữ liệu phải lưu lên cloud để load lại mỗi lần mở lại".

Hệ quả:
- **Mỗi profile có một máy nhà** (`home_worker_id`).
- Profile chuyển máy chỉ qua thao tác "Chuyển máy", hoặc xuất/nhập cookie.

## Bối cảnh

- Ngày 11/10/2026 Sabo chốt: "làm app chạy trên Mac/Windows", "dùng VPS để lưu trữ".
- Task v3 §59 ghi "Worker Linux x86_64 chạy container theo profile; nhân sự mở remote viewer". Quyết định này **thay** giả định đó cho tài khoản vận hành. Đường worker Linux vẫn giữ trong code (Camoufox cho scraping về sau).
- Đo ngày 11/10 (`spikes/desktop_d1/mac_native.py`, `out/report.json`): fingerprint-chromium 148.0.7778.215 có bản macOS arm64 (dmg sha256 `b72f091e…`) và Windows x64.
  - **Chạy trên Mac M2 Pro, theo profile (seed):**
    - Đổi theo profile: canvas, emoji, WebGL pixel, **tên GPU WebGL** (ví dụ "Apple M2" / "Apple M4"), âm thanh, deviceMemory, CPU, UA-CH.
    - Mở lại: 19/19 giá trị giữ nguyên.
  - **Theo máy:** màn hình và DPR, font cài trên máy, giọng đọc, thanh cuộn.
  - **Persona Windows trên Mac lộ macOS:** font Helvetica Neue / Menlo / Lucida Grande, thanh cuộn 0 px, màn hình Retina.
  - **Chuyển profile:**
    - Chép nguyên thư mục (Mac: `--use-mock-keychain` của Playwright và `--password-store=basic`): còn đăng nhập.
    - Nạp `storage_state` đã xuất vào thư mục mới: còn đăng nhập.
- Windows mã hóa cookie trên đĩa bằng DPAPI, gắn với tài khoản và máy. Thư mục profile chép sang máy Windows khác sẽ không đọc được cookie: phải đi đường overlay (cookie, localStorage, IndexedDB đã giải mã, sau đó mã hóa bằng khóa ProfileHub). **Chưa đo trên Windows.**

## Quyết định

1. **Control plane trên một VPS nhỏ:** FastAPI, Postgres, object store. Ra ngoài qua Cloudflare Tunnel (HTTPS), không mở cổng. Không cần VPS mạnh, vì trình duyệt không chạy trên đó.
2. **Mỗi máy nhân sự chạy "ProfileHub Agent"**, chính là worker daemon hiện có (ADR-005), với backend mới `NativeRuntimeBackend`:
   - Runner (`runtime/runner.py`) chạy thành tiến trình con trên máy, cùng spec qua stdin, cùng control API (chỉ nghe 127.0.0.1, port ngẫu nhiên, token), cùng barrier đóng, overlay và pack.
   - Cửa sổ trình duyệt thật, có giao diện; không Xvfb, workarea, cpuset hay seccomp Docker.
   - Sandbox của hệ điều hành giữ nguyên. **Không bao giờ dùng `--no-sandbox`.**
   - Tiến trình được theo dõi bằng PID và thời điểm khởi tạo. Proof "không còn chạy" = hệ điều hành xác nhận PID đó không còn, hoặc là một tiến trình khác. Không trả lời rõ thì UNKNOWN, như `DockerOps`.
3. **Máy desktop thuộc về một người; profile thuộc về một máy.**
   - Profile desktop được tạo trên máy của người tạo và ghi `browser_profile.home_worker_id`. Persona lấy hệ điều hành của máy đó.
   - Chỉ máy nhà mở được profile.
   - "Chuyển máy" do admin làm, có audit, đổi `home_worker_id`. Lần mở đầu tiên trên máy mới restore cookie và dữ liệu web từ overlay.
   - Xuất/nhập cookie (định dạng JSON) dành cho người có quyền, có audit.
   - `worker.host_os` là `windows` hoặc `macos`; `worker.owner_user_id` là người đã ghép máy.
   - Profile ở chế độ `desktop` chỉ được đặt lên máy của **chính người bấm Mở**, và máy đó phải cùng hệ điều hành với persona.
   - Persona khác hệ điều hành với máy: từ chối (UNSUPPORTED), không chỉ cảnh báo như bảng của FoxProfile.
4. **Chế độ chạy là thuộc tính của profile:** `browser_profile.runtime_mode` là `server` hoặc `desktop`, cố định sau khi tạo. Không tự chuyển giữa hai chế độ, vì màn hình và font sẽ đổi.
5. **Dữ liệu phiên đi theo profile, không theo máy:**
   - Snapshot vẫn là thư mục profile cộng overlay (ADR-003 v2).
   - Restore trên máy khác với máy đã ghi thì không dùng kho cookie trên đĩa của máy cũ; cookie và web storage lấy từ overlay. Phần này hoàn tất ở D3, sau khi đo trên Windows.
   - Thư mục trên máy bị xóa sau khi bản full cuối đã commit. Không đóng sạch thì giữ lại để khôi phục, như kept-volumes.
6. **Đi ra mạng:**
   - Không có tường lửa container, nên dựa vào `--proxy-server` qua cầu nối proxy, chính sách WebRTC `disable_non_proxied_udp`, và preflight bắt buộc trước READY.
   - Lúc khởi động, agent đo IP đi thẳng của máy và đưa vào `egress_ip_not_in`. Profile chỉ READY khi IP thoát khớp proxy và khác IP của máy.
7. **Dấu phần cứng (D3):**
   - Agent ghi màn hình, DPR, bản hệ điều hành và hash danh sách font của máy, theo từng lần mở.
   - Mở trên máy khác dấu thì báo phần khác nhau; admin chọn cảnh báo hoặc chặn.
   - Hiển thị cho admin, không ẩn.

## Đánh đổi (đã nói với người dùng 11/10/2026)

- Khi profile đang mở, cookie đã giải mã nằm trên máy nhân sự. Người rành kỹ thuật có thể sao chép; chế độ server chặn được việc này, desktop thì không.
  - Giảm rủi ro: DEK theo operation; token agent theo máy, thu hồi được; xóa thư mục sau khi đóng; audit mỗi lần mở.
- Màn hình và font theo máy. Profile nên gắn với một máy, hoặc các máy cùng cấu hình.
- Bản macOS của nhân chỉ có arm64: Mac chip Intel không chạy được.

## Hệ quả

- M3 remote view không cần cho chế độ desktop.
- Gate S1b (sandbox x86 native, VPS mạnh) chỉ còn áp dụng cho đường server.
- Gate desktop:
  - D2: E2E mở / đóng / mở lại trên Mac.
  - D3: chuyển máy, có Windows.
  - D4: gói cài.
  - D5: VPS.
