# P1 — proxy riêng từng tài khoản, fingerprint không trùng

Trạng thái: **xong DEV 04/11/2026**. Yêu cầu gốc: `docs/HANDOFF.md` §6 P1; luật cứng: `AGENTS.md`, HANDOFF §7.

Mục tiêu thực tế: 100 tài khoản = 100 profile, mỗi profile một IP riêng, một bộ dấu máy riêng, và biết ngay
khi hai thứ đó không khớp nhau — trước khi mở trình duyệt.

## 1. Proxy

### Nhập
- `POST /api/v1/proxies/bulk` — tối đa 500 dòng một lần. Mỗi dòng nhận:
  `scheme://user:pass@host:port`, `scheme://host:port`, `host:port:user:pass`, và `socks5h://` (đọc là socks5).
- Thuộc tính dùng chung cho cả lô: `provider` (9proxy, IPRoyal…), `kind`
  (`datacenter` / `isp` / `residential` / `mobile`), `rotation` (`static` / `sticky` / `rotating`), `expires_at`,
  `expected_country`, `label_prefix` (`SG-` → `SG-001`).
- Kết quả **từng dòng**: dòng hỏng/trùng không làm mất các dòng còn lại; mỗi dòng trả `error.code`
  (`proxy_format`, `proxy_protocol`, `proxy_duplicate`…).
- Ràng buộc giữ nguyên từ M1: một endpoint (protocol + host + port + username) chỉ có một dòng sống, một proxy
  chỉ gắn một profile (unique index trong DB, không phải kiểm tra ở tầng ứng dụng).

### Kiểm thật
- `POST /proxies/{id}/check`, `POST /proxies/check` (≤ 50, chạy song song 8 luồng).
- Đi qua **chính proxy đó**: `https://api.ipify.org?format=json` để lấy IP thoát, rồi `http://ip-api.com/json/{ip}`
  để lấy quốc gia + múi giờ. Đổi bằng `PROFILEHUB_PROXY_PROBE_IP_URL`, `PROFILEHUB_PROXY_PROBE_GEO_URL`,
  `PROFILEHUB_PROXY_PROBE_TIMEOUT`.
- SOCKS5 dùng `socks5h` để proxy tự phân giải tên: DNS của máy không lộ ra ngoài (cùng lý do trình duyệt đi
  qua proxy cho DNS).
- Kết quả ghi `proxy_check`: `ok`, `exit_ip`, `country`, `timezone`, `latency_ms`, `error_code`, `details`
  (nguồn đo, hosting/proxy flag). **Không** ghi username/password, không ghi URL proxy vào log hay audit.
- Lỗi được phân loại, không ném exception: `proxy_auth_failed` (407), `proxy_unreachable`, `proxy_dns`,
  `proxy_timeout`, `proxy_tls`, `proxy_probe_failed`.
- `fail_streak`: 0 khi OK, +1 khi lỗi; ≥ 2 thì UI tô "nên thay".
- Đã đo thật trên DEV bằng một proxy HTTP cục bộ (squid trong Docker): IP thoát, quốc gia, múi giờ, độ trễ trả về
  đúng và `expected_country` tự điền; không có proxy thật của nhà cung cấp nào bị gọi trong lúc thử.
- Lần kiểm OK đầu tiên điền `expected_country` nếu proxy chưa khai — để profile tạo sau đó khớp geo ngay.

### Gán
- `POST /proxies/assign` `{profile_ids, proxy_ids?, prefer_country}`:
  - không có `proxy_ids`: bốc **ngẫu nhiên** proxy trống (ưu tiên cùng quốc gia với locale của profile;
    không có thì lấy proxy trống bất kỳ — cảnh báo lệch quốc gia sẽ hiện, không im lặng);
  - có `proxy_ids`: dùng theo đúng thứ tự, bỏ qua proxy đã bị profile khác giữ;
  - profile đang `starting/running/closing` bị **bỏ qua**, không đổi IP dưới chân phiên đang mở.
- `POST /profiles/{id}/proxy` (gắn/thay) và `DELETE /profiles/{id}/proxy`: chỉ khi profile đóng; audit
  `proxy.replace` có trường `warning` = "đổi IP có thể khiến nền tảng yêu cầu xác minh".

### Cảnh báo lệch (hiện trên proxy và trên profile)
| Mã | Nghĩa |
| --- | --- |
| `proxy_timezone_mismatch` | Múi giờ của IP thoát khác múi giờ profile khai (so **offset UTC**, nên `Asia/Bangkok` và `Asia/Ho_Chi_Minh` không bị báo nhầm) |
| `proxy_language_mismatch` | Quốc gia IP thoát không nói ngôn ngữ của locale |
| `proxy_region_mismatch` | Vùng trong locale (`vi-VN`) khác quốc gia IP thoát |
| `proxy_never_checked` | Chưa kiểm lần nào |
| `proxy_check_failed` | Lần kiểm gần nhất lỗi |
| `proxy_dead` | 2 lần lỗi liên tiếp |
| `proxy_expired` / `proxy_expiring` | Hết hạn / còn ≤ 7 ngày |

## 2. Fingerprint

- Seed persona (1..2^31-1) do control plane bốc (`services/fingerprints.draw_seed`), **unique theo workspace**
  bằng index `browser_profile_seed_uniq`; ghi vào `browser_profile.fingerprint_seed` **và** vào
  `identity_request.seed`, rồi truyền xuống worker qua `gen_identity --seed=…`.
- fingerprint-chromium dẫn xuất canvas, WebGL, audio, font metrics, client rects từ seed này ⇒ hai profile
  không thể cùng noise. Hai profile trùng seed bị DB chặn, không phải "hy vọng không trùng".
- Sau khi worker trả identity: lưu `fingerprint_hash` (sha256 của identity canonical) và `fingerprint_summary`
  (OS, màn hình, nhân, brand, platform_version, locale, timezone, UA dự kiến). UI hiện chip `FP xxxxxxxx` cạnh
  tên profile; hover ra đủ specs + seed + UA.
- `fingerprints.duplicates()` báo các profile **trùng cấu hình thô** (cùng máy, cùng đời, cùng màn hình…).
  Chỉ báo: hai chiếc máy thật giống nhau là chuyện bình thường; thứ không được trùng là noise/seed.
- Camoufox bỏ qua seed; engine này vẫn nằm trong `cli.PAUSED_FOR_NEW`, nên bảo đảm trên áp cho engine đang dùng.

### Tự khớp GEO (04/11/2026)
- `POST /profiles/{id}/align-geo`: lấy quốc gia + múi giờ từ **lần kiểm proxy thành công gần nhất** rồi ghi
  `identity_request.timezone` + `locale` (`vi-VN`, `en-US`…). Chỉ làm được **trước khi profile có identity**;
  sau đó timezone/locale đã nằm trong persona và checksum, sửa lẻ là chuyện chuyển đổi identity.
- UI: trong tab Proxy của profile có nút "Khớp GEO theo proxy" và "Kiểm tra proxy" (thay nút bị vô hiệu trước đây).
- Đây là thứ các sản phẩm thương mại gọi là "automatic GEO", nhưng lấy từ số đo egress thật chứ không từ nhãn
  của nhà bán proxy.

## 3. Về "xoay proxy"

- `rotation` là **thuộc tính của endpoint** do nhà cung cấp bán (sticky theo phiên, hay xoay mỗi kết nối).
  Công cụ hiển thị và lọc theo nó, nhưng **không tự đổi proxy của một profile đang mở** để né kiểm tra —
  đó là luật cứng của dự án (HANDOFF §7) và cũng là cách nhanh nhất để cả cụm tài khoản bị khoá cùng lúc.
- "Xoay" theo nghĩa hợp lệ trong sản phẩm:
  1. mỗi tài khoản mới nhận một proxy trống, bốc ngẫu nhiên từ pool;
  2. proxy chết được thay khi profile **đóng**, có audit;
  3. hết hạn thì cảnh báo trước 7 ngày.

## 3b. Mẫu theo nền tảng (04/11/2026)

`GET /presets` + nút "Một bấm theo chợ" trong form tạo profile. Mỗi mẫu gói: `target_os`, `brand` + phiên bản OS
(cho client hints), `locale`, `timezone`, loại máy (màn hình), trang mở sẵn, tag.

| id | Nơi | locale · timezone | Máy |
| --- | --- | --- | --- |
| `ebay-us` | eBay Mỹ | en-US · America/New_York | Windows 11 23H2, văn phòng 1920×1080 |
| `etsy-us` | Etsy Mỹ | en-US · America/Chicago | Windows 10, laptop 1440×900 |
| `poshmark-us` | Poshmark Mỹ | en-US · America/Los_Angeles | Windows 11, laptop |
| `facebook-vn` | Facebook VN | vi-VN · Asia/Ho_Chi_Minh | Windows 10, văn phòng |
| `facebook-us` | Facebook Mỹ | en-US · America/New_York | Windows 11 23H2, văn phòng |
| `tiktok-us` | TikTok Shop Mỹ | en-US · America/New_York | Windows 11, laptop |

- Giá trị trong form **thắng** preset (chỉ điền chỗ trống); sau đó `align-geo` có thể sửa theo IP thoát thật.
- `POST /profiles` và `POST /profiles/batch` đều nhận `preset`; batch tạo N profile, mỗi profile một seed riêng.
- 6 test: `tests/test_presets.py`.

## 4. Việc còn lại (cần anh Sabo)

1. Ghi danh sách proxy thật (9proxy hoặc nơi khác) vào UI → bấm "Kiểm trang này" một lần cho 100 proxy, rồi
   "Gán cho profile trống". Đây là lần chạy chốt tiêu chí "100 proxy → 100 profile" trên dữ liệu thật.
2. Nếu 9proxy bán theo dạng API trả danh sách: dán nguyên danh sách vào ô "Dán nhiều"; định dạng
   `host:port:user:pass` được nhận trực tiếp. Cần tự động kéo định kỳ thì nói em viết thêm job đồng bộ.
3. Quyết định mobile/5G: `kind=mobile` chỉ là nhãn + bộ lọc; muốn đo chất lượng IP mobile thật thì cần ít nhất
   3 proxy mobile thật để so.
