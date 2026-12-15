# Trạng thái sau REVIEW_V7 (10/10/2026)

> **REVIEW_V8 (10/10/2026): PASS DEV.** V7-01 **Closed DEV**. Không có yêu cầu sửa bắt buộc mới. Vòng review DEV kết thúc; không cần review V9 cho V7-01. Lần gửi tiếp theo là bằng chứng S1b (HTTPS/proxy/egress, sandbox theo engine/build/worker), kèm diff nếu mã liên quan đổi.

## Bảng trạng thái hiện hành (sau REVIEW_V8)

| Mục | Trạng thái |
| --- | --- |
| V7-01 | **Closed DEV** |
| V6-01 | **Closed** |
| V5-01, V5-02, V5-03, V5-04 | **Closed DEV** |
| V4-02, V4-03 | **Closed DEV** trong phạm vi đã review; GC thật, backup M6, UI RPO theo loại dữ liệu ở milestone riêng |
| V4-04 | Guard/preflight DEV được chấp nhận, redirect đã đóng ở DEV; proxy/HTTPS/egress production **Pending S1b** |
| V4-05 | Đủ trường để đo; fingerprint-chromium giả lập **FAIL**; native x86_64 **Pending S1b**. `not_present`/`unreadable:*` không phải PASS |
| ADR-003 bản 4 và các quyết định đã duyệt | Giữ nguyên |
| M2 | **Tiếp tục**, không xin mở lại |
| Production / Gate 1 | Chưa nghiệm thu (`S1B_ACCEPTANCE.md`) |

Phần dưới là trạng thái lúc gửi gói v5 (trước REVIEW_V8).

Nguồn: `REVIEW_V7.md`. M2 tiếp tục; không xin mở lại. Chưa nghiệm thu production/Gate 1.

| Mục | Trạng thái |
| --- | --- |
| V6-01 | **Closed** (reviewer) |
| V5-02 | **Closed DEV** (reviewer) |
| V5-01, V5-03, V5-04 | **Closed DEV** |
| V4-02, V4-03 | **Closed DEV** trong phạm vi đã review. GC thật, backup M6, UI RPO theo loại dữ liệu ở milestone riêng |
| V4-04 | Guard preflight bắt buộc được công nhận. **V7-01** (redirect) đã sửa ở dưới, chờ reviewer đóng. Proxy/HTTPS/egress production Pending S1b |
| V4-05 | Đủ trường để đo S1b. fingerprint-chromium giả lập vẫn **FAIL**; native Pending |
| ADR-003 bản 4, tên evidence, cửa sổ đo mạng, sửa `activate` | Chấp thuận (reviewer) |

## V7-01: redirect vượt kiểm tra preflight

**Tái hiện bằng browser thật** (trên image cũ, source `f6147bb4…`; reviewer mới tái hiện bằng stub):
- Raw: `v7_01-before-fix-camoufox/`, `v7_01-before-fix-fingerprint_chromium/`.
- Probe cấu hình là `/_egress_redirect_*`, đích cuối là `/_egress` trả đúng IP của proxy.
- Kết quả, cả hai engine, cả 3 ca (302 cùng host; 302 sang origin `:8001`; chuỗi 302 → 302): runtime **tới READY**, và site ghi nhận browser đã gọi **mọi hop**.

**Sửa** (`runtime/runner.py`, `runtime/preflight.py`), theo contract "probe trả trực tiếp JSON 2xx, không nhận redirect":
1. Probe chạy trên một trang **riêng** (`about:blank`, mở bằng `context.new_page()`, đóng sau probe có timeout). Runner gọi `fetch(url, {redirect: "manual", credentials: "omit", cache: "no-store"})` **trong chính browser**, nên vẫn đi qua proxy; không thay bằng HTTP client ngoài browser.
   - `redirect: "manual"`: browser **không đi theo** redirect, nên đích redirect (kể cả HTTP khi downgrade) không nhận request nào. Kết quả là `opaqueredirect`, hoặc lỗi mạng nếu redirect thiếu header CORS. Cả hai đều fail.
   - `credentials: "omit"`: cookie của profile không còn gửi tới probe. Bản cũ dùng `goto` gửi kèm cookie cùng host.
2. `judge_fetch` từ chối khi:
   - **redirect**: `opaqueredirect`, `redirected`, hoặc trang thấy response 3xx;
   - **request khác** endpoint phát sinh trong lúc probe;
   - **URL response khác endpoint** đã cấu hình, sau chuẩn hóa (scheme/host chữ thường, bỏ port mặc định, path rỗng = `/`).
   Sau đó mới tới status/body/egress như cũ.
3. Lỗi vẫn đi `proxy_preflight_failed`: không READY, không receipt đóng sạch. URL trong log bỏ query.
4. Contract của probe (DEV fixture và production): trả 2xx JSON trực tiếp, có `Access-Control-Allow-Origin: *` (fetch từ trang trắng là cross-origin).

Thêm theo REVIEW_V7 §4: nhãn AppArmor trong `/ph/sandbox` không còn là `None`. Thiếu dữ liệu ghi rõ `not_present` hoặc `unreadable:<lỗi>`; S1b không coi đó là PASS.

## Regression

| Ca REVIEW_V7 §3 | Unit / runner (pytest) | Browser thật DEV, hai engine (S1.6) |
| --- | --- | --- |
| Direct 200, JSON đúng IP | `test_a_direct_https_answer_passes`; `test_the_preflight_reports_the_egress_it_saw` | `normal_renew_and_stop` (READY, egress = IP proxy) |
| HTTPS 302 → HTTPS, kể cả cùng host | `test_a_redirect_is_never_accepted[https_302_to_https_same_host]`; runner `probe_redirect` | `preflight_redirect_same_host_refused`, `preflight_redirect_other_origin_refused`: fail `probe_redirect`, đích nhận **0** request |
| HTTPS 302 → HTTP | `[https_302_to_http]`, `[https_302_without_cors]`; `test_the_answer_must_come_from_the_configured_endpoint` | Cùng code path; ca HTTPS thật để S1b (xem dưới) |
| HTTPS → HTTP → HTTPS | `[https_http_https_chain]`; `test_the_probe_may_cause_no_other_request` | `preflight_redirect_chain_refused`: fail ở hop đầu, hop sau nhận **0** request |
| Thiếu probe / egress sai / proxy auth | giữ nguyên | `preflight_missing_refused`, `preflight_wrong_egress_never_ready`, `preflight_proxy_auth_fails_never_ready`: không READY |

**Giới hạn ghi rõ:** fixture browser DEV là HTTP. DEV không có TLS mà browser tin cậy, trừ khi tắt kiểm chứng chỉ, mà việc đó bị cấm. Vì vậy các ca có HTTPS chạy bằng unit/runner test.
- Code path không phụ thuộc scheme: với `redirect: "manual"` browser dừng ở response 3xx đầu tiên.
- Browser thật đã cho thấy đích redirect nhận 0 request.
- Ba ca trên probe HTTPS thật (gồm listener HTTP phải ghi 0 request) đã thêm vào `S1B_ACCEPTANCE.md`.
- `egress_ip_not_in` một mình chỉ chứng minh IP không nằm trong danh sách trực tiếp. S1b kiểm thêm routing/egress với danh sách trực tiếp IPv4 + IPv6.

## Kết quả lần chạy

Source `7f1bcb5e4645a50ee9d5ff0cf318cce1bbe23bd59bbf079d43ab3ba70f73af11`. Image `ph-runtime-camoufox:dev-arm64` `sha256:514f18c86b9531ce4d04dd9a4d0b63f7050b795ac02642257ae1247abfe588f0`, `ph-runtime-fpchromium:dev-amd64` `sha256:9e7c2175fe150201a129575caf78370e3aff0c300952d9c05950bbb4b45ead40`.

| Bộ | Camoufox (arm64 native) | fingerprint-chromium (amd64 giả lập) |
| --- | --- | --- |
| pytest backend | **250/250** (preflight 35, runtime/grant 41, coordinator 55, agent 25, snapshot 14, store 10, migration 9; còn lại 61 API/engine/vault) | cùng code |
| S1.6 (19 + 3 redirect) | **22/22**, 366.0 s | **22/22**, 456.9 s |
| S1.3E (mọi managed launch đi qua preflight mới) | **26/26**, 83.2 s | **26/26**, 149.0 s |

Probe sau sửa không còn mang cookie của profile. Lấy từ log site của lần S1.3E fingerprint-chromium cuối: 4 request `/_egress` (runtime A–D), **0** có cookie; các request bình thường tới site vẫn có cookie (28). Raw ở `v7_01/probe_cookies_s13e_fpc.json`. Ở gói v4, probe `goto` còn gửi `ph_c/ph_d/ph_e`.

## Phát hiện khi chạy

- **Race của bản sửa đầu** (giữ nguyên ở `s1_3e-v7-camoufox-first-run/` kèm `NOTE.md`):
  - bản đầu dùng trang đầu tiên của browser và điều hướng nó về `about:blank`;
  - trên profile Camoufox vừa restore, trang đó còn đang tự điều hướng, nên runtime B fail `probe_error` ("navigation interrupted");
  - fail-closed đúng (không READY), nhưng là lỗi thật. Đã sửa bằng trang riêng cho probe, rồi build lại và chạy lại mọi bộ.
- **fingerprint-chromium, proxy sai mật khẩu:** `fetch` không tự kết thúc mà chờ tới timeout của probe (20 s) rồi mới fail. Kết quả vẫn đúng (không READY), chỉ chậm hơn `goto` cũ. Camoufox fail ngay (`NetworkError`).
- **Camoufox gửi request đầu không kèm auth**, nên trang thấy response 407 rồi mới tới response thật. 407 không phải 3xx, không bị coi là redirect.
- **AppArmor trên Docker Desktop:** đọc nhãn trả `EINVAL`, ghi là `unreadable:OSError:22` (kernel VM không có AppArmor). Không phải PASS.
