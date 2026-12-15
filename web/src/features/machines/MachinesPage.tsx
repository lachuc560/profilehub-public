import { Activity, Check, Copy, Cpu, KeyRound, Plus, RefreshCw, Server, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { errorMessage, isApiError } from "../../api/client";
import {
  isAdminOperator,
  type Machine,
  type WorkerCredential,
} from "../../api/types";
import {
  useCreateWorkerToken,
  useMachines,
  useOperators,
  useRevokeWorkerTokens,
} from "../../api/hooks";
import { Avatar } from "../../components/Avatar";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Select } from "../../components/Select";
import { ApiErrorAlert, EmptyState, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { useToast } from "../../components/Toast";
import { formatDateTime, formatFull, formatNumber, formatRelative } from "../../lib/format";
import { ENGINE_SHORT, TARGET_OS_LABEL } from "../../lib/labels";
import { PageHeader } from "../shell/AppShell";

const SERVER_OWNER = "__server";

function CreateTokenDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const create = useCreateWorkerToken();
  const operators = useOperators(open);
  const toast = useToast();
  const [workerId, setWorkerId] = useState("");
  const [owner, setOwner] = useState<string>(SERVER_OWNER);
  const [error, setError] = useState<string | null>(null);
  const [issued, setIssued] = useState<{ worker_id: string; token: string } | null>(null);
  const [copied, setCopied] = useState(false);

  const ops = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));

  const reset = () => {
    setWorkerId("");
    setOwner(SERVER_OWNER);
    setError(null);
    setIssued(null);
    setCopied(false);
    create.reset();
  };

  const handleOpenChange = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(reset, 200);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (create.isPending || issued) return;
    const wid = workerId.trim();
    if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$/.test(wid)) {
      setError("Mã máy gồm 2–64 ký tự (chữ, số, dấu chấm, gạch ngang, gạch dưới).");
      return;
    }
    setError(null);
    create.mutate(
      {
        worker_id: wid,
        owner_operator_id: owner === SERVER_OWNER ? null : owner,
      },
      {
        onSuccess: (res) => {
          setIssued({ worker_id: res.worker_id, token: res.token });
          toast.notify({ tone: "success", title: `Đã tạo token cho ${res.worker_id}` });
        },
        onError: (err) => {
          if (isApiError(err)) setError(err.message);
        },
      },
    );
  };

  const copyToken = async () => {
    if (!issued) return;
    try {
      await navigator.clipboard.writeText(issued.token);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard" });
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={handleOpenChange}
      title={issued ? "Token máy chạy đã được tạo" : "Tạo token máy chạy mới"}
      description={
        issued
          ? "Sao chép và lưu vào file token trên máy chạy (mode 0600). Token này chỉ hiển thị một lần duy nhất."
          : "Tạo token xác thực cho desktop agent hoặc Linux server worker kết nối vào Control Plane."
      }
      modalLock
      onSubmit={issued ? undefined : submit}
      footer={
        issued ? (
          <Button variant="primary" onClick={() => handleOpenChange(false)}>
            Đã lưu, đóng lại
          </Button>
        ) : (
          <>
            <Button variant="secondary" onClick={() => handleOpenChange(false)}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" icon={KeyRound} loading={create.isPending}>
              Tạo token
            </Button>
          </>
        )
      }
    >
      {issued ? (
        <div className="stack-4">
          <InlineAlert tone="warning" live={false} title="Chỉ hiển thị một lần">
            Đóng hộp thoại này sẽ không thể xem lại token. Nếu mất, hãy thu hồi và tạo token mới.
          </InlineAlert>
          <div className="stack-2">
            <span className="field__label">
              Mã máy: <span className="mono">{issued.worker_id}</span>
            </span>
            <div className="row-gap-2" style={{ display: "flex", gap: "8px", alignItems: "center" }}>
              <code className="mono" style={{ flex: 1, padding: "8px 10px", background: "var(--surface-2)", borderRadius: "6px", border: "1px solid var(--border)", wordBreak: "break-all" }}>
                {issued.token}
              </code>
              <Button variant="secondary" icon={copied ? Check : Copy} onClick={() => void copyToken()}>
                {copied ? "Đã copy" : "Copy"}
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <div className="stack-4">
          <Field label="Mã máy (worker_id)" required error={error ?? undefined} hint="Ví dụ: win-sabo-01, mac-linh, vps-sg-1">
            {(f) => (
              <input
                {...f}
                className="input mono"
                value={workerId}
                maxLength={64}
                placeholder="win-nhanvien-01"
                onChange={(e) => {
                  setWorkerId(e.target.value);
                  if (error) setError(null);
                }}
                autoFocus
                autoComplete="off"
              />
            )}
          </Field>
          <Field label="Chủ sở hữu">
            {() => (
              <Select
                ariaLabel="Chủ sở hữu máy"
                value={owner}
                onValueChange={setOwner}
                options={[
                  { value: SERVER_OWNER, label: "Server Linux (dùng chung)" },
                  ...ops.map((o) => ({ value: o.id, label: `Desktop của ${o.name}` })),
                ]}
              />
            )}
          </Field>
          {create.isError && !error && <ApiErrorAlert error={create.error} title="Không tạo được token" />}
        </div>
      )}
    </Modal>
  );
}

function MachineRow({
  m,
  onRevoke,
}: {
  m: Machine;
  onRevoke: (workerId: string) => void;
}) {
  return (
    <tr className="prow">
      <td>
        <span className="mono strong">{m.id}</span>
        {m.worker_class && <div className="cell-sub mono">{m.worker_class}</div>}
      </td>
      <td>
        {m.owner ? (
          <span className="person">
            <Avatar name={m.owner.name} size="xs" />
            <span className="person__name">{m.owner.name}</span>
          </span>
        ) : (
          <span className="person">
            <Server className="inline-icon muted" aria-hidden />
            <span>Server Linux</span>
          </span>
        )}
      </td>
      <td>
        <span>{TARGET_OS_LABEL[m.host_os]}</span>
        <span className="cell-sub mono">
          {" "}
          · {m.arch}
          {m.cpu_count !== null ? ` · ${formatNumber(m.cpu_count)} CPU` : ""}
        </span>
      </td>
      <td>
        {m.engines && m.engines.length > 0 ? (
          <div style={{ display: "flex", flexWrap: "wrap", gap: "4px" }}>
            {m.engines.map((e) => (
              <Badge key={e} tone="neutral">
                {ENGINE_SHORT[e] ?? e}
              </Badge>
            ))}
          </div>
        ) : m.has_engine ? (
          <Badge tone="neutral">Đã cài</Badge>
        ) : (
          <span className="muted small">Chưa báo engine</span>
        )}
      </td>
      <td>
        {m.online ? (
          <Badge tone="success" dot>
            Trực tuyến
          </Badge>
        ) : (
          <Badge tone="warning" dot>
            Ngoại tuyến
          </Badge>
        )}
        <div className="cell-sub" title={formatFull(m.last_seen_at)}>
          {formatRelative(m.last_seen_at)}
        </div>
      </td>
      <td>
        {m.telemetry ? (
          <div className="stack-0 mono small">
            <span>CPU {m.telemetry.cpu_percent.toFixed(0)}% · RAM {m.telemetry.memory_percent.toFixed(0)}%</span>
            <span className="cell-sub">Ổ đĩa {m.telemetry.disk_percent.toFixed(0)}%</span>
          </div>
        ) : (
          <span className="muted small">Chưa có số đo</span>
        )}
      </td>
      <td className="num">
        {formatNumber(m.active_runtimes ?? 0)}/{formatNumber(m.capacity_slots ?? 0)}
      </td>
      <td className="num">{formatNumber(m.profiles)}</td>
      <td className="num">{formatNumber(m.live_tokens ?? 0)}</td>
      <td>
        <div className="row" style={{ gap: "6px" }}>
          <Link to={`/monitor?agent=${encodeURIComponent(m.id)}`} className="btn btn--ghost btn--sm">
            <Activity className="btn__icon" aria-hidden />
            Monitor
          </Link>
          {(m.live_tokens ?? 0) > 0 && (
            <Button size="sm" variant="danger-ghost" icon={Trash2} onClick={() => onRevoke(m.id)}>
              Thu hồi token
            </Button>
          )}
        </div>
      </td>
    </tr>
  );
}

function CredentialRow({
  c,
  onRevoke,
}: {
  c: WorkerCredential;
  onRevoke: (workerId: string) => void;
}) {
  return (
    <tr className="prow">
      <td className="mono strong">{c.worker_id}</td>
      <td>
        {c.owner ? (
          <span className="person">
            <Avatar name={c.owner.name} size="xs" />
            <span className="person__name">{c.owner.name}</span>
          </span>
        ) : (
          <span className="muted">Server Linux</span>
        )}
      </td>
      <td>{c.created_by_name ?? <span className="muted">CLI / Hệ thống</span>}</td>
      <td title={formatFull(c.created_at)}>{formatDateTime(c.created_at)}</td>
      <td>
        {c.active ? (
          <Badge tone="success" dot>
            Đang hoạt động
          </Badge>
        ) : (
          <Badge tone="neutral" title={c.revoked_at ? formatFull(c.revoked_at) : undefined}>
            Đã thu hồi
          </Badge>
        )}
      </td>
      <td>
        {c.active && (
          <Button size="sm" variant="danger-ghost" icon={Trash2} onClick={() => onRevoke(c.worker_id)}>
            Thu hồi
          </Button>
        )}
      </td>
    </tr>
  );
}

export function MachinesPage() {
  const q = useMachines(true);
  const revoke = useRevokeWorkerTokens();
  const toast = useToast();
  const [createOpen, setCreateOpen] = useState(false);
  const [revokeTarget, setRevokeTarget] = useState<string | null>(null);

  const machines = q.data?.machines ?? [];
  const credentials = q.data?.credentials ?? [];
  const onlineCount = machines.filter((m) => m.online).length;
  const usedSlots = machines.reduce((sum, m) => sum + (m.active_runtimes ?? 0), 0);
  const totalSlots = machines.reduce((sum, m) => sum + (m.capacity_slots ?? 0), 0);
  const liveTokens = credentials.filter((c) => c.active).length;

  return (
    <>
      <PageHeader
        title="Hệ thống · Máy kết nối"
        count={machines.length}
        countLabel="máy"
        actions={
          <>
            <div className="sys-tabs" role="tablist" aria-label="Chế độ xem hệ thống">
              <Link to="/monitor" className="sys-tabs__item">
                <Activity size={14} aria-hidden /> Giám sát
              </Link>
              <Link to="/machines" className="sys-tabs__item is-active" aria-current="page">
                <Cpu size={14} aria-hidden /> Máy kết nối
              </Link>
            </div>
            <Button size="sm" variant="secondary" icon={RefreshCw} onClick={() => void q.refetch()} loading={q.isFetching && !q.isPending}>
              Làm mới
            </Button>
            <Button size="sm" variant="primary" icon={Plus} onClick={() => setCreateOpen(true)}>
              Tạo token máy
            </Button>
          </>
        }
      />
      <div className="page">
        {q.isPending ? (
          <div className="card">
            <LoadingBlock lines={6} label="Đang tải danh sách máy chạy…" />
          </div>
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => void q.refetch()} title="Không tải được danh sách máy chạy" />
        ) : (
          <div className="stack-5">
            <div className="monitor-kpis">
              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Tổng máy kết nối</span>
                  <Cpu size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{formatNumber(machines.length)}</div>
                <div className="monitor-kpi__sub">Desktop &amp; Server workers</div>
              </div>
              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Đang kết nối</span>
                  <Server size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{formatNumber(onlineCount)}</div>
                <div className="monitor-kpi__sub">{formatNumber(machines.length - onlineCount)} ngoại tuyến</div>
              </div>
              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Slot đang dùng</span>
                  <Activity size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">
                  {formatNumber(usedSlots)}/{formatNumber(totalSlots)}
                </div>
                <div className="monitor-kpi__sub">Phiên trình duyệt trực tiếp</div>
              </div>
              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Token đang sống</span>
                  <KeyRound size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{formatNumber(liveTokens)}</div>
                <div className="monitor-kpi__sub">Tổng {formatNumber(credentials.length)} token đã cấp</div>
              </div>
            </div>

            <section className="table-card" aria-label="Danh sách máy chạy">
              <div className="ptoolbar">
                <div className="ptoolbar__row">
                  <strong className="card__title" style={{ margin: 0 }}>
                    Máy đã kết nối
                  </strong>
                  <span className="muted small">Agent desktop và server worker đã từng báo về Control Plane</span>
                </div>
              </div>
              {machines.length === 0 ? (
                <EmptyState
                  icon={Cpu}
                  title="Chưa có máy chạy nào kết nối"
                  action={
                    <Button variant="primary" icon={Plus} onClick={() => setCreateOpen(true)}>
                      Tạo token máy đầu tiên
                    </Button>
                  }
                >
                  Tạo token rồi cấu hình cho desktop agent hoặc server worker kết nối vào hệ thống.
                </EmptyState>
              ) : (
                <div className="ptable-wrap">
                  <table className="ptable" aria-label="Máy đã kết nối">
                    <thead>
                      <tr>
                        <th scope="col">Mã máy</th>
                        <th scope="col">Chủ sở hữu</th>
                        <th scope="col">Hệ thống</th>
                        <th scope="col">Engine</th>
                        <th scope="col">Trạng thái</th>
                        <th scope="col">Tài nguyên</th>
                        <th scope="col" className="num">
                          Đang chạy / Slot
                        </th>
                        <th scope="col" className="num">
                          Profile
                        </th>
                        <th scope="col" className="num">
                          Token sống
                        </th>
                        <th scope="col">Thao tác</th>
                      </tr>
                    </thead>
                    <tbody>
                      {machines.map((m) => (
                        <MachineRow key={m.id} m={m} onRevoke={setRevokeTarget} />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="table-card" aria-label="Danh sách token máy chạy">
              <div className="ptoolbar">
                <div className="ptoolbar__row">
                  <strong className="card__title" style={{ margin: 0 }}>
                    Token đã cấp ({formatNumber(credentials.length)})
                  </strong>
                  <span className="muted small">Bao gồm cả token vừa tạo cho máy chưa kết nối</span>
                </div>
              </div>
              {credentials.length === 0 ? (
                <EmptyState icon={KeyRound} title="Chưa có token nào được cấp" compact>
                  Bấm “Tạo token máy” ở góc trên để cấp token cho agent mới.
                </EmptyState>
              ) : (
                <div className="ptable-wrap">
                  <table className="ptable" aria-label="Token máy chạy">
                    <thead>
                      <tr>
                        <th scope="col">Mã máy</th>
                        <th scope="col">Chủ sở hữu</th>
                        <th scope="col">Người tạo</th>
                        <th scope="col">Thời điểm tạo</th>
                        <th scope="col">Trạng thái</th>
                        <th scope="col">Thao tác</th>
                      </tr>
                    </thead>
                    <tbody>
                      {credentials.map((c) => (
                        <CredentialRow key={c.id} c={c} onRevoke={setRevokeTarget} />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}
      </div>

      <CreateTokenDialog open={createOpen} onOpenChange={setCreateOpen} />

      <ConfirmDialog
        open={revokeTarget !== null}
        onOpenChange={(o) => {
          if (!o) setRevokeTarget(null);
        }}
        title={`Thu hồi mọi token của ${revokeTarget ?? ""}?`}
        confirmLabel="Thu hồi token"
        danger
        onConfirm={async () => {
          if (!revokeTarget) return;
          try {
            const res = await revoke.mutateAsync(revokeTarget);
            toast.notify({
              tone: "success",
              title: `Đã thu hồi ${formatNumber(res.revoked)} token của ${res.worker_id}`,
            });
          } catch (e) {
            toast.notify({ tone: "danger", title: "Không thu hồi được token", description: errorMessage(e) });
            throw e;
          }
        }}
      >
        <p>
          Mọi token đang hoạt động của máy <strong className="mono">{revokeTarget}</strong> sẽ bị vô hiệu hóa ngay lập tức. Agent đang dùng token cũ
          sẽ không nhận được lệnh mới cho tới khi được cấp token khác.
        </p>
      </ConfirmDialog>
    </>
  );
}
