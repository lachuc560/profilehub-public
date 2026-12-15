# HƯỚNG DẪN TEST PROFILEHUB — PHIÊN BẢN macOS (Apple Silicon & Intel)

> **Tóm tắt nhanh:** Gói `ProfileHub-Client-macOS-installer.zip` đã cấu hình sẵn máy chủ VPS chạy độc lập 24/7 tại `https://profilehub.example.com` (phiên bản client `a5e8d5be20babc00`). Hỗ trợ cả máy Mac **Apple Silicon (M1–M4)** và **Intel (x86_64)**, không cần cài sẵn Python, Xcode hay Tailscale. Mỗi máy Mac cài xong sẽ **tự tải nhân trình duyệt mặc định (`Aliasmode 159`) và chạy trực tiếp trên chính màn hình máy đó**. Khi bấm **Đóng** hoặc bấm dấu **đỏ đóng cửa sổ trình duyệt**, toàn bộ cookie, `localStorage`, `IndexedDB` và tab đang mở được mã hóa, lưu tự động lên **Telegram** để chuyển máy vẫn giữ nguyên đăng nhập.

---

## 1. Kiến trúc & cách hoạt động

```text
App ProfileHub.app (/Applications) ──API──▶ Server trung tâm VPS (API + DB + Phân quyền)
   │                                              │
   ├─ Tự tải nhân trình duyệt                     ├─ Lưu trữ phiên mã hóa (.enc) trên Telegram
   │  (~/Library/Application Support/ProfileHub)  │  (Saved Messages, tự giữ 3 bản gần nhất)
   │                                              │
   └─ Mở Chromium/Firefox ngay trên máy Mac ◀─────┴─ Đồng bộ cookie di động (ph-cookies.json)
```

- **Chạy tại chỗ:** Bấm **Mở** ở máy nào thì cửa sổ trình duyệt bật lên ở **đúng màn hình máy Mac đó**.
- **An toàn phiên đăng nhập:** Khi bấm **Đóng** (hoặc đóng cửa sổ trình duyệt), runner tự xuất cookie không khóa máy (`ph-cookies.json`), mã hóa gói dữ liệu và đẩy lên Telegram; đồng thời hệ thống tự sao lưu định kỳ mỗi **5 phút** khi profile đang mở.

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

## 3. Cài đặt nhanh trên macOS (1–2 phút, không cần Python hay Xcode)

- [ ] **Bước 1:** Giải nén file `ProfileHub-Client-macOS-installer.zip` (nhấp đúp trên Finder).
- [ ] **Bước 2:** Mở thư mục `ProfileHub-macOS`, **nhấn chuột phải** vào `Install-ProfileHub-macOS.command` → chọn **Open** (Mở).
  - *Nếu macOS báo cảnh báo nhà phát triển chưa xác định (Gatekeeper):* bấm **Done / Cancel**, mở **System Settings → Privacy & Security**, kéo xuống cuối bấm **Open Anyway** cạnh `Install-ProfileHub-macOS.command` rồi xác nhận **Open**.
- [ ] **Bước 3:** Cửa sổ Terminal tự tải Python nhúng (đã kiểm tra SHA-256), cài thư viện và dựng `/Applications/ProfileHub.app`, sau đó tự động mở app **ProfileHub**.
- [ ] **Bước 4:** Đăng nhập bằng tài khoản được phân công (`test1` chuẩn bị sẵn app Authenticator trên điện thoại để quét mã QR 2FA ở lần đầu; `test2` và `test3` đăng nhập thẳng bằng email + mật khẩu).
- [ ] **Bước 5:** Chờ **15–30 giây** ở lần mở đầu tiên để app tự tải nhân mặc định (**`Aliasmode 159`**) về `~/Library/Application Support/ProfileHub/engines` (và tự tải thêm `Aliasmode Firefox 159` / `ShardX` ở nền). Quan sát góc dưới bên trái app thấy **`Máy này: Trực tuyến`** là sẵn sàng.

*(Khi muốn gỡ app: chuột phải `Uninstall-ProfileHub-macOS.command` → Open; dữ liệu tại `~/Library/Application Support/ProfileHub` vẫn được giữ lại.)*

---

## 4. Kịch bản test chi tiết từng vai trò

### 4.1. Luồng Quản trị (`test1@profilehub.dev` — dùng `Proxy Japan` & `Proxy AR`)

- [ ] **Thiết lập 2FA lần đầu:** Đăng nhập `test1@profilehub.dev` → app yêu cầu bật xác thực 2 lớp (TOTP) → quét mã QR bằng app Authenticator → nhập mã 6 số để xác nhận vào trang chính.
- [ ] **Kiểm tra proxy có sẵn:** Vào mục **Proxy** ở thanh bên trái → bấm **Kiểm tra** đối với `Proxy Japan`, `Proxy CL`, `Proxy TR`, `Proxy AR` để xác nhận trạng thái xanh OK.
- [ ] **Tạo profile (`Test-Admin-JP`):**
  1. Bấm nút **`+ Tạo profile`** trên thanh công cụ (mặc định đang chọn **`Aliasmode 159`** và hệ điều hành **`macOS`** khớp máy Mac).
  2. Tab **Tổng quan**: đặt tên `Test-Admin-JP`.
  3. Tab **Proxy**: chọn **`Proxy Japan`**.
  4. Tab **Vị trí & ngôn ngữ**: kiểm tra tự động khớp quốc gia **Nhật Bản (`JP`)** và múi giờ **`Asia/Tokyo`**.
  5. Ở cột tóm tắt cấu hình bên phải, bấm thử **`Đổi fingerprint`** vài lần để kiểm tra thông số thiết bị thay đổi mượt.
  6. Tab **Cookie & mở sẵn**: nhập URL mở sẵn `https://ipinfo.io`.
  7. Bấm **`Tạo & Mở ngay`**.
- [ ] **Xác nhận chạy tại chỗ:** Cửa sổ trình duyệt bật **ngay trên màn hình máy Mac này**. Trên `ipinfo.io`, xác nhận IP ra **Nhật Bản (`JP`)** và múi giờ **`Asia/Tokyo`**. Bấm **Đóng** trên app ProfileHub (hoặc đóng cửa sổ trình duyệt), chờ về trạng thái **`Sẵn sàng`**.
- [ ] **Test nút `Tạo nhanh` (1 cú bấm):** Trên thanh trên cùng bấm **`Tạo nhanh`** → xác nhận tự tạo & mở ngay trình duyệt → bấm **Đóng** sạch sẽ.
- [ ] **Chuẩn bị profile giao việc cho bài 4.4:** Bấm **`+ Tạo profile`** → đặt tên **`Test-Sync-AR`**, gắn **`Proxy AR · 154.219.81.106:63893`**, chọn người phụ trách là **`test2`**, bấm **`Chỉ tạo`**.

---

### 4.2. Luồng Nhân viên 1 (`test2@profilehub.dev` — dùng `Proxy CL`)

- [ ] **Kiểm tra phân quyền & cách ly dữ liệu:** Đăng nhập `test2@profilehub.dev`. Xác nhận chỉ nhìn thấy profile được giao (`Test-Sync-AR`) và profile tự tạo — **không thấy** `Test-Admin-JP` của `test1` hay profile của `test3`.
- [ ] **Tạo & mở profile với `Proxy CL`:** Bấm **`+ Tạo profile`**, đặt tên `Test-NV1-CL`, chọn **`Proxy CL · 45.207.148.214:64097`**, bấm **`Tạo & Mở ngay`**.
- [ ] **Kiểm tra IP & sinh cookie:** Vào `https://ipinfo.io` xác nhận IP ra **Chile (`CL`)**, mở thêm 1–2 tab đăng nhập thử để tạo cookie.
- [ ] **Kiểm tra lưu phiên khi đóng/mở lại:** Bấm nút **Đóng** trên ProfileHub → chờ thông báo **`Đã lưu và đóng`** và trạng thái **`Sẵn sàng`** → bấm **Mở** lại lần 2, xác nhận **tab, cookie và trạng thái đăng nhập vẫn còn nguyên**.

---

### 4.3. Luồng Nhân viên 2 (`test3@profilehub.dev` — dùng `Proxy TR`)

- [ ] **Kiểm tra cách ly tài khoản:** Đăng nhập `test3@profilehub.dev`. Xác nhận **không nhìn thấy** profile của `test1` hay `test2`.
- [ ] **Test Import Cookie & `Proxy TR`:** Bấm **`+ Tạo profile`**, đặt tên `Test-NV2-TR`, chọn **`Proxy TR · 154.209.144.202:63221`**. Chuyển sang tab **Cookie & mở sẵn**, dán cookie JSON/Netscape → bấm **`Tạo & Mở ngay`**.
- [ ] **Kiểm tra IP & đóng sạch:** Kiểm tra IP ra **Thổ Nhĩ Kỳ (`TR`)**, múi giờ `Europe/Istanbul` → bấm **Đóng**, xác nhận về **`Sẵn sàng`**.
- [ ] **Test `Tạo nhiều`:** Bấm **`Tạo nhiều`**, tạo nhanh 2 profile mạng trực tiếp → mở thử 1 cái rồi đóng lại.

---

### 4.4. Test đồng bộ chéo máy & lưu Cookie đám mây (`Test-Sync-AR` — `Proxy AR`)

- [ ] **Bước 1 — Chạy & lưu trên Máy A (`test1`):** Mở `Test-Sync-AR` trên Máy A (Mac hoặc Windows), đăng nhập thử một trang web và giữ 1 tab đang mở → bấm **Đóng** → chờ **`Sẵn sàng`**.
- [ ] **Bước 2 — Mở tiếp trên Máy B (`test2`):** Trên máy Mac/Windows khác (đang đăng nhập `test2`), mở `Test-Sync-AR` và xác nhận:
  1. Cửa sổ trình duyệt bật **trực tiếp trên Máy B**.
  2. IP ra đúng **Argentina (`AR`)**, múi giờ `America/Argentina/Buenos_Aires`.
  3. **Cookie, phiên đăng nhập và tab từ Máy A vẫn còn nguyên.**
- [ ] **Bước 3 — Test chống mở trùng 2 máy:** Trong lúc Máy B đang mở `Test-Sync-AR`, thử bấm **Mở** từ Máy A → hệ thống **từ chối**, không mở đè 2 cửa sổ.
- [ ] **Bước 4 — Đóng sạch:** Trên Máy B bấm **Đóng**, chờ về **`Sẵn sàng`**.

---

### 4.5. Test tiện ích nâng cao & quy tắc an toàn

- [ ] **Kiểm tra proxy trước khi lưu:** Trong **`+ Tạo profile`** → tab **Proxy** → dán proxy mới (hỗ trợ chọn `HTTP / HTTPS / SOCKS5`), bấm **`Kiểm tra proxy`**.
- [ ] **Quy tắc chống trùng proxy (`1 proxy = 1 profile`):** Thử chọn **`Proxy Japan`** cho profile mới → hệ thống phải báo từ chối / không cho chọn trùng.
- [ ] **Thùng rác & Khôi phục:** Xóa 1 profile thử nghiệm → vào **Thùng rác** → bấm **Khôi phục** và kiểm tra quay lại trạng thái **`Sẵn sàng`**.
