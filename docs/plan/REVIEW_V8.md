# ProfileHub — REVIEW V8

Ngày: 10/10/2026. Đầu vào: `S1_3_S1_6_evidence_v5.zip` và `REVIEW_PROMPT_V8.md`.

**Kết luận: PASS DEV; V7-01 Closed DEV. Không có yêu cầu sửa bắt buộc mới trong phần thay đổi được review. M2 tiếp tục theo phê duyệt hiện có.** Nghiệm thu production/Gate 1 vẫn phụ thuộc S1b trên môi trường đích.

Phạm vi vòng này: bản sửa redirect preflight, regression liên quan, contract CORS/cookie của probe, nhãn AppArmor thiếu dữ liệu và cách sửa race khi khôi phục phiên. Các quyết định kiến trúc và mục đã đóng được giữ nguyên.

**Trả lời 5 câu hỏi trong prompt**

| Câu hỏi | Quyết định | Căn cứ và giới hạn |
| --- | --- | --- |
| 1. Đóng V7-01? | **Có — Closed DEV** | Probe chạy bằng `fetch` trong chính browser/context có proxy, dùng `redirect: "manual"`, `credentials: "omit"`. Bộ đánh giá từ chối redirect, request ngoài endpoint và response URL không khớp. Raw sau sửa trên cả hai engine cho thấy dừng ở hop đầu, không READY, các đích sau nhận 0 request. |
| 2. Regression đủ DEV? | **Đủ** | Có tái hiện trước sửa bằng browser thật, kiểm tra sau sửa trên hai engine, unit/runner cho các URL HTTPS, và chạy lại đầy đủ S1.6/S1.3E. Browser fixture hiện là HTTP; HTTPS với TLS được tin cậy và các ca downgrade thực tế vẫn phải chạy ở S1b. |
| 3. CORS và bỏ cookie có phù hợp? | **Chấp nhận contract cho S1b** | Endpoint probe chuyên dụng trả trực tiếp JSON 2xx và `Access-Control-Allow-Origin: *`, không cần cookie của profile. Khi triển khai phải cấu hình endpoint đúng contract và giữ kiểm chứng TLS. Đây chưa phải bằng chứng endpoint production đã hoạt động. |
| 4. Nhãn AppArmor mới? | **Chấp nhận** | `not_present` / `unreadable:<lỗi>` phản ánh thiếu dữ liệu rõ hơn `None`. Cả hai không được tính là PASS. `unreadable:OSError:22` chỉ xác nhận lần đọc thất bại; riêng mã lỗi không đủ kết luận nguyên nhân kernel hay trạng thái bảo vệ. |
| 5. Trang probe riêng sửa race? | **Chấp nhận ở DEV** | `_preflight` tạo trang mới, không điều hướng trang khôi phục đầu tiên; có tháo listener và đóng trang trong `finally`. Bản lỗi đầu được giữ riêng và bản cuối chạy lại S1.3E thành công trên cả hai engine. |

**Căn cứ đóng V7-01**

Đã đọc thay đổi trong `src/runtime/runner.py`, `src/runtime/preflight.py`, fixture HTTP, các assertion trong S1.6 và test liên quan. `PROBE_FETCH_JS` thực hiện fetch với manual redirect, bỏ credentials, tắt cache và có timeout. `judge_fetch` xét tín hiệu redirect trước khi chấp nhận status/body/egress; URL được chuẩn hóa để so khớp endpoint. Lỗi tiếp tục đi qua `proxy_preflight_failed`, không chuyển sang READY và không tạo receipt đóng sạch.

Theo tài liệu Fetch, response của manual redirect có thể là `opaqueredirect` với status 0; vì vậy chỉ kiểm tra HTTP 3xx là chưa đủ. Bản sửa đã xử lý trường hợp này cùng tín hiệu `redirected`, response 3xx quan sát được và lỗi fetch/CORS. Tài liệu: [Request.redirect](https://developer.mozilla.org/en-US/docs/Web/API/Request/redirect), [Response.type](https://developer.mozilla.org/en-US/docs/Web/API/Response/type).

| Bằng chứng browser thật do tác giả cung cấp | Camoufox | fingerprint-chromium |
| --- | --- | --- |
| Trước sửa: 302 cùng host, khác origin và chuỗi 302 | Cả 3 tới READY, mọi hop được gọi | Cả 3 tới READY, mọi hop được gọi |
| Sau sửa: 3 ca tương ứng | Cả 3 fail `probe_redirect`, 0 request tới các hop sau | Cả 3 fail `probe_redirect`, 0 request tới các hop sau |
| Trạng thái sau lỗi redirect | Không READY, không heartbeat, container đã dọn | Không READY, không heartbeat, container đã dọn |

Assertion trong `spikes/s1_6_fencing/fencing.py` kiểm tra endpoint đầu có đúng một hit và tổng hit của các endpoint sau bằng 0. Kết luận không chỉ dựa vào nhãn PASS trong report. Response 407 khi Camoufox thực hiện proxy authentication không bị nhầm thành redirect.

Đường dẫn raw: `v7_01-before-fix-camoufox/`, `v7_01-before-fix-fingerprint_chromium/`, `s1_6/`, `s1_6-fingerprint_chromium/`. Các ca HTTPS → HTTPS, HTTPS → HTTP và HTTPS → HTTP → HTTPS bằng browser với chứng chỉ hợp lệ đã nằm trong `docs/S1B_ACCEPTANCE.md`; chưa được coi là đã chạy thực tế trong gói DEV này.

**Contract probe và sửa race**

Chấp nhận endpoint probe không dùng phiên đăng nhập, trả JSON chứa egress IP theo schema hiện có, không redirect, có CORS cho request từ trang trắng. `Access-Control-Allow-Origin: *` phù hợp với fetch bỏ credentials; endpoint không nên phụ thuộc cookie của profile. Tài liệu: [Access-Control-Allow-Origin](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Access-Control-Allow-Origin).

Raw `v7_01/probe_cookies_s13e_fpc.json` ghi 4 request probe không mang cookie, trong khi 28 request thông thường tới site có cookie. Đây là bằng chứng trực tiếp của lần S1.3E fingerprint-chromium được ghi lại; không mở rộng thành tuyên bố đã ghi nhận cookie traffic cho cả hai engine.

Lỗi bản đầu ở `s1_3e-v7-camoufox-first-run/` là race thật khi điều hướng trang vừa restore về `about:blank`; hệ thống đã fail-closed. Bản cuối dùng `context.new_page()` riêng, có cleanup và timeout. Cách sửa tránh tác động vào trang khôi phục đang điều hướng; kết quả lưu/khôi phục phiên sau sửa đã được chạy lại. Không cần mở thêm vòng sửa race trong phạm vi này.

**Độ tin cậy và phạm vi kiểm chứng**

Đã đối chiếu độc lập 403/403 mục trong `SHA256SUMS`, 87/87 mục source manifest và digest tổng hợp. Prompt đính kèm khớp bản trong gói. Các report cuối và `image-map.json` cùng chỉ về source dưới đây; các lần trước sửa và lần sửa đầu thất bại được tách riêng. Sáu sidecar hash của các report trước sửa/cuối cũng khớp.

```text
Input ZIP SHA256:
309827d85b6dc75b627449bf5ff6eefe03815ebfd256ac9746396814f6dca382

Source SHA256 dùng cho kết luận:
7f1bcb5e4645a50ee9d5ff0cf318cce1bbe23bd59bbf079d43ab3ba70f73af11

Camoufox image ID:
sha256:514f18c86b9531ce4d04dd9a4d0b63f7050b795ac02642257ae1247abfe588f0

fingerprint-chromium image ID:
sha256:9e7c2175fe150201a129575caf78370e3aff0c300952d9c05950bbb4b45ead40
```

| Bộ kiểm tra | Kết quả trong evidence tác giả |
| --- | --- |
| pytest backend | 250/250; JUnit không có failure, error hoặc skipped |
| S1.6 Camoufox arm64 native | 22/22 |
| S1.6 fingerprint-chromium amd64 giả lập | 22/22 |
| S1.3E Camoufox arm64 native | 26/26 |
| S1.3E fingerprint-chromium amd64 giả lập | 26/26 |

Reviewer đã chạy thêm **11/11 kiểm tra độc lập** trên Python source thực tế: 9 ca `judge_fetch`, 2 ca `_preflight` với browser stub. Các ca gồm direct/normalized URL, redirect, response URL downgrade, extra request, fetch error, egress sai và vòng đời trang probe riêng. Stub kiểm tra trang mới được tạo/đóng, listener được tháo và trang đầu không bị truy cập. Script và kết quả kèm trong ZIP review.

Giới hạn: checker không thực thi JavaScript hay browser thật. Reviewer không rebuild/pull image, chạy Docker/Postgres, chạy lại toàn bộ pytest hoặc tự tái hiện browser E2E trong môi trường này. Kết quả browser/JUnit ở trên là raw evidence của tác giả đã được kiểm tra cùng source và provenance. Đối chiếu digest xác nhận tính nhất quán của gói, không phải chứng thực độc lập nội dung binary image.

**Trạng thái bàn giao**

| Mục | Trạng thái sau V8 |
| --- | --- |
| V7-01 | **Closed DEV** |
| V6-01 | Giữ **Closed** |
| V5-01, V5-02, V5-03, V5-04 | Giữ **Closed DEV** |
| V4-02, V4-03 | Giữ **Closed DEV** trong phạm vi đã review; các phần theo milestone riêng giữ nguyên |
| V4-04 | Guard/preflight DEV được chấp nhận, redirect DEV đã đóng; proxy/HTTPS/egress production **Pending S1b** |
| V4-05 | Đủ trường để đo; sandbox fingerprint-chromium giả lập vẫn **FAIL**, native x86_64 **Pending S1b** |
| ADR-003 bản 4 và các quyết định đã được chấp thuận | Giữ nguyên |
| M2 | Tiếp tục; không cần xin mở lại |
| Production/Gate 1 | Chưa nghiệm thu |

Claude cập nhật bảng trạng thái theo review này và tiếp tục công việc M2 đã duyệt. Không cần gửi lại toàn bộ gói DEV hoặc xin review V9 chỉ để xác nhận V7-01. Khi có hạ tầng S1b, gửi phần bằng chứng mới của HTTPS/proxy/egress và sandbox theo từng engine/build/worker, kèm diff nếu có thay đổi mã liên quan. Vòng review DEV hiện tại kết thúc tại đây.
