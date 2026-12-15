# REVIEW S1.1 — Identity qua server Camofox đã vá

Ngày: 09/10/2026. Reviewer: Astra; Codex đối chiếu và hoàn thiện.

Đầu vào: `S1_1_REPORT.md`, SHA-256 `ffb9fa947c272afbcc0f7f63540e744d4e4513501923db9d5e59100fcf6d4b2a`. Đối chiếu `OPUS_TASK.md` S1.1, `CLOUD_SYNC_DESIGN.md` §2 và kết luận `REVIEW_ROUND2.md`. Không chạy lại spike, không sửa báo cáo đầu vào.

## 1. Kết luận

**S1.1 DEV: PARTIAL — chấp nhận kết quả từng phần, chưa chốt đạt toàn bộ. Production: NOT QUALIFIED.**

Báo cáo ghi nhận tiến triển từ thử nghiệm cấp thư viện sang server Camofox đã vá trong container Linux arm64: ba lần mở cho mỗi target OS, UA nhất quán, nhiều trường ổn định, canvas biến đổi đúng giới hạn đã công bố. Việc ghi rõ môi trường dev và giới hạn số đo RAM là đúng.

Còn một tiêu chí chức năng chưa chứng minh: geolocation báo `granted` nhưng trả `denied:1`. Ngoài ra, bản giao chỉ có báo cáo Markdown; thiếu dữ liệu gốc và mã chạy nên reviewer chưa tự xác nhận phép đo, patch hay checksum đã kê khai. Không suy từ báo cáo này thành Gate 1 đạt, fingerprint bất biến toàn bộ hoặc khả năng tránh kiểm tra của nền tảng.

Không đổi kiến trúc, không mở lại 15 issue vòng trước. Cần hoàn thiện đúng spike đang làm và tiếp tục các phần độc lập.

## 2. Điều đã ghi nhận và điểm cần sửa

| Nội dung | Đánh giá | Hành động |
| --- | --- | --- |
| Manifest image/source/version/command | Có digest image, SHA upstream, hash patch/kết quả và phiên bản dependency; hữu ích để tái lập | Gửi các file được hash và lệnh/environment thực tế, đã bỏ secret. Manifest tự ghi không thay cho artifact |
| UA, timezone, geometry, WebGL | Theo bảng, ổn định trong từng identity qua ba lần; UA navigation/fetch/navigator trùng | Giữ kết quả với nhãn “theo báo cáo”; raw cần có từng run và expected/actual để xác nhận đúng cấu hình, không chỉ giống nhau |
| Geolocation | **Chưa đạt tiêu chí tọa độ.** Lỗi lặp lại ổn định không chứng minh cấu hình vị trí hoạt động; cả ba OS đều gặp | Giữ trong phạm vi phải kiểm, đánh dấu `PENDING`, đo lại đúng origin/quyền. Không bỏ trường để có kết quả xanh |
| Managed mode | Báo cáo ba trường hợp exit 1 và một trường hợp server chạy nhưng từ chối tạo tab bằng 500 | Phân biệt startup validation với launch validation. Trường hợp thứ tư không tự nó là lỗi thiết kế; cần raw log/patch để xác nhận từ chối đúng nguyên nhân và không có browser hoạt động ngoài ý muốn |
| Không fallback GeoIP | Chỉ chứng minh không thấy chuỗi log ấy trong các lần chạy hiện tại, không có proxy | Viết đúng mức quan sát. Regression P2 và lỗi proxy/egress vẫn thuộc Gate 0/S1.2; không cần gộp chúng vào S1.1 |
| Audio/font | Có kết quả ổn định theo báo cáo; chưa đọc probe để xác nhận cách đo | Bỏ suy luận nhân quả “seed đã ghim có tác dụng” nếu chưa có bằng chứng tương ứng. Font chỉ là tập 49 tên được thử; Windows kết thúc ở `V` nên cần danh sách đầy đủ trong JSON |
| Timezone khác host | Browser báo America/New_York và offset nhất quán; chưa có số đo timezone của môi trường chạy browser | Bổ sung timezone container/worker tại lúc test hoặc bỏ phần khẳng định “khác host”. Timestamp build kernel có UTC không phải bằng chứng timezone runtime |
| Canvas/RAM/arm64 | Đã nêu giới hạn phù hợp | Giữ nguyên; không dùng RAM một mẫu để tính slot production. Không tự coi screen ít phổ biến hay chuỗi UA MacIntel là lỗi đã xác minh |

Ba target OS trên cùng host arm64 không phải ba host class. Khác biệt giữa ba identity cho ba OS cũng chưa thay bài test hai profile và hai worker của Gate 1/1B.

## 3. Nội dung sửa trực tiếp trong báo cáo

Thay câu kết luận “Đạt. 0 trường cam kết bị đổi…” bằng:

> **Đạt một phần ở môi trường DEV arm64.** Theo bảng tổng hợp, các giá trị đã đo lặp lại ổn định qua ba container mới cho mỗi target OS, ngoại trừ canvas vốn không cam kết. Riêng geolocation chỉ lặp lại lỗi `PERMISSION_DENIED`; chưa chứng minh tọa độ khớp identity nên S1.1 tổng thể vẫn PARTIAL. Chờ raw evidence và phép đo geolocation hợp lệ để chốt DEV; production phải chạy lại trên x86_64.

Ở cả ba bảng OS, giữ quan sát `denied:1` nhưng ghi rõ: “ổn định về mã lỗi; acceptance tọa độ: PENDING”. `geolocationPermission=granted` chỉ là một quan sát về quyền, không phải xác nhận API trả tọa độ.

Sửa các câu suy rộng:

- Audio: “Kết quả phép đo audio được báo là ổn định trong từng identity; chưa tách tác động của seed khỏi các khác biệt cấu hình khác.” Không cần thêm thí nghiệm nhân quả để đóng spike nếu chỉ cam kết output ổn định.
- GeoIP: “Không quan sát log fallback trong các lần chạy này; chưa phải regression lỗi proxy/egress.”
- Font: “Kết quả trên tập 49 font được probe; danh sách đầy đủ và thuật toán phát hiện nằm trong evidence.” Chỉ ghi câu cuối khi thực sự giao file đó.
- Managed mode: “Ba kiểm tra từ chối ở startup; một kiểm tra từ chối ở lần tạo tab. Kết quả theo log đính kèm.” Không gọi cả bốn trường hợp là server startup thất bại.

## 4. Việc cần làm để đóng S1.1 DEV

**Ưu tiên 1 — giải quyết geolocation ngay trên TEST-SITE.** Không cần chờ proxy thật nếu đã có HTTPS test origin với chứng chỉ được trình duyệt tin cậy. Không tắt kiểm tra TLS.

Giả thuyết “HTTP gây lỗi” có cơ sở nhưng chưa được xác nhận. W3C quy định non-secure context hoặc policy không cho phép dùng geolocation có thể trả `PERMISSION_DENIED`; đồng thời loopback/localhost có thể được coi là trustworthy dù dùng HTTP. Vì vậy cần đo origin và `isSecureContext`, không suy từ tiền tố URL. Nguồn: [Geolocation §6.5](https://www.w3.org/TR/geolocation/#request-a-position), [Secure Contexts §3.1](https://www.w3.org/TR/secure-contexts/#is-origin-trustworthy).

Với từng target OS dự định giữ trong phạm vi, chạy lại ba lần cùng identity, ghi:

- URL/origin, `window.isSecureContext`, trang top-level hay iframe và policy liên quan nếu có.
- Cách cấp quyền cho đúng browser context/origin; kết quả query permission và callback/error đầy đủ.
- Tọa độ kỳ vọng từ identity và tọa độ thực tế, với sai số được định nghĩa theo cấu hình/API.

Đạt khi điều kiện phép đo hợp lệ và tọa độ trả về khớp cấu hình trong các lần chạy. Nếu vẫn denied, xác định nguyên nhân ở probe, permission hoặc engine trước khi chốt; không kết luận nền tảng sẽ phát hiện từ lỗi này. Nếu sửa patch/image, cập nhật digest và chạy lại S1.1 trên đúng build đó để báo cáo nhất quán.

**Ưu tiên 2 — giao một ZIP evidence nhỏ, không cần gửi image lớn.** Gồm:

- `report.json` khớp SHA đã kê khai, kết quả từng lần và raw log đã lọc secret.
- `run.mjs`, probe/test-site và cấu hình cần để tái lập.
- Patch hoặc diff so với upstream SHA, Dockerfile/lock/build manifest; identity fixture của các bài test, không kèm phiên tài khoản thật.
- README ngắn: lệnh thực tế, biến môi trường không bí mật, cách kiểm checksum; danh sách font không cắt ngắn và timezone runtime nếu giữ claim “khác host”.

Đây là bổ sung evidence đã được yêu cầu trong `OPUS_TASK`, không phải một vòng audit kiến trúc mới.

## 5. Bước được tiếp tục

| Bước | Quyết định |
| --- | --- |
| Hoàn thiện S1.1 DEV | Làm ngay theo hai ưu tiên trên |
| M1 phần độc lập; S1.3 và S1.6 | Tiếp tục song song theo hợp đồng A-01/A-02 đã bổ sung ở vòng 2. Báo cáo S1.1 này không chứng minh các sửa đó đã được áp dụng |
| S1.4/S1.7 và chuẩn bị S1b | Tiếp tục khi đủ đầu vào, không cần đợi một review toàn bộ khác |
| M2 | **Chưa được mở chỉ từ báo cáo này.** Giữ điều kiện vòng 2: áp dụng sửa lõi và đạt S1.1/S1.3/S1.6 trên môi trường phù hợp |
| Gate 1 / Gate 1B / pilot tài khoản | Chưa pass. Vẫn cần x86_64, proxy/egress, phiên/commit/fencing và remote theo gate tương ứng |

## 6. Giới hạn review

Đã đọc toàn bộ báo cáo, đối chiếu contract đã chốt và tài liệu chuẩn về geolocation/secure contexts. Chưa nhận patch, script, JSON hay log của lần chạy mới; không xác minh độc lập image build, tọa độ, cách đo audio/font, process sau lỗi, hoặc tính đầy đủ của các lần thử. Không chạy Docker, proxy, tài khoản thật hay benchmark trong lượt review này.
