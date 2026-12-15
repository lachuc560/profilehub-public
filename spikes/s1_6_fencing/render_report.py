"""Render the combined S1.3 + S1.3E + S1.6 report (Vietnamese) from the raw outputs."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S16 = {"camoufox": ROOT / "s1_6_fencing" / "out", "fingerprint_chromium": ROOT / "s1_6_fencing" / "out-fingerprint_chromium"}
S13E = {"camoufox": ROOT / "s1_3e_lifecycle" / "out", "fingerprint_chromium": ROOT / "s1_3e_lifecycle" / "out-fingerprint_chromium"}
PYTEST = ROOT / "s1_3_session" / "out" / "pytest.txt"
ENGINE_NAME = {"camoufox": "Camoufox", "fingerprint_chromium": "fingerprint-chromium"}

S16_LABELS = {
    "normal_renew_and_stop": "Bình thường: renew đều, grant tới runner, đóng, stop proof",
    "partition_requests_lost": "Mất kết nối tới coordinator (request renew bị rơi)",
    "agent_frozen_shim": "Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner",
    "agent_sigstop_real": "Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile",
    "agent_sigkill_then_reconcile": "Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại",
    "ack_lost": "Coordinator renew nhưng ACK bị mất",
    "ack_delayed_past_deadline": "ACK về trễ quá deadline",
    "container_paused_past_ttl": "`docker pause` container lâu hơn TTL (grant không tới được runner)",
    "host_suspend_shim_and_pause": "Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật)",
    "slow_start_longer_than_ttl": "Khởi động lâu hơn một TTL (renew trong lúc khởi động)",
    "slow_start_with_partition": "Khởi động chậm và mất kết nối giữa chừng",
    "stop_during_create": "Stop chen vào **lúc đang tạo container**",
    "stop_during_browser_start": "Stop chen vào **sau khi tạo container, lúc browser đang khởi động**",
    "duplicate_start": "Start trùng",
    "start_after_stop_proof": "Start tới sau stop proof",
    "docker_unavailable_no_proof": "Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai",
    "preflight_missing_refused": "Launch spec **thiếu probe preflight** → runner từ chối trước khi mở browser, không READY",
    "preflight_wrong_egress_never_ready": "Probe đi qua proxy thật nhưng **egress khác kỳ vọng** → không READY",
    "preflight_proxy_auth_fails_never_ready": "**Proxy sai mật khẩu** → probe không tới site → không READY, không đi thẳng",
    "preflight_redirect_same_host_refused": "Probe **302 → `/_egress` cùng host** (đích trả đúng egress) → bị từ chối vì redirect, đích không nhận request",
    "preflight_redirect_other_origin_refused": "Probe **302 → origin khác** (`:8001/_egress`) → bị từ chối, đích không nhận request",
    "preflight_redirect_chain_refused": "Probe **302 → 302 → `/_egress`** → bị từ chối ở bước đầu, không bước sau nào được gọi",
}
FACT_KEYS = ("renewals", "grants_pushed", "renewals_during_start", "fenced_after_cut_s", "fenced_after_fault_s",
             "last_ping_after_fence_s", "last_ping_after_runner_deadline_s", "runner_deadman_fired",
             "agent_fenced_while_paused", "pings_after_unpause", "pings_after_resume", "pings_after_proof",
             "second_acquire_during_outage", "second_acquire_during_freeze", "second_acquire_while_stopped",
             "second_acquire_before_reconcile", "second_acquire_while_suspended", "second_acquire_meanwhile",
             "old_agent_fenced_after_sigcont", "stop_waited_for_create_s", "container_started", "first_stop_withheld",
             "gap_between_runtimes_s", "containers", "containers_created", "start_refused", "evidence",
             "state_during_outage", "state_while_stopped", "state_after_stop", "state_after_proof",
             "state_after_reconcile", "state_after_admin_accept", "second_stop_state", "networks_at_started",
             "preflight", "launch_failed", "browser_started", "ready", "egress_probes_at_site", "probe_hits", "proxy_auth_rejections", "heartbeats",
             "proxy_exit_actual")
S13E_LABELS = {
    "r0_initial_empty_committed": "r0 kiểu `initial-empty/v1` đi qua đủ pipeline → Ready",
    "runtime_a_started_from_r0": "Runtime A mở từ r0 (restore qua `agent/restore.py`, cổng mạng, preflight proxy)",
    "overlay_checkpoint_r1": "Checkpoint overlay r1 (`storage-state/v1`, base r0)",
    "runtime_a_has_updates_deletion_extra_db_second_origin_and_sw":
        "Sửa + xóa dữ liệu; thêm database `phold`, origin thứ hai, service worker trên origin an toàn (loopback)",
    "clean_close_full_r2_with_bound_receipt": "Đóng sạch → receipt → pack (đối chiếu receipt mong đợi, volume chỉ-đọc) → full r2 → `final_committed`",
    "stop_proof_then_ready": "Stop proof → **Ready** (phiên cuối đã lưu)",
    "pack_refuses_another_runs_receipt": "`pack` từ chối receipt của lần chạy khác (V4-02)",
    "tampered_object_refused": "Object bị sửa 1 bit → restore từ chối, volume staging bị xóa",
    "identity_mismatch_refused": "Identity không khớp → restore từ chối",
    "runtime_b_started_from_full_r2_on_new_volume": "Runtime B mở từ full r2 trên **volume mới**",
    "handoff_restored_everything": "Sau handoff: dữ liệu, database, origin thứ hai và service worker đều còn",
    "overlay_checkpoint_r3_after_deleting_a_database_and_an_origin": "Xóa hẳn database `phold` và toàn bộ origin thứ hai → checkpoint overlay r3",
    "crash_after_checkpoint_is_recovery_required": "Thay đổi sau r3 rồi container chết → `recovery_required`",
    "no_start_while_unresolved": "Không cấp runtime khi phiên chưa giải quyết",
    "admin_accepts_head_r3": "Admin chấp nhận head r3 (mất thay đổi sau r3, có ghi nhận)",
    "runtime_c_started_from_full_plus_overlay_behind_the_network_gate":
        "Runtime C: full r2 + overlay r3, áp ở launch riêng (service worker bị chặn), mạng lúc STARTED chỉ là mạng cô lập, 0 request tới site trước khi nối mạng; request đầu tiên sau cổng là probe preflight `/_egress`",
    "overlay_restored_exactly_the_checkpoint_including_deleted_database_and_origin":
        "Dữ liệu = đúng checkpoint r3: database và origin đã xóa **không** sống lại; thay đổi sau r3 không có",
    "service_worker_from_the_full_is_kept_and_its_origin_restored": "Service worker của bản full vẫn còn; origin của nó có đúng giá trị checkpoint",
    "blocked_idb_helper_probe_fails_closed": "Probe âm: gọi helper áp overlay thật trên browser đang chạy, database bị giữ → helper báo lỗi **blocked**, database vẫn còn (V5-04; không phải managed startup bị chặn READY; chạy trên origin riêng)",
    "sandbox_diagnostics_recorded": "Đã **thu** chẩn đoán sandbox từ kernel cho từng tiến trình browser (V4-05; ok = đã thu, không phải sandbox đạt)",
    "clean_close_full_r4": "Đóng sạch → full r4",
    "ready_after_r4": "Ready sau r4",
    "runtime_d_started_from_full_r4": "Runtime D mở chỉ từ full r4",
    "full_r4_kept_the_restored_checkpoint_state": "Full r4 giữ đúng trạng thái checkpoint đã khôi phục (so với dump ngay trước close **và** với checkpoint gốc)",
    "final_state_ready": "Đóng sạch r5 → Ready",
    "quarantine_empty": "Quarantine trống, không manifest hỏng",
    "runtime_c_failure_detail": "Chi tiết lỗi runtime C",
    "unexpected_error": "Lỗi ngoài dự kiến",
}


def facts(r: dict) -> str:
    out = []
    for k in FACT_KEYS:
        if k in r and r[k] not in (None, [], {}):
            out.append(f"{k}={json.dumps(r[k], ensure_ascii=False)}")
    return "; ".join(out).replace("|", "/")


def load(p: Path) -> dict | None:
    f = p / "report.json"
    return json.loads(f.read_text()) if f.exists() else None


def main() -> None:
    L = ["# S1.3 + S1.3E + S1.6 sau REVIEW_V7: DEV", "",
         "Nhãn: **DEV · TEST-SITE**. Coordinator thật (Postgres 16), object store S3 thật (SeaweedFS thay R2 ở DEV), "
         "runtime thật trong container (`--cap-drop=ALL`, read-only, no-new-privileges, seccomp `browser-userns`), "
         "agent thật (cổng create/start, journal bền, Docker ba trạng thái, grant tuyệt đối), runner có close barrier, "
         "cổng mạng (STARTED → nối mạng → preflight proxy bắt buộc, kiểm egress → READY). **Không qualify production** (S1b, x86_64). "
         "`all_pass` của một bộ **không** ghi đè kết quả sandbox (mục riêng bên dưới).", ""]
    lines = PYTEST.read_text().splitlines() if PYTEST.exists() else []
    passed = sum(1 for x in lines if " PASSED" in x)
    failed = sum(1 for x in lines if " FAILED" in x)
    summary = next((x for x in reversed(lines) if re.search(r"\d+ passed", x)), "")
    L += ["## S1.3 và hồi quy coordinator/agent/runner (pytest, Postgres + S3 thật)", "",
          f"Kết quả: {passed} đạt, {failed} không đạt. Dòng tổng của pytest: `{summary.strip('= ')}`. "
          "Danh sách đầy đủ: `s1_3/pytest.txt`, `s1_3/junit.xml`.", ""]
    L += ["## S1.6: fencing với container thật", ""]
    for engine, d in S16.items():
        r = load(d)
        if r is None:
            L += [f"**{ENGINE_NAME[engine]}**: chưa chạy.", ""]
            continue
        p = r["parameters"]
        ok = sum(1 for s in r["scenarios"].values() if s.get("pass"))
        L += [f"**{ENGINE_NAME[engine]}** (`{r['image']}`, image `{r['image_id'][:19]}…`, source `{r['image_source_sha256'][:16]}…`): "
              f"**{ok}/{len(r['scenarios'])}** đạt, {r['duration_s']} s. TTL {p['ttl_s']} s, margin {p['margin_s']} s, renew {p['renew_every_s']} s; "
              f"clock map host→VM offset {p['clock_map']['offset_s']} s (RTT {p['clock_map']['rtt_s']} s, lấy cận dưới).", "",
              "| Kịch bản | Đạt | Số đo |", "| --- | --- | --- |"]
        for name, s in r["scenarios"].items():
            L.append(f"| {S16_LABELS.get(name, name)} | {'✓' if s.get('pass') else '✗'} | {facts(s) or s.get('error', '')} |")
        sb = (r["scenarios"].get("normal_renew_and_stop") or {}).get("sandbox") or {}
        if sb.get("summary"):
            L += ["", f"Chẩn đoán sandbox (`/ph/sandbox`, ca bình thường): `{json.dumps(sb['summary'])}`"
                  + (" · `chrome://sandbox`: " + " ".join(sb["chrome_sandbox_page"].split())[:300] if sb.get("chrome_sandbox_page") else "")]
        L.append("")
    L += ["Cách đọc: `last_ping_*` âm = ping cuối của runtime tới site **trước** mốc đó. `second_acquire_*` = kết quả khi thử "
          "cấp runtime thứ hai trong lúc sự cố (`lease_held`/`runtime_unconfirmed` = bị từ chối). Sau review, runtime đã chạy mà "
          "chưa lưu bản full cuối luôn ra `recovery_required` (đúng theo V4-03); chỉ runtime chưa từng chạy mới về `ready`. "
          "Ba kịch bản `preflight_*`: `egress_probes_at_site` = số request probe site nhận được; `proxy_auth_rejections` = số lần proxy test trả 407 "
          "(Firefox luôn gửi request đầu không kèm auth, nhận 407 rồi mới gửi lại có auth, nên 1 lần 407 ở ca egress sai là bình thường).", ""]
    L += ["## S1.3E: vòng đời phiên đầu-cuối, chấm riêng từng engine", ""]
    for engine, d in S13E.items():
        r = load(d)
        if r is None:
            L += [f"**{ENGINE_NAME[engine]}**: chưa chạy.", ""]
            continue
        ok = sum(1 for s in r["steps"] if s["ok"])
        L += [f"**{ENGINE_NAME[engine]}** (`{r['build']}`, image `{r['image_id'][:19]}…`, source `{r['image_source_sha256'][:16]}…`): "
              f"**{ok}/{len(r['steps'])}** bước đạt, {r['duration_s']} s.", "", "| Bước | Đạt |", "| --- | --- |"]
        for s in r["steps"]:
            L.append(f"| {S13E_LABELS.get(s['step'], s['step'])} | {'✓' if s['ok'] else '✗'} |")
        sb = next((s for s in r["steps"] if s["step"] == "sandbox_diagnostics_recorded"), {})
        if sb.get("summary"):
            L += ["", f"Chẩn đoán sandbox S1.3E (runtime C, một thời điểm riêng, không gộp với S1.6): `{json.dumps(sb['summary'])}`"]
        L += ["", "Revision: " + ", ".join(f"r{x['rev']} {x['kind']} `{x['format']}`"
                                           + (f" (base r{x['base_full_rev']})" if x["base_full_rev"] is not None else "")
                                           + (" +receipt" if x["has_receipt"] else "") for x in r["revisions"]), ""]
    L += ["## Sandbox: kết luận riêng, không suy từ all_pass", "",
          "| Engine (môi trường đo) | Kết luận |", "| --- | --- |",
          "| Camoufox (arm64 native, DEV) | Bằng chứng DEV được công nhận; worker production native **Pending** (S1b) |",
          "| fingerprint-chromium (amd64 **giả lập**, DEV) | **FAIL sandbox trên môi trường này** (`Seccomp-BPF sandbox: No`, "
          "Chromium báo không đủ sandbox). Đã quan sát trong môi trường giả lập; nguyên nhân chưa xác minh. Native x86_64 **Pending** |", "",
          "Số liệu sandbox của S1.6 và S1.3E là hai thời điểm và hai tập tiến trình khác nhau; không cộng gộp.", ""]
    L += ["## Chưa làm / giới hạn", "",
          "- Agent chạy trên host macOS nên dùng đồng hồ monotonic; runner dùng `CLOCK_BOOTTIME` của VM Docker, deadline map qua "
          "cận dưới của offset. Worker Linux production: agent và runner cùng kernel, map là đồng nhất.",
          "- Agent ↔ coordinator gọi trực tiếp vào DB (cùng transaction như API sẽ dùng), chưa qua mạng thật. Partition/mất ACK tiêm ở lớp `Net`.",
          "- Chưa thử: coordinator/DB restart giữa chừng, reboot thật của VM Docker, suspend host thật, network fencing toàn bộ egress, "
          "AppArmor trên Ubuntu 24.04. Các mục này cần worker Linux thật (S1b).",
          "- Camoufox chạy arm64 native, fingerprint-chromium chạy amd64 qua giả lập. Cả hai phải chạy lại trên worker x86_64.",
          "- S1.3E dùng site TEST-SITE và proxy test; chưa có proxy thật, chưa có tài khoản thật (đúng phạm vi).", ""]
    out = ROOT / "s1_6_fencing" / "REPORT.md"
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
