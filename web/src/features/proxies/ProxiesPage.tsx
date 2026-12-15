import * as RPopover from "@radix-ui/react-popover";
import { useQueryClient } from "@tanstack/react-query";
import {
  CircleAlert,
  CircleCheck,
  ClipboardList,
  Copy as CopyIcon,
  FilterX,
  KeyRound,
  ListPlus,
  LoaderCircle,
  Lock,
  MoreHorizontal,
  Network,
  Plus,
  Radar,
  Search,
  SearchX,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage, isApiError, isAuthLoss } from "../../api/client";
import { keys, useAssignProxies, useCheckProxies, useCheckProxy, useCreateProxy, useDeleteProxy, useProfiles, useProxies, useSetProfileProxy } from "../../api/hooks";
import type {
  ExitPolicy,
  ProfileListResponse,
  Proxy,
  ProxyCheckManyResult,
  ProxyCreateRequest,
  ProxyKind,
  ProxyProtocol,
  ProxyRotation,
} from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge, FixtureBadge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Flag } from "../../components/Flag";
import { DropdownMenu } from "../../components/Menu";
import { Pagination } from "../../components/Pagination";
import { Segmented } from "../../components/Segmented";
import { Select } from "../../components/Select";
import { Sheet } from "../../components/Sheet";
import { ApiErrorAlert, EmptyState, ErrorState, InlineAlert, LoadingNote, Skeleton } from "../../components/States";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatNumber, formatRelative } from "../../lib/format";
import { COUNTRIES, countryName, ISO2 } from "../../lib/geo";
import { useDebounced } from "../../lib/hooks";
import { EXIT_POLICY_HINT, EXIT_POLICY_LABEL } from "../../lib/labels";
import { isPageSize, readPref, writePref, type PageSize } from "../../lib/prefs";
import { applyDefaultProtocol, parseProxyLine, PROTOCOL_LABEL, type ProxyParse } from "../../lib/proxyText";
import { padCounter } from "../../lib/text";
import { PageHeader } from "../shell/AppShell";

const EXIT_POLICIES: ExitPolicy[] = ["static_ip", "country", "sticky_unpinned"];
const PROTOCOLS: ProxyProtocol[] = ["http", "https", "socks5"];
const KINDS: { value: ProxyKind; label: string }[] = [
  { value: "unknown", label: "Chưa rõ" },
  { value: "datacenter", label: "Datacenter" },
  { value: "isp", label: "ISP" },
  { value: "residential", label: "Dân cư" },
  { value: "mobile", label: "Mobile / 5G" },
];
const ROTATIONS: { value: ProxyRotation; label: string }[] = [
  { value: "static", label: "IP tĩnh" },
  { value: "sticky", label: "Sticky (giữ phiên)" },
  { value: "rotating", label: "Xoay mỗi kết nối" },
];
const KIND_LABEL: Record<ProxyKind, string> = Object.fromEntries(KINDS.map((k) => [k.value, k.label])) as Record<ProxyKind, string>;
const MAX_LINES = 200;
const MASK_SUPPORTED = typeof CSS !== "undefined" && CSS.supports?.("-webkit-text-security", "disc");

function CountryDatalist({ id }: { id: string }) {
  return (
    <datalist id={id}>
      {COUNTRIES.map((c) => (
        <option key={c.code} value={c.code}>
          {c.name}
        </option>
      ))}
    </datalist>
  );
}

// --- single -----------------------------------------------------------------------------

type SingleMode = "text" | "fields";

interface SingleForm {
  mode: SingleMode;
  text: string;
  protocol: ProxyProtocol;
  host: string;
  port: string;
  username: string;
  password: string;
  label: string;
  country: string;
  exitPolicy: ExitPolicy;
  note: string;
}

const EMPTY_SINGLE: SingleForm = {
  mode: "text",
  text: "",
  protocol: "http",
  host: "",
  port: "",
  username: "",
  password: "",
  label: "",
  country: "",
  exitPolicy: "static_ip",
  note: "",
};

type SingleErrors = Partial<Record<"text" | "host" | "port" | "country", string>>;

const CODE_FIELD: Record<string, keyof SingleErrors> = {
  proxy_empty: "text",
  proxy_format: "text",
  proxy_protocol: "text",
  proxy_duplicate: "text",
  proxy_host: "host",
  proxy_port: "port",
};

function SingleProxyForm({
  onDone,
  onMultiLinePaste,
  formId,
}: {
  onDone: () => void;
  onMultiLinePaste?: (raw: string) => void;
  formId: string;
}) {
  const create = useCreateProxy();
  const toast = useToast();
  const [f, setF] = useState<SingleForm>(EMPTY_SINGLE);
  const [errors, setErrors] = useState<SingleErrors>({});
  const bodyRef = useRef<HTMLFormElement>(null);
  const set = <K extends keyof SingleForm>(k: K, v: SingleForm[K]) => {
    setF((prev) => ({ ...prev, [k]: v }));
    if (k in errors) setErrors((prev) => ({ ...prev, [k]: undefined }));
  };
  const parsed = f.text.trim() ? parseProxyLine(f.text, f.protocol) : null;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (create.isPending) return;
    const errs: SingleErrors = {};
    const body: ProxyCreateRequest = {
      exit_policy: f.exitPolicy,
      label: f.label.trim() || undefined,
      expected_country: f.country || undefined,
      note: f.note.trim() || undefined,
    };
    if (f.mode === "text") {
      if (!f.text.trim()) errs.text = "Dán một dòng proxy.";
      else if (parsed && !parsed.ok) errs.text = parsed.error;
      body.text = applyDefaultProtocol(f.text, f.protocol);
    } else {
      const port = Number(f.port);
      if (!f.host.trim()) errs.host = "Nhập host hoặc IP.";
      if (!Number.isInteger(port) || port < 1 || port > 65535) errs.port = "Port từ 1 đến 65535.";
      body.protocol = f.protocol;
      body.host = f.host.trim();
      body.port = port;
      body.username = f.username.trim() || undefined;
      body.password = f.password || undefined;
    }
    if (f.country && !ISO2.test(f.country)) errs.country = "Mã quốc gia 2 chữ cái, ví dụ VN, US.";
    setErrors(errs);
    if (Object.keys(errs).length) {
      window.setTimeout(() => bodyRef.current?.querySelector<HTMLElement>("[aria-invalid=true]")?.focus(), 20);
      return;
    }
    create.mutate(body, {
      onSuccess: (p) => {
        toast.notify({
          tone: "success",
          title: "Đã thêm proxy",
          description: `${p.label} — ${p.host}:${p.port}${p.has_password ? " (có mật khẩu, đã mã hóa)" : ""}`,
        });
        setF(EMPTY_SINGLE);
        onDone();
      },
      onError: (err) => {
        if (isApiError(err) && CODE_FIELD[err.code]) setErrors({ [CODE_FIELD[err.code] as keyof SingleErrors]: err.message });
      },
    });
  };

  const apiField = isApiError(create.error) ? CODE_FIELD[create.error.code] : undefined;
  // In "fields" mode the paste box is hidden: show line-level errors as an alert instead.
  const apiFieldError = Boolean(apiField) && !(f.mode === "fields" && apiField === "text");

  return (
    <form id={formId} className="stack-4" ref={bodyRef} onSubmit={submit} noValidate>
      <Segmented<SingleMode>
        ariaLabel="Cách nhập proxy"
        size="sm"
        value={f.mode}
        onValueChange={(v) => set("mode", v)}
        options={[
          { value: "text", label: "Dán một dòng" },
          { value: "fields", label: "Nhập từng trường" },
        ]}
      />
      {f.mode === "text" ? (
        <div className="stack-2">
          <Field label="Giao thức" hint="Áp dụng khi dán host:port:user:pass không có tiền tố.">
            {() => (
              <Segmented<ProxyProtocol>
                ariaLabel="Giao thức proxy"
                size="sm"
                value={parsed?.ok ? parsed.protocol : f.protocol}
                onValueChange={(v) => set("protocol", v)}
                options={PROTOCOLS.map((x) => ({ value: x, label: PROTOCOL_LABEL[x] }))}
              />
            )}
          </Field>
          <Field
            label="Proxy"
            required
            error={errors.text}
            hint={
              <>
                Chọn HTTP / HTTPS / SOCKS5 rồi dán <code>host:port:user:pass</code> hoặc <code>socks5://user:pass@host:port</code>.
              </>
            }
          >
            {(p) => (
              <input
                {...p}
                className="input mono"
                type="password"
                value={f.text}
                maxLength={600}
                onChange={(e) => set("text", e.target.value)}
                onPaste={(e) => {
                  const pasted = e.clipboardData?.getData("text") ?? "";
                  const nonEmpty = pasted.split(/\r?\n/).filter((l) => l.trim());
                  if (nonEmpty.length >= 2 && onMultiLinePaste) {
                    e.preventDefault();
                    onMultiLinePaste(pasted);
                  }
                }}
                autoComplete="off"
                spellCheck={false}
                data-1p-ignore
                data-lpignore="true"
              />
            )}
          </Field>
          {parsed?.ok && (
            <p className="paste-preview" aria-live="polite">
              <span className="proto-tag">{PROTOCOL_LABEL[parsed.protocol]}</span>
              <span className="mono">
                {parsed.host}:{parsed.port}
              </span>
              {parsed.username && (
                <>
                  · user <span className="mono">{parsed.username}</span>
                </>
              )}
              · {parsed.hasPassword ? "mật khẩu •••• (sẽ mã hóa)" : "không mật khẩu"}
            </p>
          )}
        </div>
      ) : (
        <div className="stack-4">
          <div className="grid-proxy">
            <Field label="Giao thức">
              {(p) => (
                <Select id={p.id} value={f.protocol} onValueChange={(v) => set("protocol", v)} options={PROTOCOLS.map((x) => ({ value: x, label: PROTOCOL_LABEL[x] }))} />
              )}
            </Field>
            <Field label="Host" required error={errors.host}>
              {(p) => <input {...p} className="input mono" value={f.host} maxLength={253} onChange={(e) => set("host", e.target.value)} autoComplete="off" spellCheck={false} />}
            </Field>
            <Field label="Port" required error={errors.port}>
              {(p) => (
                <input {...p} className="input mono" inputMode="numeric" value={f.port} onChange={(e) => set("port", e.target.value.replace(/\D/g, "").slice(0, 5))} autoComplete="off" />
              )}
            </Field>
          </div>
          <div className="grid-2">
            <Field label="Username" optional>
              {(p) => <input {...p} className="input mono" value={f.username} maxLength={200} onChange={(e) => set("username", e.target.value)} autoComplete="off" spellCheck={false} />}
            </Field>
            <Field label="Mật khẩu" optional hint="Chỉ ghi, không đọc lại được.">
              {(p) => (
                <input
                  {...p}
                  className="input"
                  type="password"
                  value={f.password}
                  maxLength={300}
                  onChange={(e) => set("password", e.target.value)}
                  autoComplete="new-password"
                  data-1p-ignore
                  data-lpignore="true"
                />
              )}
            </Field>
          </div>
        </div>
      )}
      <div className="grid-3">
        <Field label="Nhãn" optional hint="Trống = host:port.">
          {(p) => <input {...p} className="input" value={f.label} maxLength={120} onChange={(e) => set("label", e.target.value)} autoComplete="off" />}
        </Field>
        <Field label="Quốc gia mong đợi" optional error={errors.country} hint="Mã 2 chữ (VN, US…).">
          {(p) => (
            <>
              <input
                {...p}
                className="input mono"
                list="proxy-country-single"
                value={f.country}
                maxLength={2}
                onChange={(e) => set("country", e.target.value.toUpperCase().replace(/[^A-Z]/g, ""))}
                autoComplete="off"
              />
              <CountryDatalist id="proxy-country-single" />
            </>
          )}
        </Field>
        <Field label="Chính sách IP" hint={EXIT_POLICY_HINT[f.exitPolicy]}>
          {(p) => (
            <Select
              id={p.id}
              ariaDescribedBy={p["aria-describedby"]}
              value={f.exitPolicy}
              onValueChange={(v) => set("exitPolicy", v as ExitPolicy)}
              options={EXIT_POLICIES.map((x) => ({ value: x, label: EXIT_POLICY_LABEL[x] }))}
            />
          )}
        </Field>
      </div>
      <Field label="Ghi chú" optional>
        {(p) => <textarea {...p} className="textarea" rows={2} maxLength={2000} value={f.note} onChange={(e) => set("note", e.target.value)} />}
      </Field>
      {create.isError && !apiFieldError && <ApiErrorAlert error={create.error} title="Chưa thêm được proxy" />}
      <button type="submit" hidden aria-hidden tabIndex={-1} />
      {create.isPending && <span className="sr-only" role="status">Đang thêm proxy…</span>}
    </form>
  );
}

// --- bulk ---------------------------------------------------------------------------------

type LineStatus = "pending" | "creating" | "ok" | "duplicate" | "error" | "skipped";

interface BulkLine {
  n: number;
  parse: ProxyParse;
  dupOf: number | null;
  status: LineStatus;
  proxyId?: string;
  checkOk?: boolean;
  checkText?: string;
  message?: string;
  label?: string;
}

function buildLines(text: string, defaultProtocol: ProxyProtocol = "http"): BulkLine[] {
  const raw = text.split(/\r?\n/);
  const out: BulkLine[] = [];
  const seen = new Map<string, number>();
  raw.forEach((line, i) => {
    if (!line.trim()) return;
    const parse = parseProxyLine(line, defaultProtocol);
    let dupOf: number | null = null;
    if (parse.ok) {
      const prev = seen.get(parse.key);
      if (prev !== undefined) dupOf = prev;
      else seen.set(parse.key, i + 1);
    }
    out.push({ n: i + 1, parse, dupOf, status: "pending" });
  });
  return out;
}

function StatusCell({ l }: { l: BulkLine }) {
  if (!l.parse.ok) return <span className="line-status line-status--error">{l.parse.error}</span>;
  if (l.dupOf !== null) return <span className="line-status line-status--warning">Trùng dòng {l.dupOf} — bỏ qua</span>;
  switch (l.status) {
    case "creating":
      return (
        <span className="line-status">
          <LoaderCircle className="spin inline-icon" aria-hidden /> Đang thêm…
        </span>
      );
    case "ok":
      return (
        <span className="line-status line-status--success">
          <CircleCheck className="inline-icon" aria-hidden /> Đã thêm{l.label ? ` · ${l.label}` : ""}
          {l.checkText && (
            <span className={l.checkOk ? "text-success" : "text-danger"}> · {l.checkText}</span>
          )}
        </span>
      );
    case "duplicate":
      return <span className="line-status line-status--warning">{l.message ?? "Đã có trong hệ thống"}</span>;
    case "error":
      return (
        <span className="line-status line-status--error">
          <CircleAlert className="inline-icon" aria-hidden /> {l.message}
        </span>
      );
    case "skipped":
      return <span className="line-status">Chưa chạy</span>;
    default:
      return <span className="line-status line-status--ready">Sẵn sàng</span>;
  }
}

function BulkProxyForm({
  formId,
  initialText,
  onRunning,
}: {
  formId: string;
  initialText?: string;
  onRunning: (s: { running: boolean; done: boolean; valid: number }) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [defaultProtocol, setDefaultProtocol] = useState<ProxyProtocol>("http");
  const [text, setText] = useState(initialText ?? "");
  const debounced = useDebounced(text, 200);
  const [prefix, setPrefix] = useState("");
  const [country, setCountry] = useState("");
  const [policy, setPolicy] = useState<ExitPolicy>("static_ip");
  const [provider, setProvider] = useState("");
  const [kind, setKind] = useState<ProxyKind>("unknown");
  const [rotation, setRotation] = useState<ProxyRotation>("static");
  const [autoCheck, setAutoCheck] = useState(true);
  const [checkingLive, setCheckingLive] = useState(false);
  const [lines, setLines] = useState<BulkLine[] | null>(null);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState(0);
  const [countryError, setCountryError] = useState<string | null>(null);

  useEffect(() => {
    if (initialText && !lines && !text) setText(initialText);
  }, [initialText, lines, text]);

  const preview = useMemo(() => (lines ? lines : buildLines(debounced, defaultProtocol)), [lines, debounced, defaultProtocol]);
  const tooMany = preview.length > MAX_LINES;
  const valid = preview.filter((l) => l.parse.ok && l.dupOf === null);
  const invalid = preview.filter((l) => !l.parse.ok).length;
  const dups = preview.filter((l) => l.dupOf !== null).length;
  const finished = lines !== null && !running;

  useEffect(() => onRunning({ running, done: finished, valid: valid.length }), [running, finished, valid.length, onRunning]);

  const run = async (e: FormEvent) => {
    e.preventDefault();
    if (running || finished) return;
    if (country && !ISO2.test(country)) {
      setCountryError("Mã quốc gia 2 chữ cái, ví dụ VN, US.");
      return;
    }
    if (!valid.length || tooMany) return;
    // Freeze the parsed lines and drop the raw text (it may hold passwords).
    const rawLines = text.split(/\r?\n/);
    const work = buildLines(text, defaultProtocol);
    setLines(work);
    setText("");
    setRunning(true);
    setProgress(0);
    let index = 0;
    let stopped = false;
    let okCount = 0;
    let dupCount = 0;
    let errCount = 0;
    const createdIds: string[] = [];
    for (const l of work) {
      if (!l.parse.ok || l.dupOf !== null) continue;
      if (stopped) {
        l.status = "skipped";
        continue;
      }
      index += 1;
      const label = prefix.trim() ? `${prefix.trim()}${padCounter(index)}` : undefined;
      l.status = "creating";
      setLines([...work]);
      try {
        const p = await api.post<Proxy>("/proxies", {
          text: applyDefaultProtocol(rawLines[l.n - 1] ?? "", defaultProtocol),
          label,
          expected_country: country || undefined,
          exit_policy: policy,
          provider: provider.trim() || undefined,
          kind: kind === "unknown" ? undefined : kind,
          rotation,
        } satisfies ProxyCreateRequest);
        l.status = "ok";
        l.label = p.label;
        l.proxyId = p.id;
        createdIds.push(p.id);
        okCount += 1;
      } catch (err) {
        if (isApiError(err) && err.code === "proxy_duplicate") {
          l.status = "duplicate";
          dupCount += 1;
        } else {
          l.status = "error";
          errCount += 1;
          if (isAuthLoss(err)) stopped = true;
        }
        l.message = errorMessage(err);
      }
      setProgress(index);
      setLines([...work]);
    }
    rawLines.length = 0;

    let liveOk = 0;
    let liveErr = 0;
    if (autoCheck && createdIds.length > 0 && !stopped) {
      setCheckingLive(true);
      for (let i = 0; i < createdIds.length; i += 50) {
        const batch = createdIds.slice(i, i + 50);
        try {
          const res = await api.post<ProxyCheckManyResult>("/proxies/check", { ids: batch });
          for (const item of res.items) {
            const line = work.find((w) => w.proxyId === item.id);
            if (!line) continue;
            line.checkOk = item.ok;
            if (item.ok) {
              liveOk += 1;
              line.checkText = item.message || "Sống";
            } else {
              liveErr += 1;
              line.checkText = item.error || "Lỗi kết nối";
            }
          }
          setLines([...work]);
        } catch {
          // Best-effort check; proxy creation itself already succeeded.
        }
      }
      setCheckingLive(false);
    }

    setRunning(false);
    void qc.invalidateQueries({ queryKey: keys.proxiesAll });
    const descParts = [
      dupCount ? `${dupCount} đã có` : "",
      errCount ? `${errCount} lỗi thêm` : "",
      autoCheck && createdIds.length > 0 ? `${liveOk} sống · ${liveErr} lỗi` : "",
    ].filter(Boolean);
    toast.notify({
      tone: errCount || liveErr ? "warning" : "success",
      title: `Đã thêm ${formatNumber(okCount)}/${formatNumber(valid.length)} proxy`,
      description: descParts.join(" · ") || undefined,
    });
  };

  const reset = () => {
    setLines(null);
    setText("");
    setProgress(0);
  };

  const total = valid.length;
  const pct = total ? Math.round((progress / total) * 100) : 0;

  return (
    <form id={formId} className="stack-4" onSubmit={(e) => void run(e)} noValidate>
      {!lines ? (
        <div className="stack-3">
          <Field label="Giao thức mặc định" hint="Áp cho các dòng host:port:user:pass không ghi rõ socks5:// hay http://.">
            {() => (
              <Segmented<ProxyProtocol>
                ariaLabel="Giao thức mặc định"
                size="sm"
                value={defaultProtocol}
                onValueChange={setDefaultProtocol}
                options={PROTOCOLS.map((x) => ({ value: x, label: PROTOCOL_LABEL[x] }))}
              />
            )}
          </Field>
          <Field
            label="Danh sách proxy"
            required
            hint={
              <>
                Mỗi dòng một proxy, tối đa {MAX_LINES} dòng: <code>host:port:user:pass</code> hoặc <code>socks5://user:pass@host:port</code>.
                {MASK_SUPPORTED ? " Nội dung được che vì có thể chứa mật khẩu." : " Trình duyệt này không che được nội dung dán; tránh chia sẻ màn hình."}
              </>
            }
          >
            {(p) => (
              <textarea
                {...p}
                className={cx("textarea mono textarea--bulk", MASK_SUPPORTED && "textarea--masked")}
                rows={8}
                value={text}
                onChange={(e) => setText(e.target.value)}
                spellCheck={false}
                autoComplete="off"
                data-1p-ignore
                data-lpignore="true"
                placeholder={"socks5://user:pass@203.0.113.10:1080\n198.51.100.7:8080:user:pass"}
              />
            )}
          </Field>
        </div>
      ) : (
        <InlineAlert tone={running ? "info" : "success"} live={false} title={checkingLive ? "Đang kiểm tra sống/chết & quốc gia…" : running ? "Đang thêm proxy…" : "Đã chạy xong"}>
          {checkingLive
            ? "Đang đo IP thoát và quốc gia cho các proxy vừa thêm…"
            : running
              ? `Đang thêm từng dòng (${formatNumber(progress)}/${formatNumber(total)}). Có thể đóng bảng này; việc thêm vẫn tiếp tục.`
              : "Nội dung đã dán (kể cả mật khẩu) đã được xóa khỏi trang. Kết quả từng dòng ở bên dưới."}
        </InlineAlert>
      )}

      <div className="grid-3">
        <Field label="Tiền tố nhãn" optional hint="Ví dụ “SG-” → SG-001, SG-002…">
          {(p) => <input {...p} className="input" value={prefix} maxLength={60} disabled={Boolean(lines)} onChange={(e) => setPrefix(e.target.value)} />}
        </Field>
        <Field label="Quốc gia mong đợi" optional error={countryError} hint="Áp cho mọi dòng.">
          {(p) => (
            <>
              <input
                {...p}
                className="input mono"
                list="proxy-country-bulk"
                value={country}
                maxLength={2}
                disabled={Boolean(lines)}
                onChange={(e) => {
                  setCountry(e.target.value.toUpperCase().replace(/[^A-Z]/g, ""));
                  setCountryError(null);
                }}
              />
              <CountryDatalist id="proxy-country-bulk" />
            </>
          )}
        </Field>
        <Field label="Chính sách IP" hint={EXIT_POLICY_HINT[policy]}>
          {(p) => (
            <Select
              id={p.id}
              value={policy}
              disabled={Boolean(lines)}
              onValueChange={(v) => setPolicy(v as ExitPolicy)}
              options={EXIT_POLICIES.map((x) => ({ value: x, label: EXIT_POLICY_LABEL[x] }))}
            />
          )}
        </Field>
      </div>

      <div className="grid-3">
        <Field label="Nhà cung cấp" optional hint="9proxy, IPRoyal, tự mua…">
          {(p) => (
            <input
              {...p}
              className="input"
              value={provider}
              maxLength={80}
              disabled={Boolean(lines)}
              onChange={(e) => setProvider(e.target.value)}
              placeholder="9proxy"
            />
          )}
        </Field>
        <Field label="Loại proxy" hint="Dân cư và mobile/5G đắt hơn nhưng ít bị chặn hơn.">
          {(p) => (
            <Select
              id={p.id}
              value={kind}
              disabled={Boolean(lines)}
              onValueChange={(v) => setKind(v as ProxyKind)}
              options={KINDS}
            />
          )}
        </Field>
        <Field label="Kiểu xoay" hint="Sticky: giữ một IP cho cả phiên đăng nhập. Xoay mỗi kết nối sẽ đổi IP liên tục.">
          {(p) => (
            <Select
              id={p.id}
              value={rotation}
              disabled={Boolean(lines)}
              onValueChange={(v) => setRotation(v as ProxyRotation)}
              options={ROTATIONS}
            />
          )}
        </Field>
      </div>

      {!lines && (
        <label className="check">
          <input type="checkbox" checked={autoCheck} onChange={(e) => setAutoCheck(e.target.checked)} />
          <span>Tự động kiểm tra sống/chết &amp; lấy quốc gia ngay sau khi thêm</span>
        </label>
      )}

      {preview.length > 0 && (
        <div className="stack-2">
          <div className="bulk-summary" aria-live="polite">
            <span>
              <strong className="num">{formatNumber(valid.length)}</strong> hợp lệ
            </span>
            {invalid > 0 && (
              <span className="text-danger">
                <strong className="num">{formatNumber(invalid)}</strong> lỗi định dạng
              </span>
            )}
            {dups > 0 && (
              <span className="text-warning">
                <strong className="num">{formatNumber(dups)}</strong> trùng trong danh sách
              </span>
            )}
            {country && <span className="inline-gap">
              <Flag code={country} /> {countryName(country)}
            </span>}
            {tooMany && <span className="text-danger">Quá {MAX_LINES} dòng — bớt dòng rồi thử lại.</span>}
          </div>
          {lines && (
            <div className="progress" role="status">
              <div className="progress__bar">
                <span className="progress__fill" style={{ width: `${pct}%` }} />
              </div>
              <span className="progress__text num">
                {formatNumber(progress)}/{formatNumber(total)}
              </span>
            </div>
          )}
          <div className="table-scroll table-scroll--preview">
            <table className="table table--compact">
              <thead>
                <tr>
                  <th scope="col" className="col-n">
                    Dòng
                  </th>
                  <th scope="col">Giao thức</th>
                  <th scope="col">Host:port</th>
                  <th scope="col">Username</th>
                  <th scope="col">Mật khẩu</th>
                  <th scope="col">Kết quả</th>
                </tr>
              </thead>
              <tbody>
                {preview.slice(0, MAX_LINES + 20).map((l) => (
                  <tr key={l.n} className={cx(!l.parse.ok && "is-error", l.dupOf !== null && "is-dup")}>
                    <td className="col-n num">{l.n}</td>
                    <td>{l.parse.ok ? <span className="proto-tag">{PROTOCOL_LABEL[l.parse.protocol]}</span> : "—"}</td>
                    <td className="mono">{l.parse.ok ? `${l.parse.host}:${l.parse.port}` : "—"}</td>
                    <td className="mono">{l.parse.ok ? (l.parse.username ?? "—") : "—"}</td>
                    <td>{l.parse.ok ? (l.parse.hasPassword ? "••••" : "—") : "—"}</td>
                    <td>
                      <StatusCell l={l} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {finished && (
        <Button className="self-start" icon={ListPlus} onClick={reset}>
          Dán danh sách khác
        </Button>
      )}
      <button type="submit" hidden aria-hidden tabIndex={-1} />
    </form>
  );
}

type AddMode = "single" | "bulk";

function AddProxySheet({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const [mode, setMode] = useState<AddMode>("single");
  const [bulkInitialText, setBulkInitialText] = useState("");
  const [bulkState, setBulkState] = useState({ running: false, done: false, valid: 0 });
  const [key, setKey] = useState(0);
  const close = (o: boolean) => {
    onOpenChange(o);
    if (!o)
      window.setTimeout(() => {
        // Unmount the forms: typed passwords and pasted lines are dropped.
        if (!bulkState.running) {
          setBulkInitialText("");
          setKey((k) => k + 1);
        }
      }, 200);
  };
  return (
    <Sheet
      open={open}
      onOpenChange={close}
      title="Thêm proxy"
      description="Mật khẩu proxy được mã hóa khi lưu và không bao giờ hiển thị lại."
      width="min(760px, 92vw)"
      onInteractOutside={(e) => e.preventDefault()}
      footer={
        <>
          <Button variant="ghost" onClick={() => close(false)}>
            {mode === "bulk" && bulkState.done ? "Đóng" : "Hủy"}
          </Button>
          <span className="footer-spacer" />
          {mode === "single" ? (
            <Button type="submit" form="proxy-single-form" variant="primary" icon={Plus}>
              Thêm proxy
            </Button>
          ) : (
            !bulkState.done && (
              <Button type="submit" form="proxy-bulk-form" variant="primary" icon={ListPlus} loading={bulkState.running} disabled={bulkState.valid === 0}>
                Thêm {bulkState.valid ? formatNumber(bulkState.valid) : ""} proxy
              </Button>
            )
          )}
        </>
      }
    >
      <div className="stack-4" key={key}>
        <Segmented<AddMode>
          ariaLabel="Thêm một hay nhiều proxy"
          value={mode}
          onValueChange={setMode}
          options={[
            { value: "single", label: "Một proxy", icon: Plus },
            { value: "bulk", label: "Dán nhiều (tối đa 200)", icon: ClipboardList },
          ]}
        />
        <div hidden={mode !== "single"}>
          <SingleProxyForm
            formId="proxy-single-form"
            onDone={() => close(false)}
            onMultiLinePaste={(raw) => {
              setBulkInitialText(raw);
              setMode("bulk");
            }}
          />
        </div>
        <div hidden={mode !== "bulk"}>
          <BulkProxyForm formId="proxy-bulk-form" initialText={bulkInitialText} onRunning={setBulkState} />
        </div>
      </div>
    </Sheet>
  );
}

function AssignProxyRowPopover({ proxy }: { proxy: Proxy }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const profilesQ = useProfiles({ q: q.trim() || undefined, page_size: 50 }, open);
  const setProxy = useSetProfileProxy();
  const toast = useToast();

  const candidates = (profilesQ.data?.items ?? []).filter(
    (prof) => !prof.deleted_at && prof.state !== "starting" && prof.state !== "running" && prof.state !== "closing",
  );

  const pick = async (profileId: string, profileName: string) => {
    try {
      await setProxy.mutateAsync({ profileId, proxyId: proxy.id });
      toast.notify({ tone: "success", title: `Đã gán proxy cho ${profileName}` });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không gán được proxy", description: errorMessage(err) });
    }
  };

  return (
    <RPopover.Root
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        if (v) setQ("");
      }}
    >
      <RPopover.Trigger asChild>
        <button
          type="button"
          className="inline-trigger inline-trigger--badge"
          title="Bấm để gán nhanh cho một profile"
          aria-label={`Gán proxy ${proxy.label} cho profile`}
        >
          <Badge tone="neutral" className="badge--compact">
            Chưa gán +
          </Badge>
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover inline-popover inline-popover--wide" align="start" sideOffset={6} collisionPadding={8}>
          <div className="inline-popover__head">Gán proxy cho profile</div>
          <div className="inline-popover__search">
            <Search size={13} aria-hidden />
            <input
              type="search"
              className="input input--sm"
              placeholder="Tìm tên profile…"
              value={q}
              autoFocus
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <div className="inline-popover__list">
            {profilesQ.isPending ? (
              <p className="muted small inline-popover__empty">Đang tải profile…</p>
            ) : candidates.length === 0 ? (
              <p className="muted small inline-popover__empty">Không có profile đang đóng phù hợp.</p>
            ) : (
              candidates.map((prof) => (
                <button
                  key={prof.id}
                  type="button"
                  className="inline-popover__item"
                  disabled={setProxy.isPending}
                  onClick={() => void pick(prof.id, prof.name)}
                >
                  <span className="inline-gap">
                    <Avatar name={prof.name} size="xs" />
                    <span>{prof.name}</span>
                  </span>
                  <span className="muted small">{prof.proxy ? "Đang có proxy" : "Chưa có proxy"}</span>
                </button>
              ))
            )}
          </div>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}

// --- list -----------------------------------------------------------------------------------

function ProxyRow({ p, onDelete }: { p: Proxy; onDelete: (p: Proxy) => void }) {
  const toast = useToast();
  const check = useCheckProxy();
  const runCheck = async () => {
    try {
      const r = await check.mutateAsync(p.id);
      toast.notify({
        tone: r.check.ok ? "success" : "danger",
        title: r.check.ok ? "Proxy sống" : "Proxy lỗi",
        description: r.message,
      });
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không kiểm được proxy", description: errorMessage(err) });
    }
  };
  const dead = p.warnings.some((w) => w.code === "proxy_dead" || w.code === "proxy_check_failed" || w.code === "proxy_expired");
  return (
    <tr>
      <td className="col-proxyname">
        <div className="pcell">
          <span className="flag-box" title={p.expected_country ? countryName(p.expected_country) : "Chưa đặt quốc gia"}>
            <Flag code={p.expected_country} />
          </span>
          <div className="pcell__text">
            <div className="pcell__line1">
              <span className="pcell__name" title={p.label}>
                {p.label}
              </span>
              {p.fixture && <FixtureBadge />}
            </div>
            <div className="cell-sub">
              <span className="mono">
                {p.host}:{p.port}
              </span>
            </div>
          </div>
        </div>
      </td>
      <td>
        <div className="cell-2">
          <span className="inline-gap">
            <span className="proto-tag">{PROTOCOL_LABEL[p.protocol]}</span>
            <span className="mono small">{p.last_check?.country ?? p.expected_country ?? "—"}</span>
          </span>
          <span className="cell-sub">
            {KIND_LABEL[p.kind]}
            {p.rotation !== "static" ? " · xoay" : ""}
            {p.provider ? ` · ${p.provider}` : ""}
          </span>
        </div>
      </td>
      <td>
        <div className="cell-2">
          {p.username ? <span className="mono">{p.username}</span> : <span className="cell-empty">Không username</span>}
          <span className="cell-sub">
            {p.has_password ? (
              <span className="inline-gap">
                <Lock className="inline-icon" aria-hidden /> Có mật khẩu
              </span>
            ) : (
              "Không mật khẩu"
            )}
          </span>
        </div>
      </td>
      <td>
        <span title={EXIT_POLICY_HINT[p.exit_policy]}>{EXIT_POLICY_LABEL[p.exit_policy]}</span>
      </td>
      <td>
        {p.assigned_profile ? (
          <Link to={`/profiles/${p.assigned_profile.id}`} className="person person--link">
            <Avatar name={p.assigned_profile.name} size="xs" />
            <span className="person__name">{p.assigned_profile.name}</span>
          </Link>
        ) : (
          <AssignProxyRowPopover proxy={p} />
        )}
      </td>
      <td>
        <div className="cell-2">
          {p.last_check ? (
            <span className={p.last_check.ok ? "text-success" : "text-danger"} title={p.last_check.checked_at}>
              {p.last_check.ok ? "OK" : `Lỗi ${p.last_check.error_code ?? ""}`} · {formatRelative(p.last_check.checked_at)}
            </span>
          ) : (
            <span className="cell-empty">Chưa kiểm</span>
          )}
          {p.last_check?.exit_ip && (
            <span className="cell-sub mono small">
              {p.last_check.exit_ip}
              {p.last_check.latency_ms != null ? ` · ${p.last_check.latency_ms} ms` : ""}
            </span>
          )}
          {p.warnings.length > 0 && (
            <span className={dead ? "cell-sub text-danger" : "cell-sub"}>
              <CircleAlert className="inline-icon" aria-hidden /> {p.warnings[0]?.message}
              {p.warnings.length > 1 ? ` (+${p.warnings.length - 1})` : ""}
            </span>
          )}
        </div>
      </td>
      <td className="col-actions">
        <span className="row-actions">
          <Button
            size="sm"
            variant="ghost"
            icon={Radar}
            loading={check.isPending}
            onClick={() => void runCheck()}
            title="Kiểm IP thoát, quốc gia và độ trễ qua chính proxy này"
          >
            Kiểm tra
          </Button>
          <DropdownMenu
            label={`Thao tác cho ${p.label}`}
            entries={[
              {
                id: "copy",
                label: "Copy host:port",
                icon: CopyIcon,
                onSelect: () =>
                  navigator.clipboard
                    ?.writeText(`${p.host}:${p.port}`)
                    .then(() => toast.notify({ tone: "success", title: "Đã copy host:port" }))
                    .catch(() => toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard" })),
              },
              {
                id: "delete",
                label: "Xóa proxy",
                icon: Trash2,
                danger: true,
                separatorBefore: true,
                onSelect: () => onDelete(p),
              },
            ]}
            trigger={
              <button type="button" className="btn btn--ghost btn--sm btn--icon" aria-label={`Thao tác khác cho ${p.label}`}>
                <MoreHorizontal className="btn__icon" aria-hidden />
              </button>
            }
          />
        </span>
      </td>
    </tr>
  );
}

type AssignedFilter = "all" | "no" | "yes";
type HealthFilter = "all" | "ok" | "error" | "unchecked";

function isProxyError(p: Proxy): boolean {
  return (
    p.last_check?.ok === false ||
    p.warnings.some((w) => w.code === "proxy_dead" || w.code === "proxy_check_failed" || w.code === "proxy_expired")
  );
}

export function ProxiesPage() {
  const [sp, setSp] = useSearchParams();
  const [query, setQuery] = useState(() => sp.get("q") ?? "");
  const q = useDebounced(query.trim(), 300);
  const [assigned, setAssigned] = useState<AssignedFilter>("all");
  const [health, setHealth] = useState<HealthFilter>("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(() => readPref<PageSize>("proxies.pageSize", 50, isPageSize));
  const [adding, setAdding] = useState(() => sp.get("add") === "1");
  const [toDelete, setToDelete] = useState<Proxy | null>(null);
  const [assignOpen, setAssignOpen] = useState(false);
  const del = useDeleteProxy();
  const checkMany = useCheckProxies();
  const assign = useAssignProxies();
  const toast = useToast();

  // ?add=1 / ?q= come from the command palette.
  useEffect(() => {
    if (sp.get("add") === "1") setAdding(true);
    const pq = sp.get("q");
    if (pq !== null) setQuery(pq);
    if (sp.has("add") || sp.has("q")) setSp({}, { replace: true });
  }, [sp, setSp]);

  useEffect(() => setPage(1), [q, assigned, health, pageSize]);

  const list = useProxies({ q: q || undefined, assigned: assigned === "all" ? undefined : assigned === "yes", page, page_size: pageSize });
  const rawItems = list.data?.items ?? [];
  const items = useMemo(() => {
    if (health === "all") return rawItems;
    return rawItems.filter((p) => {
      if (health === "ok") return p.last_check?.ok === true;
      if (health === "error") return isProxyError(p);
      return !p.last_check;
    });
  }, [rawItems, health]);
  const okCount = rawItems.filter((p) => p.last_check?.ok === true).length;
  const errCount = rawItems.filter(isProxyError).length;
  const freeCount = rawItems.filter((p) => !p.assigned_profile).length;
  const filtered = Boolean(q) || assigned !== "all" || health !== "all";
  const clear = () => {
    setQuery("");
    setAssigned("all");
    setHealth("all");
  };

  return (
    <>
      <PageHeader
        title="Proxy"
        count={list.data?.total ?? null}
        countLabel="proxy"
        hideCreate
        actions={
          <>
            <Button
              variant="ghost"
              icon={Radar}
              loading={checkMany.isPending}
              onClick={() => {
                const ids = items.map((p) => p.id);
                if (!ids.length) return;
                void checkMany
                  .mutateAsync(ids)
                  .then((r) => {
                    const ok = r.items.filter((i) => i.ok).length;
                    toast.notify({
                      tone: ok === r.items.length ? "success" : "warning",
                      title: `Đã kiểm ${r.items.length} proxy`,
                      description: `${ok} sống · ${r.items.length - ok} lỗi`,
                    });
                  })
                  .catch((err) => toast.notify({ tone: "danger", title: "Không kiểm được", description: errorMessage(err) }));
              }}
            >
              Kiểm trang này
            </Button>
            <Button variant="ghost" icon={ListPlus} onClick={() => setAssignOpen(true)}>
              Gán cho profile trống
            </Button>
            <Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>
              Thêm proxy
            </Button>
          </>
        }
      />
      <div className="page">
        <div className="proxy-summary-bar" role="status">
          <Radar className="inline-icon" aria-hidden />
          <span>
            Trang này: <strong>{formatNumber(rawItems.length)}</strong> proxy ·{" "}
            <span className="text-success">{formatNumber(okCount)} sống</span> ·{" "}
            <span className={errCount > 0 ? "text-danger" : "muted"}>{formatNumber(errCount)} lỗi</span> ·{" "}
            <span className="muted">{formatNumber(freeCount)} chưa gán</span>
          </span>
        </div>
        <section className="table-card" aria-label="Danh sách proxy">
          <div className="ptoolbar">
            <div className="ptoolbar__row" role="search" aria-label="Lọc proxy">
              <div className="searchbox">
                <Search className="searchbox__icon" aria-hidden />
                <input
                  type="search"
                  className="input input--search"
                  aria-label="Tìm proxy theo nhãn hoặc host"
                  placeholder="Tìm theo nhãn hoặc host"
                  value={query}
                  onChange={(e) => setQuery(e.target.value.slice(0, 120))}
                  autoComplete="off"
                  spellCheck={false}
                  data-page-search
                />
                {query ? (
                  <button type="button" className="searchbox__clear" aria-label="Xóa nội dung tìm" onClick={() => setQuery("")}>
                    <X aria-hidden />
                  </button>
                ) : (
                  <kbd className="kbd searchbox__kbd" aria-hidden>
                    /
                  </kbd>
                )}
              </div>
              <Segmented<AssignedFilter>
                size="sm"
                ariaLabel="Lọc theo tình trạng gán"
                value={assigned}
                onValueChange={setAssigned}
                options={[
                  { value: "all", label: "Tất cả" },
                  { value: "no", label: "Chưa gán" },
                  { value: "yes", label: "Đã gán" },
                ]}
              />
              <Segmented<HealthFilter>
                size="sm"
                ariaLabel="Lọc theo trạng thái kiểm tra"
                value={health}
                onValueChange={setHealth}
                options={[
                  { value: "all", label: "Mọi trạng thái" },
                  { value: "ok", label: "Sống" },
                  { value: "error", label: "Lỗi" },
                  { value: "unchecked", label: "Chưa kiểm" },
                ]}
              />
              {filtered && (
                <Button size="sm" variant="ghost" icon={FilterX} onClick={clear}>
                  Xóa bộ lọc
                </Button>
              )}
            </div>
          </div>
          {list.isError && !list.data ? (
            <ErrorState error={list.error} onRetry={() => void list.refetch()} title="Không tải được danh sách proxy" />
          ) : (
            <>
              <div className={cx("ptable-wrap", list.isFetching && !list.isPending && "is-refreshing")}>
                <div className="table-progress" aria-hidden={!list.isFetching} />
                <table className="ptable ptable--proxies" aria-busy={list.isFetching} aria-label="Danh sách proxy">
                  <thead>
                    <tr>
                      <th scope="col">Proxy</th>
                      <th scope="col">Giao thức · QG</th>
                      <th scope="col">Xác thực</th>
                      <th scope="col">Chính sách IP</th>
                      <th scope="col">Profile</th>
                      <th scope="col">Kiểm tra</th>
                      <th scope="col" className="col-actions">
                        <span className="sr-only">Thao tác</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.isPending &&
                      Array.from({ length: 12 }, (_, i) => (
                        <tr key={i} aria-hidden className="prow prow--skeleton">
                          {Array.from({ length: 7 }, (_, j) => (
                            <td key={j}>
                              <Skeleton width={`${50 + (((i + j) * 7) % 40)}%`} />
                            </td>
                          ))}
                        </tr>
                      ))}
                    {!list.isPending && items.length === 0 && (
                      <tr className="prow--empty">
                        <td colSpan={7}>
                          {filtered ? (
                            <EmptyState icon={SearchX} title="Không có proxy khớp bộ lọc" compact action={<Button icon={FilterX} onClick={clear}>Xóa bộ lọc</Button>}>
                              {q ? (
                                <>
                                  Không tìm thấy “<strong>{q}</strong>”.
                                </>
                              ) : (
                                "Thử bỏ bộ lọc."
                              )}
                            </EmptyState>
                          ) : (
                            <EmptyState
                              icon={Network}
                              title="Chưa có proxy"
                              compact
                              action={
                                <Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>
                                  Thêm proxy
                                </Button>
                              }
                            >
                              Thêm proxy (một hoặc dán nhiều dòng) rồi gán khi tạo profile. Mỗi proxy chỉ cho một profile.
                            </EmptyState>
                          )}
                        </td>
                      </tr>
                    )}
                    {!list.isPending && items.map((p) => <ProxyRow key={p.id} p={p} onDelete={setToDelete} />)}
                  </tbody>
                </table>
              </div>
              {list.isPending && <LoadingNote label="Đang tải danh sách proxy…" />}
              {list.isError && list.data && (
                <InlineAlert tone="danger" title="Không làm mới được danh sách">
                  {list.error.message}
                </InlineAlert>
              )}
              <div className="table-card__footer">
                <Pagination
                  page={page}
                  pageSize={pageSize}
                  total={list.data?.total ?? 0}
                  onPage={setPage}
                  onPageSize={(s) => {
                    setPageSize(s);
                    writePref("proxies.pageSize", s);
                  }}
                  label="proxy"
                />
              </div>
            </>
          )}
        </section>
      </div>

      <AddProxySheet open={adding} onOpenChange={setAdding} />
      <ConfirmDialog
        open={assignOpen}
        onOpenChange={setAssignOpen}
        title="Gán proxy trống cho mọi profile đang thiếu?"
        confirmLabel="Gán"
        danger={false}
        onConfirm={async () => {
          const res = await api.get<ProfileListResponse>("/profiles", { view: "no_proxy", page_size: 100 });
          // A profile with allow_direct_egress has no proxy on purpose (ADR-007): assigning
          // one would silently change how it reaches the network.
          const targets = res.items.filter((p) => !p.allow_direct_egress);
          const skipped = res.items.length - targets.length;
          if (!targets.length) {
            toast.notify({ tone: "info", title: "Không có profile nào cần proxy",
                           description: skipped ? `${skipped} profile ra mạng trực tiếp, bỏ qua.` : undefined });
            return;
          }
          const out = await assign.mutateAsync({ profile_ids: targets.map((p) => p.id) });
          // Which rows did not get one (no free proxy left, or the profile is open):
          // re-read the same view and name them instead of hiding behind a count.
          const after = await api.get<ProfileListResponse>("/profiles", { view: "no_proxy", page_size: 100 });
          const still = new Set(after.items.map((p) => p.id));
          const failed = targets.filter((p) => still.has(p.id)).map((p) => p.name);
          toast.notify({
            tone: failed.length ? "warning" : "success",
            title: `Đã gán ${out.assigned}/${targets.length} profile`,
            description: failed.length
              ? `Chưa gán được: ${failed.slice(0, 2).join(", ")}${failed.length > 2 ? ` (+${failed.length - 2})` : ""} — hết proxy trống hoặc profile đang mở.`
              : skipped ? `${skipped} profile ra mạng trực tiếp, bỏ qua.` : undefined,
          });
        }}
      >
        Mỗi proxy chỉ phục vụ một profile. Profile đang ra mạng trực tiếp (allow_direct_egress) được bỏ qua; profile đang mở sẽ
        không nhận được proxy và được nêu tên ở kết quả.
      </ConfirmDialog>
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(o) => {
          if (!o) setToDelete(null);
        }}
        title={toDelete ? `Xóa proxy ${toDelete.label}?` : "Xóa proxy"}
        confirmLabel="Xóa proxy"
        onConfirm={async () => {
          if (!toDelete) return;
          await del.mutateAsync(toDelete.id);
          toast.notify({ tone: "success", title: "Đã xóa proxy", description: toDelete.label });
        }}
      >
        {toDelete && (
          <>
            <p>
              <span className="mono">
                {toDelete.host}:{toDelete.port}
              </span>{" "}
              sẽ bị xóa khỏi danh sách. Mật khẩu đã lưu cũng không dùng được nữa.
            </p>
            {toDelete.assigned_profile && (
              <p className="muted small">
                <KeyRound className="inline-icon" aria-hidden /> Proxy đang gắn với profile {toDelete.assigned_profile.name}; máy chủ sẽ từ chối
                xóa cho tới khi gỡ proxy khỏi profile.
              </p>
            )}
          </>
        )}
      </ConfirmDialog>
    </>
  );
}
