# So sánh ba trình duyệt antidetect thương mại — Dolphin{anty}, GoLogin, Multilogin

> Mục đích: so sánh để định vị ProfileHub khi bán cho công ty. Ngày: **04/11/2026**.
> Nguồn: chỉ trang chính thức, fetch trực tiếp trong ngày (danh sách ở §11). Không dùng bài blog bên thứ ba.
> Quy ước: **số chỉ ghi khi fetch được**. Không fetch được → ghi `chưa kiểm chứng`, không suy đoán.
> Ký hiệu: ✅ có, tài liệu nêu rõ · ⚠️ có nhưng hạn chế / tài liệu không đủ · ❌ không có · `chưa kiểm chứng` = không tìm thấy trên trang chính thức.

## 1. Tổng quan và định vị

| | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Định vị | Antidetect + hệ sinh thái riêng (cloud, parser, agent) cho team ads/social — [tarifs](https://dolphin-anty.com/tarifs/) | Antidetect + Cloud Browser + Cloud Android + Web Unlocker, nghiêng scraping/automation — [pricing](https://gologin.com/pricing/) | Nền tảng multi-account: browser + cloud phone Android + proxy built-in, định vị agency — [pricing](https://multilogin.com/pricing/) |
| Nhân trình duyệt | Anty (Chromium, tự cập nhật; **không công bố số phiên bản**) — [browser update](https://docs.dolphin-anty.com/en/faq/browser-version-update) | Orbita (Chromium; tài liệu nêu mốc 150, chưa nêu số mới nhất) — [Orbita](https://gologin.com/docs/orbita-browser) | **Mimic core 156** (03/11/2026) + Stealthfox Firefox 146 (legacy) — [release notes](https://multilogin.com/release-notes/) |
| Nền tảng app | Windows 10+, macOS 13+, Ubuntu 22.04+ — [sysreq](https://docs.dolphin-anty.com/en/getting-started/dolphin-anty-system-requirements-for-pc) | Win10/11, Server 2016, macOS 12–27, Ubuntu/Mint, Android, iOS 17+, web — [platforms](https://gologin.com/docs/getting-started/setup/supported-platforms-installation) | Win10+, macOS 14+, Ubuntu 22+ (không ARM Windows, không điện thoại) — [sysreq](https://multilogin.com/help/en_US/start/minimum-system-requirements) |
| Gói trả phí rẻ nhất | $10/tháng, 20 profile | $9/tháng, 10 profile | $11/tháng, 10 profile |
| $/profile ở 100 profile | $0.89 | $0.39 | $0.40 |
| $/profile ở 1.000 profile | $0.299 | $0.179 | $0.185 |
| Điểm mạnh theo tài liệu | Scenario Builder (RPA) + Cookie Robot + chia sẻ theo profile/folder/quyền | API/SDK/MCP dày nhất, Cloud Browser, app Android/iOS, Web Unlocker | Cloud phone thật + proxy built-in + seat không giới hạn gói Business |

Ba câu chốt:
1. **Dolphin bán quy trình**, không bán fingerprint: Scenario Builder + Cookie Robot + chia sẻ theo quyền là thứ team ads trả tiền.
2. **GoLogin bán API và hạ tầng**: REST/SDK/MCP + Cloud Browser + Cloud Android, giá/profile rẻ nhất trong ba sản phẩm này ở mốc 1.000 profile.
3. **Multilogin bán "một tài khoản = một thiết bị"**: cloud phone Android thật + proxy built-in + seat không giới hạn, đắt hơn nhưng gom được cả mobile và web.

## 2. Đóng gói và ứng dụng desktop

| Hạng mục | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Người dùng cài gì | App riêng (Win/macOS/Linux) + **bộ Chromium tải riêng** vào thư mục `browser` của app | App riêng + **Orbita tải riêng** vào `~/.gologin/browser/orbita-browser-<ver>` | App desktop **Multilogin 12.16** + core Mimic tải riêng; có bản web (cần agent) và Docker cho Linux |
| Shell Electron? | `chưa kiểm chứng` (tài liệu không nêu; chỉ nêu app + binary trình duyệt riêng) | `chưa kiểm chứng` | `chưa kiểm chứng` |
| Trình duyệt là binary riêng? | ✅ thư mục `browser` trong `%appdata%/Roaming/dolphin_anty`, `~/Library/Application Support/dolphin_anty`, `~/.config/dolphin_anty` — [docs](https://docs.dolphin-anty.com/en/faq/browser-version-update) | ✅ `~/.gologin/browser/orbita-browser-<ver>`, mỗi phiên bản một thư mục — [platforms](https://gologin.com/docs/getting-started/setup/supported-platforms-installation) | ✅ core tải về, áp dụng khi mở profile — [core](https://multilogin.com/help/en_US/browser-profile-setup/core-updates-and-how-they-work) |
| Tự cập nhật | ✅ app **và** browser tự cập nhật; không tải được bản cũ — [FAQ](https://docs.dolphin-anty.com/en/faq/application) | ✅ tải nền, **không tắt được**; profile cũ **không** tự lên bản mới (phải Update browser) — [updates](https://gologin.com/docs/general/updating-the-gologin-app) | ✅ core tự áp khi mở; phát hành chậm 1–2 tuần sau Chrome để test — [core](https://multilogin.com/help/en_US/browser-profile-setup/core-updates-and-how-they-work) |
| macOS / Windows / Linux | ✅ / ✅ / ✅ (Ubuntu 22.04+) | ✅ / ✅ / ✅ (Ubuntu, Mint) + Android + iOS 17+ | ✅ / ✅ / ✅ (Ubuntu 22+) |
| RAM mỗi profile | `chưa kiểm chứng` — docs nêu tối thiểu 2 GB và ví dụ 5 profile trên máy 8 GB, "tải như Chrome" | `chưa kiểm chứng` — docs chỉ nêu tối thiểu 4 GB | `chưa kiểm chứng` — docs chỉ nêu tối thiểu 4 GB + 1 GB đĩa + cần GUI |
| Headless | ✅ `?headless=1` ([API](https://docs.dolphin-anty.com/en/api/basic-automation-dolphin-anty)), Script Builder và Cookie Robot có chế độ headless | ✅ `extra_params: ['--headless']` ([headless](https://gologin.com/docs/api-reference/introduction/headless)) | ✅ `headless_mode=true` / `is_headless` ([headless](https://multilogin.com/help/en_US/getting-started-with-multilogin-x-automation/how-to-use-headless-mode)) |
| API automation | Local API `http://localhost:3001/v1.0` + Remote API `dolphin-anty-api.com`, 1.500 RPM | REST `https://api.gologin.com` + SDK npm/pip + MCP + CLI, 300–1.200 RPM theo gói | `launcher.mlx.yt:45001/api/v2` + CLI + Script runner + Postman, 50–100 RPM |

## 3. Bề mặt fingerprint

| Tín hiệu | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Canvas | **Real (mặc định)** / Off / Noise (noise cố định theo profile) — [fp](https://docs.dolphin-anty.com/en/working-with-fingerprints/digital-fingerprint-and-profile-settings-in-dolphin-anty) | Mask / Off / Add noise — [settings](https://gologin.com/docs/profile-fingerprint-settings) | **Real (mặc định)** / Noise / Disabled — [fp](https://multilogin.com/help/en_US/browser-profile-setup/profile-settings-fingerprint-section) |
| WebGL | Off / Noise; docs khuyến nghị để Real vì WebGL bị cắt theo card | Mask | **Noise (mặc định)** cho "WebGL graphics" |
| WebGL vendor/renderer | Real / **Manual**, kiểm theo bảng cấu hình phần cứng thật | Tự cấu hình theo OS | **Metadata masked (mặc định)** + custom Vendor/Device |
| Audio (AudioContext) | Real / **Noise** | Mask | **Real (mặc định)** / Noise |
| Fonts | Bộ font thật theo OS, chọn Manual được | Mask, "tổ hợp thực tế theo OS" | **Masked (mặc định)**, thừa nhận 2 profile có thể trùng font hash |
| Client rects | Real / **Noise** | Có (ClientRects) | **Không thấy trong tài liệu** |
| WebGPU | ✅ Off / On, phụ thuộc WebGL info ([fp](https://docs.dolphin-anty.com/en/working-with-fingerprints/digital-fingerprint-and-profile-settings-in-dolphin-anty)) | `chưa kiểm chứng` (không nêu) | ✅ che metadata WebGPU; **tham số thủ công không hỗ trợ trên Linux** |
| Timezone / locale | Auto theo proxy hoặc Manual | Auto theo IP (khuyến nghị) | **Masked theo proxy** / Custom / Real |
| Geolocation | Auto theo IP / Manual (lat, long, accuracy 1–100) | Theo IP, 3 chế độ Prompt/Allow/Block | Masked / Custom / Real |
| WebRTC | 5 chế độ: Off, Real, Without UDP, Altered, Manual | 2 chế độ: theo IP, Off | 4 chế độ: **Masked (mặc định)**, Custom, Real, Disabled |
| UA / client hints | UA theo OS + Chrome core, sửa tay được | UA, Orbita version, Platform | UA, Platform (Navigator masked); **client hints không nêu** |
| Screen | Real / Manual | Có | **Masked (mặc định)** / Custom / Real |
| hardwareConcurrency | ✅ ("Processor") | ✅ ("CPU threads") | ✅ ("HardwareConcurrency") |
| deviceMemory | ✅ ("memory", ràng buộc với số nhân) | ✅ ("RAM") | **Không nêu** |
| Media devices | Real / Manual 0–3 | Mask video/audio in/out | **Real (mặc định)** / Masked / Custom 0–1 camera, 1–4 mic, 1–4 output |
| Do Not Track | ✅ (mặc định Off) | ✅ DoNotTrack | **Không nêu** |
| Ports | Real / **Block** danh sách (mặc định chặn 3389, 5938…) | `chưa kiểm chứng` | **Masked (mặc định)** + whitelist port |
| TLS / JA3 | `chưa kiểm chứng` (không nêu) | `chưa kiểm chứng` | ❌ tự nhận "không che được TCP/IP fingerprint bằng setting trình duyệt" — [TCP/IP](https://multilogin.com/help/en_US/browser-fingerprints/tcp-ip-fingerprint) |
| Khác | MAC address, device name, cờ command-line, ẩn tên profile trên thanh địa chỉ | Fonts/CPU/RAM/DoNotTrack | OSCPU (cho Stealthfox) |
| Có cam kết "không profile nào trùng fingerprint"? | **Ngược lại**: docs nói profile trùng nhau là bình thường, đừng làm quá unique | ✅ pricing ghi "Each browser profile gets its own **unique** fingerprint" — [pricing](https://gologin.com/pricing/) | **Ngược lại**: "hai profile trùng một giá trị là bình thường", có bài "Why Multilogin doesn't mask every browser fingerprint value" — [article](https://multilogin.com/help/en_US/browser-fingerprints/the-truth-about-fingerprint-mismatches) |

## 4. Proxy

| Hạng mục | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Giao thức | HTTP, SOCKS5, **SOCKS4, SSH** — [tarifs](https://dolphin-anty.com/tarifs/) | HTTP/HTTPS, SOCKS4/5 — [protocols](https://gologin.com/docs/proxy-protocols) | HTTP, HTTPS, SOCKS5 — [proxy](https://multilogin.com/help/en_US/browser-profile-setup/profile-settings-proxy-section) |
| Nhập hàng loạt | ✅ Bulk Panel (chỉ gói trả phí), 3 định dạng `host:port`, `host:port:login:pass`, `login:pass@host:port` — [add](https://docs.dolphin-anty.com/en/working-with-proxies/how-to-add-a-proxy-in-dolphin-anty) | ✅ API `Create multiple proxies` — [API](https://gologin.com/docs/api-reference/proxy/create-multiple-proxies) | ✅ Proxy template + API |
| Gắn theo profile | ✅ 1 proxy / profile | ✅ | ✅ (kể cả template gán hàng loạt) |
| Kiểm proxy | ✅ nút check: kết nối + geolocation + timezone — [check](https://docs.dolphin-anty.com/en/working-with-proxies/check-proxy-in-dolphin-anty) | ✅ proxy check | ✅ "Check proxy" từng cái, có auto-refresh IP khi fail |
| Xoay IP | ✅ "Link to change IP" của nhà cung cấp (nút đổi IP trên màn hình profile) | ✅ static vs rotating (built-in) | ✅ built-in rotate 60–86.400 giây, refresh tay |
| Proxy đi kèm gói | ❌ (chỉ tích hợp nhà cung cấp đối tác) | ✅ 2 GB traffic residential (`includedTrafficGb: 2`) + bán thêm | ✅ 1–10 GB/tháng + bán theo GB ($2.275/GB bulk) |
| Proxy mobile | ✅ qua nhà cung cấp đối tác (9proxy, ASocks, ResiProx…) | ✅ built-in mobile | ✅ built-in mobile + ISP, 30M+ IP, 150+ quốc gia, 1.400+ thành phố |

## 5. Nhóm, phân quyền, cộng tác

| Hạng mục | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Vai trò | Admin / Teamlead / User — [teamwork](https://docs.dolphin-anty.com/en/teamwork/teamwork-in-dolphin-anty) | 4 mức: Can run / Can edit / Folder full access / Workspace full access — [team](https://gologin.com/docs/general/team-collaboration/team-members) | Owner / Manager / Operator / Starter — [team](https://multilogin.com/help/en_US/workspace-team-management) |
| Chuyển profile giữa người | ✅ Transfer + Share (cấp quyền theo profile), transfer Paid→Paid/Free | ✅ share/transfer profile + folder, transfer qua workspace | ✅ Transfer 10 profile/lần, nhận trong 48h, chỉ owner, Pro 20+ |
| Audit log | ✅ (bảng so sánh đánh dấu ở cả 5 gói) — [tarifs](https://dolphin-anty.com/tarifs/) | `chưa kiểm chứng` | ❌ pricing ghi "Workspace activity logs — **Soon**" |
| Thư viện/đồng bộ chung | Cloud sync + share folder/proxy/scenario/bookmark | Workspace + folder, cloud sync | Folder riêng cho browser và cloud phone, cloud/local storage |
| Trạng thái / tag / thư mục | ✅ status, tag, note, folder, trash, lọc theo user | ✅ tag, status, note, folder | ✅ tag, note, folder |
| 2FA | ✅ TOTP + backup code — [2FA](https://docs.dolphin-anty.com/en/personal-cabinet/two-factor-authentication-2fa-in-dolphin-anty) | ✅ TOTP — [2FA](https://gologin.com/docs/general/account-and-billing/two-factor-authentication) | ✅ TOTP, bật được **bắt buộc cho cả workspace** |
| SSO / OIDC | `chưa kiểm chứng` | `chưa kiểm chứng` | `chưa kiểm chứng` (chỉ có social sign-in) |
| Chống mở trùng 1 profile | ✅ báo ai đang mở, chặn mở song song, đóng hộ, quản lý session thiết bị — [activity](https://docs.dolphin-anty.com/en/teamwork/profile-activity) | `chưa kiểm chứng` | "profile mở ở nơi khác" là lỗi khi mở |

## 6. Tự động hoá

| Hạng mục | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| API | Local `:3001` (`/v1.0/auth/login-with-token`, `/v1.0/browser_profiles/{id}/start?automation=1`) + Remote `dolphin-anty-api.com` (`/browser_profiles`, `/fingerprints/useragent`) | REST `api.gologin.com` (`/browser/v2`, profile/cookie/proxy/workspace) + SDK npm/pip | `launcher.mlx.yt:45001/api/v2/profile/f/{folder}/p/{profile}/start`; token automation / token 30 phút / refresh token |
| Selenium / Puppeteer / Playwright | ✅ cả ba + **ChromeDriver tự sửa** để không lộ automation | ✅ cả ba + SDK + MCP server + AI skills | ✅ "hardened" cho cả ba; Playwright/Selenium/Puppeteer có script mẫu |
| RPA / kịch bản | ✅ **Scenario Builder** (block kéo thả, nhánh đỏ, log, chạy nhiều profile, headless, chuyển/copy scenario) | ❌ không thấy RPA | ❌ tự nhận "không hỗ trợ RPA" — [api](https://multilogin.com/help/en_US/getting-started-with-multilogin-x-automation/multilogin-x-api-beginners-guide) |
| Lịch chạy (cron) | `chưa kiểm chứng` (không thấy trong tài liệu) | `chưa kiểm chứng` | `chưa kiểm chứng` |
| Cookie xuất/nhập | ✅ xuất cookie (Starter+); API cookie **không có ở gói Free** | ✅ API cookies + import/export | ✅ import/export + pre-made cookies, CookieRobot qua CLI/API |
| Cloud/remote run | Dolphin{cloud} (sản phẩm riêng cho FB ads) | ✅ Cloud Browser ($2/session/tháng, $0,05–0,09/giờ) + Cloud Android | ✅ cloud phone Android 10–16 + ADB/Appium |

## 7. Giá (fetch 04/11/2026, USD/tháng, trả theo tháng)

| Sản phẩm | Gói / profile | Giá | $/profile | Ghi chú |
| --- | --- | --- | --- | --- |
| Dolphin{anty} | Free / 3 | $0 | — | tạo lại 20 lần/tháng, 1 user, không cloud sync |
| | Starter / 20 | $10 | $0.50 | **chỉ 2 thiết bị**, không thêm user |
| | Base / 100 | $89 | $0.89 | +$10/user |
| | Team / 300 | $159 | $0.53 | +$20/user, đủ tính năng team |
| | Enterprise / 1.000 | $299 | $0.299 | +$25/user, không giới hạn profile |
| GoLogin | Free / 3 | $0 | — | không share, không team |
| | Professional / 10 → 100 | $9 → $39 | $0.90 → $0.39 | seat mua thêm **$10/tháng** |
| | Business / 300 | $99 | $0.33 | 1 seat kèm |
| | Enterprise / 1.000 | $179 | $0.179 | 1 seat kèm |
| | Custom / 2.000 | $279 | $0.14 | |
| Multilogin | Free / 5 | $0 | — | chỉ cloud, 200 MB proxy one-time, 30 phút mobile, **không API** |
| | Pro / 10 → 50 | $11 → $29 | $1.10 → $0.58 | 1–2 seat |
| | Business / 100 | $40 | $0.40 | **seat không giới hạn** |
| | Business / 300 | $89 | $0.297 | |
| | Business / 1.000 | $185 | $0.185 | |
| Tham chiếu giá | AdsPower | $0.90/profile @10 → **$0.30 @100** → $0.13 @1.000 | | min 10 profile; +$5/user; 2 profile free; trial 7 ngày — [pricing](https://www.adspower.com/pricing) |
| | Octo Browser | Lite €10/3 · Starter €29/30 · Base €79/200 · Team €169/600 (6 seat) · Advanced €329/100k | €0.395 @200 | giảm 10/20/30% theo 3/6/12 tháng — [pricing](https://octobrowser.net/pricing/) |

Giảm giá chu kỳ dài: Dolphin 6 tháng −20%, 12 tháng −40%; GoLogin trả năm **−50%**, trial 7 ngày; Multilogin trả năm **−35%**, không trial (chỉ free 5 profile). Không sản phẩm nào tặng proxy không giới hạn: GoLogin 2 GB, Multilogin 1–10 GB, Dolphin 0.

Chi phí 3 năm, tính từ giá đã fetch (trả tháng, không tính proxy mua thêm, không tính seat):

| Ở 100 profile | Năm 1 | 3 năm | Ở 1.000 profile | Năm 1 | 3 năm |
| --- | --- | --- | --- | --- | --- |
| Dolphin Base | $1.068 | $3.204 | Dolphin Enterprise | $3.588 | $10.764 |
| GoLogin Professional 100 | $468 | $1.404 | GoLogin Enterprise | $2.148 | $6.444 |
| Multilogin Business 100 | $480 | $1.440 | Multilogin Business 1.000 | $2.220 | $6.660 |
| AdsPower 100 | $360 | $1.080 | AdsPower 1.000 | $1.560 | $4.680 |
| Octo Base 200 | €948 | €2.844 | Octo Advanced | €3.948 | €11.844 |

Đọc bảng này: ở 1.000 profile, Dolphin đắt hơn GoLogin/Multilogin **$1.368–1.440/năm**, còn GoLogin và Multilogin gần như bằng nhau (lệch $72/năm). Chênh lệch tiền **không đủ** để khách đổi công cụ. Cái làm khách đổi là **quy trình** (Dolphin), **API** (GoLogin) hay **cloud phone + seat** (Multilogin).

## 8. Chống gian lận và giới hạn họ tự nêu

| Chủ đề | Dolphin{anty} | GoLogin | Multilogin |
| --- | --- | --- | --- |
| Play Integrity / emulator | Không có nội dung (không có Android) | Cloud Android dùng **Aurora Store / F-Droid / Uptodown**, không nêu Play Integrity; "không phải app nào cũng chạy" — [cloud android](https://gologin.com/docs/cloud-android/overview) | Nói rõ **"không phải emulator"**, cloud phone chạy Android trên phần cứng thật; Android browser profile **đã deprecate** |
| Tài khoản bị khóa | FAQ riêng: free plan bị freeze khi nhiều tài khoản free trên cùng PC hoặc chạy trên **VDS/VPS** — [FAQ](https://docs.dolphin-anty.com/en/faq/account-freezing-due-to-multi-accounting) | Trang "Maintaining trust score": có thể bị logout, ban, verification, giảm hiển thị — [trust](https://gologin.com/docs/maintaining-trust-score) | FAQ: "không thể ngăn chặn hạn chế tài khoản", luật nền tảng vẫn áp dụng — [setup](https://multilogin.com/help/en_US/start/multiple-accounts-best-practices) |
| Warm-up | ✅ **Cookie Robot** (danh sách site, headless, không tải ảnh) + **Smart Paste** gõ giả người | ✅ **Cookie Bot** + Human Typing Simulation | ✅ **CookieRobot** + Pre-made cookies + bài hướng dẫn warm-up |
| CAPTCHA | ✅ Block "Solve captcha" trong Scenario Builder, dùng **rucaptcha.com** (phải nạp tiền + token) — [script builder](https://docs.dolphin-anty.com/en/script-builder/script-builder-dolphin-anty) | Không có solver trong profile; có sản phẩm riêng **Web Unlocker** cho scraping | Dịch vụ ngoài, **không nêu tên nhà cung cấp**; "Multilogin không tự giải CAPTCHA" — [captcha](https://multilogin.com/help/en_US/external-automation-tools/captcha-solvers-in-multilogin) |
| Tự nhận về giới hạn | Đừng làm fingerprint quá unique; đổi IP có thể khiến nền tảng đòi xác minh; Windows 7/8.1 không hỗ trợ | Fingerprint đổi nhiều giữa các phiên = bị coi là thiết bị mới; đổi proxy liên tục làm mất trust | Canvas/Audio mặc định Real; TCP/IP và font hash có thể trùng; đổi máy thì kết quả checker đổi |

## 9. Ma trận khoảng trống

Cột cuối = **ProfileHub hiện tại** theo `docs/HANDOFF.md` §3, §6 và `docs/CODE_MAP.md`.

| Năng lực | Dolphin | GoLogin | Multilogin | ProfileHub hiện tại |
| --- | --- | --- | --- | --- |
| Gói cài + tự cập nhật | ✅ | ✅ | ✅ | ❌ chưa có (D4) |
| Nhân Chromium & mask engine | Anty, số `chưa kiểm chứng` | Orbita, mốc 150 | Mimic 156 | fpc **148.0.7778.215** ghim, kiểm sha256 |
| Seed fingerprint riêng, không trùng | ⚠️ ngẫu nhiên, không cam kết | ✅ "unique" | ⚠️ coi trùng là bình thường | ✅ unique theo workspace, DB chặn trùng |
| Canvas / WebGL / audio / font noise | ✅ / ✅ / ✅ / ✅ | ✅ | ✅ (WebGL, fonts) / ⚠️ (Canvas, Audio mặc định Real) | ✅ theo seed (`gen_identity`) |
| Client rects | ✅ | ✅ | ❌ | ✅ (noise theo seed) |
| WebGPU | ✅ | `chưa kiểm chứng` | ✅ (không hỗ trợ custom trên Linux) | ⚠️ phụ thuộc engine, chưa đo |
| Timezone/locale/geo khớp proxy | ✅ auto | ✅ auto | ✅ masked auto | ⚠️ **cảnh báo lệch**, chưa tự suy ra |
| WebRTC | ✅ 5 chế độ | ✅ 2 | ✅ 4 | ⚠️ theo engine, chưa có UI |
| UA / client hints | ✅ UA | ✅ UA | ✅ UA | ⚠️ UA theo persona, CH chưa xử lý riêng |
| Screen / hardwareConcurrency / deviceMemory / media / DNT / ports | ✅ hết | ✅ hết (ports `chưa kiểm chứng`) | ✅ trừ deviceMemory và DNT | ⚠️ một phần theo engine |
| TLS / JA3 | `chưa kiểm chứng` | `chưa kiểm chứng` | ❌ tự nhận | ❌ preflight chỉ đo IP/geo |
| Proxy HTTP/SOCKS5 + bulk + gắn per-profile | ✅ (+SOCKS4/SSH) | ✅ | ✅ | ✅ bulk 500 dòng, `socks5h`, 1 proxy ↔ 1 profile |
| Kiểm egress thật | ✅ checker | ✅ | ✅ | ✅ qua chính proxy, lưu `proxy_check` |
| Cảnh báo lệch địa lý | ⚠️ hiện geo/tz | ⚠️ tự khớp | ⚠️ tự khớp | ✅ 7 mã cảnh báo (`proxy_timezone_mismatch`…) |
| Xoay IP / mobile proxy | ✅ link đổi IP | ✅ built-in | ✅ 60–86.400 s | ⚠️ ghi thuộc tính endpoint, **không tự xoay** |
| Bán proxy kèm gói | ❌ | ✅ | ✅ | ❌ (chủ trương không bán) |
| Vai trò / phân quyền | ✅ 3 vai trò | ✅ 4 mức | ✅ 4 vai trò | ✅ RBAC + grants theo resource/action |
| Chuyển profile / chuyển máy | ✅ | ✅ | ✅ | ✅ chuyển máy + dấu phần cứng (D3 18/18) |
| Audit log | ✅ (bảng so sánh đánh dấu ở cả 5 gói) | `chưa kiểm chứng` | ❌ "Soon" | ✅ append-only, ghi cả lần bị từ chối |
| Cloud sync / thư viện chung / tag-folder-trạng thái | ✅ | ✅ | ✅ | ✅ nhóm, tag, assignee, snapshot mã hoá mỗi lần đóng |
| 2FA / SSO | ✅ / ❌ | ✅ / ❌ | ✅ / ❌ | ✅ TOTP / ❌ |
| Local API + Selenium/Playwright | ✅ `:3001` | ✅ REST + SDK | ✅ launcher API | ⚠️ API nội bộ cho agent, chưa mở cho automation |
| RPA / lịch chạy | ✅ Scenario Builder | ❌ | ❌ | ❌ (loại trừ có chủ đích) |
| Cookie xuất/nhập | ✅ | ✅ | ✅ | ✅ (D3) |
| Warm-up | ✅ Cookie Robot | ✅ Cookie Bot | ✅ CookieRobot | ❌ loại trừ có chủ đích |
| CAPTCHA | ✅ rucaptcha | ❌ | ⚠️ dịch vụ ngoài | ❌ loại trừ có chủ đích |
| Android / cloud phone | ❌ | ✅ Cloud Android + app | ✅ cloud phone thật | ❌ chưa có |
| Profile gắn máy + lease/fencing (chống mở trùng) | ⚠️ chặn mở song song, báo thiết bị | ❌ chỉ cảnh báo chung | ⚠️ báo lỗi "mở ở nơi khác" | ✅ agent Mac, lease + fencing + death proof |
| UI tiếng Việt | ✅ | ✅ | ✅ | ✅ |
| Billing | ✅ | ✅ | ✅ | ❌ |

Phần **thiếu so với ba sản phẩm kia**: gói cài, Android/cloud phone, warm-up, CAPTCHA, bán proxy, extension, app mobile, billing. Trong đó warm-up và CAPTCHA **không phải hàng đợi kỹ thuật** mà là loại trừ có chủ đích của dự án.

## 10. 10 việc phải làm để bán được cho công ty

| # | Việc | Vì sao công ty mua quan tâm | Ưu tiên | Công (người-ngày) |
| --- | --- | --- | --- | --- |
| 1 | Gói cài macOS: `.app` + Python nhúng + tải fpc kèm kiểm sha256 + chạy khi đăng nhập + nút "Đóng hết rồi thoát" | Nhân viên cài trong 5 phút, không terminal; đây là điều kiện để ký triển khai | P0 | 7–10 |
| 2 | Port agent sang Windows + E2E Windows→Windows (DPAPI, Job Object, boot id) | Phần lớn công ty Việt Nam chạy Windows; không có bản này thì mất nửa thị trường | P0 | 12–16 |
| 3 | Ghép máy bằng mã ngắn hạn từ UI + thu hồi + audit | IT không phải sửa file cấu hình; thu hồi được khi nhân viên nghỉ | P0 | 3–4 |
| 4 | VPS + Cloudflare Tunnel + probe HTTPS + backup R2 + diễn tập khôi phục | Trả lời được "dữ liệu ở đâu, mất thì sao"; là điều kiện của phòng mua sắm | P0 | 6–8 |
| 5 | Bộ test fingerprint hồi quy (CreepJS, pixelscan, 20 trang thật) + báo cáo trước/sau mỗi bản engine | Thay lời hứa bằng bằng chứng đo được; khách ads so sánh trực tiếp với Dolphin | P0 | 5–7 |
| 6 | Trang "Sức khoẻ profile": proxy chết, lệch geo, seed trùng, engine lệch, snapshot cũ + nút sửa | Là màn hình khách mở hàng ngày; giảm thời gian chết tài khoản | P1 | 4–6 |
| 7 | Audit export CSV/JSON + thời hạn lưu + quyền xem audit | Truy vết khi mất tài khoản, đối soát nội bộ, yêu cầu của quản lý | P1 | 3–4 |
| 8 | SSO OIDC (Google Workspace) + vòng đời user (tạo/thu hồi theo nhóm) | Công ty >20 người coi SSO là tiêu chí loại; bỏ được quản lý mật khẩu | P1 | 6–9 |
| 9 | API mở + SDK Python/Node + recipe Playwright (chỉ điều khiển profile, không phải bot hành vi) | Tích hợp CRM/ERP và nuôi báo cáo; khách kỹ thuật hỏi ngay buổi demo | P2 | 7–10 |
| 10 | Billing + license (dùng thử 14 ngày, seat, hoá đơn VAT) + bộ onboarding tiếng Việt (tài liệu, video 10 phút, checklist 30 phút) | Biến sản phẩm thành thứ bán được, không phải dự án tư vấn; giảm support | P2 | 10–14 |

Tổng: **63–88 người-ngày**. P0 (1–5) ≈ 33–45 ngày, ra bản "cài được, có server, có bằng chứng" — đủ để demo và bán 3–5 công ty đầu.

**Không làm, và nói thẳng là không làm**: bot giả hành vi người / tự like-comment-xem-kết bạn / nuôi tài khoản, giải CAPTCHA, xoay tài khoản hoặc proxy để né kiểm tra của nền tảng, bán proxy. Đây là luật của dự án (`AGENTS.md` mục "Nền tảng"), không phải việc đang chờ làm — nên đừng đưa vào báo giá, đừng hứa trong demo. Cùng nhóm "chưa làm vì thiếu nguồn lực": Android/cloud phone (chưa có ADR, tự dựng redroid trượt Play Integrity), extension, app mobile.

### 10.1 Câu khách sẽ hỏi trong demo, và câu trả lời đúng

| Khách hỏi | Trả lời bằng bằng chứng, không bằng lời hứa |
| --- | --- |
| "Fingerprint có trùng nhau không?" | Seed unique theo workspace, DB chặn trùng. Nói thêm: trùng cấu hình thô **không** phải lỗi — Dolphin và Multilogin cũng viết vậy trong tài liệu |
| "Có che TLS/JA3 không?" | Không. Multilogin nói thẳng là không che được; Dolphin/GoLogin không công bố (chưa kiểm chứng) |
| "Mở trên máy nhân viên hay phải VPS?" | Agent Mac mở ngay trên máy (Windows đang port); profile thuộc một máy, lease + fencing chống mở trùng |
| "Mất máy thì sao?" | Snapshot mã hoá mỗi lần đóng, chuyển máy bằng admin, cookie xuất/nhập được; D3 E2E 18/18 |
| "Có nuôi tài khoản tự động không?" | Không, và không bán. Nói trước để khách không kỳ vọng sai rồi đòi hoàn tiền |
| "Proxy có kèm không?" | Không. Mỗi profile một proxy, có kiểm egress thật, cảnh báo lệch geo/múi giờ/ngôn ngữ |
| "Ai xem được gì?" | RBAC + grants, audit append-only; xuất audit là việc #7 |
| "Khác gì Dolphin/GoLogin?" | Không phải SaaS: dữ liệu trong hạ tầng công ty, không giới hạn profile theo gói, không tính tiền theo đầu profile |

## 11. Nguồn đã fetch (04/11/2026)

| Nhóm | URL |
| --- | --- |
| Dolphin giá | [dolphin-anty.com/tarifs](https://dolphin-anty.com/tarifs/) |
| Dolphin docs | https://docs.dolphin-anty.com/en/faq/browser-version-update · /working-with-fingerprints/… · /working-with-proxies/… · /teamwork/… · /api/basic-automation-dolphin-anty · /script-builder/… · /faq/account-freezing-due-to-multi-accounting · /getting-started/dolphin-anty-system-requirements-for-pc |
| GoLogin giá | [gologin.com/pricing](https://gologin.com/pricing/) — JSON `gl-pricing` trong HTML: giá theo số profile, `includedTrafficGb`, `annualDiscountPercent` |
| GoLogin docs | https://gologin.com/docs/llms.txt + /orbita-browser · /profile-fingerprint-settings · /supported-platforms-installation · /proxy-protocols · /general/team-collaboration/team-members · /maintaining-trust-score · /cloud-android/overview · /api-reference/introduction/quickstart |
| Multilogin giá | [multilogin.com/pricing](https://multilogin.com/pricing/) |
| Multilogin docs | https://multilogin.com/release-notes/ · /help/en_US/browser-profile-setup/profile-settings-fingerprint-section · /help/en_US/browser-fingerprints/tcp-ip-fingerprint · /help/en_US/browser-fingerprints/the-truth-about-fingerprint-mismatches · /help/en_US/workspace-team-management · /help/en_US/getting-started-with-multilogin-x-automation/how-to-use-headless-mode · /help/en_US/external-automation-tools/captcha-solvers-in-multilogin · /help/en_US/start/minimum-system-requirements |
| Tham chiếu giá | [adspower.com/pricing](https://www.adspower.com/pricing) · [octobrowser.net/pricing](https://octobrowser.net/pricing/) |
| Nội bộ | `docs/HANDOFF.md` · `docs/CODE_MAP.md` · `AGENTS.md` |

## 12. Linken Sphere (ls.app) — tham chiếu thêm, 04/11/2026

Fetch từ [ls.app](https://ls.app/), [fingerprint-management](https://ls.app/fingerprint-management), [pricing](https://ls.app/pricing).

| Hạng mục | Nội dung (theo trang chính thức) |
| --- | --- |
| Định vị | "Antidetect browser for multi accounting", tự nhận lâu năm (từ 2017), nhấn mạnh profile isolation, teamwork, automation, mobile emulation |
| Nền tảng | **Chỉ Windows và macOS**; không có Linux, không có app điện thoại (trang FAQ nói rõ) |
| Giá | Free: 1 seat, 5 session; **Pure $24/tháng**: ∞ seat, 30 session; trả 6 tháng −10%, 12 tháng −20% |
| Điểm mạnh tự công bố | WebRTC replacement, **automatic GEO**, cookie robot, smart text insertion, mobile device emulation, "deep fingerprint customization" tới audio fingerprint |
| Dữ liệu | Nhấn mạnh **lưu cục bộ**, mã hoá trên đĩa và khi đồng bộ |
| Giới hạn | Không công bố TLS/JA3; không có bản Linux; "invisible to anti-bot" là câu marketing, không phải số đo |

**Đáng học cho ProfileHub (nội bộ, không bán):**
1. **Automatic GEO** — mình mới *cảnh báo* lệch quốc gia/múi giờ/ngôn ngữ; bước tiếp là **tự điền** timezone +
   locale + geolocation từ IP thoát đo được, trước khi profile có identity (sau đó identity bất biến).
2. **Cookie robot / warm-up kiểu của họ** — dự án đã loại trừ có chủ đích (`AGENTS.md`), không làm.
3. **Profile template + clone** — tạo 1 profile chuẩn rồi nhân bản cấu hình (không nhân seed) là việc nhỏ, tiết
   kiệm thời gian cho team 10+ tài khoản.
4. **Session/seat pricing** — mình không bán nên không cần; nhưng khái niệm "session = profile đang giữ" trùng
   với `profile_lease` của mình.

**Không nên copy:** câu "invisible to anti-bot" và "bypass mọi hệ thống check" — không có bằng chứng, và khi
khách hỏi thì phải trả lời bằng số đo (xem `spikes/fingerprint_check/`).
