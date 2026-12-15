# S1-ENG: chuỗi dọc theo engine (Camoufox, fingerprint-chromium)

Nhãn: **DEV · TEST-SITE · MOCK coordinator/store · not production**. Thời điểm `2026-10-10T00:08:56+0700`, thời gian chạy 122.4 s. Checksum `report.json`: `76287e424ad85f3177b7821e189605a892ec19a0ef6a41ebafcb7fc62415c9c1`.

Phạm vi: coordinator, lease và object store là **MOCK**: file cục bộ, phong bì AES-256-GCM với khóa sinh cho từng lần chạy. Proxy và trang test là **TEST-SITE** trong mạng Docker, không có proxy thật, không có tài khoản thật. Đây là bằng chứng môi trường DEV, **không qualify production x86_64** (S1b).

## Kết quả theo engine

| Bước | camoufox | fingerprint_chromium |
| --- | --- | --- |
| Image / platform | ph-runtime-camoufox:dev-arm64 (linux/arm64) | ph-runtime-fpchromium:dev-amd64 (linux/amd64) |
| Build | camoufox@156.0.1-beta.36+a1 | fingerprint_chromium@148.0.7778.215+a1 |
| Mở lần 1 (proxy HTTP có mật khẩu) | READY 3.1 s | READY 4.9 s |
| Ghi cookie/localStorage/IndexedDB trên TEST-SITE | written | written |
| Mọi request tới site đi qua IP proxy | ✓ | ✓ |
| Overlay storage-state có IndexedDB | ✓ | ✓ |
| Đóng sạch (không còn process browser) | ✓ | ✓ |
| Đóng gói + mã hóa (file / byte) | 52 / 13716140 | 141 / 1015203 |
| Khôi phục vào volume mới | ✓ | ✓ |
| Mở lần 2 (SOCKS5 có mật khẩu) | READY 2.9 s | READY 5.0 s |
| Tab mở lại sau khôi phục | 1 | 1 |
| Cookie lâu dài còn | ✓ | ✓ |
| Cookie phiên (session) còn | ✓ | ✓ |
| localStorage còn | ✓ | ✓ |
| IndexedDB còn | ✓ | ✓ |
| Đóng sạch lần 2 | ✓ | ✓ |
| Số lần đo identity (container mới) | 4 | 4 |
| Trường cam kết bị đổi giữa các lần | 0 | 0 |
| Lệch kỳ vọng/thực tế | 0 | 0 |
| Số giá trị canvas khác nhau | 4 | 1 |
| Cửa sổ ngoài lúc tải trang / sau 1 s | 2560x1400 / 2560x1400 | 0x0 / 1050x748 |
| Bộ nhớ container (1 mẫu mỗi lần) | 629MiB / 3GiB · 653MiB / 3GiB | 645.7MiB / 3GiB · 656.4MiB / 3GiB |

## Kỳ vọng / thực tế (lần đo 1)

**camoufox**

| Trường | Kỳ vọng (identity) | Thực tế (browser) | Khớp |
| --- | --- | --- | --- |
| ua | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) Gecko/20100101 Firefox/156.0 | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) Gecko/20100101 Firefox/156.0 | ✓ |
| platform | Win32 | Win32 | ✓ |
| oscpu | Windows NT 10.0; Win64; x64 | Windows NT 10.0; Win64; x64 | ✓ |
| hardwareConcurrency | 12 | 12 | ✓ |
| timezone | America/New_York | America/New_York | ✓ |
| screen.width | 2560 | 2560 | ✓ |
| screen.height | 1440 | 1440 | ✓ |
| webgl.vendor | Google Inc. (Intel) | Google Inc. (Intel) | ✓ |
| webgl.renderer | ANGLE (Intel, Intel(R) HD Graphics Direct3D11 vs_5_0 ps_5_0), or similar | ANGLE (Intel, Intel(R) HD Graphics Direct3D11 vs_5_0 ps_5_0), or similar | ✓ |
| geolocation | {"latitude": 40.7128, "longitude": -74.006, "accuracy": 50.0} | {"latitude": 40.7128, "longitude": -74.006, "outcome": "position"} | ✓ |
| ua(http)=ua(navigator) | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) Gecko/20100101 Firefox/156.0 | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) Gecko/20100101 Firefox/156.0 | ✓ |

**fingerprint_chromium**

| Trường | Kỳ vọng (identity) | Thực tế (browser) | Khớp |
| --- | --- | --- | --- |
| platform | Win32 | Win32 | ✓ |
| hardwareConcurrency | 8 | 8 | ✓ |
| timezone | America/New_York | America/New_York | ✓ |
| language | en-US | en-US | ✓ |
| screen.width | 1366 | 1366 | ✓ |
| screen.height | 768 | 768 | ✓ |
| geolocation | {"latitude": 40.7128, "longitude": -74.006, "accuracy": 50.0} | {"latitude": 40.7128, "longitude": -74.006, "outcome": "position"} | ✓ |
| ua(http)=ua(navigator) | Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36 | Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36 | ✓ |

## Kiểm tra từ chối (fail-closed)

| Kịch bản | camoufox | fingerprint_chromium |
| --- | --- | --- |
| Sai mật khẩu proxy: request tới site | 0 | 0 |
| Sai mật khẩu proxy: lỗi điều hướng | Page.goto: NS_ERROR_PROXY_CONNECTION_REFUSED | Page.goto: net::ERR_INVALID_AUTH_CREDENTIALS at http://phslice-site:8000/write?v=wrongpass |
| Kill cứng rồi đóng gói | từ chối | từ chối |
| Browser chết khi runner còn sống, rồi đóng gói | từ chối (runner báo clean=False) | từ chối (runner báo clean=False) |
| Identity hỏng | identity_invalid | identity_invalid |
| Identity drift (bỏ danh sách font) | identity_drift | n/a |
| Proxy chết: request tới site | 0 | 0 |

Khôi phục snapshot Camoufox vào runtime fingerprint-chromium: **bị từ chối** ({"error": "snapshot is camoufox/camoufox-profile/v1, runtime is fingerprint_chromium/chromium-user-data/v1"}).

## Font đo được (tập 49 tên trong probe, cách đo độ rộng chữ)

- **camoufox** (29): Arial, Arial Black, Calibri, Cambria, Candara, Consolas, Constantia, Corbel, Courier New, Ebrima, Franklin Gothic Medium, Gabriola, Georgia, Impact, Lucida Console, Lucida Sans Unicode, Malgun Gothic, Microsoft Sans Serif, MS Gothic, Palatino Linotype, Segoe UI, Segoe Print, SimSun, Sylfaen, Tahoma, Times New Roman, Trebuchet MS, Verdana, Helvetica
- **fingerprint_chromium** (14): Arial, Candara, Constantia, Courier New, Ebrima, Lucida Console, Malgun Gothic, MS Gothic, Palatino Linotype, SimSun, Sylfaen, Tahoma, Times New Roman, Helvetica

## Phát hiện trong lúc làm

1. **Camoufox: identity phải ghim cả fingerprint gốc của fpgen.** Nếu chỉ ghim config đã resolve, thư viện vẫn sinh thêm một fingerprint ngẫu nhiên mỗi lần mở và chèn key còn thiếu (đo được: `navigator.maxTouchPoints`). Bước kiểm drift bắt được và từ chối mở; sửa bằng cách ghim `fpgen`.
2. **Camoufox tải uBlock Origin bản mới nhất từ addons.mozilla.org lúc mở** nếu không loại trừ, và **tải model fpgen lúc dùng lần đầu**. Provider loại UBO; image nạp sẵn model, đã kiểm sha256. Identity sinh được trong container `--network none`.
3. **Firefox qua Playwright không hỗ trợ SOCKS5 có mật khẩu** ("Browser does not support socks5 proxy authentication"). Camoufox dùng proxy bridge của FoxProfile cho trường hợp này.
4. **File `lock` của Firefox còn lại sau khi thoát sạch** (exit code 0, cơ chế fast shutdown). "Đóng sạch" vì vậy được xác định bằng: context đóng không lỗi và không còn process browser. Runner ghi marker; đóng gói bắt buộc phải có marker. Kill cứng không có marker nên bị từ chối.
5. **Môi trường browser rỗng làm Firefox treo lúc khởi động.** Provider dùng danh sách biến môi trường cho phép, không truyền toàn bộ env của host.
6. **Sandbox Chromium cần user namespace.** Profile seccomp mặc định của Docker làm fingerprint-chromium từ chối chạy. Dùng `runtime/seccomp/browser-userns.json`: profile mặc định cộng `clone/unshare/setns/chroot`, kèm `no-new-privileges`, không dùng `--no-sandbox`. Firefox với profile mặc định chạy được nhưng mất lớp namespace của sandbox (log `CanCreateUserNamespace() ... EPERM`). Production Ubuntu 24.04 còn có hạn chế AppArmor cho user namespace, phải kiểm ở S1b.
7. **Proxy test (code test của FoxProfile) trả 407 thiếu `Proxy-Authenticate`.** Chromium không bị ảnh hưởng vì bridge gửi sẵn credential, Firefox thì cần header này. Đã sửa proxy test cho đúng chuẩn.
8. **fingerprint-chromium báo `window.outerWidth/outerHeight = 0x0` khi script trang chạy ngay lúc tải**, trong tab do automation mở thêm. Bảng trên có thêm số đo lại sau 1 s. Nếu giá trị sau 1 s khác 0 thì đây là hiện tượng của tab vừa mở qua giao thức điều khiển, không phải của tab người dùng mở. Vẫn cần kiểm lại khi có remote view (M3).

## Giới hạn

- DEV trên Docker Desktop macOS. Camoufox chạy **arm64 native**. fingerprint-chromium chạy **amd64 qua giả lập Rosetta** vì upstream không có bản Linux arm64. Không phải worker x86_64 production.
- Proxy và trang test nằm trong mạng Docker (TEST-SITE); chưa có proxy thật, chưa có probe HTTPS trên domain thật (S1.2).
- Coordinator/lease/store là MOCK: không có fencing, mất ACK hay commit thật (S1.3/S1.6 theo hợp đồng A-01/A-02).
- Geolocation đo trên origin loopback `http://127.0.0.1` (secure context theo W3C).
- Bộ nhớ là một mẫu `docker stats`, không dùng để tính slot.
- Cách dò font bằng độ rộng chữ có thể bỏ sót font trùng font nền mặc định. Danh sách trên là kết quả phép đo, không phải toàn bộ font.
- Cookie phiên (session) còn lại sau khi đóng và khôi phục là quan sát trên TEST-SITE. Không suy ra mọi nền tảng giữ được đăng nhập.

## Manifest

- Host: `macOS-27.0.1-arm64-arm-64bit` · Docker `29.4.1 arm64`
- Container runtime: {"user": "10001", "read_only_rootfs": true, "tmpfs": ["/run/ph (0700)", "/tmp"], "security_opt": ["no-new-privileges", "seccomp=runtime/seccomp/browser-userns.json"], "memory_limit": "3g", "published_ports": []}
- Mạng: {"runtime": "phslice-int (--internal)", "site": "phslice-site on phslice-ext only", "proxy": {"phslice-ext": "172.26.0.3", "phslice-int": "172.25.0.2"}}
- camoufox: image `ph-runtime-camoufox:dev-arm64` id `sha256:c06d86bedb34bb56dbce714db462e098693b1377cac60cbd8008b18c18cbdda1`, identity checksum `de5e400efe008f0bc2c79ca5f7c78803a86f932ccac0bfaef14a83327f5e331c`
- fingerprint_chromium: image `ph-runtime-fpchromium:dev-amd64` id `sha256:b8629f805c55a6bf7205133747d18d597094cfa5131accc4d94c8cb23e34aecb`, identity checksum `431007744334c6e85823fb6c980325baff28a90dddee94c6315dcf5e7bb81c9c`
- Lệnh: `PYTHONPATH=backend backend/.venv/bin/python spikes/s1_eng_slice/slice.py` rồi `python3 spikes/s1_eng_slice/render_report.py`

