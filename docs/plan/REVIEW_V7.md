# ProfileHub — Review V7

Ngày: 10/10/2026. Reviewer: Codex. Review tập trung diff v3 → v4 và evidence liên quan; không mở lại kiến trúc hoặc các closure trước.

**Kết luận: V6-01 Closed; V5-02 Closed DEV.** Toàn bộ V5-01…04 nay Closed DEV; phần Ready/recovery của V4-03 đủ đóng ở mức DEV theo phạm vi đã review. **M2 tiếp tục.** Preflight đã có guard bắt buộc và regression tốt, nhưng còn một lỗi redirect cần sửa trong V4-04 trước S1b. Chưa nghiệm thu production/Gate 1; sandbox Chromium giả lập vẫn FAIL.

## 1. Trả lời prompt V7

| Mục | Quyết định |
|---|---|
| V6-01 + V5-02 | **Closed / Closed DEV.** Provenance flag giải quyết đúng nghĩa NULL của row legacy; regression nâng schema thật có đủ các ca yêu cầu. |
| Preflight sản phẩm | **Công nhận guard cấu hình bắt buộc, giới hạn DEV, kiểm egress và các ca lỗi đã thử.** Chưa đóng trọn V4-04: xử lý redirect còn thiếu, xem V7-01. Proxy/HTTPS/egress production vẫn Pending S1b. |
| ADR-003 bản 4 | **Chấp thuận.** Hợp đồng mất dữ liệu, Cache API khác HTTP cache, extra launch tuần tự, RPO theo loại và phạm vi managed pack khớp quyết định V6. |
| Tên và phạm vi evidence | **Chấp thuận.** Probe blocked tách origin, full r4 so với cả checkpoint gốc, sandbox collection tách khỏi sandbox verdict. |
| Các trường sandbox | **Đủ bộ trường để tiến hành S1b.** Kết quả đạt còn phụ thuộc raw dữ liệu thực trên native worker; không chỉ dựa vào số đếm hoặc command-line role. |
| S1B_ACCEPTANCE.md | **Chấp thuận làm checklist nghiệm thu**, bổ sung ca redirect tại §3. Giữ các gate cần VPS/proxy/R2 Pending. |
| Activate muộn sau fence | **Chấp thuận sửa nhỏ.** Guard `rt.state == starting` và regression mới phù hợp, không mở phạm vi kiến trúc. |
| Cửa sổ đo mạng mới | **Chấp thuận cho fixture DEV**, với cách gọi mốc chính xác ở §4. Lần fail đầu đã được giữ và phân biệt source/image. |

## 2. Vì sao đóng được lỗi migration

Source tương đối `src/` trong ZIP:

- `backend/profilehub/migrations/0006_review_v6.sql`: `grant_tracked NOT NULL DEFAULT false`; row tồn tại từ trước và INSERT kiểu cũ không biết cột đều mang lịch sử unknown.
- `coordinator/core.py::acquire_runtime`: INSERT mới ghi `grant_tracked=true` tường minh.
- `core.py::confirm_stop`: `never_granted = grant_tracked AND first_granted_at IS NULL`. Legacy NULL không còn là bằng chứng chưa chạy. Bằng chứng journal độc lập vẫn dùng được.
- `core.py::untracked_never_granted_verdicts` và CLI `audit-grant-history`: chỉ đọc, liệt kê verdict cũ cần xem; không viết lại hoặc xóa dữ liệu.
- 0005 không bị sửa; có migration tiếp theo cho DB đã áp 0005. Không tạo timestamp grant giả.

`test_migration_upgrade.py` thực sự dựng schema cũ, ghi runtime/lease kiểu cũ rồi chạy migration mới, thay vì chỉ khởi tạo một DB rỗng ở head. Raw trước sửa: **6 failed, 2 passed, 1 deselected**. Raw sau sửa: **9 passed**, bao gồm hai đường 0004→head và 0004→0005→head.

| Trạng thái | Kết quả được xác nhận |
|---|---|
| Legacy đã grant/chưa activate, journal thiếu, đã thấy RUNNING | Dirty → recovery_required |
| Legacy không có lịch sử đáng tin, kể cả row thời 0005 | Conservative, không auto Ready |
| Legacy có journal dương tính, không mâu thuẫn | Never-started, basis agent_journal |
| Runtime mới chưa grant | Never-started, basis never_granted |
| Runtime mới đã grant, không chứng minh chưa chạy | Dirty → recovery_required |
| Verdict cũ đã ghi | Không bị rewrite; audit liệt kê |

Reviewer chạy thêm năm nhánh actual `confirm_stop` với SQL stub; kết quả khớp bảng trên. Không gọi đây là reviewer tự chạy Postgres.

Audit DEV trước/sau được cung cấp: DB UI có 0 runtime; hai row audit còn lại thuộc spike DB. Tác giả giải thích chúng được tạo sau 0005 trên DB spike mới. Chấp nhận cách audit bảo thủ; không tạo quy tắc tổng quát bỏ qua mọi row chỉ vì timestamp sau migration. Khi triển khai thực, vẫn quiesce writer cũ; default false không phải bảo đảm mọi phối hợp coordinator nhiều phiên bản đều an toàn.

**Không còn yêu cầu bổ sung cho closure V6-01.** Không phải gửi lại toàn bộ browser suites chỉ để đóng migration này.

## 3. V7-01 — Medium: redirect có thể vượt kiểm tra preflight

**Phạm vi:** hoàn tất preflight của V4-04 trước qualification S1b. Không mở lại migration, persistence hoặc V5-01…04.

`runtime/preflight.py::parse` kiểm HTTPS của URL cấu hình. `runtime/runner.py:846–862` gọi `page.goto`, rồi chỉ đưa status/body vào `PF.judge`. Nó không kiểm redirect chain hoặc URL response thực tế. Test `PF.judge(..., 302, ...)` chỉ chứng minh helper từ chối khi được truyền thẳng 302.

Theo [Playwright page.goto](https://playwright.dev/python/docs/api/class-page#page-goto), navigation đi theo redirect và trả response không còn là redirect. Vì thế chuỗi:

```text
HTTPS probe đã cấu hình → HTTP 302 → endpoint khác → HTTP 200 + JSON ip hợp lệ
```

có thể được chấp nhận. Code không phát hiện đích cuối khác origin; nếu browser cho phép hạ xuống HTTP thì code cũng không tự từ chối downgrade. Chưa thể tuyên bố “mọi 3xx đều fail” hoặc “toàn bộ đường probe production chỉ HTTPS”.

Reviewer đã chạy actual `_preflight` với response stub mang redirect chain, status 200 và expected IP. Cả final HTTPS khác host lẫn final HTTP đều trả `ok=true`. Đây là kiểm logic actual source với browser stub, **không phải phép đo redirect thật trên hai engine**. Hành vi follow-redirect được đối chiếu tài liệu chính thức; cần regression browser ở phần sửa.

### Sửa tối thiểu, không đổi kiến trúc

Chọn contract đơn giản: **probe trả trực tiếp JSON 2xx; không nhận redirect**.

1. Trước khi judge body, từ chối response có `response.request.redirected_from` khác None; API này được mô tả ở [Playwright Request](https://playwright.dev/python/docs/api/class-request#request-redirected-from).
2. Kiểm response URL khớp endpoint đã cấu hình sau chuẩn hóa phù hợp; production phải HTTPS. Không chỉ kiểm final status.
3. Nếu contract yêu cầu không phát sinh cả request HTTP khi downgrade, chặn navigation/redirect ra ngoài endpoint từ trước request; chỉ từ chối sau khi đã nhận response không chứng minh “không có HTTP request”. Giữ probe qua browser/proxy, không thay bằng HTTP client chạy ngoài browser.
4. Failure vẫn đi `proxy_preflight_failed`, không READY, không clean-close receipt. Log lý do/URL đã loại query hoặc giá trị nhạy cảm.

Regression tập trung đủ để đóng:

| Ca | Kỳ vọng |
|---|---|
| Direct HTTPS 200, JSON đúng IP | Pass như hiện tại |
| HTTPS 302 → HTTPS 200, kể cả cùng host | Fail: redirect bị từ chối |
| HTTPS 302 → HTTP 200 | Fail; nếu cam kết chặn downgrade request thì server HTTP không nhận request |
| HTTPS → HTTP → HTTPS | Fail dù final URL HTTPS |
| Các ca thiếu probe/sai egress/proxy auth đang có | Giữ kết quả không READY |

Làm unit/runner regression và browser fixture redirect nhỏ cho hai engine; không cần chạy lại toàn bộ 19 kịch bản fencing và 26 bước persistence chỉ vì guard này nếu không sửa các đường đó. Sau fix, cập nhật source/image mapping cho evidence mới. Diff + raw test phần này đủ đóng V7-01 theo bảng, không cần một vòng review kiến trúc.

Giới hạn được giữ: `egress_ip_not_in` chỉ chứng minh IP trả về không nằm trong danh sách direct đã cấu hình; riêng nó không xác nhận đúng một nhà cung cấp proxy. S1b vẫn phải kiểm routing/egress và danh sách direct IPv4/IPv6 phù hợp như acceptance đã giao.

## 4. Evidence, ADR và sandbox

**ADR:** bảng loss contract đã đúng: Cache API Chromium trong vùng reset bị xóa, Camoufox giữ theo full đã pack; cookie/LS/IDB theo checkpoint trong phạm vi hỗ trợ. Extra launch áp dụng khi restore có overlay, tuần tự cùng lease. Các đoạn RPO và managed pack đã khớp V6. Chấp thuận, không thêm yêu cầu thuật toán.

**Blocked probe/full r4:** source và raw report mới cho thấy probe chạy ở `http://phslice-site:8001`, cleanup `dropdb-done`. Full r4 so với cả `c_before_close` và `b_at_checkpoint`; localStorage sau restore có đủ giá trị checkpoint ở cả hai engine, không còn bị negative probe làm rỗng. Tên mới phản ánh đúng phép đo.

**Network window:** source ghi `runner_started` sau inspect mạng và ngay trước gọi `open_network`; sau đó mới chạy `docker network connect`, rồi POST `/ph/network`. Kết thúc cửa sổ trước-gate tại mốc này sửa được việc đếm nhầm probe hợp lệ vào cửa sổ cũ sau POST. Raw mới của cả hai engine có 0 request trước mốc; request đầu giữa mốc và READY là `/_egress`, peer = IP proxy `172.26.0.3`.

Gọi đây là **mốc log ngay trước lệnh connect**, không phải timestamp chính xác kernel mở mạng. Đủ chấp nhận fixture DEV; khi S1b đo toàn bộ egress vẫn ghi sai số đồng hồ/timeline và bằng chứng mạng như acceptance. Lần Camoufox đầu 25/26 được giữ với source `326543de…`; không gộp vào bốn lần chạy cuối source `f6147bb4…`.

**Sandbox:** có các trường role/argv, UID/GID, capability sets, NoNewPrivs, seccomp/filter count, user namespace/uid_map và AppArmor. Dữ liệu S1.3E:

| Engine | Quan sát | Quyết định giữ nguyên |
|---|---|---|
| Camoufox native arm64 | 6/8 process có namespace riêng và extra seccomp filter; 8/8 NoNewPrivs, CapEff=0 | Có bằng chứng DEV; native production worker Pending |
| Chromium amd64 giả lập | 8/12 namespace riêng, 0 extra filter; 12/12 NoNewPrivs; 1 capability set khác 0 trong user namespace riêng, 0 trong namespace runner | **FAIL sandbox:** self-report vẫn Seccomp-BPF No / NOT adequately sandboxed |

Tách capability trong namespace riêng là đúng cách trình bày. Không suy nó thành có host SYS_ADMIN; cũng không suy đủ sandbox. Role từ argv có thể vẫn là `zygote` sau fork, nên S1b đối chiếu browser sandbox page và process evidence, không chỉ tên role.

Trường AppArmor trả None hiện có thể do không có hoặc không đọc được; trên worker S1b cần chứng minh profile/log hiệu lực, không biến dữ liệu thiếu thành PASS. Native qualification và toàn bộ acceptance S1b còn giữ như V6; chỉ thêm test redirect, không mở checklist rộng hơn.

## 5. Provenance và phạm vi reviewer đã chạy

- ZIP SHA-256: `dcfb04958088e3424dacb46fcff5d9606a3a37f2d4a2bc89dac812ee1b791019`.
- **312/312** checksum trong gói khớp; status đính kèm khớp bản trong ZIP.
- **87/87** input source manifest khớp; tính lại aggregate: `f6147bb437175604d16368329e5f148d765b22edb6b69b81fd00c5e25852594c`.
- Source/image mapping và SHA-256 sidecar của bốn report cuối khớp. First-run fail có mapping source/image riêng.

| Evidence tác giả cung cấp | Kết quả |
|---|---|
| Backend pytest/JUnit | 235 tests; 0 failure/error/skip; JUnit 47.861 s |
| Migration trước/sau | 6 fail / 2 pass / 1 deselected → 9 pass |
| S1.6 Camoufox / Chromium | 19/19, 346.9 s / 19/19, 414.9 s |
| S1.3E Camoufox / Chromium | 26/26, 82.9 s / 26/26, 151.2 s |

235 gồm agent 25, coordinator 55, migration 9, preflight 24, runtime/grant 37, snapshot 14, store 10 và 61 API/engine/vault; không gọi tất cả là browser tests. Ba ca preflight browser mới đều không READY khi thiếu probe, egress sai hoặc proxy auth lỗi; site không nhận probe ở ca auth lỗi.

Reviewer đọc diff/source/raw evidence và chạy `profilehub_v7_checks.py`: năm nhánh confirm_stop đạt; direct probe được nhận và tái hiện redirect bị nhận sai qua response stub. Kết quả ở `profilehub_v7_check_results.json` trong gói review. Reviewer **không** tự chạy lại Postgres/Docker/browser suites, không rebuild image. Checksum/input digest không phải chứng thực độc lập binary của image.

## 6. Việc tiếp theo cho Claude Code

1. Cập nhật status: **V6-01 Closed; V5-02 Closed DEV; V5-01…04 và V4-02/03 Closed DEV trong phạm vi đã review.** GC/backup/UI RPO vẫn ở milestone riêng; không biến closure DEV thành production qualification.
2. Sửa riêng **V7-01 redirect preflight**, chạy regression tập trung §3; giữ các closure trên.
3. Tiếp tục M2 và chuẩn bị S1b theo file acceptance đã có. VPS x86_64, proxy thật, HTTPS probe và R2 là đầu vào cho các phép đo còn Pending.

Không cần gửi lại gói toàn bộ để xin mở M2. Lần kiểm tiếp chỉ cần diff redirect, raw regression và status cập nhật. Review này không sửa source sản phẩm.
