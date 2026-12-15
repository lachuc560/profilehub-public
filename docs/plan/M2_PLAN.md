# M2: kế hoạch làm (sau REVIEW_V8, 10/10/2026)

**Mục tiêu DEV của M2:** nhân sự bấm **Mở** trên UI → runtime chạy trên worker (Docker DEV) qua agent thật → làm việc → **Đóng** → bản full được commit → profile về **Ready**. Toàn bộ đi qua kênh worker của ADR-005. Nghiệm thu production vẫn theo `S1B_ACCEPTANCE.md`.

Giữ nguyên mọi hợp đồng đã review: lease/fencing, grant tuyệt đối, close barrier, receipt, data_state, restore guard, network gate + preflight, quarantine, conditional PUT.

| Phần | Nội dung | Phụ thuộc | Trạng thái |
| --- | --- | --- | --- |
| **M2-1** Kênh worker | ADR-005; migration (credential, command, artifact); worker app + xác thực; `CoordinatorClient` (`DbCoordinator`/`HttpCoordinator`); artifact + DEK theo operation; URL ký sẵn; agent dùng client | — | **Xong DEV**: `tests/test_worker_channel.py` 17 ca; spike S1.3E/S1.6 vẫn đạt |
| **M2-2** Xếp chỗ và mở/đóng | Kiểm tương thích engine/build/worker class/digest; slot (`capacity_slots`); hạn mức theo nhân sự (`max_runtimes`); hàng chờ + vị trí; lệnh `start`/`stop` cho worker; API `open`/`close`/trạng thái runtime; holder thật; `expire_leases` chạy định kỳ | M2-1 | **Xong DEV (backend)**: `coordinator/placement.py`, `services/runtimes.py`, API open/close/runtime/mine, scheduler; `tests/test_placement.py` 15 ca. UI ở M2-6 |
| **M2-3** Worker sản phẩm | `RuntimeBackend` sản phẩm thay `SpikeBackend` (create/start/cổng mạng/preflight từ cấu hình worker/push grant/close/pack bound/staged restore); daemon agent (đăng ký, reconcile, poll, checkpoint định kỳ, đóng → pack → commit, quét quarantine) | M2-1, M2-2 | **Xong DEV**: `agent/{config,runtime_backend,worker}.py`; `tests/test_worker_daemon.py`; E2E `spikes/m2_e2e` (API → xếp chỗ → worker API HTTP → daemon → container thật → đóng → commit → mở lại) |
| **M2-4** Identity + r0 qua worker | Job maintenance `initial`: sinh identity trong image của engine, commit r0, bỏ trạng thái `waiting_for_worker` | M2-3 | **Xong DEV**: `coordinator/initial.py` (giao job, kiểm identity khớp yêu cầu, lưu canonical, commit r0 ở coordinator), migration 0010; test 6 ca; E2E tạo profile qua service → worker sinh identity trong image → Ready |
| **M2-5** Tự đóng khi rảnh | Heartbeat control, `idle` sau 10 phút, checkpoint + tự đóng sau 30 phút, audit `auto_close_idle` | M2-3 (control đầy đủ ở M3) | **Xong DEV (backend)**: heartbeat của người giữ (`POST /runtimes/heartbeat`), scheduler đóng bình thường sau 30 phút không heartbeat + audit `runtime.auto_close_idle` (migration 0011); test 2 ca. Heartbeat từ remote view thay thế ở M3 |
| **M2-6** UI | Bật Mở/Đóng; toast tiến trình; vị trí hàng chờ; thanh "profile tôi đang mở" (tối đa 5) + slot trống; holder; xử lý `recovery_required` cho admin | M2-2 | **Xong DEV**: `web/src/features/runtime/*` (Mở/Đóng/Hủy chờ, toast tiến trình, "Profile tôi đang mở", heartbeat, khôi phục cho admin), bảng/panel/bulk; tsc + build đạt; ảnh `docs/screenshots/2026-10-10-m2-ui/` |
| **E2E DEV** | Click Mở trên UI → READY → làm việc → Đóng → Ready; cả hai engine; TEST-SITE + proxy test | Tất cả | **Đạt DEV**: `spikes/m2_e2e/e2e.py` 14/14 cả hai engine (API thật, worker thật); bấm Mở/Đóng trên **UI thật với worker thật** cả hai engine (`spikes/m2_e2e/dev_stack.py`, ảnh `docs/screenshots/2026-10-10-m2-real-worker/`) |

| **M2-7** Cấu hình thiết bị (phản hồi 10/10) | Mẫu máy theo loại (laptop, PC văn phòng, PC cấu hình cao) cho từng hệ điều hành; nút Ngẫu nhiên; sửa từng mục; engine sinh identity đúng cấu hình; coordinator từ chối identity lệch; container ghim đúng số nhân; xếp chỗ theo số CPU của worker | M2-4 | **Xong DEV**: `engines/devices.py`, migration 0012, `GET /device-catalog`, `web/src/features/profiles/DevicePanel.tsx`; `tests/test_devices.py` 13 ca; 27 tổ hợp Camoufox sinh đúng trong image và qua kiểm drift khi launch; đo trong trình duyệt đang chạy (cả hai engine) khớp màn hình/số nhân/GPU; ảnh `docs/screenshots/2026-10-10-device-presets/` |

| **M2-8** Tạo nhiều profile (phản hồi 10/10) | Dán danh sách proxy (mỗi dòng một profile) hoặc nhập số lượng; tên theo tiền tố + số; mỗi profile một cấu hình máy ngẫu nhiên (trộn loại máy theo tỉ lệ máy thật); quốc gia đặt proxy + múi giờ + ngôn ngữ + vị trí; xem trước; tạo tất cả hoặc không tạo profile nào | M2-7 | **Xong DEV**: `POST /profiles/batch` (`services/profiles.create_batch`, tối đa 100, mỗi profile qua `create` nên kiểm và audit như tạo lẻ, thêm audit `profile.batch_create`), `web/src/features/profiles/BatchCreateSheet.tsx`; `tests/test_profile_batch.py` 4 ca; thử trên UI thật: 4 profile → Sẵn sàng, mỗi profile proxy riêng, cấu hình khớp |

| **M2-10** Vai trò engine + đánh giá nâng cấp (11/10) | Profile tài khoản chỉ dùng fingerprint-chromium; Camoufox giữ cho scraping (`engines.ENGINE_ROLES`, ẩn khỏi form tạo profile); bản build engine bị thay sẽ tự ngừng cho profile mới; probe thêm kiểm dấu vết tự động hóa (rò `Runtime.enable`, `navigator.webdriver`, biến toàn cục của driver); thử fingerprint-chromium 150 rồi giữ 148 (bản 150 sập 28/30 lần khi vẽ emoji, bản 148 0/30); CloakBrowser: không tích hợp (bản free cũ hơn, bản mới trả phí và gọi máy chủ cấp phép, mã đóng) | M2-9 | **Xong DEV**: E2E 14/14 trên fingerprint-chromium; `spikes/engine_checks/emoji_crash.py` là bước bắt buộc trước khi nâng engine |
| **M2-9** Trang mở sẵn + sửa điểm yếu đã đo (11/10) | Mỗi profile một danh sách trang (http/https, tối đa 10, không chứa mật khẩu) tự mở thành tab mỗi lần mở, cạnh các tab được khôi phục; fingerprint-chromium có taskbar như máy thật; engine mặc định là fingerprint-chromium | M2-8 | **Xong DEV**: migration 0013 `start_urls`; tạo lẻ, tạo nhiều, sửa trong panel; `runtime/runner.open_start_tabs`; `runtime/workarea.py` (EWMH `_NET_WORKAREA` qua libX11); đo trên worker thật: 2 trang mở sẵn → 2 tab, `screen` 1920×1080 avail 1920×1040; test 2 ca |

**Quyết định 11/10 (Sabo):** Camoufox tạm dừng cho profile mới (`cli.PAUSED_FOR_NEW`, áp dụng mỗi lần `migrate`); profile Camoufox đã có vẫn mở được; code, test và harness vẫn chạy cả hai engine. Lý do: hình WebGL giống nhau giữa các profile trên cùng máy chạy. Xem lại khi có bản Camoufox có nhiễu WebGL. Danh sách nền tảng tài khoản thêm eBay, Etsy, Poshmark, TikTok Shop.

Không làm (quyết định 10/10): tự động lướt web, tự tạo view, "warmup" tạo cookie hành vi giả. Đó là tạo hoạt động giả để qua mặt hệ thống chống gian lận của nền tảng; các profile cùng chạy một kịch bản tự động còn tạo dấu hiệu chung để bị gom cụm. Thay bằng: nhập cookie của phiên thật (M5) và dùng thật.

Không thuộc M2: remote view/handoff (M3), import cookie (M5), GC/backup (M6), worker native và proxy thật (S1b).

## Phát hiện khi làm M2

- **Identity qua `jsonb` không giữ nguyên giá trị.** Postgres ghi `3.4028234663852886e+38` (Float32 max trong audio fingerprint của Camoufox) thành số nguyên 39 chữ số. Browser từ chối khởi động ("Integer exceeds 64-bit range") và checksum identity cũng lệch. Đã sửa: identity lưu dưới dạng **văn bản JSON canonical** (migration 0009, `coordinator/identity.py`) và kiểm checksum trước khi launch. Không có văn bản thì dựng lại từ cột, và chỉ launch nếu khớp checksum. E2E bắt được lỗi này; có test hồi quy `tests/test_identity_store.py`.
- **TOTP `valid_for_s` có thể ra 0** ở giây cuối của chu kỳ. Đã đổi sang làm tròn lên.
- **Worker chưa báo số slot.** Daemon nay gửi `capacity_slots` cùng image digest khi khởi động.

- **Số nhân CPU trước đây lấy theo máy sinh identity.** Camoufox mặc định báo số nhân của máy đang chạy lúc sinh, nên mọi profile sinh trên cùng worker có cùng số nhân; fingerprint-chromium chọn ngẫu nhiên nhưng container không bị giới hạn, nên số nhân đo được bằng cách chạy song song khác số nhân khai báo. Nay số nhân theo mẫu máy, container được ghim đúng số CPU đó (`--cpuset-cpus`), xếp chỗ chỉ dùng worker đủ CPU. Identity cũ có số nhân lớn hơn worker thì chạy không ghim và ghi chú `cpu_pin_skipped`.
- **Mô hình fingerprint của Camoufox không luôn tôn trọng điều kiện màn hình** (1600×900 Windows ra 1440×900 khoảng một nửa số lần). Bộ sinh rút lại tới khi đúng; không đúng thì báo lỗi, không lưu identity lệch.
- **GPU của fingerprint-chromium do seed quyết định** (binary 148 không có switch chọn GPU), nên UI ghi rõ "engine tự chọn theo seed" thay vì cho chọn.

- **Độ riêng và độ ổn định của fingerprint (đo 10/10, probe trong image, cùng một mẫu máy):**
  - 40 identity Camoufox khác nhau toàn bộ; audio seed 40/40; camera/micro 33/40; font 14/40.
  - Mở lại cùng profile từ bản lưu sang thư mục khác (mô phỏng mở trên worker khác):
    - fingerprint-chromium: 26/26 trường giống hệt;
    - Camoufox: 26/27, chỉ canvas khác.
  - Canvas của Camoufox đổi theo phiên do bảo vệ fingerprint mặc định của Firefox (`privacy.baselineFingerprintingProtection`); tắt nó thì canvas cố định nhưng các profile cùng bộ font sẽ trùng canvas, nên giữ mặc định.
  - WebGL vẽ bằng `readPixels`: Camoufox cho cùng một hash ở mọi profile trên cùng image (render phần mềm, bản Firefox này không có nhiễu WebGL; `toDataURL` thì Firefox đổi theo phiên); fingerprint-chromium khác nhau theo seed và cố định qua các lần mở. Là tín hiệu có thể gom cụm các profile Camoufox; theo dõi khi nâng bản Camoufox.
  - fingerprint-chromium báo `availHeight` bằng `height` (không có taskbar): Xvfb không có window manager. Đã sửa (M2-9): runner công bố vùng làm việc EWMH trước khi mở trình duyệt (Windows 40 px, macOS 25 px, Linux 27 px).
  - Font của fingerprint-chromium (11/10, đo theo độ rộng chữ): tên font chủ yếu theo hệ điều hành giả lập (Arial, Ebrima, Franklin Gothic… / Menlo, Avenir, Geneva…), nhưng khoảng 2/12 seed báo thêm một tên font Linux ("Noto Sans", "Loma", "WenQuanYi Zen Hei"). Đây là nhiễu font của chính trình duyệt theo seed: giấu font đó khỏi fontconfig không đổi kết quả (đã thử, đã gỡ). **Đã sửa (11/10):** khi sinh identity trong image, trình duyệt chạy offline, headless một lần để đo 36 tên font chỉ Linux có; seed nào lộ thì bốc seed khác (tối đa 12 lần, quá thì từ chối). Đo: trung bình 1,8 lần (Windows), 2,7 lần (macOS), 8–12 giây mỗi identity trên Mac giả lập amd64; kết quả ghi trong `payload.font_check`; E2E 14/14.

## Review nội bộ code M2 (10/10/2026): 9 lỗi → sửa → test hồi quy

Một agent review độc lập đọc code M2 và tìm ra 9 lỗi; các test lúc đó chưa chạm tới những đường lỗi này. Sửa xong cả 9, mỗi lỗi có test hồi quy (tên test bắt đầu bằng `test_fN_`).

| # | Lỗi | Sửa |
| --- | --- | --- |
| F1 | Checkpoint lỗi giữ operation mở → lần đóng bị từ chối (`pipeline_busy`) → đóng không sạch → volume bị xóa (**mất dữ liệu**) | Export overlay trước rồi mới mở operation; operation còn mở được làm tiếp với cùng nội dung; core cho lần **đóng** thay thế checkpoint treo của chính runtime đó (đánh `abandoned`); không xóa volume khi chưa commit được bản full |
| F2 | Start/stop lỗi không được làm lại → profile kẹt; sweep quarantine chạy sau reconcile nên không bao giờ commit được | Mọi lỗi start kết thúc bằng stop proof; commit lúc đóng thử lại có giới hạn, lưu tiến độ để làm tiếp; không ACK khi chưa có proof (`retry`); sweep quarantine chạy **trước** reconcile |
| F3 | Xóa profile đang chờ slot làm scheduler dừng; 50 request kẹt chiếm cả cửa sổ tick | Xóa profile thì hủy request đang chờ; mỗi request xử lý trong savepoint riêng; lọc trong SQL; xếp chỗ theo từng engine |
| F4 | Long-poll quay vòng liên tục khi lệnh đang xử lý; ACK mất thì không bao giờ ACK lại; poll chiếm thread | Chỉ giao lại lệnh chưa ACK sau 120 s; endpoint poll dạng async; daemon lưu kết quả và ACK lại khi lệnh được giao lại |
| F5 | API trả lời **trước** khi transaction COMMIT (ACK chưa bền) | `Depends(conn, scope="function")` ở cả API nhân sự lẫn API worker; test bỏ bản sửa thì fail |
| F6 | Worker gửi được stop proof loại `power_off` (loại chỉ dành cho admin) | Kênh worker chỉ nhận `same_boot` / `new_boot` |
| F7 | Deadlock giữa tick và hủy chờ | Thứ tự khóa thống nhất: profile → request → worker; tick dùng `SKIP LOCKED` |
| F8 | Mở song song vượt hạn mức | Khóa dòng operator trước khi đếm |
| F9 | Job identity kẹt khi worker chết; job lỗi thử lại mãi; r0 kẹt khi lease khởi tạo hết hạn | Job quá 10 phút được giao lại; tối đa 3 lần, sau đó đánh `identity_failed`; giãn cách 60 s giữa các lần; r0 đi tiếp bằng recovery attempt của **cùng** operation, từ bản đã seal |

Reviewer xác nhận **không** có lỗ hổng phân quyền giữa các worker và **không** lộ secret.
