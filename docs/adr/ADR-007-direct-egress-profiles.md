# ADR-007 — Profile ra mạng trực tiếp (không proxy), theo quyết định của chủ dự án

**Ngày:** 04/11/2026 · **Trạng thái:** đã áp dụng

## Bối cảnh

Luật cũ (AGENTS.md, REVIEW_V6): "mỗi lần mở có quản lý phải có proxy và qua preflight; không đi thẳng ra mạng".
Chủ dự án yêu cầu mở được profile **không dùng proxy** (test trang nội bộ, việc không cần tách IP).

## Quyết định

1. Thêm cột `browser_profile.allow_direct_egress` (migration `0017`), mặc định `false`.
2. Chỉ khi cờ này bật thì `services/runtimes.open_profile` và `coordinator/worker_ops.launch_material` mới cho
   phép launch không proxy. Mặc định vẫn từ chối `proxy_required`.
3. Không có proxy ⇒ không có preflight (không có gì để đo qua). Agent truyền `preflight: null`; runner bỏ cổng đó.
4. Mọi thay đổi cờ được audit (`profile.direct_egress`), và `profile.create` ghi `allow_direct_egress`.
5. Không cho vừa có proxy vừa bật cờ (`direct_egress_with_proxy`), cả hai chiều.

## Hệ quả

- Profile trực tiếp đi ra bằng IP thật của máy: các site thấy cùng một IP với mọi profile khác trên máy đó.
  Đây là lựa chọn có ý thức, không phải mặc định; UI hiện cảnh báo rõ.
- Preflight không còn là bất biến tuyệt đối: nó là bất biến **của launch có proxy**. Test cũ vẫn giữ
  (`test_open_refuses_a_profile_that_is_not_ready_and_changes_nothing`).
- Không ảnh hưởng snapshot/lease/fencing/DEK.

## Amendment — 20/11/2026: the preflight stays, the expectation does not

Review finding: a profile with `allow_direct_egress` never reached READY. The runner
required a proxy preflight, and the agent built that preflight by reading the proxy
material (`m["proxy"].items()`), which is absent when there is no proxy.

The owner's decision, now implemented:

- A launch **without a proxy still probes.** The measured exit address is recorded in the
  READY message (`egress_ip`, `egress_mode: "direct"`) and in the agent's runtime record,
  so the audit shows which address the account actually used.
- `preflight.parse(..., direct=True)` accepts an empty `expect` and **refuses** an
  `egress_ip_in`/`egress_ip_not_in` list on such a launch: nobody measured those exits, so
  claiming them would be fiction (`preflight_direct_expectation`).
- A launch with a proxy is unchanged: probe required, `egress_ip_in` required.
- The other rules stand: HTTPS in production, no redirect, no extra request, fail closed.

Tests: `backend/tests/test_direct_egress.py`.
