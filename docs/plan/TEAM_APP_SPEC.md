# TEAM_APP_SPEC — đặc tả sản phẩm ProfileHub (bản nội bộ, cơ bản nhưng vận hành chuẩn)

Trạng thái: đặc tả v2 (sửa theo REVIEW_ROUND1), chờ review vòng 2. Hành vi kỹ thuật chi tiết ở CLOUD_SYNC_DESIGN và IMPLEMENTATION_PLAN.

## 1. Scope

Quy mô đã chốt: **vài nghìn profile, 10–20 nhân sự**. Việc đầu tiên: **đăng nhập tài khoản**. Automation để sau.

**Core Phase 1 (làm trước):**

- Profile Manager: bulk tạo profile, sinh identity, nhóm/tag/assignee;
- Proxy Manager: import CSV, ghép proxy↔profile một-một có preview, check hàng loạt;
- identity (fingerprint/UA) có version;
- **vault tài khoản**: tên đăng nhập, mật khẩu, mã 2FA (TOTP), có quyền xem riêng và audit;
- mở profile và **đăng nhập tay qua màn hình từ xa**, dán mật khẩu/mã 2FA từ vault vào remote;
- phiên website lưu trên cloud có revision;
- nhiều nhân sự trên nhiều máy, mỗi profile một bên điều khiển, chuyển quyền;
- import cookie vào profile (có cảnh báo và quyền riêng);
- nhãn trạng thái đăng nhập;
- giới hạn số profile mở mỗi người + hàng chờ slot + tự đóng runtime bỏ quên;
- audit, backup.

**Core Phase 2 (sau khi Phase 1 chạy ổn):**

- Automation Runner chung (script JS qua SDK REST);
- lịch/batch/API token;
- ChallengeManager cho job tự động;
- (tùy chọn) app desktop bọc dashboard.

**Optional (module riêng, brief và quyền riêng, không chặn core):**

- đăng Facebook Page (ưu tiên Graph API);
- listing eBay/Etsy;
- xử lý dữ liệu TikTok;
- tạo ảnh/caption bằng Muse/Grokbot.

**Để sau:**

- workflow builder kéo thả;
- marketplace script;
- nhiều workspace khách hàng / billing;
- cloud phone Android;
- extension store;
- theme sâu;
- clone profile kèm phiên;
- **broadcast thao tác đồng loạt** lên nhiều profile.

Cloud sync là đồng bộ dữ liệu, không phải phát click/type ra nhiều profile.

**Không làm** (theo brief và theo quyết định của plan):

- tạo tài khoản hàng loạt;
- đổi tài khoản hoặc proxy để né hạn chế;
- tích hợp dịch vụ giải CAPTCHA bên thứ ba: Phase 1 chọn xử lý tay; không nằm trong scope hiện tại. Nếu Phase 2 có nhu cầu thì quyết định riêng về capability/evidence/scope (CHALLENGE_HANDLING §1, A-15);
- scraper/crawl diện rộng.

## 2. Bảng chọn tính năng từ sản phẩm tham khảo

Đã đọc lại các trang G1/G2/M1/M2/D1/D2 ngày 09/10/2026. Đây là baseline thiết kế, không phải bằng chứng Camofox có engine hay tỷ lệ pass như các sản phẩm đó.

| Nguồn | Điều đọc được | Tính năng chọn | Cách áp dụng | Acceptance | MVP / Sau |
| --- | --- | --- | --- | --- | --- |
| G1 GoLogin profile sync | Đóng đúng cách thì upload lên cloud, lần sau khôi phục. Có trạng thái "ready". Khuyên không chạy cùng profile trên nhiều thiết bị; bài viết không mô tả lock | Đồng bộ khi đóng + trạng thái sync | Lease + revision + `sync_state` (CLOUD_SYNC_DESIGN §4.4). Mình **thêm lock** thay vì chỉ khuyến cáo | Không hiện Ready khi commit chưa xong; mở song song bị từ chối 409 | MVP |
| G2 GoLogin share | 3 mức Can run / Can edit / Full access, thu hồi được | Phân quyền theo profile/nhóm | `permission_grant`: `can_run`, `can_edit_identity_proxy`, `can_export_session`, `can_manage_scripts` | Nhân sự chỉ có `can_run` thì không sửa được identity/proxy và không export cookie (test API) | MVP |
| M1 Multilogin team | Lưu cloud để team dùng; folder theo khách/chiến dịch/nền tảng; tag; quy ước đặt tên; ghi chú trạng thái ngắn | Nhóm/tags/tên/ghi chú/assignee | Cột group, tags, note, assignee trong bảng; gợi ý mẫu tên `NỀNTẢNG_Nhóm_MụcĐích` | Lọc theo group/tag/assignee trả đúng và chỉ trong phạm vi quyền | MVP |
| M2 Multilogin automation | API start/stop profile, quản lý profile/proxy/cookie; dùng Playwright/Selenium/Puppeteer; script runner; token automation; giới hạn RPM | API có auth dùng chung backend với UI; runner script | REST API dùng chung RBAC/lock/sync; API token có scope và hạn; rate limit theo token. **Không** hứa kết nối Playwright/CDP trực tiếp (Camofox không mở; REPO_AUDIT Q6) | Script chạy qua token chịu cùng lock như UI; token hết hạn hoặc bị thu hồi thì 401 | Phase 2 (API token, runner); Phase 1 chỉ có API nội bộ cho dashboard |
| D1 Dolphin giao diện | Cột tùy chỉnh, tìm/lọc, bulk action, check proxy lẻ và hàng loạt, thùng rác khôi phục trong 48 giờ | Bảng gọn + bulk + check proxy + thùng rác | Bảng mặc định §4.1; bulk có preview và kết quả từng dòng; check proxy batch có giới hạn đồng thời; soft-delete giữ 30 ngày (cấu hình được) | Bulk trả `succeeded/failed/skipped` theo từng dòng; khôi phục giữ ID/identity/proxy | MVP |
| D2 Dolphin teamwork | Vai trò Admin/Teamlead/User; share và transfer; xóa thành viên thì mất quyền ngay, có tùy chọn chuyển profile | Hai vai trò + offboarding | Admin / Nhân sự (bỏ Teamlead). Profile luôn thuộc workspace nên không cần "transfer". Offboarding thu hồi đăng nhập, token và kết nối remote | Người đã bị thu hồi không điều khiển tiếp được bằng tab hoặc token cũ (Gate 4A) | MVP |

## 3. Vai trò và quyền

| Hành động | Admin | Nhân sự (mặc định) | Nhân sự có quyền thêm |
| --- | --- | --- | --- |
| Xem profile được cấp | ✓ (tất cả) | ✓ | |
| Mở/đóng, thao tác tay, chạy script đã duyệt trên profile được cấp | ✓ | ✓ (`can_run`) | |
| Sửa tên/tags/note/assignee | ✓ | ✓ (profile được cấp) | |
| Xem/copy mật khẩu, mã 2FA trong vault | ✓ | ✗ | `can_view_credentials` + MFA (mỗi lần có audit; không cần profile đang mở) |
| Dán mật khẩu/mã 2FA vào remote (inject) | ✓ | ✗ | `can_view_credentials` **và** đang giữ control của runtime đó |
| Sửa identity/proxy, đổi binding tài khoản | ✓ | ✗ | `can_edit_identity_proxy` |
| Export/import cookies/session | ✓ | ✗ | `can_export_session` |
| Tạo/sửa script, duyệt version | ✓ | ✗ | `can_manage_scripts` |
| Tạo nhân sự, cấp/thu hồi quyền, tiếp quản cưỡng bức, xóa/khôi phục profile, xem audit | ✓ | ✗ | |

Login vào tool (tài khoản nhân sự) **tách hẳn** khỏi login website trong profile. Đổi người hoặc thiết bị dashboard không đổi gì trong profile.

Phạm vi quyền (A-14):

- `can_export_session` chỉ chặn **đường export chính thức** của tool. Người đang điều khiển browser vẫn có thể thấy hoặc lấy dữ liệu qua chính trang web.
- Vì vậy chỉ giao quyền điều khiển cho người được tin với tài khoản đó.
- RBAC không thay được việc chọn đúng người.

## 4. Màn hình (table-first, ít màn hình)

> **v4 (task v3):** UI làm mới hoàn toàn trong `web/` (React + TypeScript), **không** dùng lại frontend, CSS, asset hay branding FoxProfile. Ngoài các mục dưới đây:
> - Profile có **engine** (Camoufox / fingerprint-chromium), chọn ở **bước đầu** khi tạo, sau đó cố định. Engine chưa qualify hiện nhãn "Thử nghiệm", chỉ dùng ở môi trường thử nghiệm.
> - Trạng thái hiển thị: "Đang khởi tạo", "Sẵn sàng", "Đang mở", "Đang sử dụng", "Đang đóng và lưu", "Cần khôi phục" (+ các lỗi). Luôn có màu kèm chữ và icon. "Đã lưu lúc …" chỉ hiện sau commit thành công.
> - Chi tiết profile tách "Cấu hình đã lưu" với "Số đo kiểm tra gần nhất".
> - Chức năng chưa có runtime (M2/M3) hiện **disabled kèm lý do**, không giả thành công. Dữ liệu fixture có nhãn "Mẫu" và banner.
> - Danh sách lọc/sắp xếp phía server, tối đa 100 dòng/trang, trả sẵn summary (một request cho cả trang).

1. **Đăng nhập** (email + mật khẩu, TOTP tùy chọn).
2. **Profiles (màn chính).**
   - Bảng mặc định: tên/ID ngắn · nhãn nền tảng · nhóm/tags · assignee · trạng thái chạy + ai/job đang giữ · proxy + lần check cuối · `sync_state` + revision + giờ sync · lần dùng cuối · actions (Mở / Xin điều khiển / Đóng / Chạy script…).
   - Cột tùy chọn ẩn/hiện. Tìm theo tên/ID/nền tảng/nhóm/assignee/trạng thái.
   - Phân trang, lọc, sắp xếp **phía server** (vài nghìn dòng).
   - Cột "Đăng nhập" theo nền tảng: `chưa login` / `đã login (nhân sự đánh dấu)` / `cần login lại` / `bị khóa/hạn chế`. Nhãn do người đặt hiển thị khác màu với trạng thái hệ thống kiểm được.
   - Chọn nhiều → bulk: gán nhóm/tags/assignee/quyền, check proxy, mở/đóng (có giới hạn đồng thời), chạy script (Phase 2).
   - Bulk luôn có màn **preview** rồi mới **kết quả từng dòng**.
3. **Chi tiết profile** (panel bên phải).
   - Tab Tổng quan (account refs, ghi chú, trạng thái đăng nhập).
   - Tab Tài khoản (vault): tên đăng nhập; các nút:
     - "Dán vào remote": chỉ bật khi mình đang giữ control. Hiện hostname đích, yêu cầu xác nhận đã click đúng ô;
     - "Mã 2FA hiện tại": đếm ngược 30 giây;
     - "Copy mật khẩu": cảnh báo đây là clipboard máy mình.

     Không bao giờ hiện secret 2FA.
   - Tab Identity: tóm tắt OS/UA/locale/timezone/screen/WebGL, version, engine build, lịch sử version. Không bắt operator đọc mọi thông số.
   - Tab Proxy: proxy đang gắn, chính sách exit, 10 lần check gần nhất.
   - Tab Phiên: revisions, nút khôi phục revision cũ (admin), cảnh báo "Phiên đã lưu: cookies + localStorage [+ IndexedDB]".
   - Tab Lịch sử (audit của profile).
4. **Tạo/sửa profile** (lẻ hoặc **bulk**).
   - Bulk: chọn số lượng N, nhóm, target OS, locale/timezone; ghép với proxy chưa gắn (tự ghép theo quốc gia, có preview); có thể ghép kèm file CSV tài khoản (nền tảng, login, mật khẩu, secret 2FA). Chạy thành job nền, kết quả từng dòng; báo phân bố identity (R-18).
   - Tên, nhóm, tags, target OS, locale/timezone (gợi ý theo proxy), chọn proxy (chỉ proxy chưa gắn).
   - Bấm "Sinh identity" để xem tóm tắt trước khi lưu.
   - Sửa identity của profile đã có thì tạo version mới, kèm lý do.
5. **Remote view.**
   - noVNC nhúng; thanh trên hiện profile, người đang điều khiển, revision base, thời gian checkpoint cuối, nút Checkpoint / Chuyển quyền / Đóng / "Đánh dấu đã login".
   - **Thanh "Profile đang mở của tôi"** (tối đa 5, cấu hình được) để chuyển nhanh giữa các remote view; hiện số slot còn trống của hệ thống.
   - Thu/phóng cửa sổ remote chỉ **scale hình**, không đổi kích thước màn hình của profile.
   - Người không giữ quyền thấy ảnh chụp màn hình định kỳ (chỉ xem) nếu có quyền xem.
6. **Proxies.** Bảng proxy: nhãn, host:port, protocol, chính sách exit, profile đang gắn, check gần nhất (IP/quốc gia/độ trễ/lỗi). Check lẻ hoặc batch (giới hạn 5 cùng lúc). Password không bao giờ hiển thị lại.
7. **Scripts** (Phase 2). Danh sách script → version (bất biến), input schema, capabilities, secret refs, trạng thái duyệt. Nút "Chạy thử trên profile…".
8. **Jobs** (Phase 2).
   - Bảng job/batch: trạng thái, profile, script@version, bước hiện tại, lỗi phân loại (`script` / `profile` / `proxy` / `runtime` / `challenge`), thời gian.
   - Chi tiết job: step log, output, artifact, nút Cancel / Pause / Resume / Reconcile.
9. **Lịch** (Phase 2). Cron + timezone + chính sách misfire + mục tiêu (profile/nhóm), xem trước 5 lần chạy kế tiếp (thể hiện đúng DST).
10. **Cần xử lý.** Phase 1: profile `cần login lại` / `bị khóa/hạn chế` / `sync_error`. Phase 2 thêm hàng đợi job `needs_action` và `waiting_challenge`: profile, loại, thời gian chờ, nút "Nhận xử lý" (giành quyền điều khiển rồi mở remote view).
11. **Quản trị.** Nhân sự (tạo, khóa, thu hồi, chuyển assignee), quyền, API token, worker/image, backup, audit log, thùng rác.
12. **Import CSV** (chỉ admin). Tải template → upload → preview kèm lỗi theo dòng (thiếu trường, proxy trùng, account trùng, định dạng sai), **mật khẩu/seed bị che** → xác nhận → kết quả từng dòng. Không ghi đè profile đang chạy và không ghi đè credential hiện có. File tạm mã hóa hoặc chỉ trong bộ nhớ, tự xóa.

## 5. Luồng operator và xử lý lỗi

### 5.0 Luồng chính Phase 1: đăng nhập tài khoản

1. Admin bulk tạo profile, ghép proxy, nhập tài khoản vào vault (CSV), giao assignee.
2. Nhân sự lọc "chưa login" của mình → bấm Mở. Hết slot thì vào hàng chờ, có thông báo khi tới lượt.
3. Trong remote view: mở trang đăng nhập → click vào ô → "Dán vào remote" (xác nhận hostname đúng) cho tên đăng nhập, rồi mật khẩu → nếu có 2FA thì "Mã 2FA hiện tại" → dán.
4. Gặp CAPTCHA/xác minh: nhân sự tự xử lý trong chính profile (CHALLENGE_HANDLING §1). Bị yêu cầu xác minh danh tính/khóa thì đánh dấu `bị khóa/hạn chế`, đóng profile, báo admin. **Không** đổi proxy hay profile để thử lại.
5. Đăng nhập xong → "Đánh dấu đã login" → Đóng → chờ **Ready (rN)**. Ready chỉ hiện khi bản phiên cuối **đã commit** và browser **đã được xác nhận dừng**.
6. Hôm sau mở lại để kiểm phiên còn. Mất phiên thì hệ thống chuyển sang `cần login lại` (nhân sự đánh dấu, hoặc detector của module nền tảng nếu có).

**Import cookie thay vì login tay** (quyền `can_export_session`, **chỉ khi profile đang Ready**, không import vào profile đang mở): chọn file Netscape hoặc JSON → preview số cookie theo domain → xác nhận → tạo revision mới, có hiệu lực ở lần mở kế tiếp. Import cookie không mang theo localStorage/IndexedDB hay fingerprint của trình duyệt cũ. Màn hình cảnh báo:

> Phiên từ trình duyệt khác (vd. Hidemium/Chromium) sang Camofox (Firefox) có thể bị nền tảng coi là thiết bị mới.

Khuyến nghị thử vài tài khoản trước (R-16).

### 5.1 Mở và thao tác tay

Bấm Mở → toast "Đang khởi động: tải phiên r12 → kiểm proxy → mở browser → kiểm qua browser" → remote view.

| Lỗi | Hiển thị | Hành động gợi ý |
| --- | --- | --- |
| `error_proxy` | "Proxy không kết nối được / exit IP lệch (dự kiến X, thấy Y)" | Mở tab Proxy; báo admin. **Không** có nút "chạy không proxy" |
| `error_identity` | "Identity đang chạy khác bản đã lưu" (trường lệch) | Báo admin; không cho chạy tiếp |
| `runtime_incompatible` | "Profile cần image X; worker hiện chạy Y" | Admin chạy migration |
| `409 đang dùng` | "Đang được A (máy …) / job #123 điều khiển từ HH:MM" | Xin điều khiển / chờ |
| `sync_error` / `conflict` | Banner đỏ trong bảng và chi tiết | Admin: thử lại / chọn revision |
| Hết slot | "Đang chờ slot (vị trí 3)" | Chờ hoặc đóng bớt profile của mình |
| `recovery_required` | "Chưa xác nhận được phiên trước đã dừng" hoặc "Còn bản phiên chưa đồng bộ" (thời điểm checkpoint cuối) | Admin xử lý. **Không** có nút mở khóa bỏ qua bằng chứng |
| `binding_conflict` | "Proxy/tài khoản cũ đã gắn profile khác" | Admin gắn lại binding; profile không mở được trước đó |
| Bị tự đóng do bỏ quên | Thông báo "Profile X đã tự đóng sau 30 phút không thao tác, phiên đã lưu rN" | Mở lại khi cần |

### 5.2 Đóng

Bấm Đóng → "Đang lưu phiên…" → chỉ khi commit xong **và** browser đã dừng mới hiện **Ready (r13)**. Upload lỗi thì browser vẫn được dừng, bản phiên giữ ở quarantine, profile chuyển `recovery_required` (CLOUD_SYNC_DESIGN §5.4). Admin chọn: thử lại / dùng revision cũ / khôi phục thành revision mới.

### 5.3 Chuyển quyền và tiếp quản

Người xin quyền bấm "Xin điều khiển". Người đang giữ nhận popup "Chuyển ngay / Từ chối". Không trả lời trong 2 phút thì admin có quyền "Tiếp quản".

Khi chuyển, màn hình cả hai bên hiện "Đang chuyển quyền…":

1. Hệ thống **ngắt hẳn đường nhập liệu của người cũ** (bàn phím, chuột, dán).
2. Có xác nhận ngắt xong mới mở cho người mới.
3. Không xác nhận được thì không giao cho ai, admin thử lại.

(Phase 2) Job đang chạy thì tạm dừng ở ranh giới step trước khi chuyển.

### 5.4 Challenge / 2FA / hết phiên

Job chuyển `waiting_challenge` hoặc `needs_action` và xuất hiện ở màn "Cần xử lý". Operator nhận xử lý, giải trong remote view, rồi bấm "Đã xong". Hệ thống kiểm trang đã qua challenge (CHALLENGE_HANDLING §4) rồi job tiếp tục.

### 5.5 Offboarding nhân sự

Admin bấm "Thu hồi". Trong cùng một thao tác:

- khóa đăng nhập;
- thu hồi mọi phiên dashboard và API token, tăng `auth_epoch`;
- gỡ khỏi policy Cloudflare Access + revoke phiên Access (chạy kèm; lỗi phía Cloudflare không làm chậm việc thu hồi trong ứng dụng);
- gateway đóng các kết nối remote của người đó;
- profile họ đang điều khiển chuyển control sang `unassigned` (runtime vẫn chạy, admin quyết định đóng hay giao người khác);
- job do họ tạo vẫn chạy theo token hệ thống, ghi `created_by` cũ;
- wizard gợi ý chuyển assignee các profile của họ.

Dữ liệu profile không bị xóa.

### 5.6 Xóa và khôi phục

Xóa (soft): chỉ khi profile không có runtime. Profile vào Thùng rác; binding proxy/account được **nhả có ghi nhớ**.

Khôi phục: kiểm proxy/account cũ còn trống không.

- Còn trống: gắn lại.
- Không còn: profile ở `binding_conflict`, **không mở được**, vì phiên cũ có thể vẫn đang đăng nhập tài khoản đó. Admin xử lý binding trước.

Identity và revision giữ nguyên. Hết retention thì job dọn dẹp xóa vĩnh viễn (có audit).

## 6. Nguyên tắc nhãn và trạng thái

- Trạng thái vận hành (`ready`, `running`, `recovery_required`, `error_proxy`…) **chỉ hệ thống đặt**.
- Nhãn nghiệp vụ do operator đặt (tags, note, "đã warm-up") hiển thị khác màu và **không bao giờ** được dùng như bằng chứng trạng thái website.
- Chẩn đoán "proxy OK / identity khớp" chỉ có nghĩa đúng như vậy, không có nghĩa "nền tảng đã tin profile". UI ghi rõ phạm vi kiểm tra.
