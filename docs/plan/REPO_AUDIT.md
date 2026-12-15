# REPO_AUDIT — camofox-browser làm nền cho tool quản lý profile (brief V4)

Ngày audit: 09/10/2026 (giờ máy +07). Người audit: Claude (Opus 5.5). Trạng thái: **bản audit v2 (sửa A-05, A-06, A-12, A-13 theo REVIEW_ROUND1), chưa phải plan đã duyệt.**

## 0. Phạm vi và cách đọc tài liệu này

Ba mức bằng chứng được dùng xuyên suốt:

| Nhãn | Nghĩa |
| --- | --- |
| **Verified in code** | Đã đọc source tại SHA ghi dưới đây (hoặc source của dependency đã cài), có trích file:dòng. Chưa chạy. |
| **Tested** | Đã chạy thật trên máy kiểm tra (mô tả ở §1.3). Kết quả và script nằm trong `spike_evidence/`. |
| **Unverified** | Chỉ có tài liệu/claim, hoặc cần môi trường chưa có (Linux worker, proxy thật, tài khoản thật). Phải thành spike. |

Số dòng `server.js:NNN` là của commit `39c8209`. Upstream đổi thì số dòng lệch, cần đối chiếu lại.

## 1. Phiên bản đã kiểm tra

### 1.1 Repo

| Mục | Giá trị |
| --- | --- |
| URL | https://github.com/jo-inc/camofox-browser |
| Branch | `master` |
| Commit | `39c82094013480b373df6600d44c7f036f58356e`, committer time `2026-10-04T19:30:55-07:00` = **2026-10-05T02:30:55Z** (`git log -1 --format=%cI`), "Merge pull request #12634: release v1.18.1 patch" |
| package | `@askjo/camofox-browser` **1.18.1**, `"type": "module"`, `engines.node >=22` |
| License wrapper | MIT (`LICENSE`, `package.json`) |

### 1.2 Dependency thực tế (cài bằng `npm ci --omit=dev` theo lockfile, Tested)

| Package | Version cài | License (package.json của chính package) |
| --- | --- | --- |
| camoufox-js | 0.11.5 (pin cứng) | MPL-2.0 (repo `apify/camoufox-js`) |
| playwright-core | 1.62.1 (package.json `^1.58.0`) | Apache-2.0 |
| fingerprint-generator | 2.1.86 (dep của camoufox-js) | Apache-2.0 |
| impit | 0.14.3 (camoufox-js dùng để tra IP qua proxy) | Apache-2.0 |
| maxmind | 5.0.6 | MIT |
| express | 5.2.1 | MIT |
| better-sqlite3 | 13.0.1 | MIT |
| **Camoufox browser** | **152.0.4-beta.30** (postinstall, `lib/camoufox-download.js:8`) | MPL-2.0 (README daijro/camoufox) |
| GeoLite2-City.mmdb | tải kèm (~50.8 MB) | Giấy phép MaxMind GeoLite2, cần đọc điều khoản trước khi phân phối |

Lệch version **ngay trong repo** (Verified in code):

| Nơi | Camoufox |
| --- | --- |
| `lib/camoufox-download.js:8` (npm postinstall) | 152.0.4-**beta.30** (comment: "beta.28 fails viewport E2E on Playwright 1.58") |
| `Dockerfile:9-10`, `Dockerfile.ci:6-7` | 152.0.4-**beta.28** |
| `Makefile:1-2` | **135.0.1-beta.24** |

Dockerfile tải zip Camoufox bằng `curl` và không kiểm checksum (`Dockerfile:64`). Không thấy dòng `USER`, nên container chạy root. Image của mình phải tự pin **một** bản, ghi sha256 của zip và chạy user không phải root.

### 1.3 Môi trường đã chạy spike

macOS 27.0.1 arm64, 12 CPU, 32 GB RAM, Node 25.9.0. Browser headless, không có Xvfb. Proxy duy nhất từng dùng là một proxy chết cố ý (`127.0.0.1:9`), không có proxy thật. Không đăng nhập tài khoản thật nào. Telemetry đã tắt (`CAMOFOX_CRASH_REPORT_ENABLED=false`), server bind `127.0.0.1` và bật `CAMOFOX_ACCESS_KEY`.

**Chưa chạy trên Linux worker.** Đó là môi trường mục tiêu, nên mọi kết luận runtime ở đây phải chạy lại trên Linux (xem OPUS_TASK S1).

Sự cố cài đặt (Tested): `npm ci` đầy đủ **fail trên Node 25.9.0**. Devdependency `openclaw@2026.9.4` đòi Node `>=24.16.0 <25 || >=26.1.0` (`package-lock.json:7042`). Cài production (`--omit=dev`) thì chạy.

Kết luận đã sửa theo A-12:

- **Node 22 cũng không cài được dev tree đầy đủ.** CI chạy unit test upstream trên Node ≥ 24.16 < 25 (chưa chạy thử; Unverified).
- Runtime image chỉ cài production deps, pin Node 22 như `Dockerfile:5` (`node:22-trixie-slim`).

## 2. Trả lời 11 câu hỏi của brief

### Q1. Một browser process dùng chung nhiều user? Fingerprint ở cấp nào?

- **Một process Camoufox cho mỗi server.** Biến toàn cục `let browser = null` (`server.js:488`) được `launchBrowserInstance()` (`server.js:1125`) gán một lần. Mỗi `userId` là một `BrowserContext` riêng trong browser đó (`getSession`, `server.js:1346`, gọi `b.newContext(contextOptions)`). **Verified in code.**
- Fingerprint được `camoufox-js.launchOptions()` sinh **lúc launch** và nhét vào biến môi trường `CAMOU_CONFIG_n` của process Firefox (`camoufox-js/dist/utils.js`, hàm `launchOptions` và `getEnvVars`). Vậy navigator, screen, WebGL, fonts, seeds, timezone, locale đều ở **cấp process**. **Verified in code.**
- **Tested** (`spike_evidence/server-restart-results.json`, run 1): user A và B trong cùng process có cùng UA, `hardwareConcurrency`, screen, WebGL, history.length. Canvas hash thì khác nhau giữa hai context.
- Kết luận: **nhiều context trong một process không phải nhiều fingerprint độc lập.** Muốn mỗi profile có identity riêng thì mỗi profile đang chạy phải là một process (instance) riêng.

### Q2. userId/sessionKey tách storage thế nào? Có phải phân quyền không?

- `userId` chỉ là khóa của `Map` (`normalizeUserId` → `String(userId)`, `server.js:495`). Mỗi userId có context riêng, nên cookie/storage tách nhau. `sessionKey` chỉ để gom tab. **Verified in code.**
- **Tested:** cookie và localStorage A đặt ra, B không thấy (run 1).
- **Không phải phân quyền.** Ai gọi được API và biết userId thì điều khiển được session đó: `/tabs/:id/*` chỉ kiểm tra tab thuộc session của userId gửi lên (`findTab`, `server.js:1757`). Phân quyền thật chỉ có một bearer key toàn cục (Q7).

### Q3. Phiên lưu gì? Restart, crash, ghi đồng thời, IndexedDB, checkpoint?

- Plugin persistence (bật mặc định, `camofox.config.json`) lưu **Playwright storageState**: cookies + localStorage. IndexedDB chỉ khi đặt `"indexedDB": true` (`plugins/persistence/index.js`). **Không lưu** sessionStorage, HTTP cache, service worker, permission, lịch sử, mật khẩu đã lưu. Không có thư mục profile Firefox bền vững: context luôn ephemeral (`newContext`) rồi nạp storageState. **Verified in code.**
- Đường dẫn: `<profileDir>/<sha256(userId)[:32]>/storage-state.json` + `meta.json` (`lib/persistence.js:5-19`). File là JSON **plaintext**. **Tested:** file tạo ra có mode `644`.
- Ghi atomic (file tạm rồi `rename`, `lib/persistence.js:60-85`). Checkpoint xếp hàng tuần tự theo user (`checkpointPromises`, `plugins/persistence/index.js`). **Verified in code.**
- **Chỉ checkpoint khi:** import cookie, `session:destroying` (đóng session), `server:shutdown`, hoặc plugin khác phát `session:storage:export`. **Không có checkpoint định kỳ.** Crash hoặc SIGKILL sẽ mất mọi thay đổi từ lần checkpoint trước. **Verified in code, chưa test crash.**
- **Tested:** cookie + localStorage của A còn sau 2 lần restart có SIGTERM (run 2, run 3).

### Q4. Có lưu fingerprint theo profile và khôi phục qua restart không? UA HTTP/navigator có nhất quán?

- **Upstream không lưu.** `launchBrowserInstance` gọi `launchOptions` chỉ với `os: hostOS`, `humanize`, `geoip`, `locale`, `proxy`… (`server.js:1170-1182`). Không truyền `fingerprint`/`config`. Khi đó camoufox-js **random** fingerprint BrowserForge, seed canvas/audio/fonts, `window.history.length`, cặp WebGL và `canvas:aaOffset` cho mỗi lần launch. **Verified in code** (camoufox-js `utils.js` `launchOptions`, `fingerprints.js` `generateFingerprint`, `webgl/sample.js`).
- Browser còn **tự tắt khi idle** (`BROWSER_IDLE_TIMEOUT_MS`, mặc định 5 phút, `server.js:706-708`) và lần dùng sau launch lại với fingerprint mới, dù server không restart.
- **Tested** qua 3 lần restart (`server-restart-results.json`). UA không đổi: Firefox/152 macOS, vì `os` cố định theo host. Các trường sau thì đổi:

  | Trường | Run 1 | Run 2 | Run 3 |
  | --- | --- | --- | --- |
  | `hardwareConcurrency` | 10 | 14 | 10 |
  | screen | 1728×1117 | 1728×1117 (avail khác) | 1512×982 |
  | `history.length` | 4 | 5 | 3 |
  | canvas hash | khác | khác | khác |

- **Pref WebGL2 nằm ngoài `camou_config`:** `launchOptions` đặt `firefox_user_prefs['webgl.enable-webgl2']` theo `webGl2Enabled` của row WebGL đã chọn (`utils.js` đoạn xử lý WebGL). Với `webgl_config` cố định thì row cố định, nhưng identity vẫn phải lưu và kiểm `launch_prefs` (A-05). **Verified in code.**
- **Ghim được ở cấp thư viện (Tested, `pinned-identity-results.json`).** Gọi `launchOptions({ config: <config đã lưu>, webgl_config: [vendor, renderer], os, i_know_what_im_doing: true, geoip: false })`. Hàm `mergeInto`/`setInto` của camoufox-js **không ghi đè key đã có** (`utils.js`, hàm `mergeInto`). Qua 3 lần launch, 17 trường giữ nguyên: UA, UA HTTP, Accept-Language, platform, oscpu, hardwareConcurrency, language(s), **timezone (America/New_York, khác timezone máy)**, screen, dpr, inner/outer, maxTouchPoints, history.length, WebGL vendor/renderer.
- **Canvas KHÔNG ổn định ngay cả khi ghim `canvas:seed`** (Tested): vẽ lại trong cùng tab thì giống, nhưng mỗi context và mỗi lần launch ra hash khác. Gate 1 không được yêu cầu canvas giống nhau. Ghi thành giới hạn engine, cần spike tìm hiểu thêm (R-03).
- **GeoIP ghi đè config:** khi `geoip` bật, `config = { ...config, ...geolocation.asConfig() }` (`utils.js`), tức locale/timezone/geolocation bị tính lại theo exit IP mỗi lần launch. Identity ghim phải tắt geoip và tự đặt các trường này.
- **UA HTTP ↔ navigator (Tested):** `navigator.userAgent`, UA của request điều hướng và UA của `fetch()` trùng nhau trong mọi lần chạy. Accept-Language khớp `navigator.languages`. Camoufox build này có property `headers.User-Agent` và `headers.Accept-Language` (đọc `properties.json` của bundle đã cài, 109 property). Mới test với OS macOS trên host macOS; OS chéo trên Linux là Unverified.
- Version Firefox trong UA do camoufox-js thay bằng major của engine đã cài (`fingerprints.js` `_castToProperties`, regex `1[0-9]{2}.0`). **Nâng engine thì UA đã lưu thành lệch**, nên cần migration identity có version (xem CLOUD_SYNC_DESIGN §2).

### Q5. Proxy ở cấp nào? Mỗi profile một credential được không? Có auto-rotate/fallback sai binding không?

- Cấu hình proxy **chỉ qua env, ở cấp server** (`lib/config.js`, các khóa `PROXY_*`): một bộ username/password. Không có API gán proxy theo user. **Verified in code.**
- `createProxyPool` (`lib/proxy.js:179`):
  - `round_robin` (mặc định): mỗi context mới lấy port kế tiếp (`index++`, `lib/proxy.js:239-241`). Cùng một userId có thể ra port khác sau mỗi lần tạo lại session, tức **sai binding** nếu có nhiều port.
  - `backconnect`: mỗi context mới có session ID sticky ngẫu nhiên, thường là IP mới. Khi gặp lỗi proxy hoặc navigation timeout, code **hủy session để lần sau lấy proxy session mới** (`server.js:1549-1590`). Đây là auto-rotate, **trái binding**.
- Proxy còn được đặt ở cấp launch (`proxy: launchProxy`) và GeoIP tra theo proxy launch. Plugin hook `session:creating` sửa được `contextOptions.proxy` theo user, nhưng timezone/locale vẫn là của proxy launch, nên **không nên trộn nhiều proxy trong một process**.
- **Tested** với proxy chết (`dead-proxy-results.json`):
  - Điều hướng ra ngoài: `NS_ERROR_PROXY_CONNECTION_REFUSED`, **không rơi về mạng trực tiếp**. Đạt.
  - Nhưng **browser vẫn launch được**. GeoIP fail và code âm thầm launch lại với `geoip:false` (`server.js:1110-1123`, log `camoufox geoip setup failed; retrying launch options without geoip`). Hậu quả: trang thấy **timezone của máy chủ** (`Asia/Ho_Chi_Minh`). Đây là fail-open về identity.
  - `127.0.0.1` **đi thẳng, không qua proxy** (Firefox bypass localhost). Kiểm tra exit IP phải dùng endpoint bên ngoài.
- WebRTC: camoufox-js chỉ đặt `webrtc:ipv4` theo IP proxy khi geoip bật (`utils.js`). Tắt geoip mà không tự đặt hoặc chặn WebRTC thì **có thể lộ IP thật của worker**. Unverified, có spike S1.2.
- Kết luận: **một instance = một profile = một proxy**, dùng chế độ simple (một host:port) để không có rotate. Identity ghim đặt `geoip:false`; ở nhánh này upstream **đã throw thay vì fallback** (`server.js:1110-1123`), nên không cần patch, chỉ cần regression test (A-13). Tự kiểm tra exit IP qua chính browser và chặn egress ở mức network (CLOUD_SYNC_DESIGN §3).

### Q6. API/script điều khiển bằng gì?

- **REST** (Express) là giao diện duy nhất, cộng MCP server (`mcp/server.mjs`) và plugin OpenClaw cùng gọi REST đó. **Không mở endpoint Playwright/Juggler hay CDP**: không có `launchServer`/`wsEndpoint` trong `server.js`. Firefox dùng Juggler, **không có Chromium CDP**. **Verified in code.**
- Endpoint đã đọc (`server.js`, xem `openapi.json`):
  - Tab: `POST /tabs`, `GET /tabs`, `DELETE /tabs/:id`, `DELETE /tabs/group/:id`, `DELETE /sessions/:userId`.
  - Thao tác: `navigate`, `snapshot` (accessibility tree với ref `e1…`, có `offset`, `includeScreenshot`), `click`, `type`, `press`, `scroll`, `select`, `wait`, `viewport`, `back`, `forward`, `refresh`.
  - Đọc dữ liệu: `links`, `images`, `downloads`, `screenshot`, `stats`, `evaluate`, `extract` (JSON Schema + `x-ref`).
  - File: `upload`, `fetch-current-resource` (chỉ PDF).
  - Session: cookies import, traces.
  - Plugin: `GET /sessions/:userId/storage_state` (VNC plugin), `DELETE /sessions/:userId/storage_state` (persistence).
- `evaluate` chạy `page.evaluate` ở isolated world. **Tested:** truy cập TypedArray qua Xray bị chặn ("Accessing TypedArray data over Xrays is slow, and forbidden"). Script phải trả JSON thuần, không trả buffer.
- Script của tool sẽ gọi REST qua SDK do mình viết (IMPLEMENTATION_PLAN §5). Không hứa script dùng Playwright API trực tiếp.

### Q7. Upload/download, file path, auth, VNC, trace có đủ cho tool đa profile không?

- **Upload:** chỉ nhận đường dẫn tuyệt đối nằm trong `CAMOFOX_UPLOADS_DIR`, có kiểm `realpath` chống symlink thoát ra ngoài (`lib/upload-paths.js`). **Verified in code.** Agent phải đặt file của job vào đúng thư mục này.
- **Download:** lưu vào `os.tmpdir()/camofox-download-<uuid>-<tên>`. Tối đa 20 bản ghi/tab. Dữ liệu inline tối đa 20 MB (`lib/downloads.js`).
- **Ảnh:** `GET /tabs/:id/images` trả **tối đa 20 thẻ `<img>` đầu tiên theo thứ tự DOM**, tải bằng `fetch` trong trang với `credentials: 'include'` (`lib/images.js`). Không chọn đúng ảnh của một job, nên script phải tự xác định phần tử ảnh.
- **Auth:** xem bảng §3, mục Auth.
- **VNC plugin** (`plugins/vnc/`) chỉ chạy Linux (Xvfb + x11vnc + noVNC). Có một mật khẩu chung tùy chọn và `VIEW_ONLY` toàn cục. **Không có xác thực theo người.** noVNC mặc định bind `127.0.0.1:6080`. Route xuất storage_state chỉ có khi bật VNC. Trên macOS thì dùng `CAMOFOX_INTERACTIVE=desktop` để mở cửa sổ thật. **Verified in code**, VNC chưa test.
- **Trace:** zip Playwright trong `~/.camofox/traces/<hash>/`, quét TTL 24 giờ lúc khởi động. Trace chứa DOM, network và screenshot của phiên đã đăng nhập, nên là dữ liệu nhạy cảm.
- Kết luận: các mảnh đó dùng được, nhưng **thiếu xác thực theo người, lock và gateway**. Phần này tool phải tự xây.

### Q8. Có giảm tín hiệu automation hay có CAPTCHA solver thật không?

- Phần giảm tín hiệu nằm ở engine Camoufox: spoof ở tầng C++ theo 109 property, `humanize` con trỏ. Repo bật `humanize: true` (`server.js:1175`).
- **Không có CAPTCHA solver.** Code chỉ:
  - bỏ qua iframe CAPTCHA khi chụp snapshot (`IFRAME_SKIP_PATTERNS`, `server.js:200-211`);
  - phát hiện Google chặn để rotate proxy backconnect;
  - phát hiện CAPTCHA trên DuckDuckGo/Bing để đổi công cụ tìm kiếm (`server.js:2004-2007`).

  **Verified in code.**
- Câu "bypasses Google, Cloudflare, and most bot detection" trong README là claim marketing, **Unverified**. Không có test nào trong repo chứng minh điều đó cho Facebook/eBay/TikTok/Etsy.

### Q9. Có dịch vụ hosted trả phí chính thức không?

- Tìm kiếm ngày 09/10/2026 **không thấy** gói hosted chính thức của Camofox hay Jo bán browser fleet, profile hoặc proxy. Jo (askjo.ai) là sản phẩm trợ lý AI cá nhân. Railway có template deploy do cộng đồng làm, tức vẫn là tự host trên hạ tầng Railway. Không đưa vào so sánh buy/build vì không có giá chính thức để đối chiếu.

### Q10. Telemetry? License?

- **Telemetry BẬT mặc định:** `enabled = config.crashReportEnabled !== false` (`lib/reporter.js:642`). Báo cáo gửi tới `https://camofox-telemetry.askjo.workers.dev/report` (`lib/reporter.js:478`), worker này tạo **GitHub Issue công khai** ở `jo-inc/camofox-browser`.
  - Nội dung gửi: stack, route, resource snapshot, health counter của tab, cờ proxy (configured/type/authConfigured/lỗi), URL đã ẩn danh.
  - Domain có trong danh sách "public" như `facebook.com`, `instagram.com` (`lib/reporter.js:168`) được gửi **nguyên văn**. Domain lạ được HMAC.
  - **Bắt buộc tắt:** `CAMOFOX_CRASH_REPORT_ENABLED=false`. Sentry chỉ bật khi có `SENTRY_DSN`.
- **License** (không phải tư vấn pháp lý):
  - Wrapper MIT: phải giữ notice.
  - camoufox-js và Camoufox theo MPL-2.0, copyleft cấp file. Nếu **phân phối** file MPL đã sửa thì phải công bố mã nguồn của chính các file đó. Dùng nội bộ, không phân phối cho bên ngoài, thì không phát sinh nghĩa vụ công bố.
  - Apache-2.0 (playwright-core, fingerprint-generator, impit): giữ NOTICE.
  - GeoLite2: theo EULA của MaxMind.
  - Bản vá dự kiến chỉ đụng `server.js`/`lib/` (MIT) và không sửa file nào của camoufox-js.

### Q11. VNC có cho nhiều operator ở nhiều máy truy cập cùng runtime theo quyền không?

- **Không.** noVNC là một cổng/instance, mật khẩu chung, không biết ai đang xem, không có lock, không thu hồi được từng người. Script `vnc-watcher` chỉ gắn vào Xvfb là con của chính process đó (`vnc-watcher-lib.sh:9`), nên nhiều instance trên một host không giẫm lên nhau. Tuy vậy cổng 5900/6080 cố định theo env, nên mỗi instance cần cổng hoặc container riêng.
- Phải bổ sung:
  - gateway có xác thực theo người;
  - ticket ngắn hạn gắn với lease;
  - ngắt kết nối khi chuyển quyền hoặc thu hồi;
  - checkpoint lên cloud có revision;
  - ghim identity;
  - worker image cố định.

  Chi tiết ở CLOUD_SYNC_DESIGN.

## 3. Bảng capability

| Yêu cầu | Bằng chứng | Trạng thái | Giới hạn | Tái sử dụng | Phải bổ sung |
| --- | --- | --- | --- | --- | --- |
| Isolation cookie/storage theo profile | `getSession` context riêng | Tested | Cùng process thì chung fingerprint | Có | Instance theo profile |
| Identity ổn định qua restart | camoufox-js `launchOptions(config…)` | Tested (thư viện, macOS) | Canvas không ổn định; upstream random; pref WebGL2 ngoài config | Engine | Patch P1 truyền config + kiểm `launch_prefs`; lưu IdentityConfigVersion |
| UA HTTP = navigator | probe | Tested (macOS→macOS) | OS chéo trên Linux chưa test | Có | Kiểm trong preflight |
| Proxy theo profile, có credential | `lib/config.js`, `lib/proxy.js` | Verified in code | Chỉ cấp server; round_robin/backconnect rotate | Chế độ simple, 1 port | Proxy Manager, preflight, chặn fallback geoip |
| Proxy chết không đi thẳng | dead proxy test | Tested (một navigation) | Browser vẫn launch, lộ timezone host; localhost bypass; mới chứng minh **một** navigation thất bại, chưa chứng minh mọi đường egress | Có | Preflight fail-closed + `geoip:false` (regression test) + network policy chặn direct/DNS/UDP/IPv6 |
| Lưu phiên qua restart | persistence plugin | Tested (graceful) | Không định kỳ; plaintext 644; không lưu full profile | Có | Checkpoint định kỳ, mã hóa, cloud revision |
| Xuất/nhập phiên qua API | VNC `GET storage_state`; persistence `DELETE` | Verified in code | Export chỉ khi bật VNC; không có route import storageState | Một phần | Plugin `profilehub-sync` |
| Điều khiển bằng script | REST + OpenAPI | Tested (tabs/evaluate) | Không có CDP/Playwright remote; evaluate isolated world | Có | SDK + Runner |
| Upload/download | `lib/upload-paths.js`, `lib/downloads.js` | Verified in code | Download ra tmpdir, giới hạn 20 bản ghi/tab, 20 MB inline | Có | Agent đưa file vào/ra object store |
| Thao tác tay từ xa | VNC plugin (Linux) | Verified in code, chưa chạy | Không auth theo người; 1 mật khẩu | Có (trong container) | Gateway + lock + ticket |
| Auth API | `CAMOFOX_ACCESS_KEY` | Tested (401 khi thiếu key) | 1 key toàn cục; không có key thì mở hết `/tabs`; mặc định bind mọi interface | Có | Không mở ra ngoài; key riêng mỗi container |
| CAPTCHA/challenge | chỉ phát hiện để rotate/fallback | Verified in code | Không có solver | Không | ChallengeManager (phát hiện + chuyển operator) |
| Telemetry | `lib/reporter.js` | Verified in code | Bật mặc định, gửi ra issue công khai | — | Tắt bằng env |
| Nhiều instance trên một host | `lib/tmp-cleanup.js` | Verified in code | Dọn `playwright_firefoxdev_profile-*` trong tmpdir chung, không bảo vệ process khác | — | Container riêng hoặc TMPDIR riêng |
| Thao tác tay lâu dài | reaper `server.js:6130-6165` | Verified in code | Tab không có lời gọi API 5 phút thì bị đóng; hết tab thì đóng context | — | `TAB_INACTIVITY_MS` rất lớn + `SESSION_TIMEOUT_MS=0` + `BROWSER_IDLE_TIMEOUT_MS=0` |

## 4. Các phát hiện ảnh hưởng thiết kế

1. **F-ID — fingerprint random mỗi lần launch (Tested).** Không vá thì không đạt yêu cầu "giữ nhất quán qua các lần mở". Giải pháp: patch P1 (IMPLEMENTATION_PLAN §3).
2. **F-PROC — identity ở cấp process (Verified + Tested).** Giải pháp: chạy một container Camofox cho mỗi profile đang mở, khởi động theo nhu cầu.
3. **F-PROXY — rotate và fallback (Verified + Tested).** Không dùng `PROXY_STRATEGY=backconnect` và không dùng `PROXY_PORTS` nhiều port. Mỗi container chỉ một `PROXY_HOST`/`PROXY_PORT`. Patch P1 tắt geoip. Preflight của agent fail-closed.
4. **F-BOOT — cookie bootstrap dùng chung (Verified in code).** Nếu có `<cookiesDir>/cookies.txt`, file này được import vào **mọi** user mới chưa có state (`plugins/persistence/index.js:126`, `mcp/lib/cookies.mjs` `importBootstrapCookies`). Mỗi container phải có `CAMOFOX_COOKIES_DIR` riêng và rỗng.
5. **F-TMP — dọn profile tạm của process khác (Verified in code).** `cleanupStaleFirefoxProfiles()` lúc khởi động và sau khi đóng browser (`server.js:1007`, `server.js:7212`) xóa mọi `playwright_firefoxdev_profile-*` cũ hơn 2 phút trong `os.tmpdir()`, không bảo vệ process khác. Trên macOS còn không có danh sách bảo vệ vì snapshot process chỉ đọc `/proc` (`lib/process-ownership.js`). Giải pháp: mỗi instance một container, hoặc ít nhất một `TMPDIR` riêng.
6. **F-REAP — reaper đóng phiên khi thao tác tay (Verified in code).** `TAB_INACTIVITY_MS` mặc định 300000. Code `parseInt(...) || 300000` khiến **giá trị 0 không tắt được** (`lib/config.js`). Đặt `TAB_INACTIVITY_MS=2147483647`, `SESSION_TIMEOUT_MS=0`, `BROWSER_IDLE_TIMEOUT_MS=0`. Việc đóng mở do agent quyết định.
7. **F-PERSIST — chỉ lưu storageState, không định kỳ, plaintext 644 (Verified + Tested).** Tool tự checkpoint định kỳ qua plugin, mã hóa trước khi rời worker. File trên tmpfs mode 600 nhờ `umask 077`, phủ cả nhánh Playwright tự ghi file (A-06).
7b. **F-PLUGINCTX — mỗi plugin có context riêng; plugin lỗi không làm dừng server (Verified in code, A-06).**
   - `loadPlugins` tạo `Object.create(ctx)` cho từng plugin (`lib/plugins.js:194-205`). Vì vậy `ctx.persistenceStorageStateOptions` do persistence plugin đặt (`plugins/persistence/index.js:62`) **không** nhìn thấy được từ plugin khác: route export của VNC plugin bỏ qua cờ IndexedDB.
   - Hook async chạy song song (`lib/plugins.js:131-133`).
   - Plugin load lỗi chỉ được log rồi chạy tiếp (`:211-213`).
   - Hệ quả: truyền cờ IndexedDB tường minh qua cấu hình chung; một owner restore; agent kiểm plugin bắt buộc qua `/ph/health` và fail-closed.
8. **F-AUTH — mở toàn bộ nếu thiếu key, bind mọi interface (Verified + Tested).** Container chỉ nằm trong mạng Docker nội bộ, không publish cổng. Key ngẫu nhiên cho mỗi container.
9. **F-TEL — telemetry bật mặc định (Verified in code).** Tắt bằng env, và kiểm trong smoke test rằng không có request nào tới `askjo.workers.dev`.
10. **F-XRAY — evaluate ở isolated world (Tested).** SDK ghi rõ giới hạn này.
11. **F-RES — tài nguyên (Tested, một mẫu, KHÔNG phải năng lực hệ thống).** Trên macOS, headless, 1–2 context, trang tĩnh: RSS của Node 177–244 MB; tổng RSS cây process browser 1.05–1.29 GB. Tổng RSS tính trùng bộ nhớ chia sẻ. Con số "~40MB idle" trong README là lúc browser đã tắt. Phải benchmark trên Linux với trang thật (S1.5).
12. **F-NODE — Node 25 làm hỏng `npm ci` đầy đủ (Tested).** CI dùng Node ≥ 24.16 < 25; runtime image Node 22 chỉ production deps (A-12).
13. **F-VER — repo tự lệch version Camoufox (Verified in code).** Tự pin trong image (§1.2).

## 5. Danh sách chưa kiểm chứng (phải thành spike)

| ID | Việc | Spike |
| --- | --- | --- |
| U-01 | Identity ghim chạy qua **server Camofox đã vá** (không chỉ thư viện) trên **Linux + Xvfb** | S1.1 |
| U-02 | Target OS khác host (Windows/macOS trên worker Linux): fonts, `oscpu`, WebGL có nhất quán | S1.1 |
| U-03 | Canvas không ổn định do đâu, có knob nào trong Camoufox 152 không | S1.1 |
| U-04 | Proxy thật: exit IP qua đường browser, sticky IP đổi sau bao lâu, SOCKS5 remote DNS, rò rỉ WebRTC | S1.2 |
| U-05 | storageState (± IndexedDB) có đủ giữ đăng nhập trên test site và trên từng nền tảng mục tiêu không | S1.3, PLATFORM_COMPATIBILITY |
| U-06 | Mức mất dữ liệu khi crash, checkpoint định kỳ có giữ được phiên | S1.3 |
| U-07 | noVNC qua gateway trong container: độ trễ, nhập liệu, ngắt khi chuyển quyền | S1.4 |
| U-08 | RAM/CPU thật mỗi instance trên Linux, số instance đồng thời theo cấu hình VPS | S1.5 |
| U-09 | Self-fencing: agent mất mạng hoặc chết thì container chết trước khi lease mới được cấp | S1.6 |
| U-10 | Upgrade engine (beta.30 → bản sau): migration identity, rollback | M6 (Phase 1 vận hành) |
| U-11 | Facebook/eBay/TikTok/Etsy: login, giữ phiên, challenge gặp phải | PLATFORM_COMPATIBILITY |
| U-12 | Cloudflare: challenge trên domain mình cấu hình, Turnstile test key | CHALLENGE_HANDLING |

## 6. Tái tạo spike

```bash
git clone https://github.com/jo-inc/camofox-browser && cd camofox-browser && git checkout 39c82094013480b373df6600d44c7f036f58356e
npm ci --omit=dev
node <spike_evidence>/spike_server.mjs "$PWD" ./data_server
node <spike_evidence>/spike_pinned.mjs "$PWD" ./data_pinned
node <spike_evidence>/spike_deadproxy.mjs "$PWD" ./data_dead
```

Các script bật `CAMOFOX_ACCESS_KEY`, bind `127.0.0.1`, tắt telemetry, dùng thư mục dữ liệu riêng và echo server cục bộ. Không gửi dữ liệu ra ngoài, trừ request tới `example.com` trong test proxy chết (request này bị proxy chặn). Cache Camoufox nằm ở `~/Library/Caches/camoufox` (~702 MB) và có thể xóa sau khi test.
