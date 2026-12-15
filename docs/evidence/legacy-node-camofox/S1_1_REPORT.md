# Spike S1.1 — identity qua server Camofox đã vá (S1a, chạy lại theo REVIEW_S1_1)

Nhãn evidence: **TEST-SITE / DEV arm64 (S1a) — not production x86_64 qualification**. Đây là spike, không phải Gate 1.

## Kết luận

> **S1.1 DEV (arm64): ĐẠT theo tiêu chí OPUS_TASK S1.1 và REVIEW_S1_1 §4.** Các giá trị đo lặp lại ổn định qua ba container mới cho mỗi target OS, ngoại trừ canvas vốn không cam kết. Giá trị đo khớp cấu hình identity (bảng kỳ vọng/thực tế). Geolocation trên origin secure context trả tọa độ khớp identity trong mọi lần chạy. **Production: NOT QUALIFIED** — phải chạy lại trên x86_64 (S1b).

| Tiêu chí | Kết quả |
| --- | --- |
| Trường cam kết ổn định qua 3 container mới / OS | Đạt |
| Giá trị đo khớp cấu hình identity (kỳ vọng/thực tế) | Đạt (0 lệch) |
| Geolocation trên origin secure context: tọa độ khớp identity (sai số ≤ 0.0001°) | Đạt mọi lần chạy |
| Managed mode từ chối cấu hình sai | Đạt (3 ở startup, 1 ở lần tạo tab, không còn process browser) |
| Lỗi chạy | Không |

Câu chữ theo REVIEW_S1_1 §3:

- **Audio:** kết quả phép đo audio được báo là ổn định trong từng identity; chưa tách tác động của seed khỏi các khác biệt cấu hình khác.
- **GeoIP:** không quan sát log fallback trong các lần chạy này; chưa phải regression lỗi proxy/egress (thuộc Gate 0/S1.2).
- **Font:** kết quả trên tập 49 font được probe; danh sách đầy đủ có mặt theo từng OS ở dưới và trong `report.json`; thuật toán phát hiện (so độ rộng chữ với 3 font nền) nằm trong `probe-server.mjs`.
- **Managed mode:** ba kiểm tra từ chối ở startup; một kiểm tra từ chối ở lần tạo tab. Kết quả theo log đính kèm.
- Ba target OS trên **cùng host arm64** không phải ba host class, và không thay bài test hai profile / hai worker của Gate 1/1B.

## Manifest

| Mục | Giá trị |
| --- | --- |
| Thời điểm | 2026-10-09T15:01:10.121Z |
| Image | `ph-camofox:dev` `sha256:6d547099d762b75a6fa6ef20a0cd6f218d4abb7f3d3ead8747d5cb44bba866a9` (arm64) |
| Docker server | 29.4.1 |
| Upstream base | `39c82094013480b373df6600d44c7f036f58356e` |
| Patch | `evidence/patch-vs-upstream.diff` sha256 `7025b1701d2ec672d353f6a0bff1eddc46ab3771472175ea5806ff9d03a6acab` |
| Camoufox lock | `CAMOUFOX_VERSION=152.0.4`<br>`CAMOUFOX_RELEASE=beta.30`<br>`CAMOUFOX_SHA256_ARM64=60447260af8bebdb0ec3f2aa72f687b879e5598367303de2e3fdbc7a5be8c124`<br>`CAMOUFOX_SHA256_AMD64=` |
| Trong container | `Linux 94c9fd6090ab 6.12.76-linuxkit #1 SMP Fri Apr 17 14:56:37 UTC 2026 aarch64 GNU/Linux`<br>`v22.23.3`<br>`{"version":"152.0.4","release":"beta.30"}`<br>`0.11.5`<br>`1.62.1`<br>`libgl1-mesa-dri:arm64 25.0.7-2+deb13u1`<br>`xvfb 2:21.1.16-1.3+deb13u4` |
| Timezone máy host (macOS) | `2026-10-09T22:01:10 +07 +0700`, Intl `Asia/Saigon` |
| Origins đo | network `http://phs11-probe:18080/probe`; loopback `http://127.0.0.1:18080/probe` (probe chạy chung network namespace với container browser) |
| Tọa độ kỳ vọng | {"latitude":40.7128,"longitude":-74.006,"accuracy":50,"toleranceDeg":0.0001} |
| Biến môi trường không bí mật | {"CAMOFOX_MANAGED":"1","CAMOFOX_IDENTITY_FILE":"/etc/ph/identity.json","CAMOFOX_BIND_HOST":"0.0.0.0","keys":"CAMOFOX_ACCESS_KEY/CAMOFOX_API_KEY random per run, redacted from logs"} |
| Lệnh | `node spikes/s1_1_identity/run.mjs (PH_OS=linux,windows,macos, PH_RUNS=3, PH_IMAGE=ph-camofox:dev)` |
| Checksum `report.json` | `9e9e6db7d9a6e2c750770acc5760ea41138f6f9a87efa6d871161ead6540ab35  report.json` |

## linux

- Identity fixture: `identities/linux.json` (sha256 `a76c7ea3e209c3916ff5f053c71cf2a21fe35b815a26cfaaa5bdb1e8e5bf3c14`)
- Timezone runtime của container lúc đo: `2026-10-09T15:01:13 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:01:20 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:01:26 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC`
- Bộ nhớ container (một mẫu `docker stats` mỗi lần, không phải capacity): 442.9MiB / 7.75GiB · 443.6MiB / 7.75GiB · 446MiB / 7.75GiB
- Log fallback GeoIP: không quan sát thấy
- Trường cam kết đổi giữa các lần: không có; trường không cam kết đổi: canvasHash
- Lệch kỳ vọng/thực tế: 0

**Geolocation theo origin**

| Run | Origin | isSecureContext | Top-level | Quyền (query) | Kết quả API | Tọa độ thực tế | Δ (độ) | Đạt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 1 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 2 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 2 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 3 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 3 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |

**Bảng giá trị (origin network, 3 lần chạy)**

| Trường | Ổn định | Cam kết | Giá trị |
| --- | --- | --- | --- |
| appVersion | ✓ | có | 5.0 (X11) |
| audioSampleRate | ✓ | có | 44100 |
| audioSum | ✓ | có | 75.7960565009 |
| canvasHash | ✗ | không | 90efc740 ⟂ 78f15871 ⟂ e91cd5cb |
| devicePixelRatio | ✓ | có | 1 |
| doNotTrack | ✓ | có | unspecified |
| fonts.count | ✓ | có | 2 |
| fonts.hash | ✓ | có | bc7eac0f |
| fonts.present | ✓ | có | Courier New,Times New Roman |
| geolocation.code | ✓ | không | 1 |
| geolocation.message | ✓ | không | User denied geolocation prompt |
| geolocation.outcome | ✓ | không | error |
| geolocationPermission | ✓ | không | granted |
| hardwareConcurrency | ✓ | có | 16 |
| historyLength | ✓ | có | 1 |
| httpHeaders.acceptEncoding | ✓ | có | gzip, deflate |
| httpHeaders.acceptLanguage | ✓ | có | en-US,en;q=0.9 |
| httpHeaders.ua | ✓ | có | Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| inner | ✓ | có | 1440x811 |
| intlLocale | ✓ | có | en |
| language | ✓ | có | en-US |
| languages | ✓ | có | en-US,en |
| maxTouchPoints | ✓ | có | 0 |
| navigationAcceptLanguage | ✓ | có | en-US,en;q=0.9 |
| navigationUA | ✓ | có | Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| oscpu | ✓ | có | Linux x86_64 |
| outer | ✓ | có | 1440x867 |
| pdfViewerEnabled | ✓ | có | true |
| platform | ✓ | có | Linux x86_64 |
| rtcPeerConnection | ✓ | có | undefined |
| screen | ✓ | có | 1440x900x1440x900x24x24 |
| timezone | ✓ | có | America/New_York |
| tzOffsetJan | ✓ | có | 300 |
| tzOffsetJul | ✓ | có | 240 |
| ua | ✓ | có | Mozilla/5.0 (X11; Linux x86_64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| webdriver | ✓ | có | false |
| webgl1.available | ✓ | có | true |
| webgl1.extensionCount | ✓ | có | 28 |
| webgl1.extensionsHash | ✓ | có | cc90472c |
| webgl1.paramsHash | ✓ | có | cbb87b35 |
| webgl1.precisionHash | ✓ | có | 6e600c03 |
| webgl1.renderer | ✓ | có | NVIDIA GeForce GTX 980, or similar |
| webgl1.vendor | ✓ | có | NVIDIA Corporation |
| webgl2.available | ✓ | có | true |
| webgl2.extensionCount | ✓ | có | 15 |
| webgl2.extensionsHash | ✓ | có | 302ad266 |
| webgl2.paramsHash | ✓ | có | 909e5692 |
| webgl2.precisionHash | ✓ | có | 6e600c03 |
| webgl2.renderer | ✓ | có | NVIDIA GeForce GTX 980, or similar |
| webgl2.vendor | ✓ | có | NVIDIA Corporation |

## windows

- Identity fixture: `identities/windows.json` (sha256 `8571edb3bc793e3ed02d8f22fe3a7969d3cf28fc0d5dd238e81c88888ecb77d2`)
- Timezone runtime của container lúc đo: `2026-10-09T15:01:34 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:01:42 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:01:48 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC`
- Bộ nhớ container (một mẫu `docker stats` mỗi lần, không phải capacity): 445MiB / 7.75GiB · 446MiB / 7.75GiB · 450.5MiB / 7.75GiB
- Log fallback GeoIP: không quan sát thấy
- Trường cam kết đổi giữa các lần: không có; trường không cam kết đổi: canvasHash
- Lệch kỳ vọng/thực tế: 0

**Geolocation theo origin**

| Run | Origin | isSecureContext | Top-level | Quyền (query) | Kết quả API | Tọa độ thực tế | Δ (độ) | Đạt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 1 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 2 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 2 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 3 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 3 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |

**Bảng giá trị (origin network, 3 lần chạy)**

| Trường | Ổn định | Cam kết | Giá trị |
| --- | --- | --- | --- |
| appVersion | ✓ | có | 5.0 (Windows) |
| audioSampleRate | ✓ | có | 44100 |
| audioSum | ✓ | có | 75.8033245532 |
| canvasHash | ✗ | không | 2fe9b125 ⟂ 0e85bccd ⟂ ab1637d8 |
| devicePixelRatio | ✓ | có | 1 |
| doNotTrack | ✓ | có | unspecified |
| fonts.count | ✓ | có | 27 |
| fonts.hash | ✓ | có | 11644d04 |
| fonts.present | ✓ | có | Arial Black,Calibri,Cambria,Candara,Consolas,Constantia,Corbel,Courier New,Ebrima,Franklin Gothic Medium,Gabriola,Georgia,Impact,Lucida Console,Lucida Sans Unicode,Malgun Gothic,Microsoft Sans Serif,MS Gothic,Palatino Linotype,Segoe UI,Segoe Print,SimSun,Sylfaen,Tahoma,Times New Roman,Trebuchet MS,Verdana |
| geolocation.code | ✓ | không | 1 |
| geolocation.message | ✓ | không | User denied geolocation prompt |
| geolocation.outcome | ✓ | không | error |
| geolocationPermission | ✓ | không | granted |
| hardwareConcurrency | ✓ | có | 16 |
| historyLength | ✓ | có | 5 |
| httpHeaders.acceptEncoding | ✓ | có | gzip, deflate |
| httpHeaders.acceptLanguage | ✓ | có | en-US,en;q=0.9 |
| httpHeaders.ua | ✓ | có | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| inner | ✓ | có | 1280x989 |
| intlLocale | ✓ | có | en |
| language | ✓ | có | en-US |
| languages | ✓ | có | en-US,en |
| maxTouchPoints | ✓ | có | 0 |
| navigationAcceptLanguage | ✓ | có | en-US,en;q=0.9 |
| navigationUA | ✓ | có | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| oscpu | ✓ | có | Windows NT 10.0; Win64; x64 |
| outer | ✓ | có | 1280x1040 |
| pdfViewerEnabled | ✓ | có | true |
| platform | ✓ | có | Win32 |
| rtcPeerConnection | ✓ | có | undefined |
| screen | ✓ | có | 3840x1080x3840x1032x24x24 |
| timezone | ✓ | có | America/New_York |
| tzOffsetJan | ✓ | có | 300 |
| tzOffsetJul | ✓ | có | 240 |
| ua | ✓ | có | Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) Gecko/20100101 Firefox/152.0 |
| webdriver | ✓ | có | false |
| webgl1.available | ✓ | có | true |
| webgl1.extensionCount | ✓ | có | 27 |
| webgl1.extensionsHash | ✓ | có | 3f23bb17 |
| webgl1.paramsHash | ✓ | có | b02f9b53 |
| webgl1.precisionHash | ✓ | có | d61d43e5 |
| webgl1.renderer | ✓ | có | ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar |
| webgl1.vendor | ✓ | có | Google Inc. (NVIDIA) |
| webgl2.available | ✓ | có | true |
| webgl2.extensionCount | ✓ | có | 14 |
| webgl2.extensionsHash | ✓ | có | ceeb7107 |
| webgl2.paramsHash | ✓ | có | afdca312 |
| webgl2.precisionHash | ✓ | có | d61d43e5 |
| webgl2.renderer | ✓ | có | ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar |
| webgl2.vendor | ✓ | có | Google Inc. (NVIDIA) |

## macos

- Identity fixture: `identities/macos.json` (sha256 `f00cd9d4cd8d1f0ee6c20f7b9eaeb2d6349469c0a2fe5b373adf3df3d0774b3a`)
- Timezone runtime của container lúc đo: `2026-10-09T15:01:55 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:02:03 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC` / `2026-10-09T15:02:11 UTC +0000 · TZ=unset · /usr/share/zoneinfo/Etc/UTC · UTC`
- Bộ nhớ container (một mẫu `docker stats` mỗi lần, không phải capacity): 487.9MiB / 7.75GiB · 487.5MiB / 7.75GiB · 470.5MiB / 7.75GiB
- Log fallback GeoIP: không quan sát thấy
- Trường cam kết đổi giữa các lần: không có; trường không cam kết đổi: canvasHash
- Lệch kỳ vọng/thực tế: 0

**Geolocation theo origin**

| Run | Origin | isSecureContext | Top-level | Quyền (query) | Kết quả API | Tọa độ thực tế | Δ (độ) | Đạt |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 1 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 2 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 2 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |
| 3 | http://phs11-probe:18080 | false | true | granted | error 1: User denied geolocation prompt | — | — | n/a (non-secure, kỳ vọng bị chặn) |
| 3 | http://127.0.0.1:18080 | true | true | granted | position | 40.7128, -74.006 (±50 m) | 0, 0 | ✓ |

**Bảng giá trị (origin network, 3 lần chạy)**

| Trường | Ổn định | Cam kết | Giá trị |
| --- | --- | --- | --- |
| appVersion | ✓ | có | 5.0 (Macintosh) |
| audioSampleRate | ✓ | có | 44100 |
| audioSum | ✓ | có | 75.7943265912 |
| canvasHash | ✗ | không | b331637e ⟂ 7f9046bd ⟂ 868cd2af |
| devicePixelRatio | ✓ | có | 1 |
| doNotTrack | ✓ | có | unspecified |
| fonts.count | ✓ | có | 22 |
| fonts.hash | ✓ | có | 78b61570 |
| fonts.present | ✓ | có | Arial,Arial Black,Courier New,Georgia,Impact,Microsoft Sans Serif,Tahoma,Times New Roman,Trebuchet MS,Verdana,Helvetica,Helvetica Neue,Menlo,Monaco,Avenir,Futura,Geneva,Gill Sans,Lucida Grande,Optima,Apple Color Emoji,Apple SD Gothic Neo |
| geolocation.code | ✓ | không | 1 |
| geolocation.message | ✓ | không | User denied geolocation prompt |
| geolocation.outcome | ✓ | không | error |
| geolocationPermission | ✓ | không | granted |
| hardwareConcurrency | ✓ | có | 8 |
| historyLength | ✓ | có | 3 |
| httpHeaders.acceptEncoding | ✓ | có | gzip, deflate |
| httpHeaders.acceptLanguage | ✓ | có | en-US,en;q=0.9 |
| httpHeaders.ua | ✓ | có | Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:152.0) Gecko/20100101 Firefox/152.0 |
| inner | ✓ | có | 1512x896 |
| intlLocale | ✓ | có | en |
| language | ✓ | có | en-US |
| languages | ✓ | có | en-US,en |
| maxTouchPoints | ✓ | có | 0 |
| navigationAcceptLanguage | ✓ | có | en-US,en;q=0.9 |
| navigationUA | ✓ | có | Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:152.0) Gecko/20100101 Firefox/152.0 |
| oscpu | ✓ | có | Intel Mac OS X 10.15 |
| outer | ✓ | có | 1512x949 |
| pdfViewerEnabled | ✓ | có | true |
| platform | ✓ | có | MacIntel |
| rtcPeerConnection | ✓ | có | undefined |
| screen | ✓ | có | 1512x982x1512x949x30x30 |
| timezone | ✓ | có | America/New_York |
| tzOffsetJan | ✓ | có | 300 |
| tzOffsetJul | ✓ | có | 240 |
| ua | ✓ | có | Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:152.0) Gecko/20100101 Firefox/152.0 |
| webdriver | ✓ | có | false |
| webgl1.available | ✓ | có | true |
| webgl1.extensionCount | ✓ | có | 27 |
| webgl1.extensionsHash | ✓ | có | bdcf1588 |
| webgl1.paramsHash | ✓ | có | c7e33a18 |
| webgl1.precisionHash | ✓ | có | 6e600c03 |
| webgl1.renderer | ✓ | có | Apple M1, or similar |
| webgl1.vendor | ✓ | có | Apple |
| webgl2.available | ✓ | có | true |
| webgl2.extensionCount | ✓ | có | 13 |
| webgl2.extensionsHash | ✓ | có | 4cf3e2aa |
| webgl2.paramsHash | ✓ | có | 1893e41b |
| webgl2.precisionHash | ✓ | có | 6e600c03 |
| webgl2.renderer | ✓ | có | Apple M1, or similar |
| webgl2.vendor | ✓ | có | Apple |

## Managed mode (fail-closed)

| Kịch bản | Giai đoạn | Kết quả | Thông điệp lỗi đúng trong log | Process browser sau khi từ chối | Log |
| --- | --- | --- | --- | --- | --- |
| managed_without_identity_file | startup | exit 1 | có | container đã thoát | `logs/failclosed-managed_without_identity_file.log` |
| malformed_identity_json | startup | exit 1 | có | container đã thoát | `logs/failclosed-malformed_identity_json.log` |
| per_launch_key_in_identity | startup | exit 1 | có | container đã thoát | `logs/failclosed-per_launch_key_in_identity.log` |
| launch_prefs_mismatch | launch (first tab) | server chạy, tạo tab → HTTP 500: Internal server error | có | không có | `logs/failclosed-launch_prefs_mismatch.log` |

## Giới hạn

- DEV **arm64** (Docker Desktop trên macOS); production phải chạy lại trên x86_64 (S1b).
- Không proxy (S1.2 riêng). Origin `loopback` là secure context theo chuẩn Secure Contexts (`http://127.0.0.1`); HTTPS có chứng chỉ thật sẽ đo ở S1.2 qua probe Worker.
- Mỗi lần chạy là container mới; phiên không restore giữa các lần (S1.3 riêng).
- Bộ nhớ là một mẫu `docker stats`, không dùng tính slot production (S1.5).
- Cách dò font bằng độ rộng chữ có thể **bỏ sót** font trùng với font nền mặc định (vd. Windows không thấy "Arial" dù thấy "Arial Black", có thể vì Arial chính là sans-serif mặc định). Danh sách là kết quả của phép đo này, không phải danh sách font đầy đủ của identity.
- Origin network (`isSecureContext=false`) bị Firefox chặn geolocation với lỗi 1 — đúng quy định W3C cho non-secure context; không tính là lỗi identity.
