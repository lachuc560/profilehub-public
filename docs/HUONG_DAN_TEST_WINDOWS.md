# HƯỚNG DẪN TEST PROFILEHUB — PHIÊN BẢN WINDOWS (x64)

> **Tóm tắt nhanh:** Gói `ProfileHub-Client-windows-x64.zip` đã cấu hình sẵn máy chủ VPS chạy độc lập 24/7 tại `https://profilehub.example.com` (phiên bản client `a5e8d5be20babc00`). Mỗi máy Windows cài xong sẽ **tự tải nhân trình duyệt và chạy trực tiếp trên chính màn hình máy đó** (không cần Tailscale trên máy người test, không mở nhầm sang máy khác). Khi bấm **Đóng**, toàn bộ cookie, `localStorage`, `IndexedDB` và tab đang mở được mã hóa, lưu tự động lên **Telegram** để chuyển máy vẫn giữ nguyên đăng nhập.

---

## 1. Kiến trúc & cách hoạt động

```text
App ProfileHub Desktop (Windows) ──API──▶ Server trung tâm VPS (API + DB + Phân quyền)
   │                                              │
   ├─ Tự tải nhân trình duyệt                     ├─ Lưu trữ phiên mã hóa (.enc) trên Telegram
   │  (%LOCALAPPDATA%\ProfileHub\engine)          │  (Saved Messages, tự giữ 3 bản gần nhất)
   │                                              │
   └─ Mở Chrome/Chromium ngay trên máy bạn ◀──────┴─ Đồng bộ cookie di động (ph-cookies.json)
```

- **Chạy tại chỗ:** Bấm **Mở** ở máy nào thì cửa sổ trình duyệt bật lên ở **đúng màn hình máy đó**.
- **An toàn phiên đăng nhập:** Khi bấm **Đóng**, runner tự xuất cookie không khóa máy (`ph-cookies.json`), mã hóa gói dữ liệu và đẩy lên Telegram; đồng thời hệ thống tự sao lưu định kỳ mỗi **5 phút** khi profile đang mở.

---

## 2. Tài khoản test & Proxy có sẵn

### 2.1. Danh sách 3 tài khoản test

> **Mật khẩu chung cho cả 3 tài khoản:** `<your-test-password>`

| Tài khoản | Email đăng nhập | Vai trò | Xác thực 2 lớp (2FA) | Mật khẩu | Phạm vi test chính |
| --- | --- | --- | --- | --- | --- |
| **test1** | `test1@profilehub.dev` | **Quản trị** (`admin`) | **Bắt buộc, chưa bật** (app tự hiện QR cài 2FA ở lần đầu) | `<your-test-password>` | Cài 2FA, kiểm tra proxy, tạo & giao profile, test đồng bộ chéo máy |
| **test2** | `test2@profilehub.dev` | **Nhân viên** (`staff`) | Chưa bật (vào thẳng) | `<your-test-password>` | Kiểm tra phân quyền nhân viên, tạo/mở/đóng profile giữ cookie, nhận profile từ `test1` |
| **test3** | `test3@profilehub.dev` | **Nhân viên** (`staff`) | Chưa bật (vào thẳng) | `<your-test-password>` | Kiểm tra cách ly dữ liệu, tạo nhiều / import cookie, đóng mở sạch |

### 2.2. Danh sách 5 proxy SOCKS5 hiện có

> **Quy tắc hệ thống:** Mỗi proxy chỉ gắn được cho **tối đa 1 profile đang hoạt động**. Nhân viên chỉ nhìn thấy các proxy đang trống hoặc proxy đang gắn vào profile của mình. Vui lòng dùng đúng proxy được phân công dưới đây để 3 người không tranh nhau.

| Tên hiển thị trong app | Giao thức | Quốc gia & Múi giờ | Trạng thái hiện tại | Phân công test |
| --- | --- | --- | --- | --- |
| `Proxy Japan` | SOCKS5 | Nhật Bản (`JP` · `Asia/Tokyo`) | Đang trống | **`test1` (Quản trị)** — bài 4.1 |
| `Proxy CL · 45.207.148.214:64097` | SOCKS5 | Chile (`CL` · `America/Santiago`) | Đang trống | **`test2` (Nhân viên)** — bài 4.2 |
| `Proxy TR · 154.209.144.202:63221` | SOCKS5 | Thổ Nhĩ Kỳ (`TR` · `Europe/Istanbul`) | Đang trống | **`test3` (Nhân viên)** — bài 4.3 |
| `Proxy AR · 154.219.81.106:63893` | SOCKS5 | Argentina (`AR` · `America/Argentina/Buenos_Aires`) | Đang trống | **Đồng bộ chéo máy** (`Test-Sync-AR`) — bài 4.4 |
| `Proxy KR · 46.203.217.65:55821` | SOCKS5 | Hàn Quốc (`KR` · `Asia/Seoul`) | Đang dùng (`Profile 001` của `chuc`) | **Giữ nguyên, không đụng** |

---

## 3. Cài đặt nhanh trên Windows (3 phút, không cần quyền Admin)

- [ ] **Bước 1:** Nếu máy đang mở bản ProfileHub cũ hơn, đóng cửa sổ app lại trước khi cài bản mới (`ProfileHub-Setup.exe` sẽ tự động dọn sạch thư mục cài cũ, không mất dữ liệu cá nhân).
- [ ] **Bước 2:** Giải nén toàn bộ file `ProfileHub-Client-windows-x64.zip` ra một thư mục riêng (ví dụ `C:\ProfileHub` hoặc Desktop).
- [ ] **Bước 3:** Nhấp đúp **`ProfileHub-Setup.exe`** để cài ứng dụng vào Windows và tạo shortcut **ProfileHub** ngoài Desktop (hoặc nhấp đúp thẳng **`ProfileHub.exe`** nếu muốn mở dùng ngay không cần cài).
- [ ] **Bước 4:** Mở icon **ProfileHub** ngoài Desktop, đăng nhập bằng tài khoản được phân công (`test1` chuẩn bị sẵn Google Authenticator / Microsoft Authenticator / Authy trên điện thoại để quét mã QR 2FA ở lần đầu; `test2` và `test3` đăng nhập thẳng bằng email + mật khẩu).
- [ ] **Bước 5:** Chờ **10–25 giây** ở lần mở đầu tiên để app tự tải nhân trình duyệt mặc định (**`Aliasmode 159`**) về `%LOCALAPPDATA%\ProfileHub\engines` (và các nhân phụ `Aliasmode Firefox` / `ShardX`). Quan sát góc dưới bên trái app thấy **`Máy này: Trực tuyến`** (hoặc vào **Cài đặt → Ứng dụng máy tính (Desktop Client)** thấy máy đã kết nối và có nhân sẵn sàng).

---

## 4. Kịch bản test chi tiết từng vai trò

### 4.1. Luồng Quản trị (`test1@profilehub.dev` — dùng `Proxy Japan` & `Proxy AR`)

- [ ] **Thiết lập 2FA lần đầu:** Đăng nhập `test1@profilehub.dev` → app yêu cầu bật xác thực 2 lớp (TOTP) → quét mã QR bằng app Authenticator → nhập mã 6 số để xác nhận vào trang chính.
- [ ] **Kiểm tra proxy có sẵn:** Vào mục **Proxy** ở thanh bên trái → bấm **Kiểm tra** đối với `Proxy Japan`, `Proxy CL`, `Proxy TR`, `Proxy AR` để xác nhận trạng thái xanh OK.
- [ ] **Tạo profile Studio 2 cột (`Test-Admin-JP`):**
  1. Bấm nút **`+ Tạo profile`** trên thanh công cụ.
  2. Tab **Tổng quan**: đặt tên `Test-Admin-JP`.
  3. Tab **Proxy**: chọn **`Proxy Japan`**.
  4. Tab **Vị trí & ngôn ngữ**: kiểm tra tự động khớp quốc gia **Nhật Bản (`JP`)** và múi giờ **`Asia/Tokyo`**.
  5. Ở cột tóm tắt cấu hình bên phải, bấm thử **`Đổi fingerprint`** vài lần để kiểm tra thông số thiết bị thay đổi mượt.
  6. Tab **Cookie & mở sẵn**: nhập URL mở sẵn `https://ipinfo.io`.
  7. Bấm **`Tạo & Mở ngay`**.
- [ ] **Xác nhận chạy tại chỗ:** Profile mở gần như tức thì (không bị kẹt *Đang khởi tạo* lâu) và cửa sổ trình duyệt bật **ngay trên màn hình máy Windows này**. Trên trang `ipinfo.io` (hoặc `whoer.net`), xác nhận IP ra **Nhật Bản (`JP`)** và múi giờ **`Asia/Tokyo`**. Đóng cửa sổ hoặc bấm **Đóng** trên app ProfileHub, chờ về trạng thái **`Sẵn sàng`**.
- [ ] **Test nút `Tạo nhanh` (1 cú bấm):** Trên thanh trên cùng bấm **`Tạo nhanh`** (nút tia sét, mạng trực tiếp không cần proxy) → xác nhận tự tạo & mở ngay trình duyệt → bấm **Đóng** sạch sẽ.
- [ ] **Chuẩn bị profile giao việc cho bài 4.4:** Bấm **`+ Tạo profile`** → đặt tên **`Test-Sync-AR`**, gắn **`Proxy AR · 154.219.81.106:63893`**, chọn người phụ trách là **`test2`**, bấm **`Chỉ tạo`** (hoặc `Tạo & Mở ngay`).

---

### 4.2. Luồng Nhân viên 1 (`test2@profilehub.dev` — dùng `Proxy CL`)

- [ ] **Kiểm tra phân quyền & cách ly dữ liệu:** Đăng nhập `test2@profilehub.dev` (không cần 2FA). Xác nhận ở danh sách **Profiles** chỉ nhìn thấy profile được giao (`Test-Sync-AR`) và profile do mình tự tạo — **không thấy** `Test-Admin-JP` của `test1` hay profile của `test3`.
- [ ] **Tạo & mở profile với `Proxy CL`:** Bấm **`+ Tạo profile`**, đặt tên `Test-NV1-CL`, tab **Proxy** chọn **`Proxy CL · 45.207.148.214:64097`**, bấm **`Tạo & Mở ngay`**.
- [ ] **Kiểm tra IP & sinh cookie:** Vào `https://ipinfo.io` xác nhận IP ra **Chile (`CL`)**, múi giờ `America/Santiago`. Mở thêm 1–2 tab (ví dụ đăng nhập thử 1 tài khoản phụ hoặc lưu tùy chọn trên web demo) để tạo cookie và dữ liệu trình duyệt.
- [ ] **Kiểm tra lưu phiên khi đóng/mở lại:** Bấm nút **Đóng** ngay trên danh sách ProfileHub → chờ thông báo **`Đã lưu và đóng`** và trạng thái quay về **`Sẵn sàng`** → bấm **Mở** lại lần 2, xác nhận **tab, cookie và trạng thái đăng nhập vẫn còn nguyên**.

---

### 4.3. Luồng Nhân viên 2 (`test3@profilehub.dev` — dùng `Proxy TR`)

- [ ] **Kiểm tra cách ly tài khoản:** Đăng nhập `test3@profilehub.dev` (trên một máy Windows khác hoặc sau khi đăng xuất tài khoản cũ). Xác nhận **không nhìn thấy** `Test-Admin-JP` (`test1`) hay `Test-NV1-CL` (`test2`).
- [ ] **Test Import Cookie & `Proxy TR`:** Bấm **`+ Tạo profile`**, đặt tên `Test-NV2-TR`, chọn **`Proxy TR · 154.209.144.202:63221`**. Chuyển sang tab **Cookie & mở sẵn**, dán thử một đoạn cookie mẫu định dạng JSON hoặc Netscape (hoặc tải file cookie lên), quan sát bộ đếm cookie nhận đúng số lượng → bấm **`Tạo & Mở ngay`**.
- [ ] **Kiểm tra IP & đóng sạch:** Kiểm tra trên trình duyệt IP ra **Thổ Nhĩ Kỳ (`TR`)**, múi giờ `Europe/Istanbul` → bấm **Đóng** trên app, xác nhận về **`Sẵn sàng`**.
- [ ] **Test `Tạo nhiều`:** Bấm **`Tạo nhiều`**, tạo nhanh 2 profile mạng trực tiếp (không cần proxy) → xác nhận cả 2 chuyển **`Sẵn sàng`** ngay, mở thử 1 cái rồi đóng lại.

---

### 4.4. Test đồng bộ chéo máy & lưu Cookie đám mây (`Test-Sync-AR` — `Proxy AR`)

> **Mục tiêu:** Chứng minh 1 profile có thể đóng trên Máy A, lưu cookie lên Telegram và mở tiếp trên Máy B mà vẫn giữ nguyên đăng nhập — đồng thời chặn không cho 2 máy mở trùng cùng lúc.

- [ ] **Bước 1 — Chạy & lưu trên Máy A (`test1`):** Mở `Test-Sync-AR` trên Máy A, đăng nhập thử một trang web bất kỳ (hoặc đặt dữ liệu/cookie trên trình duyệt) và giữ 1 tab đang mở → bấm **Đóng** trên app ProfileHub → chờ hiện **`Đã lưu và đóng`** và trạng thái về **`Sẵn sàng`**.
- [ ] **Bước 2 — Mở tiếp trên Máy B (`test2`):** Trên máy Windows khác (đang đăng nhập `test2`), tìm `Test-Sync-AR` và bấm **Mở**. Xác nhận đủ 3 điều kiện:
  1. Cửa sổ trình duyệt bật **trực tiếp trên Máy B** (Máy A không bị tự bật cửa sổ).
  2. Kiểm tra IP ra đúng **Argentina (`AR`)**, múi giờ `America/Argentina/Buenos_Aires`.
  3. **Cookie, phiên đăng nhập và tab từ Máy A vẫn còn nguyên.**
- [ ] **Bước 3 — Test chống mở trùng 2 máy:** Trong lúc Máy B đang mở `Test-Sync-AR`, trên Máy A thử bấm **Mở** vào đúng `Test-Sync-AR` → hệ thống phải **từ chối** (báo profile đang chạy / đã có người mở), không mở đè 2 cửa sổ cùng lúc.
- [ ] **Bước 4 — Đóng sạch:** Trên Máy B bấm **Đóng**, chờ về **`Sẵn sàng`**.

---

### 4.5. Test tiện ích nâng cao & quy tắc an toàn

- [ ] **Kiểm tra proxy trước khi lưu:** Trong **`+ Tạo profile`** → tab **Proxy** → chọn nhập proxy mới, bấm **`Kiểm tra proxy`** → xác nhận trả về quốc gia và múi giờ trước khi tạo profile.
- [ ] **Quy tắc chống trùng proxy (`1 proxy = 1 profile`):** Thử tạo một profile mới và chọn **`Proxy Japan`** (đang gắn cho `Test-Admin-JP`) → hệ thống phải báo từ chối (`Proxy đã gắn với profile ... Mỗi proxy chỉ cho một profile`) hoặc không cho chọn trùng.
- [ ] **Thùng rác & Khôi phục:** Xóa 1 profile thử nghiệm (ví dụ profile tạo từ `Tạo nhanh` / `Tạo nhiều`) → vào **Thùng rác** → bấm **Khôi phục** và kiểm tra profile quay lại danh sách ở trạng thái **`Sẵn sàng`**.
