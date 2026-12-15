/*
 * Admin recovery for a profile in "Đã dừng, cần khôi phục" (quick panel).
 * 1. If the last runtime still has no stop proof and its worker is really
 *    powered off: POST /runtimes/{id}/power-off-proof with the provider's record.
 * 2. POST /profiles/{id}/accept-head with a reason: back to the last committed
 *    save; later unsaved changes are lost.
 * Server refusals (worker_online, runtime_unconfirmed, no_head…) are shown as returned.
 */
import { History, PowerOff, RefreshCw } from "lucide-react";
import { useState } from "react";
import { useAcceptHead, useCloseProfile, usePowerOffProof } from "../../api/hooks";
import { errorMessage } from "../../api/client";
import type { ProfileDetail, RuntimeInfo, RuntimeStatus } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { ApiErrorAlert, InlineAlert } from "../../components/States";
import { useToast } from "../../components/Toast";
import { formatDateTime, formatRelative } from "../../lib/format";
import { stateInfo } from "../../lib/labels";

const MIN = 5;

function SavedText({ p }: { p: ProfileDetail }) {
  if (p.head_rev === null) return <>chưa có bản lưu nào</>;
  return (
    <>
      <span className="mono">r{p.head_rev}</span>
      {p.last_commit_at && ` (${formatDateTime(p.last_commit_at)}, ${formatRelative(p.last_commit_at)})`}
    </>
  );
}

function AcceptHeadDialog({ p, onClose }: { p: ProfileDetail; onClose: () => void }) {
  const accept = useAcceptHead(p.id);
  const toast = useToast();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = () => {
    const v = note.trim();
    if (v.length < MIN) {
      setError(`Ghi rõ lý do (ít nhất ${MIN} ký tự).`);
      return;
    }
    setError(null);
    accept.mutate(
      { note: v },
      {
        onSuccess: (st: RuntimeStatus) => {
          const info = stateInfo(st.state, null);
          toast.notify(
            st.state === "ready"
              ? { tone: "success", title: `Đã chấp nhận bản lưu của ${p.name}`, description: "Profile sẵn sàng mở lại." }
              : { tone: "warning", title: `Đã chấp nhận bản lưu; ${p.name} đang “${info.label}”`, description: info.description },
          );
          onClose();
        },
      },
    );
  };
  return (
    <Modal
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Chấp nhận bản đã lưu"
      size="sm"
      role="alertdialog"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Hủy
          </Button>
          <Button type="submit" variant="danger" icon={History} loading={accept.isPending}>
            Chấp nhận bản đã lưu
          </Button>
        </>
      }
    >
      <div className="stack-4">
        <p>
          <strong>{p.name}</strong> quay về bản lưu gần nhất: <SavedText p={p} />.
        </p>
        <InlineAlert tone="warning" live={false} title="Thay đổi sau lần lưu này sẽ mất">
          Mọi thứ làm trên trình duyệt sau lần lưu đó (đăng nhập, cookie, tab…) không lấy lại được.
        </InlineAlert>
        <Field label="Lý do" required hint="Ghi vào nhật ký hoạt động." error={error}>
          {(f) => (
            <textarea
              {...f}
              className="textarea"
              rows={3}
              maxLength={500}
              autoFocus
              value={note}
              placeholder="Ví dụ: worker mất điện, đã kiểm tra bản lưu r12 vẫn dùng được"
              onChange={(e) => {
                setNote(e.target.value);
                setError(null);
              }}
            />
          )}
        </Field>
        {accept.isError && <ApiErrorAlert error={accept.error} title="Máy chủ từ chối" />}
      </div>
    </Modal>
  );
}

function PowerOffDialog({ p, runtime, onClose }: { p: ProfileDetail; runtime: RuntimeInfo; onClose: () => void }) {
  const proof = usePowerOffProof(p.id);
  const toast = useToast();
  const [record, setRecord] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = () => {
    const v = record.trim();
    if (v.length < MIN) {
      setError(`Ghi mã sự kiện tắt máy (ít nhất ${MIN} ký tự).`);
      return;
    }
    setError(null);
    proof.mutate(
      { runtimeId: runtime.id, body: { provider_record: v } },
      {
        onSuccess: (st: RuntimeStatus) => {
          const info = stateInfo(st.state, null);
          toast.notify({
            tone: "info",
            title: "Đã ghi xác nhận máy worker đã tắt",
            description:
              st.state === "recovery_required"
                ? `${p.name} vẫn cần khôi phục: chấp nhận bản đã lưu để mở lại.`
                : `${p.name}: ${info.label}.`,
          });
          onClose();
        },
      },
    );
  };
  return (
    <Modal
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title="Xác nhận máy worker đã tắt"
      size="sm"
      role="alertdialog"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Hủy
          </Button>
          <Button type="submit" variant="danger" icon={PowerOff} loading={proof.isPending}>
            Xác nhận đã tắt
          </Button>
        </>
      }
    >
      <div className="stack-4">
        <p>
          Chỉ dùng khi máy worker <span className="mono">{runtime.worker_id}</span> <strong>thật sự đã tắt</strong> (đã tắt hoặc xóa ở nhà cung
          cấp). Nếu worker còn chạy, hãy để worker tự xác nhận đã dừng; máy chủ từ chối khi worker vẫn đang hoạt động.
        </p>
        <Field label="Mã sự kiện tắt máy của nhà cung cấp" required hint="Mã sự kiện hoặc bản ghi trên trang quản lý của nhà cung cấp." error={error}>
          {(f) => (
            <input
              {...f}
              className="input mono"
              maxLength={500}
              autoFocus
              autoComplete="off"
              value={record}
              onChange={(e) => {
                setRecord(e.target.value);
                setError(null);
              }}
            />
          )}
        </Field>
        {proof.isError && <ApiErrorAlert error={proof.error} title="Máy chủ từ chối" />}
      </div>
    </Modal>
  );
}

/** Shown to admins only, while the profile is `recovery_required`. */
export function RecoveryBlock({ p, status }: { p: ProfileDetail; status: RuntimeStatus | undefined }) {
  const [dialog, setDialog] = useState<"accept" | "power" | null>(null);
  const close = useCloseProfile();
  const toast = useToast();
  const runtime = status?.runtime ?? null;
  const workerOnline = runtime?.worker_online !== false;
  return (
    <div className="qp-recovery">
      <InlineAlert tone="danger" live={false} title="Phiên trước chưa lưu được bản cuối">
        <p>
          {runtime ? (
            workerOnline ? (
              <>
                Phiên trên worker <span className="mono">{runtime.worker_id}</span> đang trực tuyến nhưng chưa có xác nhận đã dừng: bấm{" "}
                <strong>Yêu cầu worker xác nhận dừng</strong> trước khi chấp nhận bản đã lưu.
              </>
            ) : (
              <>
                Phiên trên worker <span className="mono">{runtime.worker_id}</span> chưa có xác nhận đã dừng (máy đang ngoại tuyến): xác nhận máy đã tắt,
                trước khi chấp nhận bản đã lưu.
              </>
            )
          ) : (
            <>Trình duyệt đã dừng nhưng thay đổi cuối chưa được lưu.</>
          )}{" "}
          Bản lưu gần nhất: <SavedText p={p} />.
        </p>
        <div className="qp-recovery__actions">
          {runtime && workerOnline && (
            <Button
              size="sm"
              variant="secondary"
              icon={RefreshCw}
              loading={close.isPending}
              disabled={close.isPending || runtime.closing_requested}
              onClick={() => {
                close.mutate(p.id, {
                  onSuccess: () => {
                    toast.notify({
                      tone: "info",
                      title: "Đã gửi yêu cầu xác nhận dừng",
                      description: "Chờ vài giây để worker xác nhận rồi bấm Chấp nhận bản đã lưu.",
                    });
                  },
                  onError: (err) => {
                    toast.notify({
                      tone: "danger",
                      title: "Không gửi được yêu cầu dừng",
                      description: errorMessage(err),
                    });
                  },
                });
              }}
            >
              {runtime.closing_requested ? "Đang chờ worker xác nhận…" : "Yêu cầu worker xác nhận dừng"}
            </Button>
          )}
          {runtime && !workerOnline && (
            <Button size="sm" variant="secondary" icon={PowerOff} onClick={() => setDialog("power")}>
              Xác nhận máy worker đã tắt…
            </Button>
          )}
          <Button
            size="sm"
            variant="secondary"
            icon={History}
            disabled={runtime !== null}
            title={runtime !== null ? "Cần xác nhận phiên trước đã dừng trước khi khôi phục" : undefined}
            onClick={() => setDialog("accept")}
          >
            Chấp nhận bản đã lưu…
          </Button>
        </div>
      </InlineAlert>
      {dialog === "accept" && <AcceptHeadDialog p={p} onClose={() => setDialog(null)} />}
      {dialog === "power" && runtime && <PowerOffDialog p={p} runtime={runtime} onClose={() => setDialog(null)} />}
    </div>
  );
}
