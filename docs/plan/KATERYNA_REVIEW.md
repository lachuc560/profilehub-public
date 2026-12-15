# Soi "KaterynaLogin v1.2 Beta" — 20/11/2026

Gói: `~/Downloads/KaterynaLogin_v1.2_Beta.zip` (1,76 GB) → giải nén 3,3 GB.
Kết luận ngắn: **không phải của Nga, không có bí quyết Gmail** — nó là bản fork của **FoxProfile**
(MIT, tác giả Việt `chienbm98`), tức đúng dự án mà engine adapter của mình đã vendor từ đầu.

## 1. Nó là gì (bằng chứng)

| Thành phần | Nhận dạng |
| --- | --- |
| `.engines-manifest.json` | `KaterynaFox`, `Katerynium-148.0.7778.215`, `geoip`, `flet_client` |
| `engines/KaterynaFox/version.json` | `{"version":"159.0","build":"beta.42","prerelease":true,...}` → **Camoufox 159 beta** (Firefox) |
| `engines/Katerynium/148.0.7778.215/` | `Katerynium.exe` + `chrome.dll` → **fingerprint-chromium 148.0.7778.215** (đúng bản mình đang chạy) |
| `_internal/camoufox/launchServer.js` | package `camoufox 0.5.9` (daijro) |
| `_internal/fpgen/` | generator fingerprint kiểu **browserforge**: `bayesian_network.py`, `data/fingerprint-network.json.zst` |
| `_internal/maxminddb` | **GeoLite2** offline (116 MB trong `engines/geoip`) |
| `_internal/flet`, `_internal/playwright` | UI Flutter qua flet, Playwright 1.57 |
| `README.md` | ghi thẳng: *“Fork of chienbm98/foxprofile (MIT)”*, “Engine: Camoufox (Firefox)” |
| `LICENSE` | MIT, `Copyright (c) 2026 chienbm98` |

Thêm một chi tiết đáng chú ý: mỗi engine có **2 bản exe** — `*.kateryna-branded` và `*.kateryna-original`,
tức họ đổi tên/thương hiệu binary của Chromium và Camoufox (xem mục 4).

## 2. Vì sao "reg Gmail được"

Trong gói **không có** module nào liên quan Gmail: chỉ chuỗi `maxminddb`, `fpgen`, `camoufox`, `playwright`.
Nghĩa là không có "chiêu" riêng — nó vẫn là: persona mạch lạc (browserforge sinh theo mạng Bayes) + proxy
residential/5G sạch + thao tác chậm như người. Đúng những thứ mình **đã có và đang làm tốt hơn**:

| | Kateryna (FoxProfile fork) | ProfileHub hiện tại |
| --- | --- | --- |
| Chromium | 148.0.7778.215 | **157.0.8103.50** (ShardX, đã tích hợp) |
| Firefox | Camoufox 159 beta.42 | Camoufox (đang dùng cho scraping) |
| Persona | browserforge (sinh theo xác suất) | ShardX: **220 bản capture thật** + browserforge nếu muốn |
| Đa máy / roaming | không (chạy 1 máy) | có (snapshot mã hoá, chuyển máy, cookie portable) |
| Chống tranh chấp | không | lease + fencing + death proof + receipt |
| Team / audit / RBAC | không | có |
| Đóng gói cho nhân viên | zip 3,3 GB tự giải nén | `.app` + bộ cài Windows có Postgres, không env |

Nói thẳng: **mình đang đi trước họ một thế hệ engine** (157 vs 148) và hơn hẳn ở tầng vận hành.

## 3. Ba thứ đáng lấy (đều miễn phí, không phải copy từ gói của họ)

1. **browserforge** (MIT, `pip install browserforge`) làm nguồn identity thứ ba cho engine `camoufox`
   (scraping). Cách dùng đúng: generator chỉ **đề xuất**, mình vẫn **đóng băng** persona vào identity version
   (giữ nguyên bất biến: 1 profile = 1 identity, hash trên payload).
2. **GeoLite2 offline** làm fallback cho bước khớp GEO khi proxy check lỗi mạng. Cần account MaxMind của anh
   (miễn phí) để tải DB; không copy DB trong gói của họ (EULA MaxMind không cho phân phối lại tuỳ tiện).
3. **MCP server** — sau khi có CDP endpoint (P3), thêm 1 lớp MCP là ~1 ngày; cho phép lái profile bằng agent.

## 4. Thứ KHÔNG nên bắt chước

- **Đổi tên binary engine** (`*.kateryna-branded`): Chromium là BSD-3, Camoufox là MPL-2.0 — phân phối bản đã
  sửa dưới tên khác phải kèm NOTICE và công bố phần sửa của MPL. Rủi ro pháp lý không đáng.
  Nếu vendor engine ShardX thì giữ nguyên NOTICE của họ (đã ghi trong `docs/REUSE_MAP.md`).
- **Đóng gói 3,3 GB**: nhồi cả 2 engine vào zip. Mình nên tải engine lần đầu có xác minh sha256.
- **UI Flutter (flet)**: mình đã có web UI + agent, không cần bê.

## 5. Việc cần làm

| Việc | Ai | Ghi chú |
| --- | --- | --- |
| Xoá `KaterynaLogin` + zip sau khi đọc xong (~5 GB) | anh | không cần copy gì từ gói |
| Quyết có dùng **browserforge** cho engine camoufox không | anh | MIT, 1 ngày tích hợp + test |
| Cấp account MaxMind (miễn phí) nếu muốn GeoLite2 offline | anh | em viết script tải + kiểm sha256 |
| Bật/tắt `p0f + UDP relay` | anh đã nói **không dùng proxy của họ** → em để **tắt**, ghi rõ trong UI | engine ShardX vẫn chạy với proxy ngoài bình thường |
