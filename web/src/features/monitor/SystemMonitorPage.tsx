import { Activity, AlertTriangle, Cpu, Gauge, HardDrive, MemoryStick, Monitor, Pause, Play, RefreshCw, Server } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useSystemMonitor } from "../../api/hooks";
import type { HostTelemetry, MonitorAlert, MonitorAgent, TelemetrySample } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { EmptyState, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { formatDateTime, formatFull, formatNumber, formatRelative } from "../../lib/format";
import { ENGINE_SHORT, TARGET_OS_LABEL } from "../../lib/labels";
import { PageHeader } from "../shell/AppShell";

function formatBytesGiB(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || bytes < 0) return "—";
  const gib = bytes / (1024 * 1024 * 1024);
  if (gib >= 10) return `${gib.toFixed(1)} GB`;
  if (gib >= 1) return `${gib.toFixed(2)} GB`;
  const mib = bytes / (1024 * 1024);
  return `${Math.round(mib)} MB`;
}

function formatUptime(seconds: number | undefined): string {
  if (seconds === undefined || seconds < 0) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function barTone(pct: number, warn = 85, danger = 92): string {
  if (pct >= danger) return "metric-bar__fill--danger";
  if (pct >= warn) return "metric-bar__fill--warn";
  return "metric-bar__fill--ok";
}

function Sparkline({ history }: { history: TelemetrySample[] }) {
  if (history.length < 2) {
    return (
      <div className="sparkline-wrap muted small" style={{ textAlign: "center", padding: "14px 10px" }}>
        Đang thu thập thêm mẫu lịch sử (cập nhật mỗi 5s)…
      </div>
    );
  }
  const w = 320;
  const h = 54;
  const pad = 3;
  const toPoints = (pick: (s: TelemetrySample) => number) =>
    history
      .map((s, idx) => {
        const x = pad + (idx / (history.length - 1)) * (w - pad * 2);
        const v = Math.max(0, Math.min(100, pick(s)));
        const y = h - pad - (v / 100) * (h - pad * 2);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  return (
    <div className="sparkline-wrap">
      <div className="metric-row__head" style={{ marginBottom: "4px" }}>
        <span className="muted">Lịch sử {history.length} mẫu gần nhất</span>
        <span className="mono">
          <span style={{ color: "var(--accent)" }}>● CPU</span> ·{" "}
          <span style={{ color: "#10b981" }}>● RAM</span>
        </span>
      </div>
      <svg className="sparkline-svg" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden>
        <polyline
          fill="none"
          stroke="var(--accent)"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
          points={toPoints((s) => s.cpu_percent)}
        />
        <polyline
          fill="none"
          stroke="#10b981"
          strokeWidth="2"
          strokeDasharray="4 2"
          strokeLinejoin="round"
          strokeLinecap="round"
          points={toPoints((s) => s.memory_percent)}
        />
      </svg>
    </div>
  );
}

function MetricBars({ m }: { m: HostTelemetry }) {
  return (
    <div className="stack-3">
      <div className="metric-row">
        <div className="metric-row__head">
          <span>
            CPU {m.cpu_count_logical ? `(${m.cpu_count_logical} luồng)` : ""}
          </span>
          <strong className="mono">{m.cpu_percent.toFixed(1)}%</strong>
        </div>
        <div className="metric-bar">
          <div className={`metric-bar__fill ${barTone(m.cpu_percent)}`} style={{ width: `${Math.min(100, m.cpu_percent)}%` }} />
        </div>
      </div>

      <div className="metric-row">
        <div className="metric-row__head">
          <span>
            RAM ({formatBytesGiB(m.memory_used_bytes)} / {formatBytesGiB(m.memory_total_bytes)})
          </span>
          <strong className="mono">{m.memory_percent.toFixed(1)}%</strong>
        </div>
        <div className="metric-bar">
          <div className={`metric-bar__fill ${barTone(m.memory_percent)}`} style={{ width: `${Math.min(100, m.memory_percent)}%` }} />
        </div>
      </div>

      <div className="metric-row">
        <div className="metric-row__head">
          <span>
            Ổ đĩa {m.disk_path ? `(${m.disk_path})` : ""} · trống {formatBytesGiB(m.disk_free_bytes)}
          </span>
          <strong className="mono">{m.disk_percent.toFixed(1)}%</strong>
        </div>
        <div className="metric-bar">
          <div className={`metric-bar__fill ${barTone(m.disk_percent, 90, 95)}`} style={{ width: `${Math.min(100, m.disk_percent)}%` }} />
        </div>
      </div>
    </div>
  );
}

function AlertsList({ alerts }: { alerts: MonitorAlert[] }) {
  if (!alerts.length) return null;
  return (
    <div className="stack-2">
      {alerts.map((a, i) => (
        <InlineAlert key={`${a.metric}-${i}`} tone={a.level === "danger" ? "danger" : "warning"} live={false}>
          {a.message}
        </InlineAlert>
      ))}
    </div>
  );
}

function AgentCard({ a }: { a: MonitorAgent }) {
  return (
    <section className="card stack-4">
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: "12px" }}>
        <div className="stack-0">
          <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
            <strong className="mono">{a.id}</strong>
            {a.online ? (
              <Badge tone="success" dot>
                Trực tuyến
              </Badge>
            ) : (
              <Badge tone="warning" dot>
                Ngoại tuyến
              </Badge>
            )}
          </div>
          <div className="muted small">
            {TARGET_OS_LABEL[a.host_os]} · {a.arch}
            {a.telemetry?.hostname ? ` · ${a.telemetry.hostname}` : ""}
            {a.telemetry?.uptime_s !== undefined ? ` · Uptime ${formatUptime(a.telemetry.uptime_s)}` : ""}
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          {a.owner ? (
            <span className="person">
              <Avatar name={a.owner.name} size="xs" />
              <span className="person__name small">{a.owner.name}</span>
            </span>
          ) : (
            <Badge tone="neutral" icon={Server}>
              Server
            </Badge>
          )}
        </div>
      </div>

      <AlertsList alerts={a.alerts} />

      {a.telemetry ? (
        <>
          <MetricBars m={a.telemetry} />
          <Sparkline history={a.history} />
        </>
      ) : (
        <EmptyState icon={Cpu} title="Chưa có dữ liệu telemetry" compact>
          Agent này chưa gửi số đo CPU/RAM gần đây. Hãy khởi động lại hoặc cập nhật worker trên máy.
        </EmptyState>
      )}

      <div className="muted small" style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "8px" }}>
        <span>
          Phiên đang chạy: <strong className="mono">{formatNumber(a.active_runtimes)}/{formatNumber(a.capacity_slots ?? 0)}</strong>
        </span>
        <span title={a.telemetry_at ? formatFull(a.telemetry_at) : formatFull(a.last_seen_at)}>
          Cập nhật: {formatRelative(a.telemetry_at ?? a.last_seen_at)}
        </span>
      </div>
    </section>
  );
}

export function SystemMonitorPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [live, setLive] = useState(true);
  const selectedAgent = searchParams.get("agent") || "all";
  const q = useSystemMonitor(true, live ? 5_000 : false);

  const data = q.data;
  const filteredAgents = useMemo(() => {
    if (!data) return [];
    if (selectedAgent === "all") return data.agents;
    if (selectedAgent === "control_plane") return [];
    return data.agents.filter((a) => a.id === selectedAgent);
  }, [data, selectedAgent]);

  const showControlPlane = selectedAgent === "all" || selectedAgent === "control_plane";

  return (
    <>
      <PageHeader
        title="Hệ thống"
        actions={
          <>
            <div className="sys-tabs" role="tablist" aria-label="Chế độ xem hệ thống">
              <Link to="/monitor" className="sys-tabs__item is-active" aria-current="page">
                <Activity size={14} aria-hidden /> Giám sát
              </Link>
              <Link to="/machines" className="sys-tabs__item">
                <Monitor size={14} aria-hidden /> Máy kết nối
              </Link>
            </div>
            <Button
              size="sm"
              variant={live ? "secondary" : "ghost"}
              icon={live ? Pause : Play}
              onClick={() => setLive((v) => !v)}
            >
              {live ? "Tự động 5s" : "Đã tạm dừng"}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              icon={RefreshCw}
              onClick={() => void q.refetch()}
              loading={q.isFetching && !q.isPending}
            >
              Làm mới
            </Button>
          </>
        }
      />

      <div className="page">
        {q.isPending ? (
          <div className="card">
            <LoadingBlock lines={6} label="Đang tải số đo tài nguyên hệ thống…" />
          </div>
        ) : q.isError ? (
          <ErrorState error={q.error} onRetry={() => void q.refetch()} title="Không tải được giám sát hệ thống" />
        ) : data ? (
          <div className="stack-5">
            <div className="monitor-kpis">
              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>CPU trung bình</span>
                  <Cpu size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{data.summary.avg_cpu_percent.toFixed(1)}%</div>
                <div className="monitor-kpi__sub">
                  Control Plane: {data.control_plane.metrics.cpu_percent.toFixed(1)}%
                </div>
              </div>

              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>RAM trung bình</span>
                  <MemoryStick size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{data.summary.avg_memory_percent.toFixed(1)}%</div>
                <div className="monitor-kpi__sub">
                  Control Plane: {formatBytesGiB(data.control_plane.metrics.memory_used_bytes)} /{" "}
                  {formatBytesGiB(data.control_plane.metrics.memory_total_bytes)}
                </div>
              </div>

              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Ổ đĩa cao nhất</span>
                  <HardDrive size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">{data.summary.max_disk_percent.toFixed(1)}%</div>
                <div className="monitor-kpi__sub">
                  Trống trên Control Plane: {formatBytesGiB(data.control_plane.metrics.disk_free_bytes)}
                </div>
              </div>

              <div className="monitor-kpi">
                <div className="monitor-kpi__head">
                  <span>Local Agents &amp; Phiên</span>
                  <Gauge size={15} aria-hidden />
                </div>
                <div className="monitor-kpi__val">
                  {formatNumber(data.summary.agents_online)}/{formatNumber(data.summary.agents_total)}
                </div>
                <div className="monitor-kpi__sub">
                  {formatNumber(data.summary.active_runtimes)}/{formatNumber(data.summary.capacity_slots)} slot đang chạy
                  {data.summary.alerts_count > 0 ? ` · ${data.summary.alerts_count} cảnh báo` : ""}
                </div>
              </div>
            </div>

            {data.agents.length > 0 && (
              <div className="row" style={{ flexWrap: "wrap", gap: "8px" }}>
                <Button
                  size="sm"
                  variant={selectedAgent === "all" ? "primary" : "ghost"}
                  onClick={() => setSearchParams({})}
                >
                  Tất cả ({data.agents.length + 1})
                </Button>
                <Button
                  size="sm"
                  variant={selectedAgent === "control_plane" ? "primary" : "ghost"}
                  onClick={() => setSearchParams({ agent: "control_plane" })}
                >
                  Control Plane
                </Button>
                {data.agents.map((a) => (
                  <Button
                    key={a.id}
                    size="sm"
                    variant={selectedAgent === a.id ? "primary" : "ghost"}
                    onClick={() => setSearchParams({ agent: a.id })}
                  >
                    <span className="mono">{a.id}</span>
                  </Button>
                ))}
              </div>
            )}

            <div className="monitor-agents-grid">
              {showControlPlane && (
                <section className="card stack-4">
                  <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: "12px" }}>
                    <div className="stack-0">
                      <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                        <strong>Control Plane (Máy chủ điều phối)</strong>
                        <Badge tone="success" dot>
                          Đang chạy
                        </Badge>
                      </div>
                      <div className="muted small">
                        {data.control_plane.metrics.hostname} · Uptime {formatUptime(data.control_plane.metrics.uptime_s)}
                      </div>
                    </div>
                    <Badge tone="info" icon={Activity}>
                      API Host
                    </Badge>
                  </div>
                  <AlertsList alerts={data.control_plane.alerts} />
                  <MetricBars m={data.control_plane.metrics} />
                  <Sparkline history={data.control_plane.history} />
                  <div className="muted small" title={formatFull(data.sampled_at)}>
                    Lấy mẫu lúc: {formatDateTime(data.sampled_at)}
                  </div>
                </section>
              )}

              {filteredAgents.map((a) => (
                <AgentCard key={a.id} a={a} />
              ))}
            </div>

            <section className="table-card" aria-label="Tài nguyên theo profile đang chạy">
              <div className="ptoolbar">
                <div className="ptoolbar__row">
                  <strong className="card__title" style={{ margin: 0 }}>
                    Profile trình duyệt đang chạy ({formatNumber(data.runtimes.length)})
                  </strong>
                  <span className="muted small">Mức RAM và CPU của từng trình duyệt đang mở trên các máy</span>
                </div>
              </div>
              {data.runtimes.length === 0 ? (
                <EmptyState icon={AlertTriangle} title="Chưa có profile nào đang mở" compact>
                  Khi mở một profile trên Local Agent, mức tiêu thụ RAM và CPU của trình duyệt đó sẽ hiển thị tại đây.
                </EmptyState>
              ) : (
                <div className="ptable-wrap">
                  <table className="ptable" aria-label="Profile đang chạy">
                    <thead>
                      <tr>
                        <th scope="col">Profile</th>
                        <th scope="col">Engine</th>
                        <th scope="col">Máy chạy</th>
                        <th scope="col">Người mở</th>
                        <th scope="col" className="num">
                          Tiến trình
                        </th>
                        <th scope="col" className="num">
                          RAM
                        </th>
                        <th scope="col" className="num">
                          CPU %
                        </th>
                        <th scope="col">Bắt đầu</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.runtimes.map((rt) => (
                        <tr key={rt.runtime_id} className="prow">
                          <td>
                            <Link to={`/profiles/${rt.profile_id}`} className="strong">
                              {rt.profile_name}
                            </Link>
                          </td>
                          <td>
                            <Badge tone="neutral">{ENGINE_SHORT[rt.engine] ?? rt.engine}</Badge>
                          </td>
                          <td className="mono">{rt.worker_id}</td>
                          <td>{rt.holder_name ?? <span className="muted">—</span>}</td>
                          <td className="num">{rt.pid_count !== null ? formatNumber(rt.pid_count) : "—"}</td>
                          <td className="num mono">{formatBytesGiB(rt.rss_bytes)}</td>
                          <td className="num mono">{rt.cpu_percent !== null ? `${rt.cpu_percent.toFixed(1)}%` : "—"}</td>
                          <td title={formatFull(rt.started_at)}>{formatRelative(rt.started_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        ) : null}
      </div>
    </>
  );
}
