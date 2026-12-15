# Dữ liệu profile đi theo người, không theo máy (04/11/2026)

Mục tiêu chủ dự án đặt ra: cookie, bookmark, mật khẩu phải nằm trên cloud, để cùng một tài khoản đăng nhập ở
nhiều máy / nhiều phiên vẫn là **cùng một thiết bị** với nền tảng — không bị coi là máy lạ rồi bắt xác minh lại.

## Cái đã có từ trước (kiểm lại bằng chứng)

1. **Toàn bộ thư mục profile được đóng gói lên object store** mỗi lần đóng sạch (ADR-003): snapshot có receipt
   đóng sạch, checksum, và được **restore theo từng bước** khi mở lại (staged restore).
   Trong đó có, nằm trong `Default/`:
   - `Network/Cookies` — cookie phiên, cookie thiết bị của nền tảng (`datr`, `ttwid`, `NID`…)
   - `Login Data` — mật khẩu đã lưu
   - `Bookmarks` — bookmark
   - `Local State`, `Preferences`, `History`, `IndexedDB`, `Local Storage`…
2. **Mật khẩu/cookie giải mã được trên máy khác**: engine chạy với `--password-store=basic`, tức khoá mã hoá
   là khoá cố định của Chromium chứ không phải keychain của từng máy. Nếu không có cờ này, profile copy sang máy
   khác sẽ mở ra trắng (mất cookie, mất mật khẩu).
3. **Windows DPAPI**: trên Windows, cookie bị mã hoá bằng khoá gắn với máy + user. `runtime/portable.py` ghi thêm
   bản cookie đã giải mã (`ph-cookies.json`) vào trong profile lúc đóng, và khi mở trên máy khác thì bỏ store
   gắn máy rồi nạp bản này.

Ba thứ trên đã đủ cho "dữ liệu cũ không mất".

## Cái còn thiếu và vừa làm: profile **roaming**

Trước đây profile desktop **chỉ mở được trên đúng máy nhà** (`not_home_machine`), nên đổi máy là phải tạo
profile mới → nền tảng thấy thiết bị mới. Nay (migration `0018`):

- `browser_profile.roaming = true` → profile mở được trên **mọi máy của chính người đó, cùng hệ điều hành**.
- Cùng một `fingerprint_seed` ⇒ cùng persona, cùng canvas/WebGL/audio ⇒ nền tảng thấy cùng một máy.
- Mở trên máy nào thì máy đó restore **snapshot mới nhất** từ object store, nên cookie/bookmark/mật khẩu mới nhất
  đi theo.
- Chưa có máy nào đang bật agent cho OS đó → lỗi rõ ràng `no_roaming_machine`, không mở bừa.
- Non-roaming vẫn bị chặn như cũ (test giữ nguyên).

UI: ô **Roaming** trong mục "Chạy trên" khi tạo profile, chip `Roaming` ở danh sách.

## Giới hạn — nói thẳng

| Giới hạn | Vì sao |
| --- | --- |
| Phải **cùng hệ điều hành** | Font, màn hình, thanh cuộn là của máy thật; persona mac không chạy trên Windows |
| Kích thước màn hình khác nhau | Persona giữ nguyên `screen`, nhưng cửa sổ/cửa sổ con có thể lệch; nên chọn máy cùng cỡ |
| Snapshot lấy lúc **đóng sạch** | Crash/đóng cưỡng bức thì mất phần của phiên đó (đã có `checkpoint_every_s` cho server runtime) |
| Cookie thiết bị của nền tảng **có hạn** | `datr`/`ttwid` hết hạn theo thời gian; mở lại sau nhiều tuần vẫn có thể bị xác minh |
| TLS/JA3 | Vẫn là TLS thật của Chromium 148 trên máy đang chạy, không giả lập TLS của máy khác |
| Nhiều máy cùng lúc | Lease bảo đảm một profile chỉ có **một** runtime; mở máy thứ hai sẽ báo đang mở |

## Việc nên làm tiếp

1. **Snapshot khi đóng bất thường**: hiện chỉ đóng sạch mới có snapshot; thêm checkpoint định kỳ cho desktop
   (đã có cho server) để mất ít dữ liệu hơn.
2. **Kiểm chứng thật 2 máy**: đăng nhập Facebook trên Mac, đóng, mở cùng profile trên Windows VM bằng roaming,
   so `datr`/`ttwid` trước–sau (nếu đổi → phải xem lại restore).
3. **Chọn máy theo "lớp máy"** (laptop 14" / desktop) để màn hình không lệch giữa các máy roaming.
