# ProfileHub — cập nhật yêu cầu và giao việc cho Claude Code

Ngày: 09/10/2026 · Bản giao việc v3

## 1. Yêu cầu mới nhất của chủ dự án

Tiếp tục dự án ProfileHub hiện có và triển khai code theo các quyết định sau:

1. **Tận dụng code FoxProfile để giảm công xây dựng**, nhất là browser worker, engine integration, downloader, proxy adapter, parser và test phù hợp. Không mặc định viết lại các module Python sang TypeScript.
2. **Làm mới toàn bộ UI/UX của ProfileHub.** Không dùng lại frontend, layout, CSS, asset hoặc branding FoxProfile; không chỉ đổi màu/logo. Backend/API có thể tái sử dụng có chọn lọc.
3. **Hỗ trợ cả Camoufox và adryfish/fingerprint-chromium trong cùng một sản phẩm.** Không tổ chức spike để loại một engine khỏi phạm vi đã chốt. Có thể triển khai tuần tự; mỗi engine phải có kết quả kiểm thử và trạng thái sẵn sàng riêng.
4. Một profile gắn với một engine, một cấu hình identity và một proxy. Dữ liệu cloud, quyền nhân sự, lifecycle và điều khiển từ xa dùng một hệ thống chung.
5. Phase 1 hoàn thiện quản lý profile, đăng nhập thủ công/cookie import, proxy, team, vault và cloud sync. Phase 2 mới triển khai automation/API client/MCP/scheduler. Core không phụ thuộc Muse, Grokbot hoặc một nền tảng website cụ thể.

Đây là task **cập nhật plan rồi triển khai phần code được phép làm**, không chỉ trả một bản đề xuất. Kiểm tra code hiện có trước, giữ phần đã làm tốt và tiếp tục theo các mốc bên dưới.

### Hiệu lực với tài liệu trước

Đọc bản mới nhất của `FOXPROFILE_ADOPTION_ADDENDUM.md`, `REVIEW_ROUND2.md`, `REVIEW_S1_1.md` và bộ đặc tả trong repo nếu có.

File này thay những ý cũ về “tái sử dụng web panel/UI FoxProfile”, “chọn duy nhất một engine” và “mặc định hoãn Chromium”. Hai engine cùng nằm trong phạm vi, nhưng không xây hai sản phẩm, hai dashboard hoặc hai nguồn metadata.

Các hợp đồng cloud/team, kiểm chứng runtime và điều kiện mở pilot trong review vẫn giữ. Chỉ cập nhật phần bị ảnh hưởng; không bắt làm lại toàn bộ review hoặc hoàn thiện wrapper Node cũ nếu đã chọn đường tích hợp Python.

Nếu thiếu file review, các yêu cầu tối thiểu tại §6 vẫn áp dụng; ghi thiếu tài liệu và tiếp tục phần độc lập. Không suy đoán rằng code hoặc gate đã hoàn thành.

## 2. Nguồn tái sử dụng và phạm vi đã xác minh

| Nguồn | Cách sử dụng |
| --- | --- |
| [chienbm98/foxprofile](https://github.com/chienbm98/foxprofile/tree/9f5ac2e823d15ac13b5dc02a8a98b5314c396fb2) | Baseline đã đọc: commit `9f5ac2e823d15ac13b5dc02a8a98b5314c396fb2`, v2.3.1. Giữ MIT copyright/notice cho phần mã lấy lại. Dependency có điều kiện riêng. |
| Camoufox qua FoxProfile | FoxProfile dùng Python `AsyncCamoufox` và persistent context. Kiểm tra dependency lock cùng binary thực tế; không coi config của wrapper Node là tương thích trực tiếp. |
| [adryfish/fingerprint-chromium](https://github.com/adryfish/fingerprint-chromium) | Tận dụng `chrome_engine/` của FoxProfile làm điểm tích hợp. Đây là Chromium được chỉnh sửa bởi bên thứ ba, không phải binary được Google bảo chứng. |
| Chromium upstream | [Mirror chính thức](https://github.com/chromium/chromium) là nguồn browser nền tảng. Không cần tự build toàn bộ Chromium để bắt đầu tích hợp hai engine. |

Baseline FoxProfile đang ghim Chromium `148.0.7778.215` trong `chrome_engine/release.py`; tag source adryfish tương ứng đã đối chiếu tại commit `13b89eae304123f0710f2d33fd0816a2f61d7ffc`. Đây là mốc audit, **không phải khuyến nghị đó là bản mới nhất hoặc đủ điều kiện vận hành hiện nay**. Kiểm release/changelog chính chủ khi chọn bản triển khai; pin version, URL, SHA-256, image và cấu hình đã kiểm thử. Checksum tải xuống không tự chứng minh binary được tái lập từ source.

Review trước chỉ đọc source và CI; chưa chạy integration này trên Linux production. Phần Chromium của FoxProfile được tác giả ghi là thử nghiệm, Linux chưa xác minh. Không chuyển các tuyên bố của upstream thành kết quả kiểm thử của mình.

## 3. Kiến trúc: hai engine, một hệ thống chung

Ưu tiên giữ Python cho worker và module lấy từ FoxProfile. Nếu control plane hiện tại đã có code tốt thì giữ và nối qua API/IPC có schema. Nếu chưa có backend đáng kể, có thể mở rộng FastAPI. Chọn cách ít công tích hợp hơn dựa trên repo thực tế, ghi ADR ngắn; không tạo thêm backend đầy đủ chỉ để giữ hai ngôn ngữ.

Một `BrowserEngineProvider` dùng chung hợp đồng quản lý runtime, tối thiểu:

- Khai báo capability và kiểm tra config/version/worker compatibility.
- Khởi động, health/readiness, lấy quan sát identity và kiểm proxy.
- Dừng có xác nhận; chuẩn bị/khôi phục dữ liệu phiên bằng định dạng riêng của engine.
- Xuất thông tin chẩn đoán đã lọc secret.

Tên method tùy code hiện tại. Coordinator chung sở hữu lease, fencing, revision và quyền; adapter engine không tự cấp quyền launch hoặc ghi head snapshot.

Triển khai hai provider rõ ràng: `camoufox` và `fingerprint_chromium`. Tận dụng `src/services/browser/` và `chrome_engine/`; không bắt cả hai có mọi capability giống nhau. Chức năng chưa hỗ trợ trả lỗi rõ, không giả thành công.

Metadata phải ghi được engine, browser build, adapter/config schema version, identity version, snapshot format và worker class tương thích. Mỗi profile có engine cố định sau khi đã khởi tạo dữ liệu. Không tự fallback sang engine kia khi crash, timeout, proxy lỗi hoặc mất file identity.

Không đưa profile directory Firefox vào Chromium hoặc ngược lại. Cookie import là chuyển dữ liệu có giới hạn, không chứng minh cùng thiết bị hoặc giữ nguyên đăng nhập. Cross-engine migration nằm ngoài MVP; UI không cung cấp thao tác đổi engine trực tiếp trên profile đang có phiên. Nâng version trong cùng engine phải có migration/rollback được kiểm chứng.

Worker Linux x86_64 chạy container theo profile. Mỗi engine có bộ dependency/image phù hợp, dùng cùng control plane. Nhân sự mở dashboard/remote viewer từ máy khác không làm đổi OS, engine, viewport hoặc cấu hình profile trên worker. Handoff chỉ giữa các worker đã được xác nhận tương thích; cloud sync một mình không bảo đảm fingerprint giống trên mọi phần cứng.

## 4. UI/UX mới hoàn toàn

Tạo giao diện riêng cho ProfileHub, ưu tiên công việc hằng ngày của 10–20 nhân sự với vài nghìn profile. Dùng framework frontend hiện tại nếu phù hợp; nếu chưa có, chọn React + TypeScript và bộ component có accessibility tốt. Không mở rộng thành sản phẩm SaaS nhiều tenant trong Phase 1.

Hướng thiết kế: dashboard desktop gọn, màu trung tính, một màu nhấn, typography và spacing nhất quán, ít nhiễu. UI tiếng Việt mặc định, nhãn engine giữ nguyên tên. Không lấy screenshot/layout của FoxProfile làm template. Chốt design tokens và một màn Profiles mới rồi triển khai tiếp; không cần dừng hỏi duyệt từng màu hay icon.

| Khu vực | Luồng và thông tin chính |
| --- | --- |
| Profiles | Bảng phân trang: tên, engine, nhóm/tag, proxy rút gọn, trạng thái, người đang dùng, đồng bộ gần nhất, thao tác mở/đóng. Tìm kiếm và lọc theo engine/nhóm/trạng thái/người phụ trách. |
| Tạo profile | Chọn engine → tên/nhóm/proxy → cấu hình phù hợp engine → xem lại. Chỉ hiện lựa chọn đã hỗ trợ; engine chưa qualify được ghi rõ và giới hạn ở môi trường thử nghiệm. |
| Chi tiết profile | Drawer hoặc trang chi tiết với Tổng quan, Cấu hình, Phiên & đồng bộ, Nhật ký. Phân biệt cấu hình đã lưu với số đo kiểm tra gần nhất. |
| Proxies | Thêm/sửa, gán profile, kiểm kết nối, kết quả đo và thời điểm. Che credential; cảnh báo cấu hình trùng theo quy tắc dự án. Lỗi proxy không tự chuyển sang kết nối trực tiếp. |
| Remote workspace | Viewer, người giữ quyền điều khiển, yêu cầu/bàn giao quyền, trạng thái kết nối, đóng và lưu phiên. Thay kích thước cửa sổ người xem chỉ đổi cách hiển thị, không đổi viewport browser. |
| Nhân sự & quyền | Vai trò và quyền theo profile/nhóm; mời hoặc tạo tài khoản theo hệ thống auth đang có. Không dùng token admin chung. |
| Hoạt động & cài đặt | Audit có lọc; trạng thái worker, engine version, backup và cấu hình vận hành. Chi tiết kỹ thuật sâu đặt trong chẩn đoán dành cho admin. |

Yêu cầu trải nghiệm:

- Trạng thái đọc được: “Sẵn sàng”, “Đang mở”, “Đang sử dụng”, “Đang đóng và lưu”, “Cần khôi phục”. Màu đi kèm chữ/icon. Chỉ hiện “Đã đồng bộ” sau commit thành công.
- Lỗi có nguyên nhân và hành động phù hợp: kiểm proxy, thử lại cùng operation, khôi phục hoặc liên hệ quản trị. UI timeout không tạo thêm runtime.
- Có empty/loading/error state, điều hướng bàn phím, focus rõ, tên cho icon button và độ tương phản phù hợp.
- Bulk action có số lượng, quota, tiến độ và kết quả từng profile; không launch toàn bộ bằng `Promise.all`.
- Danh sách lọc/sort phía server, tối đa 100 dòng/trang; trả sẵn summary, tránh một request fingerprint cho mỗi dòng.
- Không hiển thị cookie, password, proxy secret hoặc runtime token trong bảng, log, URL hay thông báo lỗi. Reveal/export theo quyền và audit.
- Phase 2 chưa làm thì không đặt các nút automation giả hoạt động. Những yếu tố nội bộ như fencing token không đưa vào luồng thao tác thông thường.

## 5. Reuse có chọn lọc

Lập `REUSE_MAP.md` ghi module nguồn, commit, giữ/sửa/thay, lý do và test liên quan.

| Phần | Chỉ dẫn triển khai |
| --- | --- |
| Runner và engine integration | Giữ phần launch/config đã phù hợp; bọc bằng lifecycle và provider chung. Không để engine tự bypass coordinator. |
| Downloader/release/proxy bridge | Tái sử dụng có kiểm version/hash, timeout, cleanup và quyền file; kiểm đường egress thật trong browser. |
| Fingerprint/identity | Dùng format phù hợp engine; sửa hành vi tự sinh lại khi identity của profile đã quản lý bị thiếu/hỏng. Trường hợp đó phải chặn mở và yêu cầu phục hồi/migration. |
| Cookie parser và fixtures | Giữ format hỗ trợ và test hữu ích; bỏ việc tự kéo dài cookie session thành 365 ngày, không âm thầm bỏ dòng sai hoặc đổi semantics. Có preview/lỗi theo dòng. |
| Process cleanup | Giữ ownership/PID safety phù hợp; sửa thứ tự xóa registry trước khi terminate. Callback cũ không được dọn hoặc cập nhật runtime mới. |
| API scaffolding | Có thể giữ route/schema phù hợp; thay shared token, kiểm quyền và data access. Một nguồn metadata có transaction. |
| Metadata/sync | Thay local JSON/ZIP bằng metadata DB và encrypted snapshot protocol. ZIP duyệt thư mục đang chạy không phải cloud sync. |
| Frontend | Làm mới; không copy frontend/asset/CSS của FoxProfile. Giữ phần UI riêng của dự án đã đạt yêu cầu nếu có. |
| MCP | Backlog Phase 2; adapter đi qua API có scope/audit, không giữ key điều khiển browser trực tiếp. |

Không claim phần trăm tiết kiệm trước khi có diff thực tế. Giữ notice/license cho code backend được tái sử dụng dù frontend hoàn toàn mới.

## 6. Hợp đồng vận hành phải giữ

Đồng bộ các điểm sau vào thiết kế và code; chi tiết tham chiếu `REVIEW_ROUND2.md`:

**Một runtime cho một profile.** Runtime lease renew ở `starting/active/closing`. Agent có grant/deadline hợp lệ trước khi browser chạy, dùng clock phù hợp suspend và deadline bảo thủ từ lúc gửi request. ACK trễ/hết hạn không gia hạn quyền chạy. Deadman thiếu/hết hạn phải dừng runtime; không tự restart.

Start/stop idempotent, serialize theo runtime và kiểm grant lúc thực thi. Stop proof chỉ phát sau khi vô hiệu hóa start cũ/đang queue/đến muộn và xác nhận runtime đã dừng. Lease hết hạn hoặc mất kết nối Tailscale không đủ để mở profile trên worker khác. Nếu chưa có death proof hợp lệ thì giữ trạng thái cần khôi phục.

**Snapshot có revision và idempotency.** Snapshot UUID tách revision; immutable encrypted object, unique original operation ID, lock profile → lease và CAS expected base. Khi mất ACK phải resolve operation gốc trước khi tạo lần recovery mới; không commit trùng, không tạo conflict giả, không rollback head đã tiến.

Initial/import/restore/recovery dùng maintenance lease độc quyền, không có runtime chưa xác nhận dừng. Maintenance lease tự nó không cấp quyền launch browser. Nếu cookie helper cần browser, phải thiết kế runtime giới hạn với runtime lease/death proof bình thường hoặc phương án nhập không cần browser; không gọi helper âm thầm ngoài lifecycle.

Profile mới chỉ Ready sau r0 commit. Recovery/close chỉ Ready khi dữ liệu đã được giải quyết, không còn lease/runtime chưa rõ/conflict/pending operation. Reboot chứng minh browser đã chết, không chứng minh dữ liệu cuối đã lưu. Nếu chỉ còn checkpoint cũ, cần recovery hoặc admin chấp nhận phần mất có audit.

**Persistence theo từng engine.** Không tar/copy profile directory đang chạy rồi gọi đó là snapshot nhất quán. Nếu dùng persistent profile, clean-close trước snapshot; định nghĩa rõ checkpoint khi phiên còn mở, lượng dữ liệu có thể mất và cách phục hồi. Không hứa RPO 10 phút nếu không có checkpoint cloud thành công tương ứng. UI hiển thị thời điểm commit thành công cuối.

**Identity, proxy và quyền.** Identity hỏng không tự random lại. Không đồng nhất cấu hình đã pin với giá trị browser thực sự xuất ra. Kiểm identity/GeoIP bằng probe HTTPS trong browser, phân biệt với request của agent. Proxy invalid/down phải fail closed. Bàn giao remote có control epoch/barrier; REST, viewer và đường input không được mở lối bỏ qua kiểm quyền.

CAPTCHA Phase 1 có thể chuyển cho nhân sự xử lý. Không dùng tuyên bố “không bị phát hiện”, “vượt mọi CAPTCHA” hoặc “có chứng chỉ Cloudflare” làm acceptance criteria.

## 7. Trình tự triển khai

### Bước A — rà hiện trạng và cập nhật các phần bị ảnh hưởng

Đọc hướng dẫn repo, git status, cấu trúc code, test và evidence hiện có. Dùng branch/worktree phù hợp; không reset/xóa thay đổi của người dùng, dữ liệu profile hoặc secret. Ghim upstream ở checkout riêng để diff; chưa cần publish fork/PR.

Giao bản đồ code ngắn: đã có gì, dùng lại gì, cần sửa gì, thiếu dependency nào. Cập nhật `TEAM_APP_SPEC.md`, `IMPLEMENTATION_PLAN.md`, `CLOUD_SYNC_DESIGN.md`, `OPUS_TASK.md`, `CHANGES_FROM_REVIEW.md` hoặc file tương đương. Viết ADR ngắn cho Python/runtime/persistent storage và hai provider. Không tạo một bộ plan trùng lặp mới.

### Bước B — code UI mới và phần độc lập

Triển khai auth/RBAC/profile CRUD/proxy metadata/audit cùng màn Profiles mới ở mức tối thiểu. Dữ liệu fixture phải ghi rõ; chưa có runtime thì không hiển thị thao tác giả là đã thành công. Không cần chờ đủ cả hai engine mới làm UI.

### Bước C — tích hợp và chứng minh từng engine

Làm một luồng dọc cho Camoufox, rồi fingerprint-chromium, dùng chung provider contract và test harness. Có thể điều chỉnh thứ tự theo code sẵn có; phạm vi vẫn giữ cả hai.

Với mỗi engine trên Linux x86_64, chứng minh: tạo profile test → gắn proxy → mở → đo identity → ghi dữ liệu test → đóng sạch → lưu snapshot → restore → mở lại. Tiếp theo kiểm handoff giữa worker tương thích, proxy lỗi, launch/stop race, mất ACK và recovery theo review.

Spike được dùng coordinator/store giả để kiểm adapter nhưng phải ghi rõ phạm vi; đó không thay kết quả cloud/fencing thật. Engine lỗi giữ trạng thái pending kèm nguyên nhân, không âm thầm chuyển profile sang engine kia.

Bằng chứng S1.1 trước đây mới là DEV partial trên arm64, chưa qualify production: canvas thay đổi, geolocation chưa trả kết quả thành công và báo cáo được giao còn thiếu raw evidence. Kiểm script/log/JSON thật trong repo của bạn; không tự đánh dấu pass dựa vào Markdown cũ. Dùng lại test còn phù hợp, chạy lại phần bị ảnh hưởng cho từng engine.

### Bước D — nối lifecycle/cloud/remote và hoàn thiện Phase 1

Sửa A-01/A-02 trước khi chốt lifecycle schema. Gate 0, S1 và phần M1 độc lập được làm ngay. M2 theo điều kiện identity/storage/fencing tương ứng; M3 sau Gate 1 và remote/barrier khả thi. Hoàn tất Gate 1B cần hai worker tương thích và hai client. Cookie import sau M2/S1.7, trước cohort pilot dùng import.

Gate runtime được ghi theo engine/build/worker class. Một engine pass không chứng minh engine kia pass. Engine chưa qualify chỉ dùng thử nghiệm; không bỏ khỏi backlog hoặc bật cho tài khoản vận hành. Pilot từng engine sau các gate cần thiết; rollout sau kiểm vận hành/backup và qualification nền tảng tương ứng.

Nếu thiếu VPS x86_64, proxy hoặc domain probe, ghi chính xác mục bị chặn và tiếp tục phần độc lập. Không yêu cầu một vòng duyệt kiến trúc toàn bộ nếu invariant không đổi. Nếu buộc phải thay death proof, recovery hoặc maintenance contract, trình diff ngắn phần đó trước khi code phần phụ thuộc.

## 8. Đầu ra cần giao sau mỗi mốc

- Code thực tế và diff tóm tắt: phần lấy từ upstream, phần sửa, phần tự viết.
- UI mới có ảnh chụp màn Profiles/chi tiết/remote khi các màn đã triển khai; kiểm các trạng thái chính và khả năng dùng bàn phím.
- `REUSE_MAP.md`, ADR và đặc tả cập nhật trong cùng repo.
- Kết quả test có lệnh tái chạy, environment, engine version/hash, raw evidence cần thiết đã lọc secret; phân biệt mock/dev/production.
- Bảng Camoufox và fingerprint-chromium: tính năng đã chạy, test pass/fail/pending, lỗi còn lại, mốc tiếp theo.
- Thông tin còn thiếu chỉ khi thực sự chặn công việc, không hỏi lại các lựa chọn đã chốt ở §1.

Không báo hoàn tất chỉ vì unit test dùng mock pass hoặc upstream CI xanh. Không báo đã deploy, đồng bộ cloud, giữ login hay chịu tải nếu chưa thực hiện. Giữ 50–100 browser đồng thời là giả định cho tới khi benchmark; kiểm UI bằng vài nghìn metadata không thay benchmark browser.

**Bắt đầu ngay bằng Bước A, rồi tiếp tục B và C trong phạm vi môi trường cho phép. Không dừng ở việc nhắc lại kế hoạch.**

