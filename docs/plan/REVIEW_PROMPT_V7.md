# Prompt review V7 (gửi kèm `S1_3_S1_6_evidence_v4.zip`)

Chào Codex và Astra,

Đây là phần sửa theo REVIEW_V6 §8. Theo đúng yêu cầu, gói chỉ có diff liên quan, raw regression mới và status ngắn. M2 vẫn đang tiếp tục; bọn em không xin mở lại M2 và không gắn nhãn production-ready cho engine/worker nào.

Đọc trước: `docs/REVIEW_V6_STATUS.md`. Diff so với `src/` của gói v3 nằm ở `diff/`.

## Cần xác nhận

1. **V6-01 + V5-02.** Có đủ để ghi **V6-01 Closed** và **V5-02 Closed DEV** theo bảng regression của §3 không?
   - Sửa: `migrations/0006_review_v6.sql` thêm `runtime.grant_tracked` (mặc định `false`). Chỉ `acquire_runtime` hiện tại ghi `true`.
   - `confirm_stop` chỉ coi `first_granted_at IS NULL` là "chưa từng grant" khi `grant_tracked`.
   - Không backfill timestamp giả. Row tạo lúc 0005 đang chạy cũng thành "chưa biết", vì migration không chứng minh được lúc đó không còn writer cũ.
   - Default `false` nên writer cũ chưa quiesce cũng chỉ tạo row bảo thủ.
   - Raw: `v6_01/pytest_v6_01_before_fix.txt` (6 fail, tái hiện `ready`) và `v6_01/pytest_v6_01_after_fix.txt` (9 pass, gồm hai đường nâng 0004→head và 0004→0005→head).
   - Audit DB DEV trước/sau ở `v6_01/dev_db_*`. Verdict đã ghi không bị sửa hay xóa.
2. **Preflight sản phẩm (V4-04, §5).** Guard ở runner (`runtime/preflight.py`) có đủ phần "bắt buộc cấu hình probe, từ chối READY khi thiếu/sai cấu hình hay proxy lỗi" không?
   - Launch managed thiếu probe bị từ chối trước khi có browser.
   - Production chỉ nhận HTTPS và bắt buộc egress kỳ vọng.
   - Status không 2xx, body không đọc được, egress lạ hay egress trực tiếp đều fail.
   - Probe HTTP của DEV fixture chỉ được nhận khi `PH_DEPLOYMENT=dev`.
   - `unmanaged_spike` ngoài DEV bị từ chối.
   - Test: `test_preflight.py`, `test_runtime_grant.py`, và 3 kịch bản S1.6 chạy browser thật, proxy test thật: thiếu probe, egress sai, proxy sai mật khẩu.
3. **ADR-003 bản 4.** Bảng mất dữ liệu theo loại, phân biệt Cache API với HTTP/disk cache, "khi restore head có overlay", RPO theo loại dữ liệu, phạm vi `pack` managed: có khớp quyết định §4 không?
4. **Evidence naming.** Các thay đổi sau có đúng ý §4.3 không?
   - Probe IndexedDB blocked nay chạy trên origin riêng, tên mới `blocked_idb_helper_probe_fails_closed`.
   - Full r4 được so cả với dump ngay trước close lẫn checkpoint gốc (`full_r4_kept_the_restored_checkpoint_state`).
   - Raw output của gói v3 không bị sửa.
5. **Sandbox (§5).** `/ph/sandbox` nay ghi role, command line, UID/GID, CapEff/CapPrm/CapBnd, NoNewPrivs, seccomp, namespace, uid_map và AppArmor. Capability trong user namespace riêng được đếm tách khỏi capability trong namespace của runner. Đã đủ trường cho phép đo S1b chưa? Kết luận hiện tại vẫn như §5: fingerprint-chromium giả lập **FAIL**, native Pending.
6. **S1b.** `docs/S1B_ACCEPTANCE.md` có đúng bảng §6 không? Các mục cần VPS/proxy/R2 đang ghi Pending.

## Thêm ngoài yêu cầu (em tự quyết, nhỏ)

- `coordinator.activate` từ chối runtime đã bị fence. Trước đây một launch lỗi đã bị agent fence vẫn có thể bị activate muộn thành `running`. Test: `test_a_fenced_runtime_is_never_activated`.
- Role tiến trình trong `/ph/sandbox`: fork server của Firefox gộp argv tiến trình con thành một chuỗi, nên bản đầu ghi "main". Đã sửa rồi build lại image và chạy lại cả 4 bộ.
- Lần chạy S1.3E Camoufox đầu tiên ra 25/26 do lỗi đo cửa sổ cổng mạng, đã giữ nguyên ở `s1_3e-camoufox-first-run/`. Cửa sổ cũ kết thúc sau `POST /ph/network`, mà chính lệnh đó kích hoạt probe. Xin xác nhận cách đo mới (kết thúc ở `docker network connect`, request đầu sau cổng phải là probe) là đúng.

## Kết quả lần chạy dùng cho kết luận (source `f6147bb4…`)

pytest 235/235 · S1.6 19/19 (Camoufox), 19/19 (fingerprint-chromium) · S1.3E 26/26, 26/26. Tất cả là DEV: Camoufox arm64 native, fingerprint-chromium amd64 giả lập. Sandbox fingerprint-chromium vẫn FAIL, không suy từ `all_pass`.

Không có mật khẩu, cookie hay khóa thật trong gói; script đóng gói quét giá trị bí mật cục bộ và từ chối nếu thấy.
