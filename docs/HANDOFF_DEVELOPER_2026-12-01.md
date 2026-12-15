# Bàn giao cho developer — 01/12/2026

Tài liệu này để một **developer** (người, không phải AI) tiếp nhận ProfileHub và làm nốt phần còn thiếu.
Đọc hết §1–§4 trước khi mở code. Mọi con số trong tài liệu này đã được đo lại ngày **01/12/2026**, không phải ước lượng.

Chủ dự án: **Sabo** (anh). Giao tiếp **tiếng Việt**. Không commit/push trừ khi anh ấy yêu cầu — và thư mục này **không phải git repo** (không có `.git`), nên mọi thay đổi chỉ nằm trên đĩa.

---

## 1. Sản phẩm đang ở đâu

ProfileHub là trình quản lý **trình duyệt antidetect nội bộ**: nhân viên chạy nhiều tài khoản sàn TMĐT / mạng xã hội, mỗi tài khoản một profile với fingerprint, proxy, cookie và snapshot riêng, khoá theo người và theo máy.

**Đã chạy được, đã cài thật:**

| Hạng mục | Trạng thái | Bằng chứng |
| --- | --- | --- |
| Backend (FastAPI + Postgres) | Xong, 61 endpoint | `pytest -q` → **710 passed, 22 skipped** (76.96s) |
| Web (React + Vite) | Xong | `pnpm typecheck` sạch, `pnpm build` 415ms |
| Agent desktop (macOS/Windows) | Xong | test `test_agent.py`, `test_worker_daemon.py` |
| Runner (Playwright) + preflight | Xong | `test_runtime_grant.py`, `test_direct_egress.py` |
| Snapshot / restore / fencing | Xong, bất biến đã review | `test_restore_errors.py`, `test_envelope.py` |
| Bản cài Windows | Đã cài thật trên VM | `health 200` sau 6 s, `pg_hba` 0 rule `trust` |
| Bản cài macOS | Dựng được, chưa ký notarize | `scripts/build_app_macos.py` |
| 3 engine | fpc 148, camoufox, ShardX 158/157 | `engines/`, `test_persona_pin.py` |
| Đợt sửa review 20/11 (7 nhóm) | **Xong 100%** | `docs/HANDOFF_2026-11-20.md` §7b |

**Chưa xong** (chi tiết §3): phục hồi volume bị giữ, kiểm GUI trên Windows x64 thật, đo fingerprint trên máy thật, vài chỗ UI còn nuốt lỗi.

---

## 2. Chạy trong 5 phút

```bash
# 0) Docker Desktop phải chạy
docker start ph-pg-dev ph-s3-dev        # Postgres :55432, S3 (SeaweedFS) :58333

# 1) Backend
cd profilehub/backend
PYTHONPATH=. .venv/bin/python -m pytest -q            # 710 passed, 22 skipped
PYTHONPATH=. .venv/bin/python -m profilehub.cli --help

# 2) Web
cd profilehub/web && pnpm typecheck && pnpm build

# 3) Chạy local một máy (không cần env, không cần key)
cd profilehub && PYTHONPATH=backend backend/.venv/bin/python -m profilehub.desktop --local --port 18200
#   → http://127.0.0.1:18200  (PostgreSQL + object store nhúng trong %LOCALAPPDATA%/ProfileHub hoặc ~/Library/Application Support/ProfileHub)

# 4) DEV stack có worker + web
cd profilehub && PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d2/dev_stack.py   # API :18080, worker :18081
cd profilehub/web && pnpm dev --mode m2 --port 5174
```

Nếu `pytest` ra hàng trăm `error` với `Connection refused ... :55432`: Docker chưa lên. Không phải lỗi code.

**Máy mới, chưa có gì:** `python3 scripts/dev_setup.py` (tạo container, `.dev/`, venv, pnpm, migration, admin đầu tiên; mật khẩu ghi ra file 0600, không in ra màn hình).

---

## 3. Việc còn thiếu — làm theo thứ tự này

### 3.1 `kept-volumes` không có đường phục hồi (ưu tiên 1, ~1–2 ngày)

**Hiện tượng:** agent không commit được snapshot cuối (mất mạng, hết lease) thì `finish(..., keep_volume=True)` giữ thư mục profile và ghi `kept-volumes/<runtime_id>.json`. **Không có gì đọc lại** → dữ liệu phiên đó coi như mất, dù file còn trên đĩa.

**Liên quan:**
- `backend/profilehub/agent/fencing.py::reconcile` — nơi ghi.
- `backend/profilehub/agent/native_backend.py::finish` — nơi ghi (`kept / f"{runtime_id}.json"`).
- `backend/profilehub/coordinator/core.py::unconfirmed_runtimes` — đã trả `data_state`.

**Cần làm:**
1. Viết `docs/adr/ADR-008-kept-volume-recovery.md` (tiếng Việt): khi nào volume bị giữ, ai được nhận, kiểm gì trước khi dùng, xử lý khi head đã tiến.
2. Lệnh CLI `python -m profilehub.cli kept-volumes list|adopt <runtime_id>` (hoặc endpoint admin — chọn một, đừng làm cả hai).
3. Luật fail-closed: volume không rõ nguồn / thiếu file / head đã tiến hơn volume → **từ chối**, mã lỗi tiếng Anh, message tiếng Việt.
4. Xoá bản ghi sau khi nhận thành công.
5. Test mới `backend/tests/test_kept_volume_recovery.py`: nhận được; từ chối khi head mới hơn; từ chối khi file hỏng; bản ghi bị xoá sau khi nhận.

**Xong khi:** 4 test trên xanh + toàn bộ suite vẫn 710+ passed.

### 3.2 Chưa kiểm GUI trên Windows x64 thật (~0.5 ngày, cần máy)

**Hiện tượng:** bản cài đã cài trên VM Windows 11 (ARM, session 0) và `health 200`, nhưng **cửa sổ pywebview chưa từng hiện**. Engine ShardX cũng không chạy được trong VM đó (`GPU process exited unexpectedly: exit_code=34`).

**Cần làm trên một máy Windows x64 thật (hoặc VPS có GUI):**
1. Cài `build/ProfileHub-Setup-0.1.0.exe` (bản nhẹ) hoặc `…-offline.exe`.
2. Mở app → cửa sổ hiện, đăng nhập, tạo 1 profile fpc, mở, đóng.
3. Chạy ShardX: `scripts/fetch_shardx_engine.py --platform windows-amd64` rồi tạo profile ShardX persona Windows, mở `https://abrahamjuliot.github.io/creepjs/` → kỳ vọng `lies: 0`, `trash: []`.
4. Ghi lại ảnh chụp + log vào `docs/HANDOFF_2026-11-20.md` §7b.

**Xong khi:** có ảnh cửa sổ thật + kết quả CreepJS, hoặc ghi rõ lỗi kèm log.

### 3.3 Direct egress chưa có test qua runner thật (~0.5 ngày)

Hiện `tests/test_direct_egress.py` kiểm tầng spec (`preflight.parse(direct=True)`) và tầng agent (`direct_preflight()`), **chưa** chứng minh runner nhận `{"mode": "direct"}` rồi READY có `egress_ip`.

**Cần làm:** thêm test vào `tests/test_runtime_grant.py` (đã có harness giả lập Playwright): spec direct → READY có `egress_ip` + `egress_mode: "direct"`; probe lỗi → `LAUNCH_FAILED proxy_preflight_failed`. **Không** nới lỏng: profile có proxy vẫn phải đòi `egress_ip_in`.

### 3.4 UI còn nuốt lỗi (~0.5 ngày)

- `web/src/features/shell/Sidebar.tsx`: `useMeta()` lỗi → chỉ mất nhãn môi trường, không có thông báo. Thêm nhãn "không tải được môi trường".
- Rà `grep -rn "?? \[\]" web/src` — chỗ nào lỗi trông như "rỗng" ở màn hình chính (profiles, proxies, runtimes) thì tách nhánh `isError`. Đừng đụng mảng tĩnh.

### 3.5 Việc nhỏ, không chặn

- `Sidebar`/`meta` như trên.
- `tests/test_engine_provision_hardening.py::test_two_profiles_opening_at_once_unpack_once` dùng thread cùng process; khoá hiện là `threading.Lock` — nếu sau này agent chạy nhiều process thì phải đổi sang file lock.
- macOS chưa notarize: `scripts/build_app_macos.py` dựng được `.app` nhưng Gatekeeper sẽ chặn nếu phát cho người ngoài. Cần Apple Developer ID + `notarytool`.

---

## 4. Luật không được vi phạm

Đọc `profilehub/AGENTS.md`. Tóm tắt phần dễ vi phạm nhất:

**Bí mật:** không in/log/commit mật khẩu, token, cookie, master key, khoá S3, TOTP. Giá trị bí mật chỉ vào vault (`services/common.store_secret`); audit chỉ ghi số lượng/id.

**Bất biến đã review** (đổi thì phải có ADR/diff ngắn trước):
- lease + fencing token + death proof; receipt đóng sạch; staged restore; DEK theo operation; AES-256-GCM AAD `workspace|profile|snapshot|identity_version`; object write-once.
- Identity, preflight, restore **fail-closed** — không có "thử lại rồi cho qua".
- Mỗi lần mở có quản lý phải có proxy + preflight. Ngoại lệ duy nhất: `allow_direct_egress` (ADR-007) — và **vẫn phải đo IP ra**, ghi vào READY + audit.
- Host lock: profile ShardX chỉ mở trên máy cùng OS persona, trừ khi admin bật `allow_host_drift` (audit `profile.host_drift`).

**Không làm:** tắt TLS; `--no-sandbox`; container privileged; dịch vụ giải CAPTCHA; bot giả hành vi người; đổi tài khoản/proxy để né khoá nền tảng; đăng bài bằng điều khiển trình duyệt (chỉ qua API chính thức).

**Quy ước:** migration **chỉ thêm**, số tiếp theo `0021`. Comment/docstring **tiếng Anh**, `docs/` **tiếng Việt**, UI tiếng Việt. Không làm giao diện giả: nút chưa có backend thì ghi "chưa làm".

**Định nghĩa xong:** test đỏ trước → sửa nhỏ nhất → xanh → chạy cả bộ → cập nhật `docs/HANDOFF_2026-11-20.md` §7b.

---

## 5. Kiến trúc trong 10 dòng

```
Người dùng (web)  ──HTTP──▶  Control plane (FastAPI)
                              ├─ Postgres: profile, lease, snapshot, audit
                              ├─ Object store (S3/SeaweedFS | local dir): snapshot mã hoá
                              └─ Placement: chọn worker theo OS / host lock / roaming

Agent (mỗi máy)   ──poll──▶  Control plane
  ├─ nhận command (identity | open | close | snapshot)
  ├─ native backend (macOS/Windows) hoặc Docker backend (Linux)
  └─ runner (Playwright) mở Chromium với identity + proxy, chạy preflight, báo READY

Engine: fingerprint_chromium | camoufox | shardx_chromium (persona JSON)
```

| Thư mục | Vai trò |
| --- | --- |
| `backend/profilehub/coordinator/` | lease, fencing, placement, snapshot, identity + r0 |
| `backend/profilehub/agent/` | daemon, native/docker backend, restore, provision |
| `backend/profilehub/runtime/` | runner, preflight, gen_identity, portable |
| `backend/profilehub/engines/` | contract + 3 provider + `provision.py` |
| `backend/profilehub/api/app.py` | 61 endpoint |
| `backend/profilehub/migrations/` | `0001`…`0020` |
| `web/src/features/` | profiles, proxies, runtime, auth, palette |
| `scripts/build_app_windows.py` | đóng gói Windows (CPython embeddable + wheel lock 42 gói) |
| `scripts/build_app_macos.py` | đóng gói macOS (python-build-standalone) |
| `installer/ProfileHub.iss` | Inno Setup, `PrivilegesRequired=lowest` |

Chi tiết đầy đủ: `docs/CODE_MAP.md`.

---

## 6. Bẫy đã gặp — đừng trả giá lần hai

| Bẫy | Triệu chứng | Cách đúng |
| --- | --- | --- |
| `pnpm tsc --noEmit -p .` | "checks 0 files" (`tsconfig` có `"files": []`) | dùng `pnpm typecheck` / `pnpm build` |
| `psql` không `-w` | treo 300 s chờ mật khẩu | `-w`, `stdin=DEVNULL`, timeout 30 s |
| `ALTER ROLE … '{pw}'.replace("'","''")` | `unrecognized role option` (nháy bao bị nhân đôi) | escape mật khẩu **rồi** mới bọc nháy |
| Đổi `pg_hba` trước khi role có mật khẩu | app khoá chính mình khỏi DB | đặt mật khẩu trước, `finally` dọn dòng `trust` tạm |
| Comment `;` trong `[Code]` Inno | ISCC abort, script cũ vẫn copy Setup cũ → "cài bản mới" thực chất cài bản cũ | dùng `//`; script dựng `throw` khi ISCC ≠ 0 |
| SeaweedFS hết volume | hàng loạt test đỏ `No writable volumes` | `-volume.max=0 -master.volumeSizeLimitMB=1024` (đã sửa trong `dev_setup.py`) |
| `_pick_persona` fallback im lặng | profile trình bày máy khác persona | nay **ném `IdentityInvalid`** — đừng nới lại |
| Thiếu nhãn engine mới | UI hiện "?" | thêm vào `web/src/lib/labels.ts` |

---

## 7. ShardX — cần biết trước khi động vào

- Là **Chromium bên thứ ba** (ProxyShard/ShardBrowser), archive 206 MB (Windows amd64) / macOS arm64. **Không** có mã nguồn trong repo này.
- Persona library: 220 bộ JSON (MIT, 3 MB, đã có trong `vendor/shardx/`).
- Chạy: `chrome.exe --fingerprint-profile=<json>`.
- Ghim build + sha256 ở `backend/profilehub/engines/shardx_chromium.py::BUILD`; đổi version phải sửa cả `VERSION_BY_ARCH` và `archive_sha256`.
- Lấy engine: `python3 scripts/fetch_shardx_engine.py --platform windows-amd64` (in ra sha256 để đối chiếu).
- **Chưa rõ license phân phối lại** — anh Sabo đang kiểm. Đừng tự ý đóng gói vào bản phát cho khách.
- Không có build cho Linux và Mac Intel (`host_arch()` từ chối rõ ràng).

---

## 8. Checklist nhận việc (đánh dấu khi xong)

- [ ] `docker start ph-pg-dev ph-s3-dev` + `pytest -q` → 710 passed, 22 skipped
- [ ] `pnpm typecheck && pnpm build` sạch
- [ ] Đọc `AGENTS.md`, `docs/HANDOFF_2026-11-20.md` §7b, `docs/CODE_MAP.md`
- [ ] 3.1 kept-volumes + ADR-008 + 4 test
- [ ] 3.2 GUI Windows x64 thật (nếu có máy)
- [ ] 3.3 direct egress qua runner
- [ ] 3.4 UI không nuốt lỗi
- [ ] Cập nhật handoff + báo cáo tiếng Việt cho anh Sabo (số test trước/sau, việc còn lại)
