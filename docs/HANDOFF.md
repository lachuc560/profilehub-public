# Bàn giao ProfileHub (cập nhật 04/11/2026)

Người bàn giao: Claude (Claude Code). Người nhận: AI agent tiếp theo (DeepSeek Harness) cùng Sabo.

Lịch sử:
- 20/10/2026: giao cho Google Antigravity. Antigravity dựng môi trường và chạy test (21/10: thu thập 595 test, không ghi nhận test hỏng), nhưng **không sửa mã nguồn**.
- Mã nguồn trong gói này là bản ngày 20/10.

Đọc `AGENTS.md` trước file này.

## 1. Sản phẩm là gì

Công cụ antidetect nội bộ cho đội của Sabo. Tài khoản cần quản lý: Facebook (10+ page), eBay, Etsy, Poshmark, TikTok Shop.

**Một profile là một "máy giả lập" cố định**, gồm:
- fingerprint riêng: canvas, WebGL, âm thanh, font, CPU, RAM, UA;
- một proxy riêng;
- cookie và dữ liệu lưu trên máy chủ.

**Hướng hiện hành: chế độ desktop** (ADR-006, Sabo chốt 11/10/2026).
- Nhân viên cài agent trên máy Mac/Windows của mình.
- Mỗi profile thuộc một **máy nhà** và chỉ mở trên máy đó. Cửa sổ trình duyệt fingerprint-chromium mở ngay trên máy.
- Mỗi lần đóng (và cứ mỗi `checkpoint_every_s`), dữ liệu được mã hóa và đẩy lên máy chủ; lần mở sau tải về.
- Chuyển máy (admin) hoặc xuất/nhập cookie để chuyển tài khoản sang nơi khác.
- Máy chủ là một VPS nhỏ chạy API, Postgres và kho S3. Không chạy trình duyệt trên VPS.

**Đường "server"** (trình duyệt trong container Linux trên worker, nhân viên xem từ xa) vẫn nằm trong code và test. Nó không phải hướng chính.
- Camoufox chỉ dùng cho scraping về sau và đang tắt với profile mới (`cli.PAUSED_FOR_NEW`).

## 2. Kiến trúc nhanh

```
Trình duyệt web (UI React, web/)  ──HTTPS──▶  API điều phối (FastAPI, backend/profilehub/api/app.py)
                                                 │  Postgres: profile, lease, fencing, vault, audit
                                                 │  Kho S3 (R2/SeaweedFS): snapshot mã hóa
Agent trên máy nhân viên  ──long-poll──▶  Worker API (api/worker_app.py, token theo máy)
  └ agent/worker.py + agent/native_backend.py
      └ tiến trình con: runtime/runner.py  ──▶  fingerprint-chromium (cửa sổ thật, proxy bridge, preflight)
```

**Lệnh "Mở":**
1. `placement.request_open` kiểm tra profile chỉ mở trên máy nhà, do chủ máy bấm.
2. Coordinator cấp lease cùng fencing token, gửi lệnh `start` cho agent của máy đó.
3. Agent nhận khóa dữ liệu theo operation và URL ký sẵn, rồi staged restore vào thư mục mới.
4. Runner mở trình duyệt, qua preflight egress, báo READY.

**Lệnh "Đóng":**
1. Runner qua barrier đóng, ghi receipt và `ph-cookies.json`.
2. Agent pack thư mục, seal bằng DEK, upload, commit, gửi stop proof, rồi xóa thư mục trên máy.

## 3. Trạng thái

| Phần | Trạng thái | Bằng chứng |
| --- | --- | --- |
| M1: profile, proxy, vault, phân quyền, nhóm, audit, UI | Xong DEV | `tests/test_api_m1.py`, `test_vault.py` |
| P1: proxy riêng từng tài khoản, kiểm proxy thật, fingerprint không trùng | **Xong DEV 04/11** | `tests/test_proxies_p1.py` (18 test), migration `0016` |
| M2: kênh worker, placement, hàng đợi, identity, đóng khi rảnh | Xong DEV (đường server) | `spikes/m2_e2e/e2e.py` 14/14 |
| M2-7…10: mẫu cấu hình máy, tạo hàng loạt, trang mở sẵn, vai trò engine | Xong DEV | `test_devices.py`, `test_profile_batch.py` |
| D1: đo fpc 148 chạy trực tiếp trên macOS | Xong | `spikes/desktop_d1/` |
| D2: agent desktop, máy nhà, UI "Chạy trên" | Xong DEV (macOS) | `spikes/desktop_d2/e2e.py` 17/17, `tests/test_desktop.py` |
| D3: chuyển máy, xuất/nhập cookie | Xong DEV (macOS) | `spikes/desktop_d3/e2e.py` 18/18 (2 lần), `tests/test_cookies.py` |
| D4: gói cài, ghép máy, bản Windows | **Một phần 04/11**: `.app` Mac (Python nhúng + dashboard); **agent Windows 11 chạy thật trong Parallels**: đăng ký, boot id registry, sinh identity + r0 | `scripts/build_app_macos.py`, `platform_ops.py`, `docs/plan/PACKAGING.md` §2b |
| D5: VPS, Tunnel, probe HTTPS, script dựng môi trường | **Chưa làm** | §6 |

**Lần kiểm gần nhất:**
- 11/10/2026: pytest 574 đạt, 21 bỏ qua; `pnpm tsc` và `pnpm build` đạt.
- 20/10/2026: Docker Desktop tắt, nên các test cần Postgres báo lỗi kết nối (193 error); 381 test còn lại đạt. Bật Docker rồi chạy lại.
- 21/10/2026 (bản của Antigravity, Docker bật): 595 test thu thập, không ghi nhận test hỏng.
- 04/11/2026 (DeepSeek Harness, môi trường dựng lại bằng `scripts/dev_setup.py`): pytest **619 đạt, 21 bỏ qua**;
  `pnpm tsc` và `pnpm build` đạt. D5-1 xong: `.dev/` mới, Postgres `ph-pg-dev` + SeaweedFS `ph-s3-dev`,
  `backend/.venv` (extras engines/store/dev), `web/node_modules`, migration tới `0016`, fpc 148 tải + kiểm sha256 vào
  `.dev/engines/fpc-148-macos/Chromium.app` (báo version 148.0.7778.215).
- 04/11/2026: gói Mac `.app` dựng bằng `scripts/build_app_macos.py` (Python nhúng, dashboard phục vụ cùng origin),
  `--check` và mở cổng thử đều đạt; chi tiết `docs/plan/PACKAGING.md`.
- 04/11/2026: **D3 E2E 18/18 đạt trên macOS sau khi port Windows** (đổi journal/grant/store/runner sang
  `platform_ops`), tức refactor không làm hỏng luồng mở/đóng/chuyển máy trên Mac.
- 04/11/2026: **D3 E2E 18/18 đạt trên macOS** với nhân fpc 148 thật (`spikes/desktop_d3/e2e.py`), gồm tạo profile
  với seed mới, mở/đóng, chuyển mac-a → mac-b, xuất/nhập cookie, và bước "không lộ bí mật trong log/audit".

Chưa commit gì (repo git chưa có commit nào). Prompt giao việc: `docs/plan/HANDOFF_PROMPT.md`.

## 4. Chạy trên Mac của Sabo

Môi trường DEV đã có sẵn trong `profilehub/.dev/` (không nằm trong bản zip):
- `profilehub.env`: URL Postgres, khóa S3, đường master key;
- mật khẩu DEV;
- `engines/fpc-148-macos/Chromium.app`: bản macOS arm64 của fpc 148.
  - Nguồn: `https://github.com/adryfish/fingerprint-chromium/releases/download/148.0.7778.215/ungoogled-chromium_148.0.7778.215-1.1_macos.dmg`
  - sha256: `b72f091e2e1a7583eed389c4b8e3534ed355e568af8c8bbf8fc30a25e23ca679`

1. Bật Docker Desktop. Container `ph-pg-dev` (postgres:16, 127.0.0.1:55432) và `ph-s3-dev` (SeaweedFS, 127.0.0.1:58333) phải chạy.
2. Test backend: `cd backend && PYTHONPATH=. .venv/bin/python -m pytest -q`.
3. Bộ DEV desktop: `PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d2/dev_stack.py`.
   - Bộ này dựng DB mới, 2 agent (`mac-sabo` cửa sổ thật, `mac-qa` cửa sổ ngoài màn hình) và proxy test trong Docker.
   - Đăng nhập bằng file ở `spikes/desktop_d2/dev-stack/secrets/`:
     - `admin.login`: đăng ký TOTP ở lần đầu;
     - `qa-admin.login`: có sẵn seed TOTP để kiểm tự động.
4. UI: `cd web && pnpm dev --mode m2 --port 5174`, rồi mở http://localhost:5174.
5. E2E:
   - `spikes/desktop_d2/e2e.py` dùng mạng test `phslice-*`, **trùng với bộ DEV**: tắt bộ DEV trước khi chạy.
   - `spikes/desktop_d3/e2e.py` dùng mạng riêng `phd3-*`, chạy song song được.
   - Cả hai cần biến môi trường `FPC_MAC_APP` trỏ tới Chromium.app.

**Máy mới:** chưa có script dựng `.dev/`; đây là việc D5-1.
- Cần Postgres 16, một kho S3 (SeaweedFS/MinIO/R2), file env với các biến trong `backend/profilehub/config.py`, và master key 32 byte dạng base64 (mode 600).
- Cần bản fpc 148 đúng sha256: Linux/Windows lấy từ `runtime/engines.lock`; bản macOS lấy từ release `148.0.7778.215` của adryfish/fingerprint-chromium.

## 5. Lưu ý kỹ thuật đã gặp (đừng giẫm lại)

**Engine fpc**
- **Ghim bản 148.0.7778.215.** Bản 150.0.7871.186 crash khi vẽ emoji (28/30 lần). Cổng kiểm khi nâng cấp: `spikes/engine_checks/emoji_crash.py`.
- Bản macOS của fpc 148 chỉ có arm64; Mac chip Intel không chạy được.
- Trên macOS, tên GPU WebGL vẫn đổi theo seed (đã đo). Màn hình, font và giọng đọc là của máy thật, nên persona luôn trùng hệ điều hành của máy (`check_compat`).

**Fingerprint (đo 04/11/2026, `spikes/fingerprint_check/`)**
- Cùng identity do sản phẩm sinh, mở bằng fpc 148: canvas **4/4 khác nhau**, WebGL renderer đổi theo seed,
  `navigator.webdriver` = false, không thấy dấu CDP.
- **Audio KHÔNG đi theo seed**: `OfflineAudioContext` cho ra từng bit giống nhau giữa hai seed khác nhau (đo
  lại 3 lần, có lần lặp cùng seed để chắc). 6 seed → chỉ 4 giá trị audio khác nhau (2 cặp trùng), trong khi
  canvas 6/6 khác. Hai profile trên cùng máy có thể trùng dấu âm thanh.
  Chưa sửa; hướng xử lý ở `spikes/fingerprint_check/README.md`. **fpc 150 không có bản macOS** (chỉ Windows +
  Linux, kiểm 04/11), nên thử 150 phải làm trên máy Windows hoặc VPS Linux — chưa làm được trên Mac này.
- Persona phải cùng hệ điều hành với máy đang mở (persona Windows trên Mac lộ thanh cuộn 0 px và font macOS —
  probe báo `scrollbar_width`).

**Đồng hồ và grant**
- `time.monotonic` trên macOS dừng khi máy ngủ. Agent và runner dùng chung `CLOCK_MONOTONIC` (`runtime/grant.SUSPEND_CLOCK`); boot id lấy từ `kern.bootsessionuuid`.
- Chromium trên Mac tắt mất 2–20 giây. Agent vẫn đẩy grant trong lúc runner đóng và chỉ `release_runner` sau CLOSED (`agent/worker.py`); nếu không, deadman giết runner và phiên thành không sạch.

**Cookie khi chuyển máy**
- Windows mã hóa kho cookie bằng DPAPI, gắn với máy.
- Vì vậy mỗi lần đóng, runner ghi `ph-cookies.json` (`runtime/portable.py`). Trên máy khác, runner xóa `Default/Cookies` và `os_crypt` trong Local State rồi nạp lại cookie từ file đó.
- **Chưa đo trên Windows.**

**Proxy**
- Mỗi endpoint proxy (giao thức, host, port, user) là duy nhất trong một workspace. Một proxy chỉ gắn một profile.
- Playwright `storage_state()` chỉ biết các origin đã mở trong phiên. Checkpoint có xử lý điều này: xem `runner.h_overlay` và ADR-003.

**Môi trường DEV**
- Không gọi `page.close()` mà không có timeout. fpc có thể treo sau `goto(wait_until=commit)`; dùng `runner.close_page`.
- jsonb làm sai số float rất lớn, nên identity được lưu dạng text canonical (`coordinator/identity.py`).
- macOS chặn preview server đọc `~/Documents` (TCC): chạy Vite từ terminal rồi mở trình duyệt tới địa chỉ đó.

## 6. Việc còn lại, theo thứ tự (kèm tiêu chí xong)

**D4: bản Windows và gói cài** (Mac `.app` đã có: `scripts/build_app_macos.py`, xem `docs/plan/PACKAGING.md`) (cần một máy Windows thật để thử)
1. Port agent sang Windows:
   - `agent/journal.py` dùng `fcntl` và `killpg`: chuyển sang `msvcrt.locking`, tắt cây tiến trình bằng psutil hoặc Job Object.
   - `runner.write_atomic` fsync thư mục: bỏ qua trên Windows.
   - `grant.kernel_boot_id`: đọc BootId trong registry `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters`.
   - Kiểm đồng hồ có đếm thời gian ngủ không.
   - `native_backend.executable_version` cho `chrome.exe`.
   - Xong khi `spikes/desktop_d2/e2e.py` và `desktop_d3/e2e.py` (bản chuyển sang Windows) đạt trên Windows thật, và chuyển máy Windows → Windows vẫn còn đăng nhập (DPAPI).
2. Ghép máy từ UI:
   - Admin hoặc nhân viên bấm "Thêm máy này", nhận mã ghép ngắn hạn.
   - Agent đổi mã lấy token theo máy (lưu mode 600 hoặc Keychain/Credential Manager).
   - Thu hồi được. Có audit.
3. Gói cài:
   - Mac: `.app` có Python nhúng (python-build-standalone), tải fpc kèm kiểm sha256, tự chạy khi đăng nhập máy.
   - Windows: zip hoặc trình cài tương tự.
   - Có nút "Đóng hết rồi thoát" để không bỏ dở profile đang mở.
   - Xong khi một nhân viên cài, ghép máy và mở profile mà không cần dòng lệnh.
4. Dấu phần cứng:
   - Mỗi lần mở, ghi màn hình, DPR, bản hệ điều hành và hash danh sách font.
   - Khi chuyển máy, hộp thoại so sánh hai máy và cảnh báo phần khác.
5. Cho phép nhân viên tự tạo profile trên máy mình. Hiện `profiles.create` chỉ cho admin; cần thêm cờ quyền.

**D5: máy chủ**
1. `scripts/dev_setup.py`: dựng Postgres, kho S3 và `.dev/` trên máy mới, idempotent, không in bí mật.
2. Docker Compose cho VPS (API, worker API, scheduler, Postgres, backup), ra ngoài qua Cloudflare Tunnel. Worker API không lộ ra Internet công khai; agent kết nối qua Tunnel kèm token.
3. Probe egress HTTPS (Cloudflare Worker trên workers.dev) cho preflight `scope = "production"`; agent đo IP đi thẳng của máy (`native_backend.direct_ips`).
4. Sao lưu Postgres và snapshot sang R2. Có bài tập khôi phục.

**P1: proxy riêng cho từng tài khoản** — **Xong DEV 04/11/2026**, còn phần cần proxy thật của anh.
- Đã có:
  - `POST /proxies/bulk` (tối đa 500 dòng/lần): nhận `scheme://user:pass@host:port`, `host:port:user:pass`, `socks5h`;
    mỗi dòng trả kết quả riêng (dòng hỏng không làm mất 99 dòng còn lại), kèm `provider`, `kind`
    (datacenter/isp/residential/mobile), `rotation`, `expires_at`, `label_prefix`.
  - `POST /proxies/{id}/check` và `POST /proxies/check` (tối đa 50): kiểm **qua chính proxy đó**, lấy IP thoát,
    quốc gia, múi giờ, độ trễ; ghi `proxy_check` (via=`manual`), cập nhật `fail_streak`; lần kiểm OK đầu tiên
    điền `expected_country` nếu proxy chưa có. Mặc định: `https://api.ipify.org?format=json` + `http://ip-api.com/json/{ip}`;
    đổi bằng `PROFILEHUB_PROXY_PROBE_IP_URL` / `_GEO_URL` / `_TIMEOUT`. SOCKS5 dùng `socks5h` (DNS đi qua proxy).
  - `POST /proxies/assign`: gán hàng loạt; không truyền `proxy_ids` thì bốc **ngẫu nhiên** proxy trống (ưu tiên cùng
    quốc gia với locale của profile, không có thì lấy proxy trống bất kỳ và cảnh báo lệch). Profile đang mở bị bỏ qua.
  - `POST /profiles/{id}/proxy` (gắn/thay) và `DELETE .../proxy`: chỉ khi profile **đóng**, có audit
    `proxy.replace` kèm câu cảnh báo "đổi IP có thể khiến nền tảng yêu cầu xác minh".
  - Cảnh báo lệch geo (hiện trên cả proxy và profile): `proxy_timezone_mismatch`, `proxy_language_mismatch`,
    `proxy_region_mismatch`, `proxy_expired`, `proxy_expiring`, `proxy_dead` (2 lần lỗi liên tiếp), `proxy_never_checked`.
  - UI Proxy: nút "Kiểm tra" từng dòng và "Kiểm trang này", nút "Gán cho profile trống", chọn nhà cung cấp /
    loại proxy / kiểu xoay khi dán hàng loạt, cột quốc gia + IP thoát + độ trễ + cảnh báo.
- Còn lại (cần anh): cắm tài khoản 9proxy (hoặc danh sách proxy thật) rồi kiểm 100 proxy thật một lần để chốt
  tiêu chí "100 proxy dán một lần → gán cho 100 profile". DEV không có proxy thật; test dùng probe giả.
- **Không** làm: xoay proxy tự động để né kiểm tra của nền tảng (§7). `rotation` ở đây là thuộc tính của endpoint
  do nhà cung cấp bán, không phải thứ công cụ tự đổi sau lưng nền tảng.

**P1c: mẫu theo nền tảng** — xong 04/11. `GET /presets`, 6 mẫu (eBay/Etsy/Poshmark/Facebook VN-US/TikTok US),
form tạo profile có dải "Một bấm theo chợ", `preset` nhận ở cả tạo lẻ và tạo lô.

**P1b: fingerprint riêng, không trùng** — **Xong DEV 04/11/2026**.
- `browser_profile.fingerprint_seed` (1..2^31-1) do control plane bốc qua `services/fingerprints.py`, unique theo
  workspace; seed được truyền `--seed` xuống `gen_identity` nên persona (canvas/WebGL/audio/font/rect noise) là
  duy nhất cho từng profile; hai profile không thể trùng seed (DB chặn).
- Sau khi worker nhận identity: lưu `fingerprint_hash` + `fingerprint_summary` (OS, màn hình, nhân, brand,
  platform_version, locale, timezone, UA dự kiến). UI hiện chip `FP xxxx` cạnh tên profile, hover ra full specs.
- `fingerprints.duplicates()` báo các profile trùng **cấu hình thô** (cùng máy cùng đời) — chỉ báo, không chặn,
  vì hai máy thật giống nhau là bình thường; cái không bao giờ trùng là noise/seed.
- Camoufox bỏ qua seed (vẫn bị `PAUSED_FOR_NEW`), nên bảo đảm này áp cho engine đang dùng (fingerprint-chromium).

**Android từ xa (GeeLark/redroid)**: khảo sát + khuyến nghị ở `docs/plan/CLOUD_PHONE_OPTIONS.md`
(chưa chốt ADR; cần anh quyết mua hay tự dựng). Tóm tắt: mua GeeLark rental ~$29,9/máy/tháng;
tự dựng redroid 25–35 người-ngày và **trượt Play Integrity**; đề xuất mô hình dữ liệu
`worker(worker_class='android_cloud')` + `android_device` + `profile_android_binding` (không đặt tên bảng `device`).

**P2: tự động đăng bài và video lên Facebook, TikTok qua API chính thức** (Sabo yêu cầu 20/10/2026)
- Kênh:
  - **Facebook Page:** Meta Graph API (bài viết, ảnh, video, Reels của Page), quyền `pages_manage_posts`, `pages_read_engagement`, `publish_video`.
  - **TikTok:** Content Posting API (Direct Post). App chưa qua audit của TikTok chỉ đăng được ở chế độ riêng tư.
  - Đọc tài liệu chính thức hiện hành trước khi code; không đoán endpoint.
- Sabo tự tạo app trên Meta Developers và TikTok for Developers. Client secret và token ghi vào `~/.secrets/profilehub.env`. Token của Page/tài khoản lưu trong vault (thêm loại secret mới).
- Module `publishing`:
  - kênh gắn với profile hoặc tài khoản;
  - thư viện media trên S3;
  - bài theo lịch (giờ đăng, múi giờ, chú thích, hashtag);
  - hàng đợi có trạng thái (nháp → chờ duyệt → đã lên lịch → đã đăng / lỗi), thử lại có giới hạn, tôn trọng rate limit;
  - admin duyệt trước khi đăng;
  - audit mọi lần đăng;
  - UI lịch đăng.
- **Không** đăng bằng cách điều khiển trình duyệt trong profile. **Không** đăng lên trang thật khi phát triển: dùng Page test, app ở chế độ development, và chế độ riêng tư của TikTok.
- Xong khi: một video lên lịch được đăng đúng giờ lên Page test; lỗi token hết hạn hiện rõ trên UI; có test với HTTP giả lập.

## 6b. Định vị so với sản phẩm thương mại

`docs/plan/ANTIDETECT_COMPETITORS.md` (04/11/2026, số liệu fetch từ trang chính thức): Dolphin{anty}, GoLogin,
Multilogin, kèm AdsPower/Octo làm mốc giá. Ba điểm dùng được khi bán:

- **Audit + lease/fencing là khác biệt kiến trúc**, không phải tính năng nhỏ: Multilogin còn ghi audit là "Soon",
  Dolphin chỉ chặn mở song song, không sản phẩm nào bán "profile gắn máy + lease".
- **Không ai che TLS/JA3**; Multilogin nói thẳng. Đừng hứa che.
- **Trùng cấu hình thô không phải lỗi**: Dolphin và Multilogin viết vậy trong docs; chỉ seed/noise mới phải unique.

Thứ tự việc còn lại để bán cho công ty (10 việc, 63–88 người-ngày; P0 ≈ 33–45 ngày) ở §10 của file đó.
P0-1 (gói cài Mac) đã xong một phần bằng `scripts/build_app_macos.py`.

## 7. Không làm (quyết định của dự án)

- **Bot giả hành vi người:** tự động lướt, like, comment, xem, kết bạn để "nuôi" tài khoản, hoặc tạo cookie hành vi giả.
  - Lý do: vi phạm chính sách hành vi không xác thực của Meta/TikTok, và dễ khiến cả cụm tài khoản bị khóa cùng lúc.
  - Thay vào đó: nhân viên tự dùng tài khoản; công cụ lo trang mở sẵn, lịch đăng qua API, và nhập cookie từ phiên thật.
- Giải CAPTCHA tự động. Xoay tài khoản hoặc proxy để né hạn chế.
- CloakBrowser: binary đóng, bản mới cần thuê bao và gọi về máy chủ cấp phép.
