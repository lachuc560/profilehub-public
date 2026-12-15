# REUSE_MAP — phần lấy lại từ FoxProfile

## Nguồn

- Repo: `chienbm98/foxprofile`, commit `9f5ac2e823d15ac13b5dc02a8a98b5314c396fb2` (v2.3.1), license MIT.
- Checkout ghim để đối chiếu: `vendor/foxprofile-upstream/`. Không ship, không sửa.
- Code lấy lại nằm ở `backend/profilehub/vendor/foxprofile/`, kèm `LICENSE` (MIT, giữ nguyên copyright) và `UPSTREAM.md` liệt kê từng file và từng chỗ sửa.

Baseline test của upstream trên máy dev (macOS arm64, Python 3.12.13, `camoufox==0.5.8`, `playwright==1.62.0`), browser chưa tải:

```bash
uv venv --python 3.12 .venv-fox && VIRTUAL_ENV=.venv-fox uv pip install -r vendor/foxprofile-upstream/requirements-dev.txt
cd vendor/foxprofile-upstream && FOXPROFILE_CHROME_HOME=/tmp/none ../../.venv-fox/bin/python -m pytest -q -p no:cacheprovider
# 357 passed, 33 skipped (test cần browser thật tự skip)
```

Không ước tính phần trăm công sức tiết kiệm được. Dưới đây chỉ là số dòng đo bằng `diff -u` và `wc -l` ngày 09/10/2026.

| Nhóm | Số dòng |
| --- | --- |
| Code FoxProfile lấy lại, giữ nguyên: release, fetch, probe, geo, control, proxy_parser, proxy_bridge (chỉ đổi import) | 1.650 dòng upstream |
| Code FoxProfile lấy lại có sửa: engine.py (+11/−1), persona.py (+23/−5), cookies.py (+146/−101), geo_check/session (chỉ đổi import) | 1.156 dòng upstream |
| Test FoxProfile lấy lại (đã chỉnh theo hành vi mới) | 2.336 dòng, 203 test chạy lại ở vị trí mới |
| Code ProfileHub viết mới: Python ngoài vendor, gồm API, service, engine provider, runner, snapshot | 3.771 dòng |
| Test ProfileHub viết mới | 744 dòng (50 test) |
| SQL, Dockerfile, script build, harness spike | 1.339 dòng |

Danh sách file và từng chỗ sửa: `backend/profilehub/vendor/foxprofile/UPSTREAM.md`.

## Bảng quyết định

Ký hiệu: **Giữ** = copy nguyên, chỉ đổi import. **Sửa** = copy rồi sửa (ghi trong `UPSTREAM.md`). **Thay** = viết mới, chỉ lấy bài học. **Bỏ** = không dùng.

| Module upstream | Quyết định | Lý do | Test liên quan |
| --- | --- | --- | --- |
| `chrome_engine/release.py` | Giữ | Bảng build fingerprint-chromium ghim theo SHA-256. Bản 148 khớp digest trên GitHub release (đã kiểm 09/10/2026) | `chrome_engine/tests/test_release.py` |
| `chrome_engine/fetch.py` | Giữ (chỉ dùng lúc build image) | Tải, kiểm SHA-256, chống path traversal, lock giữa các process. Container không tải gì lúc chạy | `test_fetch.py` |
| `chrome_engine/proxy_bridge.py` | Sửa nhẹ | Chromium không nhận mật khẩu proxy và không hỗ trợ SOCKS5 có auth. Chỉ đổi import `normalize_proxy` | `test_proxy_bridge.py` |
| `chrome_engine/persona.py` | Sửa | Upstream `load_or_create` **tự sinh lại** khi file hỏng hoặc OS đổi. Profile được quản lý thì phải chặn mở và yêu cầu khôi phục. Giữ `generate`, `validate`, `to_args`, bảng tương thích | `test_persona.py` + test fail-closed mới |
| `chrome_engine/engine.py` | Sửa | Giữ phần bỏ switch automation, WebRTC policy, sandbox. Bỏ tra GeoIP lúc launch cho profile được quản lý (timezone/locale/geo đã ghim). Thêm `--password-store=basic` (ADR-003) | `test_engine_unit.py` |
| `chrome_engine/probe.py` | Giữ | Đọc giá trị từ window, worker và iframe; `check()` liệt kê chỗ lệch persona | `test_probe_check.py` |
| `chrome_engine/geo.py` | Giữ (dùng ở control plane khi tạo identity) | Tra exit IP qua proxy và GeoIP của Camoufox | `tests/test_geo.py` (phần áp dụng) |
| `chrome_engine/runner.py`, `src/services/browser/runner.py` | Thay | Runner chung của ProfileHub (`profilehub/runtime/runner.py`), dựa trên cấu trúc runner upstream: signal → `context.close()`, giao thức stdout. Thêm identity ghim fail-closed, không GeoIP, clean close có xác nhận, overlay export | Test runner mới |
| `src/services/browser/fingerprint.py` | Thay | Upstream tự sinh lại fingerprint khi file hỏng hoặc OS đổi. Identity nay là bản ghi bất biến trong DB (`identity_version`). Thiếu hoặc hỏng thì chặn mở | Test fail-closed |
| `src/services/browser/control.py` | Giữ cho Phase 2 | Server điều khiển trang trên loopback có token và allow-list scheme. Phase 1 không mở ra ngoài; Phase 2 đi qua broker có scope/audit | `tests/test_control.py` |
| `src/services/browser/session.py` | Giữ | Lưu và mở lại danh sách tab (`tabs.json` trong thư mục profile, đi theo snapshot) | `tests/test_session.py` |
| `src/services/browser/cookies.py` | Sửa | Giữ parser JSON (extension/Playwright) và Netscape. **Bỏ** việc kéo dài session cookie thành 365 ngày. **Bỏ** việc âm thầm bỏ dòng sai; thay bằng preview và lỗi theo dòng | `tests/test_cookies.py` + test mới |
| `src/services/browser/cookie_tool.py` | Thay (M5) | Import cookie chạy dưới maintenance lease trong runtime có giới hạn (review vòng 2), không gọi helper ngoài lifecycle | M5 |
| `src/services/browser/launcher.py`, `process.py` | Thay | Quản lý subprocess cục bộ được thay bằng worker agent và container theo profile. Bài học giữ lại: registry theo `runtime_id`, chỉ xóa sau khi xác nhận process đã thoát, callback của runtime cũ không được động vào runtime mới | M2 |
| `src/services/browser/display.py` | Thay | Mỗi container có Xvfb riêng | — |
| `src/services/browser/chrome_prefetch.py` | Bỏ | Binary nằm sẵn trong image | — |
| `src/utils/proxy_parser.py` | Giữ | Đọc `[scheme://][user:pass@]host:port` và `host:port:user:pass`; `mask_proxy` | `tests/test_validation.py` (phần proxy) |
| `src/services/proxy/geo_check.py` | Sửa (control plane) | Kiểm proxy so nhiều nguồn GeoIP, đã che credential trong lỗi. Bỏ phụ thuộc `strings.py` | `tests/test_geo.py` |
| `src/utils/proxy_checker.py` | Bỏ | Gọi httpbin; thay bằng geo_check và probe | — |
| `src/utils/validation.py` | Sửa | Giữ kiểm timezone, locale, proxy. Bỏ phụ thuộc `strings.py` | `tests/test_validation.py` |
| `src/models/profile.py`, `src/services/profile/*` (profiles.json, ZIP) | Thay | Metadata vào Postgres có transaction. ZIP duyệt thư mục đang chạy không phải cloud sync | M1/M2 |
| `src/api/auth.py`, `guard.py` | Thay, giữ ý tưởng | Token admin chung được thay bằng tài khoản, session, RBAC và MFA. Giữ ý tưởng chặn bind không an toàn và kiểm Origin/CSRF | M1 |
| `src/api/routes/page.py`, `src/mcp_server/`, `src/api/mcp_http.py` | Backlog Phase 2 | Automation, MCP qua API có scope/audit | — |
| `src/ui/`, `src/web/`, `src/assets/`, `DESIGN.md`, `.impeccable/` | Bỏ | UI ProfileHub làm mới hoàn toàn | — |

## Dependency có điều kiện riêng

- Camoufox (MPL-2.0), fingerprint-chromium (BSD-3, bản Chromium sửa bởi bên thứ ba, không do Google bảo chứng) và Playwright (Apache-2.0) **không** nằm trong license của FoxProfile.
- Checksum archive chỉ chứng minh đúng file đã ghim. Nó không chứng minh binary build lại được từ source.

## Phát hiện khi chạy code tái sử dụng (S1-ENG, DEV)

| Phát hiện | Ảnh hưởng | Xử lý |
| --- | --- | --- |
| `requirements.txt` của FoxProfile không ghim version (`camoufox[geoip]>=0.4.11`); bản hiện hành 0.5.8 dùng fpgen, không còn browserforge | Cùng một code có thể sinh identity khác nhau tùy ngày cài | Ghim mọi dependency kèm hash (`runtime/requirements-runtime.txt`) |
| Camoufox mặc định tải addon uBlock Origin **bản mới nhất** từ addons.mozilla.org lúc mở; model fpgen tải lần đầu khi dùng | Gọi mạng ngầm, dependency không ghim | Provider loại UBO; image nạp sẵn model đã kiểm sha256; sinh identity chạy được với `--network none` |
| FoxProfile chỉ ghim fingerprint fpgen; thư viện vẫn tính lại font/WebGL/voice… mỗi lần mở | Nâng thư viện có thể đổi thiết bị âm thầm | Ghim cả fingerprint fpgen lẫn config đã resolve và prefs; kiểm drift, lệch thì từ chối |
| Firefox qua Playwright không nhận SOCKS5 có mật khẩu | Proxy SOCKS5 có auth không dùng được trực tiếp với Camoufox | Dùng proxy bridge của FoxProfile cho cả Camoufox |
| Sandbox Chromium không chạy với seccomp mặc định của Docker | fingerprint-chromium không khởi động trong container | Profile seccomp riêng (ADR-002), không dùng `--no-sandbox` |
| FoxProfile dừng browser bằng `terminate` với timeout 2 s | Có thể kill trước khi đóng sạch | Runner đóng qua `context.close()`, xác nhận không còn process, mới ghi marker |

## ShardBrowser / ShardX (ProxyShard/ShardBrowser) — MIT — 20/11/2026

| Lấy | Không lấy |
| --- | --- |
| Engine Chromium 157 (nếu chủ dự án duyệt) — tải từ manifest công khai, phải pin + sha256 | Launcher Tauri, control plane của họ |
| Thư viện 220 fingerprint JSON (khi dùng engine đó) | MCP server / SDK |
| Cách thiết kế CDP endpoint (`start` trả `web_socket_debugger_url`, chờ `DevToolsActivePort`) | p0f / UDP relay (chỉ có với proxy ShardX) |
| Cách đặt `--fingerprint-profile=<json>` thay cho seed | Tuyên bố "pass CreepJS" (đo thật vẫn 2 cờ) |

Giấy phép: launcher MIT; engine là Chromium (BSD-3) + patch của họ. Khi dùng phải giữ LICENSE/NOTICE và ghi nguồn
trong app + docs. Chi tiết đo đạc: `docs/plan/SHARDBROWSER_EVAL.md`.
