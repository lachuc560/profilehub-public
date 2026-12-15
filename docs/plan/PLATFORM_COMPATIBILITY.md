# PLATFORM_COMPATIBILITY — ma trận tương thích nền tảng

Trạng thái ngày 09/10/2026: **tất cả nền tảng là Unverified.** Chưa thử bất kỳ nền tảng thật nào với Camofox. Core MVP (Gate 0–4A) **không phụ thuộc** bảng này. Một nền tảng chưa thử chỉ có nghĩa là nền tảng đó chưa được công nhận, không có nghĩa core bị coi là chưa xong.

## 0. Ưu tiên theo yêu cầu người dùng

Người dùng muốn **đăng nhập tài khoản trước**, nên pilot nhỏ (IMPLEMENTATION_PLAN §7) chạy flow 1–4 và 6 cho từng nền tảng **sau Gate 1 + Gate 1B và sau khi vault/quyền của luồng pilot đã qua test**. Không chờ dashboard/bulk hoàn chỉnh. Pilot dùng 2–3 tài khoản test mỗi nền tảng, gồm:

- 1 tài khoản đăng nhập mới bằng tay;
- 1 tài khoản chuyển từ Hidemium bằng import cookie (R-16).

Theo dõi 7 ngày. Pilot dùng để **phát hiện lỗi**, không phải thống kê tỷ lệ pass. Chuyển tài khoản thật theo đợt nhỏ, **từng nền tảng sau khi nền tảng đó qualified** và sau Gate 4-P1.

## 1. Quy trình qualification (mỗi nền tảng)

Điều kiện trước khi thử:

- người dùng chỉ định **tài khoản được phép dùng để test** (không phải tài khoản quan trọng nhất);
- profile riêng, proxy riêng;
- flow cụ thể được phép;
- admin đã đọc điều khoản của nền tảng về tự động hóa và nhiều tài khoản.

Credential nhập qua dashboard (secret) hoặc operator login tay trong remote view. **Không gửi mật khẩu hay cookie qua chat.**

Flow cơ bản (không đăng bài, không listing, trừ khi brief module cho phép):

1. **Open:** mở trang chủ qua profile.
2. **Login:** đăng nhập tay trong remote view (dán từ vault), hoặc import cookie khi profile đang `ready` (cần quyền `can_export_session`). Import cookie không mang theo localStorage/IndexedDB hay fingerprint của trình duyệt cũ.
3. **Persist:** đóng profile → commit revision → mở lại trên **worker/lần mở khác** → vẫn đăng nhập.
4. **Handoff:** operator A chuyển quyền cho B giữa phiên; vẫn đăng nhập, không bị đòi xác minh lại (ghi nếu có).
5. **Minimal action:** một thao tác đọc được phép (vd. mở trang cài đặt tài khoản hoặc danh sách đơn).
6. **Re-open sau 24 giờ** để kiểm phiên còn hạn.

## 2. Ma trận (điền sau mỗi lần thử)

| Nền tảng | Flow | Engine / image | Profile / proxy (ID) | Challenge quan sát | Cách xử lý | Số lần thử | Kết quả | Thời gian / chi phí | Auto / manual | Phần chưa test | Ngày / người test / evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Facebook | 1–6 | — | — | — | — | 0 | **Unverified** | — | — | Tất cả | — |
| eBay | 1–6 | — | — | — | — | 0 | **Unverified** | — | — | Tất cả | — |
| TikTok | 1–6 | — | — | — | — | 0 | **Unverified** | — | — | Tất cả | — |
| Etsy | 1–6 | — | — | — | — | 0 | **Unverified** | — | — | Tất cả | — |
| Website khác do người dùng chỉ định | 1–6 | — | — | — | — | 0 | **Unverified** | — | — | Tất cả | — |
| Muse / Grokbot (chỉ nếu người dùng chọn) | 1–3 | — | — | — | — | 0 | **Not in scope** | — | — | — | — |

Mỗi dòng có evidence (bảng `platform_compat_result` + ảnh chụp đã che thông tin cá nhân + log job). Kết quả đúng tại thời điểm test, cho engine/image đó.

## 3. Điểm cần ghi riêng cho từng nền tảng

- **Phiên cần những gì:** chỉ cookies + localStorage có đủ không, hay cần IndexedDB (U-05, R-05).
- **Phản ứng khi đổi người điều khiển hoặc mở lại:** có đòi xác minh lại không.
- **Phản ứng với timezone/locale của profile** so với vị trí proxy.
- **Có API chính thức cho nghiệp vụ dự định không.** Module optional nên ưu tiên API khi điều kiện cấp quyền đáp ứng: Facebook Page có Graph API (`pages_manage_posts`; người dùng đã có nguyên mẫu `tools/photo_engine/publish_fb.py`); eBay, Etsy, TikTok đều có chương trình API cho nhà phát triển. Điều kiện cấp quyền của từng nền tảng **chưa kiểm** trong plan này.

## 4. Không làm trong qualification

- Không tạo tài khoản mới.
- Không thử nhiều lần liên tục để "ép" challenge xuất hiện.
- Không đăng bài/listing thật nếu brief module chưa duyệt.
- Không đổi proxy/account khi gặp hạn chế.
- Không dùng dịch vụ giải CAPTCHA (CHALLENGE_HANDLING §1).
