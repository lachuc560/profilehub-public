# Đánh giá ShardBrowser (ShardX) — có tích hợp được gì? (20/11/2026)

Nguồn: https://github.com/ProxyShard/ShardBrowser — MIT, 1.592 sao, cập nhật 10/11/2026.
Đây là bản kế nhiệm của `phuducnguyen/ShardBrowser` (HeroV) đã xem trước đây; giờ do nhóm ShardX (cựu ProxyShard)
phát triển, engine là **Chromium 157.0.8103.50** đã vá.

Em đã **tải engine thật và đo**, không chỉ đọc README. Script trong `spikes/engine_checks/`.

## 1. Đo được gì

Engine tải công khai từ R2 của họ (168 MB, `ShardX-Mac-arm64.zip`), chạy được bằng Playwright:

```
--fingerprint-profile=<file.json>   # persona đầy đủ, không phải seed
```

| Hạng mục | ShardX Chromium 157 | fpc 148 (đang dùng) |
| --- | --- | --- |
| User-Agent | `Chrome/157.0.0.0` | `Chrome/148.0.0.0` |
| Persona | **file JSON đầy đủ**: `navigator`, `client_hints`, `screen`, `window`, `webgl` (vendor/renderer/**max params**/extensions), `webgpu` (limits/features), `audio`, `connection`, `webauthn`, `memory`, `battery`, `media_devices`, `speech`, `noise`, **`tls`** | `--fingerprint=<seed>` — engine tự sinh, không chỉnh được WebGL params |
| WebGL trên máy M4 | khai `Apple M1, ANGLE Metal` (đúng như profile) | khai theo seed, chuỗi Apple thật |
| WebGPU | có trong schema, `navigator.gpu` false khi headless | không có |
| JA3 / JA4 (tls.peet.ws) | `9172025b…` / `t13d1517h2_8daaf6152771_cb7bf5808d99` | `3636fd3b…` / `t13d1516h2_8daaf6152771_d8a2da3f94cd` |
| CreepJS (headless, profile Mac) | lies 0 · **trash: `suspicious gpu`, `suspicious capabilities`** · headless 0% | lies 0 · **trash: đúng 2 mục đó** |
| Sannysoft | pass (`WebDriver: missing`, `PluginArray`, ngôn ngữ theo profile) | pass |
| BrowserLeaks WebRTC (không proxy) | "No Leak" nhưng **Public IP = IP thật** (đúng như mọi engine khi không proxy) | như trên |
| Thư viện thiết bị | **220 profile** (Mac M1–M5, Windows RTX/GTX/Intel/AMD, Linux, Android), có `tls` + `webgpu` | 1 catalog nhỏ, GPU suy từ seed |

## 2. Kết luận thẳng

**Điều đáng giá nhất không phải "antidetect mạnh hơn"** — CreepJS vẫn gắn đúng 2 cờ như engine của mình.
Điều đáng giá là **ba thứ mình đang thiếu**:

1. **Chromium 157** thay vì 148. UA/Client Hints lệch 9 phiên bản Chrome là tell rõ ràng với mọi site
   (và là thứ ta không sửa được bằng config, chỉ bằng engine mới).
2. **Persona dạng file JSON** thay vì seed: kiểm soát được **bộ tham số WebGL**, WebGPU, fonts, audio, TLS.
   Đây là điều kiện cần để sau này khớp allow-list thiết bị thật (CreepJS) — seed-based như fpc thì không thể.
3. **Thư viện 220 thiết bị** kèm `tls` block — dùng trực tiếp làm catalog thiết bị.

**Điều KHÔNG lấy được**:

- `p0f` (giả TCP/SYN-ACK) và **SOCKS5 UDP relay** chỉ có khi đi qua **proxy của ShardX/ProxyShard**.
  9proxy/SOCKS5 thường không có UDP relay ⇒ không hứa được QUIC/HTTP3 "sạch" cho khách.
- Không phải "pass CreepJS": đo thật vẫn 2 cờ.
- Không dùng launcher/Tauri của họ: mình đã có control plane + agent + snapshot + lease; thay vào đó chỉ mượn
  **engine** và **cách thiết kế API**.

## 3. Kế hoạch tích hợp (đề xuất, theo thứ tự)

### P1 — Thêm engine thứ hai `shardx_chromium` (3–5 ngày)
- Viết provider mới theo đúng contract `engines/contract.py` (như `engines/fingerprint_chromium.py`):
  `generate_identity` (dựng JSON persona từ `IdentityRequest` + catalog), `validate_identity`, `engine_for`
  (args `--fingerprint-profile=<tmp>`, `--user-data-dir`, proxy, webrtc policy), `expected_observation`.
- Pin engine: tải từ manifest của họ, **lưu sha256 + version vào `engines/`**, không tải runtime mỗi lần mở.
- Mapping: `IdentityRequest(target_os, locale, timezone, screen, device, seed)` → JSON persona;
  giữ nguyên model seed để uniqueness + hash vẫn tính được (`fingerprint_hash` trên persona JSON).
- Test: dựng persona → launch → probe đọc lại đúng UA/WebGL/timezone; snapshot round-trip; đổi proxy.
- Điều kiện: `check_compat` vẫn bắt persona cùng OS với máy; engine chưa có bản macOS Intel? (kiểm).

### P2 — Nhập thư viện 220 thiết bị (1 ngày)
- `services/devices.py` thêm nguồn thứ hai: `shardx` catalog (MIT, ghi attribution trong `docs/REUSE_MAP.md`).
- Chỉ dùng khi engine = `shardx_chromium`; fpc giữ catalog cũ.

### P3 — CDP endpoint cho profile (1 ngày, độc lập engine)
Học đúng cơ chế của họ: `POST /profiles/{id}/start` trả `cdp.web_socket_debugger_url`, chờ
`DevToolsActivePort` tối đa 30 s, và **chỉ bật CDP khi mở qua API** (UI không bật).
Mình đã có sẵn chỗ: `agent/native_backend.py` (thêm `--remote-debugging-port` + token cục bộ + trả endpoint
qua `/profiles/{id}/runtime`).

### Không làm
- Không thay control plane bằng launcher của họ; không dùng MCP/SDK của họ.
- Không hứa p0f/UDP relay trừ khi khách dùng proxy ShardX.

## 4. Rủi ro cần chủ dự án quyết

| Rủi ro | Ghi chú |
| --- | --- |
| Giấy phép | Launcher MIT; engine là Chromium BSD-3 + patch của họ. Phải giữ `LICENSE`/NOTICE, ghi nguồn engine trong app |
| Kích thước | 387 MB mỗi nền tảng (giải nén) — nhét vào bộ cài Windows local sẽ thành ~150 MB nén; hoặc tải lần đầu |
| Cập nhật engine | Họ đổi build liên tục; mình phải pin + hash + test trước khi bump (đúng như fpc hiện nay) |
| Tính ổn định | Engine tải từ R2 của bên thứ ba; nếu họ đổi URL, bản cài cũ vẫn phải chạy (vendor trong gói) |
| Không giải quyết | CreepJS `suspicious gpu` vẫn còn; TLS chỉ "Chrome-157-shaped", không phải giả mạo tuỳ ý |

## 5. Việc chỉ chủ dự án làm được

1. Quyết định **có đổi engine chính sang ShardX 157** hay giữ fpc 148 (đổi = mở lại bài test toàn bộ + build lại 2 bản cài).
2. Nếu dùng: chấp nhận giấy phép/attribution và việc tải engine từ hạ tầng của họ (hoặc cho phép vendor vào repo nội bộ).
3. Cho biết có dùng proxy ShardX hay không — chỉ khi đó mới có p0f + UDP relay.

## 6. Tiến độ sau khi chủ dự án chốt (20/11/2026)

Đã làm:

- `backend/profilehub/engines/shardx_chromium.py` — provider thứ ba theo đúng contract ADR-004:
  persona JSON (`--fingerprint-profile`), `archive_sha256` pin sẵn (arm64 đo hôm nay), capability đầy đủ
  (`FULL_CONFIG_PIN`, arm64 + amd64, WEBSOCKET BLOCK, OVERLAY_EXPORT), exclusions/lock files như Chromium.
- `migrations/0019_shardx_engine.sql` — mở CHECK constraint cho `engine_build` và `browser_profile`;
  `sync_engine_builds` có tham số `engines` để test nâng cấp cũ không chèn engine mới vào schema cũ.
- `vendor/shardx/fingerprints/` — 220 persona (3.3 MB, MIT) đã vendor; engine 387 MB để ngoài git.
- `scripts/fetch_shardx_engine.py` — tải + sha256 + giải nén vào `vendor/shardx/engine/<version>/`,
  in digest để pin; `--library` để làm mới thư viện.
- `backend/tests/test_engine_shardx.py` — 4 test persona/pin/validate + 1 test **live** (chạy engine thật):
  UA `Chrome/157`, `pl-PL`, `Europe/Warsaw`, renderer ANGLE đúng persona. Live test đã PASS.

Còn lại của P1: cho engine xuất hiện trong UI chọn engine + readiness gate, `check_compat` cho worker
không phải desktop, và nhét engine vào bộ cài (hoặc tải lần đầu có xác minh sha256).

## 7. Chủ dự án chốt lại (20/11/2026)

- Dùng **proxy ngoài** (residential xoay, 5G xoay) — **không dùng proxy của ShardX**.
  ⇒ `p0f` và SOCKS5 UDP relay **để tắt** (chỉ hoạt động qua proxy của họ); engine ShardX vẫn chạy bình thường
  với proxy HTTP/SOCKS5 thường. UI ghi rõ điều này để không ai tưởng đang bật.
- Engine: đổi sang ShardX 157 làm engine chính cho profile tài khoản (fpc 148 giữ làm dự phòng).
- Engine được vendor nội bộ, không tải lúc mở profile.

## 8. Chấm 220 persona (20/11/2026)

Script: `scripts/audit_personas.py` (static + `--live N`). Kết quả đầy đủ: `docs/plan/SHARDX_PERSONA_AUDIT.md`,
danh sách dùng được: `docs/plan/SHARDX_PERSONA_CLEAN.json`.

### Static (đọc JSON, kiểm tính mạch lạc)

| Nhóm | Sạch | Tổng | Ghi chú |
| --- | --- | --- | --- |
| Windows | **120** | 120 | UA/GPU/screen/DPR/TLS khớp nhau |
| macOS | **31** | 31 | |
| Linux | **18** | 19 | 1 cái sai `navigator.platform` (`Linux armv81`) |
| Android | **0** | 50 | **placeholder chưa hoàn chỉnh**: `platform: "Linux armv81"`, `timezone: "auto"`, languages rỗng, screen bị đảo ngang/dọc |
| **Tổng** | **169** | **220** | 77% dùng được ngay |

Provider đã có `_normalise()` sửa các lỗi cơ học đó khi nhập persona, nên nhóm Android không còn bị từ chối
vì lý do kỹ thuật — nhưng vẫn không nên dùng cho profile desktop (mobile persona trên máy desktop là lệch).

### Live (engine thật, CreepJS)

Mẫu 8 persona; Windows chạy lại 2 lần mỗi cái:

| Persona | CreepJS lies | CreepJS trash | headless |
| --- | --- | --- | --- |
| `win-amd-00001114` (×2) | 0 | **[]** | [] |
| `win-nvidia-00002571` (×2) | 0 | **[]** | [] |
| `mac-m1-air13`, `mac-m1-imac24` | 0 | 2 mục (`suspicious gpu`, `suspicious capabilities`) | [] |
| `linux-gt1030`, `linux-gtx1050` | 0 | 2 mục | [] |

**Đây là kết quả quan trọng nhất của cả đợt:** persona **Windows** đi với engine ShardX cho **CreepJS sạch hoàn toàn**
(0 lies, 0 trash, 0 headless) — thứ mà fpc 148 và persona macOS/Linux chưa từng đạt. Lý do: bộ tham số WebGL của
các bản capture Windows nằm trong allow-list thiết bị của CreepJS, còn Apple/Mesa thì không.

Hệ quả vận hành: **profile tài khoản nên mặc định persona Windows** (kể cả khi agent chạy trên macOS — engine
đổi cả font theo persona, đã đo: bề rộng text đổi theo persona chứ không theo host).

### Mở rộng thư viện — làm được, 3 cách

1. **Biến thể từ persona sạch (rẻ nhất, không giới hạn)**: giữ nguyên khối `webgl`/`webgpu`/`tls` đã kiểm, chỉ đổi
   `locale`, `timezone`, `hardware_concurrency`, `screen` theo `IdentityRequest`. Đây chính là việc provider đang làm
   → 120 persona Windows = 120 "bộ GPU thật" × vô số tổ hợp ngôn ngữ/múi giờ. Cần đo lại 1 mẫu để chắc CreepJS vẫn sạch.
2. **Tự capture thêm thiết bị**: Mac M4 của anh + Windows VM + máy nhân viên → thêm GPU/OS thật vào thư viện.
   Viết 1 script capture (webgl params + extensions + webgpu limits + fonts + TLS) chạy trên máy đó.
3. **Chuẩn hoá Android** nếu sau này làm mobile: sửa `platform`, `timezone`, đảo screen, thêm languages — đã có
   `_normalise()`, nhưng mobile persona cần engine mobile thật mới đáng dùng.

## 9. Persona Windows trên máy Mac — cái gì theo persona, cái gì còn theo máy (đo 20/11/2026)

Đo bằng engine thật, hai persona, cùng một máy Mac (M4):

| Tín hiệu | Persona Windows trên macOS | Persona macOS trên macOS | Kết luận |
| --- | --- | --- | --- |
| `navigator.platform` | `Win32` | `MacIntel` | theo persona |
| User-Agent | Windows NT 10.0 | Macintosh | theo persona |
| `screen` / `devicePixelRatio` | 1536×960 / 1.25 | 1280×800 / 2 | theo persona |
| WebGL vendor/renderer | ANGLE (AMD…) | ANGLE (Apple…) | theo persona |
| Bề rộng text theo font | **đổi theo persona** (147.1 ↔ 137.8 px) | | theo persona |
| `screen.colorDepth` / `color-gamut` | 24 / sRGB | 30 / P3 | theo persona |
| **Bề rộng thanh cuộn** | **0 px** (kiểu macOS overlay) | 0 px | **theo máy** |
| **Rasterization text (canvas hash)** | **giống hệt persona macOS** | | **theo máy** |

Thử tắt overlay scrollbar (`--disable-features=OverlayScrollbar`, `FluentScrollbar`) — **không đổi**, Chromium trên
macOS luôn vẽ thanh cuộn overlay. Đây là Tell duy nhất đo được khi giả Windows trên máy Mac.

Hệ quả:

- **Persona Windows + agent Windows** = mạch lạc hoàn toàn (thanh cuộn ~15–17 px, ClearType thật).
- **Persona Windows + agent macOS** = mọi thứ site đọc bằng JS đều là Windows; chỉ 2 thứ còn theo máy
  (thanh cuộn, rasterization). Vẫn sạch CreepJS như đo ở §8.
- **Roaming Mac → Windows**: identity đóng băng theo profile, nên mở lại trên Windows là **máy khớp persona**
  → tell biến mất, cookie/phiên giữ nguyên. Tức di chuyển từ Mac sang Windows làm profile *mạch lạc hơn*, không xấu đi.

## 10. Đã làm 1–5 (20/11/2026) và những chỗ còn tối ưu được

### Đã làm

1. `services/profiles.py`: profile desktop dùng `shardx_chromium` **mặc định persona Windows** (kể cả máy Mac);
   engine cũ vẫn bắt buộc cùng OS với máy (`desktop_os_mismatch` giữ nguyên).
2. UI: banner `Persona: Windows 11 · Máy chạy: macOS` trong form tạo, kèm giải thích; tooltip FP hiện
   `persona · GPU` của bản capture.
3. `_free_persona()`: persona được **ghim lúc tạo profile** và **không trùng trong workspace** (quét
   `fingerprint_summary->>'persona'`); chọn bằng blake2b(seed) trên danh sách sạch, không dùng modulo.
4. Ghi chú cho nhân sự Mac: vẫn dùng persona Windows; nên tạo/mở profile tài khoản trên máy Windows khi có thể
   (2 dấu vết: thanh cuộn overlay + rasterization text).
5. Test: `test_a_shardx_desktop_profile_keeps_a_windows_persona_on_a_mac_machine`,
   `test_two_shardx_profiles_never_claim_the_same_machine`; suite **637 passed, 22 skipped**.

Đo thêm: khởi động engine ShardX **0,46 s** (median 3 lần) vs fpc 148 **0,67 s** — nhanh hơn, không phải đánh đổi.

### Còn tối ưu được (xếp theo giá trị/công sức)

| # | Việc | Vì sao đáng | Công |
| --- | --- | --- | --- |
| 1 | Kiểm live **roaming Mac → Windows** (mở cùng profile trên VM, so `datr` + đo thanh cuộn) | Chứng minh tell biến mất khi máy khớp persona | 2 h (cần VM + engine Windows) |
| 2 | Đo **WebRTC có proxy** trên engine ShardX (hiện mới đo không proxy) | Chính sách WebRTC của engine khác fpc | 1 h |
| 3 | Giảm kích thước engine trong bộ cài: bỏ `locales/*.pak` không dùng (giữ en/vi), cân nhắc `vk_swiftshader` | 387 MB → ~300 MB, bộ cài nhẹ hơn | 2 h |
| 4 | Điền `archive_sha256` cho **amd64** sau khi tải bản Windows | Hiện chỉ pin arm64 | 20 phút |
| 5 | Biến thể persona: giữ `webgl/webgpu/tls`, đổi screen/cores theo `device` | 120 persona × nhiều tổ hợp → không bao giờ hết máy | 2 h + đo lại CreepJS 1 mẫu |
| 6 | Đo kích thước snapshot ShardX vs fpc (roaming 2–4 MB?) | Ảnh hưởng chi phí cloud | 1 h |
| 7 | Tự capture thiết bị (script) để mở rộng thư viện bằng máy thật của công ty | Không phụ thuộc nhà cung cấp | 1 ngày |

## 11. Tối ưu cho Windows + đồng bộ giữa hai máy (20/11/2026)

Bối cảnh chủ dự án chốt: **nhân viên tạo trên Windows**, chủ dự án **mở lại trên macOS**; cần dữ liệu đồng bộ
mà nền tảng không thấy "hai thiết bị khác nhau".

### Sự thật quyết định hướng làm

Bản phát hành của họ **không cùng phiên bản giữa các nền tảng** (đo hôm nay):

| Nền tảng | Archive | Chromium | sha256 |
| --- | --- | --- | --- |
| Windows amd64 | `ShardX-Windows.zip` (206 MB) | **158.0.8127.36** | `4194a699…42f60` |
| macOS arm64 | `ShardX-Mac-arm64.zip` (168 MB) | **157.0.8103.50** | `a4a8f325…de14` |

Cộng với việc thanh cuộn và rasterization vẫn theo máy (§9), mở cùng một profile trên Windows rồi macOS sẽ đổi
**phiên bản trình duyệt** giữa hai lần đăng nhập — đúng tín hiệu "hai thiết bị" cần tránh. Nên phương án đúng
không phải "làm cho hai máy giống nhau" mà là **giữ nguyên một loại máy**.

### Đã làm

1. **Host lock** (migration `0020`): profile ShardX chỉ mở trên worker cùng `host_os` với persona; khác thì
   `host_mismatch` kèm giải thích. Cờ `allow_host_drift` là lối thoát có audit cho trường hợp bất khả kháng.
2. **Engine provisioning** (`engines/provision.py`): máy Windows tự cài engine một lần khi mở profile đầu tiên —
   tải archive, **kiểm sha256**, sai thì xoá và từ chối, đúng thì giải nén vào
   `%LOCALAPPDATA%\ProfileHub\engine\<version>\`. Có `SHARDX_ARCHIVE_DIR` cho mạng nội bộ/air-gap và
   `PROFILEHUB_ENGINE_AUTOFETCH=0` để tắt.
3. **BUILD pin cả hai nền tảng**: `archive_sha256` có amd64 + arm64; UA/Client Hints sinh theo **đúng bản sẽ chạy**
   (Windows 158, macOS 157) nên persona không tự mâu thuẫn với engine.
4. Test: `test_engine_provision.py` (cài đúng, từ chối archive sai, tắt autofetch), `host_drift` test trong
   `test_desktop.py`. Suite **641 passed, 22 skipped**.

### Cách đồng bộ "một thiết bị" đúng nghĩa (khuyến nghị)

| Cách | Kết quả | Ghi chú |
| --- | --- | --- |
| **A. Agent Windows trong Parallels/VM trên Mac của anh**, mở profile ở đó | **Hoàn hảo**: cùng host, cùng bản engine, thanh cuộn/ClearType thật | Đã có VM "Windows 11"; cần cài agent + đăng ký worker `host_os=windows` |
| B. Windows VPS cho vài profile quan trọng | Hoàn hảo, nhưng thêm IP/chi phí | Dùng khi cần IP khác |
| C. Mở native trên Mac (bật `allow_host_drift`) | Persona vẫn Windows nhưng engine 157 + thanh cuộn macOS | Chỉ nên dùng để kiểm tra, không để đăng nhập thật |

Nghĩa là: nhân viên tạo trên Windows → profile thuộc "máy Windows" → anh mở bằng agent trong VM Windows của
anh (song song với Mac), không mở native. Cookie/phiên vẫn đồng bộ qua snapshot; thiết bị không đổi.

## 12. Làm #1 → #5 → #3 (20/11/2026)

### #1 Kiểm roaming Windows — kết quả: bị chặn bởi phần cứng, và đó là thông tin quan trọng

Đã cài engine Windows vào VM Parallels và xác nhận:

| Bước | Kết quả |
| --- | --- |
| Giải nén `ShardX-Windows.zip` (431 MB sau giải nén) | OK |
| `chrome.exe --version` | **`ShardX 158.0.8127.36`** — đúng bản Windows |
| Chạy headless (`--headless=new --dump-dom`) | **treo**, `GPU process exited unexpectedly: exit_code=34` lặp lại |

Nguyên nhân: VM Windows 11 trên Apple Silicon là **ARM**, engine là **x64** — Chromium x64 chạy qua emulation
không khởi động được GPU process. Hệ quả cho kế hoạch: **không thể dùng VM ARM của anh làm "máy Windows"**.
Đường đúng:

1. mở trên **máy Windows x64 thật của nhân viên** (đa số nhân sự), hoặc
2. **Windows VPS x64** (rẻ, IP riêng) cho vài profile quan trọng, hoặc
3. native macOS với `allow_host_drift` — chỉ để kiểm tra, không để đăng nhập thật.

Đo được (không cần GPU): phiên bản engine Windows = 158, khác macOS = 157 ⇒ xác nhận lý do phải có host lock.

### #5 Biến thể persona — xong

Một "máy" giờ là bộ ba **(persona capture, màn hình, số nhân)**, không chỉ tên persona:

- `_free_persona()` nhận `variant` (`1920x1080@8`) và chỉ tái dùng persona khi **variant khác**;
- variant được ghi vào `fingerprint_summary.variant` và `payload._meta.variant`, nên UI/kiểm trùng đọc được;
- 120 persona Windows × các tổ hợp màn hình/CPU đã bốc → không cạn máy cho vài nghìn profile.

### #3 Giảm dung lượng engine — xong, tiết kiệm 48 MB

Đo bên trong archive: Windows 431 MB, trong đó `locales/` **42,9 MB**, `vk_swiftshader` **5,2 MB**.
`engines/provision.py` giờ **tỉ lọc khi cài**: giữ `en-US`, `en-GB`, `vi`; bỏ locale khác, bỏ SwiftShader và
`angledata` (persona giả GPU thì không được phép rơi về software renderer). Tắt bằng
`PROFILEHUB_ENGINE_SLIM=0`. Test: `test_the_install_drops_unused_locales_and_keeps_ours`.

Suite sau cả ba việc: **642 passed, 22 skipped**.
