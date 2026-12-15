# Kết quả chạy các trang kiểm tra antidetect — 04/11/2026

Chạy bằng `spikes/fingerprint_check/sites.py`: engine `fingerprint-chromium 148.0.7778.215` (bản thật),
persona macOS 1 seed, cửa sổ thật (`--window desktop`), đi qua proxy test (điểm ra: VNPT Vinh).
Screenshot từng trang ở `spikes/fingerprint_check/out/sites/`, dữ liệu thô ở `out/sites/report.json`.

## Bảng kết quả

| Trang | Kết quả | Ghi chú |
| --- | --- | --- |
| **Sannysoft** | **Đạt** | `WebDriver: missing (passed)`, `WebDriver Advanced: passed`, `Chrome: present`, plugins 5, `PluginArray` đúng |
| **CreepJS** | **Một phần** | `lies = 0`, `headless = 0%`, `stealth = 0%`, like-headless 31% (trước khi mở cửa sổ thật là 7 cờ) — còn 2 trash: `suspicious gpu`, `suspicious capabilities` |
| **BrowserLeaks WebRTC** | **Đạt — sau khi sửa** | Trước: `srflx` lộ IP thật. Sau: **`No Leak`, Local IP `-`, Public IP `-`** |
| **BrowserLeaks Canvas / WebGL** | Chạy được | Canvas hash đổi theo seed; WebGL renderer: `ANGLE (Apple, ANGLE Metal Renderer: Apple M4…)` |
| **Whoer** | Chạy được | IP 14.241.59.233 · VNPT · Vinh; `Proxy: No` (proxy test là proxy nội bộ, không có header lạ) |
| **DNS Leak Test** | Chạy được | Trang chào đúng IP điểm ra; test chuẩn cần bấm tay |
| **AmIUnique** | Chạy được | Bảng 82 thuộc tính JS + header đọc được; tỉ lệ "unique" cần thêm thời gian/ tải lại |
| **Cover Your Tracks** | Chưa tự động được | Nút `TEST YOUR BROWSER` không phản hồi khi click bằng text — phải bấm tay |
| **Pixelscan** | Chưa tự động được | Nút `Scan My Browser Now` nằm trong SPA; click theo text không kích hoạt |
| **FingerprintJS demo** | Một phần | Trang demo tải muộn, chưa đọc được `visitorId` trong 10 s |
| **IPQualityScore** | Bị chặn | Cloudflare "Performing security verification" — không phải lỗi profile |
| **Scamalytics / IPinfo** | Chạy được | Cần nhập IP thủ công mới ra điểm; IPinfo hiện trang chủ |

## Lỗi thật đã tìm và sửa: rò IP qua WebRTC

- **Triệu chứng**: CreepJS in `candidate:… 14.241.59.233 56075 typ srflx` — tức là browser gửi STUN ra
  ngoài và trang đọc được **IP thật của máy**, kể cả khi profile đang đi qua proxy.
- **Nguyên nhân**: `fingerprint-chromium` bỏ qua `--force-webrtc-ip-handling-policy`; chính sách chỉ ghi được vào
  `Default/Preferences`. Hàm `set_webrtc_policy()` đã có trong vendor nhưng **không ai gọi**.
- **Sửa**: `FingerprintChromiumProvider.engine_for()` gọi `set_webrtc_policy()` mỗi lần mở:
  có proxy → `disable_non_proxied_udp`, không proxy → `default_public_interface_only`.
- **Kiểm chứng**: browserleaks WebRTC `No Leak` (ảnh `03-browserleaks-webrtc.png`), CreepJS `host connection: blocked`.
- Test: `test_webrtc_policy_lands_in_the_profile_preferences`, `test_a_launch_sets_the_webrtc_policy_for_its_proxy`.

## Cái còn bị gắn cờ, và vì sao không "sửa" được bằng cách thêm nhiễu

`suspicious gpu` + `suspicious capabilities` của CreepJS là so **bộ tham số WebGL** với allow-list ~300 thiết bị
thật. Máy này là Apple M4 qua ANGLE/Metal; persona khai GPU Apple nhưng bộ số không trùng mục nào trong danh sách
của họ. Cùng lý do đã ghi trong `docs/plan/SHARDBROWSER_REVIEW.md`: chỉ dữ liệu máy thật mới qua được, sinh thêm
tham số chỉ làm sai thêm.

Hướng đúng cho sản phẩm: mỗi máy nhân viên chạy profile **cùng hệ điều hành với máy** (đã ép trong
`check_compat`), nên GPU/thanh cuộn/font là thật; đừng trộn persona Windows trên máy Mac.

## Cách chạy lại

```bash
FPCHROMIUM_EXECUTABLE_PATH="$PWD/.dev/engines/fpc-148-macos/Chromium.app/Contents/MacOS/Chromium" \
PYTHONPATH=backend backend/.venv/bin/python spikes/fingerprint_check/sites.py \
  --os macos --window desktop --wait 10 \
  --proxy "http://USER:PASS@HOST:PORT" --only creepjs,browserleaks-webrtc,sannysoft
```

`--window desktop` là quan trọng: chạy headless sinh thêm cờ `noTaskbar`, `hasVvpScreenRes` trong like-headless.

## Nền tảng tự kiểm: profile antidetect + proxy có bị họ phát hiện không (04/11/2026)

Đo 3 trạng thái cho mỗi nền tảng: profile antidetect **qua proxy US (SOCKS5)**, profile **không proxy**, và
**Safari trên IP nhà** làm đối chứng. Dấu hiệu "được chấp nhận" mạnh nhất khi chưa đăng nhập là nền tảng có cấp
cookie nhận diện/anti-bot của họ hay không (chỉ ghi tên cookie, không ghi giá trị).

| Nền tảng | Qua proxy US | Không proxy | Safari (IP nhà) | Cookie nền tảng cấp |
| --- | --- | --- | --- | --- |
| Poshmark | OK, feed đầy đủ | OK | OK | `__ps_*`, `esid`, `_fbp` |
| TikTok | OK | OK | OK | `ttwid`, `tt_chain_token`, `msToken`, `x-web-secsdk-uid` |
| Facebook | OK (wall đăng nhập bình thường) | OK | OK | `datr`, `fr`, `sb`, `wd` |
| TikTok Shop | **Security Check (puzzle)** | y hệt | **y hệt** | — |
| eBay | **SORRY** | y hệt | **y hệt** | — |

Kết luận: với 3 nền tảng đầu, **không có dấu hiệu bị phát hiện là antidetect** — họ cấp đúng bộ cookie anti-bot
thường lệ cho profile đi qua proxy. Hai nền tảng còn lại chặn **cả Safari trên IP nhà**, tức là chính sách của họ
với khách chưa đăng nhập/vùng IP, không phải do profile.

Chưa chứng minh được (và không nên tuyên bố): trạng thái **đã đăng nhập** có giữ được không, hành động thật
(đăng bán, đăng bài) có bị hạn chế không, và TLS/JA3 — engine dùng TLS thật của Chromium nhưng không giả lập
được lớp TLS của máy khác.
