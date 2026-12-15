# CHALLENGE_HANDLING — CAPTCHA, kiểm tra automation, Cloudflare

Trạng thái: thiết kế v2 (sửa A-15), chờ review vòng 2. Chưa có test challenge nào chạy thật. Camofox **không có solver** (REPO_AUDIT Q8).

## 0. Theo phase

- **Phase 1 (đăng nhập tay):** nhân sự tự thấy và tự xử lý CAPTCHA/xác minh trong remote view của chính profile. Tool chỉ:
  - có nút "Ghi nhận challenge" (loại, nền tảng) để thống kê vào `challenge_attempt` với `resolution=operator`;
  - đánh dấu `bị khóa/hạn chế` khi gặp hạn chế tài khoản.

  Không cần detector tự động.
- **Phase 2 (job tự động):** ChallengeManager đầy đủ theo các mục dưới đây.

## 1. Quyết định phạm vi

**MVP xử lý challenge theo 3 cách:**

1. **Phát hiện** đúng loại.
2. **Chờ có giới hạn** để browser tự qua những kiểm tra không cần tương tác (vd. Cloudflare managed/JS challenge, Turnstile non-interactive). Đây là hành vi duyệt web bình thường của engine. Plan không thêm kỹ thuật vượt kiểm tra.
3. **Chuyển operator** giải tay ngay trong chính profile (cùng runtime, proxy, phiên), rồi **xác minh** trang đã qua và luồng gốc tiếp tục.

**Phạm vi hiện tại (A-15): Phase 1 chọn xử lý tay; không tích hợp dịch vụ giải CAPTCHA bên thứ ba trong scope hiện tại.**

- Brief §4A cho phép hai nhánh: resolver có hỗ trợ thực tế, **hoặc** chuyển operator. Plan chọn nhánh operator. Đây là **lựa chọn của người lập plan**, không phải lệnh cấm người dùng đã đặt.
- Lý do chọn: CAPTCHA là cơ chế chính các nền tảng dùng để chặn tự động hóa; gửi ảnh/sitekey ra bên thứ ba để lấy token là vượt rào chống bot, thường trái điều khoản nền tảng và làm tăng rủi ro khóa tài khoản. Ở Phase 1 (đăng nhập tay), nhân sự đã có mặt trong remote view nên không cần.
- Nếu Phase 2 có nhu cầu thì quyết định riêng: capability, evidence, scope. Người lập plan này (Claude) **sẽ không thiết kế** phần giải CAPTCHA tự động cho website bên thứ ba. Core không cần solver để pass.
- Interface `ChallengeResolver` chỉ dùng trên domain do chính người dùng sở hữu/cấu hình (vd. Turnstile test key trên test site).

## 2. Phân loại tín hiệu (không lẫn với nhau)

| Loại | Dấu hiệu quan sát được (detector) | Xử lý |
| --- | --- | --- |
| Cloudflare challenge page (JS/managed) | URL/HTML trang interstitial; script từ `challenges.cloudflare.com`; title kiểu "Just a moment…" | Chờ tối đa 30 giây xem tự qua; không qua thì chuyển operator |
| Turnstile widget trong trang | iframe `challenges.cloudflare.com/…turnstile…` | Non-interactive thì chờ; interactive thì chuyển operator |
| reCAPTCHA / hCaptcha / Arkose / DataDome / PerimeterX | iframe/script tương ứng (danh sách mẫu tái dùng ý tưởng từ `IFRAME_SKIP_PATTERNS`, `server.js:200-211`) | Chuyển operator |
| **Hết phiên** (bị đăng xuất) | Adapter nền tảng: trang login thay vì trang mong đợi | `needs_action` (login lại); không phải challenge |
| **2FA/OTP, xác minh danh tính** | Adapter: trang checkpoint/verify | `needs_action`, chỉ người có quyền xử lý |
| **Rate limit** | HTTP 429, thông báo giới hạn | Chờ theo cooldown cấu hình hoặc báo; không đổi account/proxy |
| **Hạn chế tài khoản** (khóa, chặn tính năng) | Adapter: thông báo hạn chế | `failed` + `needs_action`; **cấm** đổi account/proxy để né |

Detector chung chạy trong runner **sau mỗi lần điều hướng hoặc submit**. Nó dùng `snapshot` hoặc `evaluate` (đọc DOM, iframe src, title, URL). Adapter nền tảng (module optional) bổ sung detector riêng. Core không chứa logic của từng nền tảng.

## 3. State machine và ngân sách

```
running → challenge_detected → auto_waiting (≤ wait_s) → resolved → verify → running
                             ↘ needs_operator → operator_claimed → operator_done → verify → running
verify thất bại / hết hạn / quá ngân sách → failed (job) | needs_action
```

| Tham số (mặc định, cấu hình theo script/profile) | Giá trị |
| --- | --- |
| `auto_wait_s` | 30 |
| Thời gian chờ operator nhận | 30 phút; quá hạn thì job `needs_action`, giữ runtime tối đa 10 phút rồi checkpoint + đóng |
| Số challenge tối đa mỗi job | 3 (lần 4 → `failed`, `error_class=challenge_loop`) |
| Ngân sách challenge mỗi profile/ngày | 5; vượt thì tạm dừng job tự động trên profile đó 24 giờ (cooldown) và báo admin |
| Retry sau challenge | Chỉ lặp lại step **đọc**. Step side-effect đi theo quy tắc reconcile (IMPLEMENTATION_PLAN §6) |

Mọi lần đều ghi `challenge_attempt`: loại, host, thời điểm, cách xử lý, operator, kết quả, thời gian.

Thống kê auto/manual hiển thị ở màn Quản trị. Kết quả mock hoặc test key được **gắn nhãn `test`** và không tính vào thống kê thật.

## 4. Xác minh trước khi resume

"Đã giải" chưa đủ. Phải chứng minh website **chấp nhận** kết quả:

1. Detector chạy lại: không còn tín hiệu challenge.
2. Trang đạt **kỳ vọng của step** (script khai báo `expect`: URL pattern, selector có mặt, hoặc text). Vd. sau login, thấy phần tử chỉ có khi đã đăng nhập.
3. Với submit: dùng `reconcile()` của step (IMPLEMENTATION_PLAN §6). Không submit lại mù quáng.

Không đạt thì `needs_action`. Không bao giờ đánh dấu `resolved` chỉ dựa trên việc operator bấm "Đã xong".

## 5. Giữ đúng profile khi xử lý

- Operator giải trong **chính runtime** đang chạy job (chuyển quyền qua lease/control, CLOUD_SYNC_DESIGN §5.5). Không mở browser thứ hai, không đổi proxy.
- `cf_clearance` và cookie liên quan nằm trong storageState của **chính profile đó**. Không copy sang profile khác, không xuất riêng.
- Checkpoint trước khi chuyển operator và sau khi resume thành công.

## 6. Cloudflare: định nghĩa chính xác (nguồn chính thức, đọc 09/10/2026)

- **`cf_clearance`:**
  - cookie Cloudflare cấp sau khi người dùng vượt một Challenge (trang challenge, hoặc Turnstile có bật pre-clearance);
  - phạm vi là **zone** đã cấp, cho phép đi qua WAF Challenge của zone đó trong thời gian Challenge Passage;
  - có thể hết sớm nếu phiên bị đánh giá đáng ngờ;
  - tài liệu nói cookie "securely tied to the specific visitor and device it was issued to".

  Nguồn: developers.cloudflare.com/cloudflare-challenges/concepts/clearance/
- **Challenge Passage:** mặc định 30 phút, khuyến nghị 15–45 phút, do chủ website cấu hình, không áp dụng cho rate limiting rules. Nguồn: …/challenge-passage/
- **Turnstile token:** hiệu lực **300 giây**, **dùng một lần** (dùng lại báo `timeout-or-duplicate`), được chủ website kiểm qua `POST https://challenges.cloudflare.com/turnstile/v0/siteverify`. Nguồn: …/turnstile/get-started/server-side-validation/
- **Universal SSL** là chứng chỉ TLS miễn phí cho hostname của **domain mình đã đưa lên Cloudflare** (apex và subdomain cấp 1), hiệu lực 90 ngày, tự gia hạn. Nó bảo vệ kết nối người xem → Cloudflare. **Nó không cấp quyền vượt chống bot của website khác.** Nguồn: …/universal-ssl/enable-universal-ssl/

Hệ quả cho thiết kế:

- Không coi `cf_clearance` hay token là "chứng chỉ" dùng chung cho nhiều domain hay nhiều profile.
- Không lấy cookie rồi chuyển sang HTTP client khác với kỳ vọng giữ kết quả challenge. Tài liệu nói clearance gắn với visitor/thiết bị; mọi thao tác phải đi qua chính browser của profile.
- Không giả chứng chỉ, không tắt kiểm tra TLS, không tuyên bố "Cloudflare certified".
- Nếu "chứng chỉ Cloudflare" nghĩa là bằng chứng browser pass, thì giao **báo cáo test** (ngày, engine/image, môi trường, domain/flow, kết quả) theo §7.

**HTTPS cho dashboard (deployment):**

- Chọn (người dùng muốn dùng Cloudflare): domain của người dùng trên Cloudflare, dashboard qua **Cloudflare Tunnel + Access**, Universal SSL ở edge, TLS edge → origin qua Tunnel. WebSocket remote view qua Tunnel kiểm ở S1.4.
- Dự phòng: Tailscale end-to-end (IMPLEMENTATION_PLAN §2.1).

## 7. Kế hoạch kiểm chứng

| Loại evidence | Cách làm | Chứng minh được | Không chứng minh |
| --- | --- | --- | --- |
| Tích hợp (test key) | Test site của mình nhúng Turnstile với **test sitekey chính thức**: `1x00000000000000000000AA` luôn qua, `2x00000000000000000000AB` luôn trượt, `3x00000000000000000000FF` buộc tương tác; secret test `1x…AA`, `2x…AA`, `3x…AA` (token đã dùng). Nguồn: developers.cloudflare.com/turnstile/troubleshooting/testing/ | Detector, state machine, chuyển operator, verify, ngân sách, nhãn `test` | Browser vượt được challenge thật |
| Domain có challenge do mình cấu hình | Domain của người dùng trên Cloudflare + WAF custom rule "Managed Challenge" cho một path test | Engine có tự qua managed challenge trong cấu hình đó không; `cf_clearance` có giữ qua checkpoint/restore không | Kết quả trên website khác |
| Website thật | Theo PLATFORM_COMPATIBILITY, chỉ flow được phép, tài khoản được chỉ định | Hành vi thực tế tại thời điểm test | Lần sau cũng như vậy |

Không cố tạo challenge bằng cách gửi request dồn dập tới website của người khác. Một lần pass không chứng minh mọi nền tảng đều pass. Không gặp CAPTCHA cũng không chứng minh có khả năng xử lý.

## 8. Ma trận năng lực (ban đầu, trước test)

| Loại | Supported automatically | Requires operator | Not supported | Evidence hiện có |
| --- | --- | --- | --- | --- |
| Cloudflare managed/JS challenge | Chỉ khi engine tự qua trong `auto_wait_s` | Có (fallback) | — | Chưa test |
| Turnstile non-interactive | Như trên | Có | — | Chưa test |
| Turnstile interactive, reCAPTCHA, hCaptcha, Arkose… | — | Có | Giải tự động bằng bên thứ ba (quyết định §1) | Chưa test |
| Hết phiên | — | Có (login lại) | — | — |
| 2FA/OTP/xác minh danh tính | — | Có (người có quyền) | — | — |
| Rate limit | Chờ cooldown | Báo | Đổi account/proxy | — |
| Hạn chế tài khoản | — | Báo admin | Mọi cách né | — |

Cập nhật ma trận sau Gate 1A và từng lần qualification nền tảng.
