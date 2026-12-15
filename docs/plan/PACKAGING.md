# Đóng gói thành ứng dụng (D4) — bản Mac hôm nay, Windows ở bước sau

Mục tiêu: một người trong công ty mở được ProfileHub mà không cần terminal, không cần cài Python, Node hay
Docker bằng tay. Bản pilot gói **control plane + giao diện** vào một `.app`; bản chạy công ty tách thành
VPS (control plane) + agent trên máy từng người (D5 + D4 phần agent).

## 1. Đã có: `ProfileHub.app`

Dựng bằng một lệnh:

```bash
cd profilehub
python3 scripts/build_app_macos.py            # arm64 (Apple Silicon); --arch x86_64 cho Intel
python3 scripts/build_app_macos.py --zip      # thêm file .zip để gửi nội bộ
```

Bên trong:

```
ProfileHub.app/Contents/
  MacOS/ProfileHub              launcher sh -> python trong bundle
  Resources/python/             python-build-standalone 3.12 (không cần Python của máy)
  Resources/py/profilehub/      backend (API + coordinator + agent)
  Resources/web/                web/dist (dashboard đã build)
  Resources/env.example         mẫu biến môi trường, không có bí mật
  Info.plist                    bundle id vn.profilehub.app, macOS >= 12
```

Không có trong bundle: `~/.secrets/profilehub.env`, `.dev/`, DATABASE_URL có mật khẩu, master key, cookie.
App đọc cấu hình từ `~/Library/Application Support/ProfileHub/profilehub.env` (mode 0600) lúc khởi động.

Đã dựng và chạy thử 04/11/2026 trên Mac này: `build/ProfileHub.app` ~175 MB trên đĩa (~200 MB nếu tính cả tài nguyên), ký ad-hoc, `--check` báo
env file 0600 / Postgres reachable / master key set / S3, mở cổng 18110 thì `/api/v1/health` = 200,
`/` trả `index.html` tiếng Việt, route SPA `/profiles` = 200, file `/assets/*.js` = 200.

### Lần chạy đầu trên máy mới

1. Copy `env.example` → `~/Library/Application Support/ProfileHub/profilehub.env`, điền DATABASE_URL,
   đường master key, S3; `chmod 600`.
   **Master key phải nằm ngoài `~/Documents`** (ví dụ `~/Library/Application Support/ProfileHub/master.key`):
   lần chạy đầu 04/11/2026 app treo ở `open()` vì macOS TCC chặn bundle mới đọc file trong Documents —
   `--check` giờ đọc thật file khoá để lỗi này hiện ra thay vì treo.
2. `ProfileHub.app/Contents/MacOS/ProfileHub --check` → in ra: env file, database (đã che mật khẩu),
   master key có/không, S3, Postgres có kết nối được không. Đây là lệnh support cần khi có sự cố.
3. Mở app: **cửa sổ ứng dụng thật** (WKWebView qua pywebview, không phải tab trình duyệt). Chọn cổng trống,
   phục vụ API + dashboard cùng origin (cookie phiên và CSRF là first-party),
   tự mở trình duyệt. Log: mở từ Finder thì ghi vào `~/Library/Application Support/ProfileHub/app.log`
   (chạy từ terminal thì in ra terminal). Mở lần thứ hai chỉ đưa dashboard ra trước, không dựng server thứ hai
   (port ghi ở `…/ProfileHub/port`, kiểm bằng `/api/v1/health` trước khi tin).

### Ký và phát nội bộ

- Mặc định: ký ad-hoc (`codesign -s -`). Máy khác mở lần đầu phải chuột phải → Open (Gatekeeper), hoặc
  `xattr -dr com.apple.quarantine ProfileHub.app`.
- Phát cho cả công ty: cần **Developer ID Application** + notarisation, tức tài khoản Apple Developer của anh:
  `python3 scripts/build_app_macos.py --identity "Developer ID Application: ..." --zip`. Không có bước này thì
  mỗi máy phải bấm cho phép một lần.

## 2. Bản công ty: VPS + agent (D5 + D4)

```
VPS nhỏ (D5)                         Máy nhân viên
API + Postgres + S3 + Tunnel   <-->  ProfileHub Agent (.app/.exe)
Admin mở dashboard qua HTTPS        Mở profile -> cửa sổ fingerprint-chromium tại máy
```

- Dashboard là web, không cần cài cho nhân viên: mở `https://<tunnel-domain>/` bằng trình duyệt.
- Phần cài trên máy nhân viên là **agent**, không phải control plane. Cùng một bộ mã (`profilehub.agent`),
  khác điểm vào: agent chạy bằng launchd (Mac) / Task Scheduler (Windows), có mã ghép máy.
- App hôm nay là bản pilot một máy hoặc máy admin: nó chạy control plane tại chỗ, phù hợp để anh và một
  người thử trước khi lên VPS.

## 2b. Port Windows: đã làm 04/11/2026, chạy thật trong Parallels

Máy: Windows 11 (build 26200) trong Parallels Desktop trên Mac này; điều khiển bằng `prlctl exec`, Python 3.12.10
bản embeddable + wheel win_amd64 (không cần mạng trong VM).

Đã port:
- `profilehub/platform_ops.py` (mới): `boot_id()` (Windows: `BootId` trong registry PrefetchParameters, fallback
  `psutil.boot_time()`), `process_start` (psutil `create_time`), `pid_alive`, `own_group`/`group_alive`/`kill_group`
  (Windows không có process group → trả 0/False, việc kill cây đã do psutil trong `native_backend`), `spawn_flags`
  (`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`), `fsync_dir` (no-op trên Windows), `FileLock`
  (`msvcrt.locking` thay `flock`).
- `agent/journal.py`: bỏ `import fcntl`, dùng `FileLock`; boot id/pid/process start qua platform layer; không
  `os.getpgid`/`os.killpg` trên Windows.
- `runtime/grant.py`: `kernel_boot_id()` dùng platform layer ⇒ **Windows không còn trả `no-boot-id`**, agent không
  bị từ chối chạy.
- `coordinator/store.py`: lock quarantine qua `FileLock`.
- `runtime/runner.py`: fsync thư mục qua `fsync_dir` (Windows bỏ qua).
- `agent/config.py`: bỏ kiểm mode 0600 trên Windows (Windows dùng ACL; mọi file sẽ báo 0666 và chặn oan).

Kết quả đo trong VM (04/11):
- `tests/test_platform_ops.py`: **11/11 đạt** (boot id `win-boot-*`, khoá file độc quyền, journal từ chối agent thứ hai…).
- `tests/test_preflight.py`: **35/35 đạt**.
- 8/8 module import được trên Windows: `platform_ops`, `agent.journal`, `runtime.grant`, `runtime.runner`,
  `agent.native_backend`, `agent.worker`, `coordinator.store`, `api.app`.
- **Agent thật chạy trong VM, nối vào coordinator trên Mac** (`http://10.211.55.2:18091`): `reconcile` 200,
  `booted`, DB có `worker(win-sabo, host_os=windows, boot_id=win-boot-11)` — boot id đọc từ registry, không phải
  `no-boot-id`.
- **Sinh identity trên Windows chạy trọn**: profile `Win · eBay 01` (preset `ebay-us`, pin vào máy Windows) →
  job identity → `gen_identity` trong VM → coordinator nhận, commit r0 → profile **ready**, `fingerprint_hash`
  `359aad889313`, summary: Windows, Chrome 148, 4 nhân, 1920×1080, `en-US` / `America/New_York`,
  `platform_version 19.0.0` (Windows 11 23H2).

**Hai lỗi thật chỉ lộ ra khi chạy trên Windows** (đã sửa + có test):
1. `executable_version()` trả `None` với bản ZIP: Chrome portable không có thư mục phiên bản cạnh `chrome.exe`,
   nên agent báo "không có engine" và không nhận job identity. Sửa: đọc thêm phiên bản từ tên thư mục
   (`…_148.0.7778.215-1.1_windows_x64\chrome.exe`).
2. `zoneinfo` trên Windows không có cơ sở dữ liệu IANA → `PersonaError: Unknown timezone` ở mọi múi giờ.
   Sửa: thêm **`tzdata==2026.6`** vào dependency (thuần Python) + test hồi quy.

- **Mở profile trên Windows: chưa xong, và lý do là môi trường chứ không phải code.** Đã có proxy test + probe
  (`phwin-proxy` 0.0.0.0:18128, `phwin-site` 0.0.0.0:18100), profile pin vào `win-sabo` có proxy thật; bấm Mở thì
  runtime bị `fenced` với `data_state = never_started`: agent đang chạy bằng `prlctl exec` nên ở **session 0**,
  không có desktop — Chromium có cửa sổ không khởi động được trong session đó.
  → Yêu cầu triển khai (ghi vào đây để không ai quên): **agent Windows phải chạy trong phiên đăng nhập của người
  dùng**, không phải service, không phải session 0. Cách đúng: Task Scheduler "Run only when user is logged on",
  hoặc một shortcut trong `shell:startup`. Đó cũng là điều D4 cần cho "tự chạy khi đăng nhập".
- Chưa làm: chạy trọn `test_runtime_grant.py` trong VM (prlctl cắt phiên dài) và mở/đóng browser trong phiên desktop
  (bước tiếp theo, cần khởi động lại agent trong phiên người dùng).

## 3. Windows (chưa chạy thử — cần máy Windows)

Kế hoạch, theo thứ tự:

1. **Agent chạy được**: port `journal.py` (fcntl/killpg → msvcrt/psutil hoặc Job Object), `grant.kernel_boot_id`
   đọc registry `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters`,
   `native_backend.executable_version` cho `chrome.exe`, `runner.write_atomic` bỏ fsync thư mục. Đây là D4-1
   trong `docs/HANDOFF.md` §6.
2. **Gói cài**: embeddable Python 3.12 (hoặc python-build-standalone cho Windows) + cùng layout
   `Resources\py`, `Resources\web`; launcher `.bat`/`.exe`; đóng gói bằng Inno Setup để có shortcut và
   "chạy khi đăng nhập" (Task Scheduler, `/RL LIMITED`).
3. **Tự chạy khi mở máy**: Task Scheduler, không dùng service (cửa sổ trình duyệt phải thuộc phiên người dùng).
4. **Kiểm**: chạy lại `spikes/desktop_d2/e2e.py` + `desktop_d3/e2e.py` trên Windows thật, và chuyển máy
   Windows → Windows vẫn còn đăng nhập (DPAPI, xem HANDOFF §5).

## 4. Cập nhật phiên bản

- Không tự cập nhật ngầm. App có `GET /api/v1/meta` (đã có) để dashboard hiện phiên bản; bản phát hành mới
  là file `.zip` trên share nội bộ, kèm ghi chú thay đổi.
- Muốn tự cập nhật kiểu Sparkle thì phải ký bằng Developer ID và có appcast — làm sau khi có chứng chỉ.

## 5. Việc còn lại để "cài một lần là dùng" (D4)

| Việc | Trạng thái | Ghi chú |
| --- | --- | --- |
| `.app` Mac có Python nhúng + dashboard | **xong 04/11** | `scripts/build_app_macos.py`, test `test_dashboard_is_served_when_web_dir_is_set` |
| `--check` báo tình trạng cài đặt | **xong** | không in mật khẩu |
| Ghép máy bằng mã từ UI | chưa | mã 8 ký tự → `worker_credential` (đã có bảng), thêm màn hình trong dashboard |
| Agent tự chạy khi đăng nhập | chưa | launchd plist trong bundle; Windows: Task Scheduler |
| "Đóng hết rồi thoát" | chưa | gọi close cho mọi runtime đang mở trước khi kill agent |
| Dấu phần cứng khi chuyển máy | chưa | màn hình, DPR, bản HĐH, hash font (ADR-006 §7) |
| Windows | chưa | cần máy Windows thật |
| Tải fpc 148 kèm kiểm sha256 khi cài | một phần | `dev_setup.py --fetch-engine` đã làm trên Mac; cần đưa vào bước cài của agent |

## 6. Bảo mật của gói

- Bundle chỉ chứa mã; bí mật nằm ở file env 0600 do người dùng tạo, hoặc trong vault (Postgres, mã hóa bằng
  master key). `--check` không in mật khẩu, chỉ in phần sau `@` của URL.
- API chỉ nghe `127.0.0.1` trong bản app. Ra ngoài Internet phải qua Tunnel + HTTPS (D5), không mở cổng.
- Bản app không bao gồm `--no-sandbox` hay bất kỳ nới lỏng sandbox nào; trình duyệt vẫn là fingerprint-chromium
  chạy trong sandbox của hệ điều hành.

## 4. Bản Windows (04/11/2026): `build/ProfileHub-windows-x64.zip` (43 MB)

`scripts/build_app_windows.py` dựng một thư mục chạy được, không cần installer, không cần quyền admin:

```
ProfileHub-windows-x64/
  ProfileHub.exe     launcher (biên dịch bằng csc có sẵn trên Windows, xem scripts/win_launcher.cs)
  CHECK.cmd          chẩn đoán + giữ màn hình
  RUN.cmd            chạy không qua .exe
  python\            CPython 3.12.10 embeddable + toàn bộ wheel win_amd64
  app\profilehub    backend
  app\web           dashboard đã build
  env.example
```

Vì sao dùng bản embeddable: không installer, không admin — đúng hình dạng máy nhân viên. Wheel được giải nén
vào `Lib\site-packages` (bản embeddable không có pip) và `python312._pth` được sửa để giữ `python312.zip`
(stdlib) rồi thêm `Lib\site-packages`, `..\app`.

Đã kiểm trong Windows 11 (Parallels, qua `prlctl`):

| Bước | Kết quả |
| --- | --- |
| Giải nén + biên dịch `ProfileHub.exe` bằng `csc` | OK |
| `import profilehub.desktop, profilehub.api.app, profilehub.agent.worker, webview` bằng python trong gói | OK, 3.12.10 |
| `--check` | đọc được env + master key, báo đúng `s3: missing`, DB timeout đúng như cấu hình thử |
| `--headless --port 18200` | `/api/v1/health` **200** `{"status":"ok"}`, `/` **200** (dashboard phục vụ từ gói) |

Ba lỗi thật chỉ lộ khi chạy trên Windows (đã sửa):
1. `._pth` bị ghi đè làm mất `python312.zip` → `Fatal Python error: init_fs_encoding… No module named 'encodings'`.
2. Thiếu dependency bắc cầu (`annotated-doc`, `typing-inspection`, rồi `opentelemetry` của fastapi). Cách sửa bền:
   wheelhouse để **pip tự resolve closure** thay vì liệt kê tay.
3. `--check` báo sai đường dẫn env và đòi mode 0600: Windows không có POSIX mode (mọi file là 0666), quyền do ACL.
   Đã thêm `%LOCALAPPDATA%\ProfileHub\profilehub.env` và bỏ kiểm mode trên Windows (`config._posix_modes_enforced`).

Chưa làm: bản cài tự động (Inno Setup / MSI), tự chạy khi đăng nhập (Task Scheduler), và **mở cửa sổ GUI trong
phiên người dùng** — `prlctl exec` chạy ở session 0 nên chỉ kiểm được chế độ headless; đó là bài test còn lại.

## 5. Bản cài một máy cho Windows: `build/ProfileHub-Setup-0.1.0.exe` (55 MB)

Yêu cầu của chủ dự án: cài bằng **exe**, chạy **local trên máy**, **không phải điền env / key**.

| Thành phần | Vai trò |
| --- | --- |
| `ProfileHub-Setup-0.1.0.exe` | Inno Setup: cài vào `%LOCALAPPDATA%\Programs\ProfileHub`, shortcut Desktop + Start Menu, mục gỡ cài, chạy được sau khi cài |
| `python\` | CPython 3.12 embeddable + toàn bộ wheel win_amd64 |
| `app\profilehub` + `app\web` | backend + dashboard |
| `pgsql\` | **PostgreSQL 16.4 đi kèm** (đã lược bỏ pgAdmin/StackBuilder/doc/locale: 102 MB) |
| `ProfileHub.exe` | launcher: chạy `pythonw -m profilehub.desktop --local` (không console) |

`--local` (`profilehub/local_mode.py`) làm hết phần khó, lần đầu chạy:

1. Tạo `%LOCALAPPDATA%\ProfileHub\` và **tự sinh master key** (32 byte, base64) — không có key nào để dán.
2. `initdb` một `pgdata` riêng, chọn cổng trống, ghi vào `local.json`, `pg_ctl start` (chỉ nghe 127.0.0.1).
3. `createdb profilehub`, chạy migration, đồng bộ engine builds.
4. Tạo admin `admin@profilehub.local` với mật khẩu ngẫu nhiên, ghi `login.txt` (UTF-8 BOM) — đăng nhập rồi đổi.
5. Object store = **thư mục `objects\`** (`LocalObjectStore`), vẫn tar + AES-256-GCM như bản S3.

Kiểm trong Windows 11 (Parallels, chạy dưới SYSTEM):

| Bước | Kết quả |
| --- | --- |
| Cài im lặng bằng Setup.exe | OK (có `ProfileHub.exe`, `pgsql\bin\pg_ctl.exe`) |
| Chạy `--local --headless` | **health 200 sau ~3 giây**, `pgdata` + `objects` được tạo, `login.txt` có |
| Cài đè phiên bản mới | OK — installer tự `pg_ctl stop` trước khi ghi đè (RestartManager chặn nếu PostgreSQL đang chạy) |

Lỗi thật đã gặp và sửa trong quá trình đóng gói:
1. `._pth` mất `python312.zip` → `No module named 'encodings'`.
2. Thiếu dependency bắc cầu → để pip tự resolve closure.
3. `--check` sai đường dẫn env + đòi mode 0600 (Windows không có POSIX mode).
4. Import tương đối `from .. import db` trong `local_mode.py` → `beyond top-level package`.
5. `print()` tiếng Việt trên console cp1252 → `UnicodeEncodeError` làm app thoát; giờ stdout là UTF-8 và log local viết ASCII.
6. Cài đè bị chặn vì PostgreSQL đang chạy → `[Code] PrepareToInstall` dừng `pg_ctl` trước.

## 6. Bản cài Windows 0.1.0 có engine ShardX (build 20/11/2026)

Bộ cài vẫn **56 MB** (engine không nhét trong gói). Thay đổi so với bản trước:

| Thành phần | Ghi chú |
| --- | --- |
| `app/vendor/shardx/fingerprints/` | 220 persona capture (3 MB, MIT) + `clean.json` (169 persona đã chấm) |
| `app/profilehub/engines/shardx_chromium.py` | provider engine thứ ba + `_normalise()` sửa lỗi thư viện |
| `app/profilehub/engines/provision.py` | tự cài engine lần đầu: tải → **kiểm sha256** → giải nén → **tỉ lọc 46 MB** |

Kiểm trên Windows 11 (Parallels, chạy dưới SYSTEM):

| Bước | Kết quả |
| --- | --- |
| Cài Setup.exe, chạy `--local` | **health 200 sau ~3 giây**, `login.txt` có |
| `ensure_engine()` | tải + xác minh + giải nén **11 giây**, **385 MB** sau tỉ lọc |
| Locale giữ lại | `en-US`, `en-GB`, `vi` (bỏ phần còn lại + SwiftShader) |
| Provider sinh identity | persona `win-amd-00001681`, variant `1920x1080@8`, UA Chrome/158, WebGL AMD 680M, `validate ok` |
| Mở Chromium thật | **không chạy được trong VM ARM** (engine x64) — cần máy Windows x64 thật hoặc VPS |

Lỗi thật đã gặp khi đóng gói lần này:

1. Bucket của họ trả **403** cho user-agent `Python-urllib` → phải gửi UA giống trình duyệt.
2. `library_dir()` đếm thư mục cha nên trong gói tìm sai chỗ (`<install>/vendor` thay vì `app/vendor`)
   → đổi sang dò ngược lên.
3. UI còn thiếu nhãn cho engine mới (`ENGINE_SHORT`, `ENGINE_GLYPH`, `PROTECTIONS`, `ENGINE_CAPABILITY`)
   → Vite build fail; đã bổ sung.

## 7. Hai kiểu giao engine cho nhân viên (20/11/2026)

Câu hỏi của chủ dự án: *"sao không tạo thành file cho mình luôn?"* — tạo được, và giờ có cả hai:

| | **Bản gọn** `ProfileHub-Setup-0.1.0.exe` | **Bản offline** `...-offline.exe` |
| --- | --- | --- |
| Kích thước bộ cài | **56 MB** | **191 MB** |
| Engine | tải lần mở profile đầu (206 MB → 385 MB sau tỉ lọc) | **nằm trong bộ cài**, không tải gì |
| Sau khi cài | `%LOCALAPPDATA%\ProfileHub\engine\<version>` | `%LOCALAPPDATA%\Programs\ProfileHub\engine\<version>` |
| Cần mạng | có, tới bucket của ShardX | **không** (LAN nội bộ, máy offline cũng được) |
| Kiểm toàn vẹn | sha256 archive trước khi giải nén | sha256 đã kiểm lúc đóng gói |
| Dùng khi | nhân viên có mạng, muốn cài nhanh | phát một lần cho cả công ty, hoặc mạng chặn |

Cách dựng:

```bash
python3 scripts/prepare_shardx_engine.py --zip ~/Downloads/ShardX-Windows.zip   # giải nén + tỉ lọc vào build/cache
python3 scripts/build_app_windows.py --local                 # bản gọn 56 MB
python3 scripts/build_app_windows.py --local --with-engine   # bản offline 191 MB
```

`provision.ensure_engine()` **ưu tiên bản nằm trong thư mục cài** (`bundled_executable()`), chỉ khi không có mới
tải. Đo trong Windows 11: bản offline cài xong có `engine/` 385 MB, `provider dùng bản bundled: True`, không tạo
bản tải về.

Ghi chú vận hành: khi cài đè, installer dừng PostgreSQL đi kèm trước (`PrepareToInstall` → `pg_ctl stop`). Nếu
lần cài trước bị treo giữa đường, Windows Restart Manager có thể còn giữ handle của `postgres.exe` và Setup sẽ
abort — đóng app rồi chạy lại là được (đã gặp và xác nhận trong VM).

## 8. Sửa theo review 20/11 (mục 3 trong PROMPT_DEEPSEEK)

| Lỗi | Sửa | Kiểm chứng |
| --- | --- | --- |
| `pywebview` resolve ra **2.1**, thiếu `pythonnet`/`tzdata`/`psutil` | thêm ba gói; `pywebview==6.2.1` tải riêng (`--no-deps`), `proxy_tools`/`bottle` dựng wheel tại chỗ | trên Windows: `pywebview 6.2.1`, `pythonnet 3.2.1` |
| Hai phiên bản `psycopg` trong một gói | wheelhouse luôn resolve lại từ đầu; `psycopg[binary]` hết bị hiểu là lớp ký tự | wheelhouse còn đúng 1 bản |
| `PY_SHA256` là chuỗi giả | ghim sha256 thật của Python embeddable; `verify_sha256()` chặn sau khi tải | `tests/test_build_pins.py` |
| Không có lock cho wheel | `scripts/windows-wheels.lock` (42 wheel, sha256); build từ chối wheel ngoài lock | build fail nếu lệch |
| macOS tải interpreter không kiểm hash | lấy `digest` từ GitHub API và xác minh sau khi tải | `verify_sha256` trong `build_app_macos.py` |
| Upgrader để lại file cũ (`pywebview-2.1` cạnh 6.2.1) | `[InstallDelete]` hai cây payload sở hữu + `profilehub/boot.py` dọn metadata trùng lúc khởi động | cài đè xong chỉ còn 6.2.1 |
| `initdb -A trust` (superuser cho mọi tiến trình local) | `-A scram-sha-256 --pwfile`, `PGPASSFILE`, nâng cấp một lần cho `pgdata` cũ | `pg_hba.conf`: 6 rule, **0 trust** |
| Thiếu `master.key` mà đã có database | **dừng và báo lỗi**, không sinh key mới; tạo key bằng link/O_EXCL | `tests/test_local_mode.py` |
| `pg_ctl` không dừng khi app thoát | `local_mode.stop()` gọi từ `desktop.main` finally; `[UninstallRun]` dừng trước khi gỡ | VM: "server stopped" khi cài đè |
| `_pg_bin` trả `Path("")` → nhánh thiếu PostgreSQL là mã chết | trả `None`, `_pg_bin_or_fail()` | test riêng |

Lỗi thật chỉ lộ khi chạy trên Windows (ghi lại để lần sau không mất thời gian):

1. `psql` **treo 300 s** vì chờ nhập mật khẩu → thêm `-w`, `stdin=DEVNULL`, timeout ngắn.
2. `ALTER ROLE ph PASSWORD '{pw}'.replace("'", "''")` **nhân đôi luôn dấu nháy bao** → PostgreSQL đọc thành
   `unrecognized role option`. Phải escape mật khẩu rồi mới bọc nháy.
3. Nâng cấp `pg_hba` trước khi role có mật khẩu → khoá chính app khỏi database; nay đặt mật khẩu trước,
   đổi rule sau, và `finally` luôn dọn dòng `trust` tạm.
4. Comment `;` trong `[Code]` của Inno là **lỗi cú pháp Pascal** → ISCC aborted mà script cũ vẫn copy Setup cũ,
   nên ba lần "cài bản mới" thực chất cài bản cũ. Script dựng giờ `throw` khi ISCC trả mã khác 0.
