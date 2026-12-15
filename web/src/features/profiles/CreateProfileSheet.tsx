/*
 * Create profile: one scrollable form in a large right sheet, with a section
 * nav (Tổng quan · Proxy · Vị trí & ngôn ngữ · Thiết bị & fingerprint · Xem lại).
 *
 * Smart parts (all suggestions, all editable):
 * - name "<thư mục> NNN" from the chosen folder's count;
 * - timezone / locale / geolocation from the proxy's expected country, applied
 *   automatically until the user edits those fields;
 * - "Mẫu tạo nhanh": engine, OS, device kind, location, folder, tags saved in
 *   this browser (never the name, never the proxy);
 * - the device (DevicePanel): a random machine of the chosen kind, drawn again
 *   for every profile ("Tạo và tạo tiếp" never repeats the same device).
 * A pasted proxy is created first (POST /proxies), then the profile; if the
 * profile fails, the created proxy is reused on the next try.
 */
import * as RPopover from "@radix-ui/react-popover";
import {
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardPaste,
  Compass,
  Cookie,
  Dices,
  Fingerprint,
  Globe2,
  MapPin,
  Network,
  Plus,
  Upload,
  CornerDownRight,
  FolderPlus,
  LayoutTemplate,
  Play,
  Radar,
  Sparkles,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, errorMessage, isApiError } from "../../api/client";
import { useCheckProxy, useCreateGroup, useCreateProfile, useCreateProxy, useDeviceCatalog, useMachines, useMeta, useOperators, usePresets, useProbeProxyText, useProfilesOverview, useProxies } from "../../api/hooks";
import {
  isAdminOperator,
  type Brand,
  type DeviceKindId,
  type DeviceSpec,
  type EngineId,
  type EngineInfo,
  type MarketplacePreset,
  type ExitPolicy,
  type ProfileCreateRequest,
  type Proxy,
  type ProxyProtocol,
  type TargetOs,
} from "../../api/types";
import { Badge } from "../../components/Badge";
import { Button, IconButton } from "../../components/Button";
import { Combobox } from "../../components/Combobox";
import { Field } from "../../components/Field";
import { Flag } from "../../components/Flag";
import { Segmented } from "../../components/Segmented";
import { Select } from "../../components/Select";
import { Sheet } from "../../components/Sheet";
import { ApiErrorAlert, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { TokenInput } from "../../components/TokenInput";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { COUNTRIES, countryGeo, ISO2 } from "../../lib/geo";
import { useDebounced } from "../../lib/hooks";
import { ENGINE_GLYPH, ENGINE_SHORT, EXIT_POLICY_HINT, EXIT_POLICY_LABEL, readinessInfo, TARGET_OS_LABEL } from "../../lib/labels";
import { newId, readPref, writePref } from "../../lib/prefs";
import { applyDefaultProtocol, parseProxyLine, PROTOCOL_LABEL } from "../../lib/proxyText";
import { cleanTags, padCounter, splitUrls } from "../../lib/text";
import { allTimezones, DEFAULT_TIMEZONE, LOCALE_PATTERN, LOCALE_SUGGESTIONS, utcOffset } from "../../lib/timezones";
import { useIsAdmin } from "../auth/CurrentUser";
import { useRuntime } from "../runtime/RuntimeProvider";
import { useDesktopClient } from "../shell/useDesktopClient";
import { BrowserSystemCard, buildPreviewUserAgent, engineFamily, majorVersion, type BrowserFamily } from "./BrowserSystemCard";
import { DevicePanel, deviceSummary, drawDevice } from "./DevicePanel";

/** The egress check, on the proxy this draft will use. It runs through the proxy
 *  itself (services/proxy_probe.py) and reports what a site would see; a draft
 *  proxy that is not saved yet has no id, so the button waits for Save-draft. */
function ProxyCheckRow({ proxyId }: { proxyId?: string }) {
  const check = useCheckProxy();
  const [result, setResult] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  return (
    <div className="row" data-testid="create-proxy-check">
      <Button
        size="sm"
        variant="ghost"
        icon={Radar}
        loading={check.isPending}
        disabled={!proxyId}
        onClick={() => {
          if (!proxyId) return;
          setFailed(false);
          check
            .mutateAsync(proxyId)
            .then((r) => {
              setFailed(!r.check.ok);
              setResult(r.message);
            })
            .catch((err) => {
              setFailed(true);
              setResult(errorMessage(err));
            });
        }}
      >
        Kiểm tra proxy
      </Button>
      <span className={cx("small", failed ? "text-danger" : "muted")} role="status" aria-live="polite">
        {result ?? (proxyId ? "Chưa kiểm — bấm để đo IP ra thật." : "Lưu nháp proxy trước, rồi kiểm được.")}
      </span>
    </div>
  );
}

type ProxyMode = "existing" | "paste" | "none";

interface Draft {
  engine: EngineId | null;
  name: string;
  nameTouched: boolean;
  groupId: string | null;
  tags: string[];
  note: string;
  assigneeId: string | null;
  proxyMode: ProxyMode;
  /** No proxy, on purpose: the owner accepted that this profile talks to the
   *  network directly (server side: migration 0017, audited per profile). */
  allowDirect: boolean;
  proxy: Proxy | null;
  pasteProtocol: ProxyProtocol;
  pasteText: string;
  pasteLabel: string;
  pasteCountry: string;
  pastePolicy: ExitPolicy;
  targetOs: TargetOs;
  locale: string;
  timezone: string;
  geoEnabled: boolean;
  lat: string;
  lon: string;
  acc: string;
  brand: Brand;
  locTouched: boolean;
  startText: string;
  device: DeviceSpec | null;
  /** engine|os the device was drawn for; another one draws a new device. */
  deviceKey: string;
  /** Kind to draw next (from a template), null = any. */
  deviceKind: DeviceKindId | null;
  /** Cookies to put in the new profile (JSON or Netscape text). */
  cookiesText: string;
  /** The person picked an engine themselves: the machine's default no longer applies. */
  engineTouched: boolean;
}

const EMPTY: Draft = {
  engine: null,
  name: "",
  nameTouched: false,
  groupId: null,
  tags: [],
  note: "",
  assigneeId: null,
  proxyMode: "none",
  allowDirect: true,
  proxy: null,
  pasteProtocol: "http",
  pasteText: "",
  pasteLabel: "",
  pasteCountry: "",
  pastePolicy: "static_ip",
  targetOs: "windows",
  locale: "vi-VN",
  timezone: DEFAULT_TIMEZONE,
  geoEnabled: false,
  lat: "",
  lon: "",
  acc: "1000",
  brand: "Chrome",
  locTouched: false,
  startText: "",
  device: null,
  deviceKey: "",
  deviceKind: null,
  cookiesText: "",
  engineTouched: false,
};

type ErrorKey = "engine" | "name" | "group" | "proxy" | "paste" | "pasteCountry" | "locale" | "timezone" | "lat" | "lon" | "acc" | "brand" | "targetOs" | "device" | "startUrls";
type Errors = Partial<Record<ErrorKey, string>>;

/** Which field an API error code belongs to. */
const CODE_FIELD: Record<string, ErrorKey> = {
  bad_engine: "engine",
  engine_unavailable: "engine",
  engine_not_qualified: "engine",
  bad_name: "name",
  name_taken: "name",
  group_not_found: "group",
  proxy_in_use: "proxy",
  proxy_not_found: "proxy",
  proxy_duplicate: "paste",
  proxy_format: "paste",
  proxy_protocol: "paste",
  proxy_empty: "paste",
  proxy_host: "paste",
  proxy_port: "paste",
  proxy_exit_policy: "paste",
  bad_target_os: "targetOs",
  bad_locale: "locale",
  bad_timezone: "timezone",
  bad_geolocation: "lat",
  bad_brand: "brand",
  bad_device_kind: "device",
  bad_device_screen: "device",
  bad_device_cores: "device",
  bad_device_gpu: "device",
  bad_device_os_version: "device",
  bad_device_device: "device",
  bad_start_url: "startUrls",
};

// --- templates (UI prefs, this browser only) -------------------------------------------

interface CreateTemplate {
  id: string;
  name: string;
  engine: EngineId | null;
  targetOs: TargetOs;
  locale: string;
  timezone: string;
  geoEnabled: boolean;
  lat: string;
  lon: string;
  acc: string;
  brand: Brand;
  deviceKind?: DeviceKindId | null;
  groupId: string | null;
  tags: string[];
}

const TEMPLATES_PREF = "create.templates";

function isTemplates(v: unknown): v is CreateTemplate[] {
  return Array.isArray(v) && v.every((x) => typeof x === "object" && x !== null && typeof (x as CreateTemplate).id === "string" && typeof (x as CreateTemplate).name === "string");
}

/** Aliasmode Chromium 159 first as the default desktop/account engine (GPL-3.0, Chromium 159).
 * Aliasmode Firefox 159 stays intact for Firefox workflows; ShardX / Chromaphore / fingerprint-chromium remain available. */
const ENGINE_PREFERENCE: EngineId[] = ["aliasmode_chromium", "shardx_chromium", "chromaphore_chromium", "aliasmode_firefox", "fingerprint_chromium"];

export function preferredEngine(engines: EngineInfo[], allowExperimental: boolean): EngineInfo | undefined {
  const usable = engines.filter((e) => !engineBlocked(e, allowExperimental));
  return [...usable].sort((a, b) => ENGINE_PREFERENCE.indexOf(a.engine) - ENGINE_PREFERENCE.indexOf(b.engine))[0];
}

export function engineBlocked(e: EngineInfo, allowExperimental: boolean): string | null {
  if (!e.enabled_for_new) return e.notes || "Bản build này chưa được bật cho profile mới.";
  if (e.readiness !== "qualified" && !allowExperimental) return "Môi trường này không cho dùng engine chưa qualify.";
  return null;
}

const ENGINE_NOTE: Record<EngineId, string> = {
  fingerprint_chromium: "Canvas, WebGL, font riêng từng profile · persona phải cùng OS với máy",
  shardx_chromium: "Chromium 157 · persona là bản capture thiết bị thật · CreepJS sạch với persona Windows",
  aliasmode_chromium: "Chromium 159 (Mặc định) · catalogue phần cứng đồng bộ theo seed · Pixelscan sạch",
  aliasmode_firefox: "Firefox 159 (MPL-2.0) · vá C++ tầng engine · không giới hạn phiên đồng thời",
  chromaphore_chromium: "Chromium 158 (Chromaphore) · vá C++ đồng bộ theo seed · Pixelscan 5/5 xanh",
};

/** "Firefox 156" / "Chrome 148": the real browser the engine runs. */
function browserLabel(engine: EngineInfo | null, brand: Brand): string {
  if (!engine) return "—";
  const major = engine.browser_version.split(".")[0];
  if (engine.engine === "shardx_chromium") return `${brand} ${major} (ShardX)`;
  if (engine.engine === "aliasmode_chromium") return `Chrome ${major} (Aliasmode)`;
  if (engine.engine === "aliasmode_firefox") return `Firefox ${major} (Aliasmode)`;
  if (engine.engine === "chromaphore_chromium") return `Chrome ${major} (Chromaphore)`;
  return `${brand} ${major} (fingerprint-chromium)`;
}

const deviceKeyOf = (engine: EngineId | null, os: TargetOs) => `${engine ?? ""}|${os}`;

const MASK_SUPPORTED = typeof CSS !== "undefined" && CSS.supports?.("-webkit-text-security", "disc");

// --- pieces ---------------------------------------------------------------------------------

export function EngineCards({
  engines,
  allowExperimental,
  value,
  onChange,
  error,
}: {
  engines: EngineInfo[];
  allowExperimental: boolean;
  value: EngineId | null;
  onChange: (e: EngineId) => void;
  error?: string;
}) {
  return (
    <fieldset className="fieldset">
      <legend className="field__label">Engine trình duyệt</legend>
      <div className="engine-pick" role="radiogroup" aria-label="Engine">
        {engines.map((e) => {
          const blocked = engineBlocked(e, allowExperimental);
          const r = readinessInfo(e.readiness);
          const id = `cp-engine-${e.engine}`;
          return (
            <label key={e.build_id} htmlFor={id} className={cx("engine-pick__card", value === e.engine && "is-selected", blocked && "is-disabled")}>
              <input
                id={id}
                type="radio"
                name="cp-engine"
                className="engine-pick__radio"
                checked={value === e.engine}
                disabled={Boolean(blocked)}
                onChange={() => onChange(e.engine)}
              />
              <span className="engine-pick__top">
                <span className={cx("engine-glyph engine-glyph--lg", `engine-glyph--${e.engine}`)} aria-hidden>
                  {ENGINE_GLYPH[e.engine]}
                </span>
                <span className="stack-0">
                  <span className="engine-pick__name">{e.label}</span>
                  <span className="engine-pick__ver mono">{e.browser_version}</span>
                </span>
                <span className="engine-pick__check" aria-hidden>
                  <Check />
                </span>
              </span>
              <span className="engine-pick__meta">
                <Badge tone={r.tone} icon={r.icon} className="badge--compact">
                  {r.label}
                </Badge>
                {e.arches.map((a) => (
                  <span key={a} className="os-tag">
                    {a}
                  </span>
                ))}
              </span>
              <span className="engine-pick__note">{ENGINE_NOTE[e.engine]}</span>
              {blocked && <span className="engine-pick__blocked">{blocked}</span>}
            </label>
          );
        })}
      </div>
      <p className="field__hint">Không đổi được sau khi tạo.</p>
      {error && (
        <p className="field__error" role="alert">
          {error}
        </p>
      )}
    </fieldset>
  );
}

export function FolderPicker({
  value,
  onChange,
  groups,
  error,
}: {
  value: string | null;
  onChange: (id: string | null) => void;
  groups: { id: string; name: string; count: number }[];
  error?: string;
}) {
  const create = useCreateGroup();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const submit = () => {
    const n = name.trim();
    if (!n || n.length > 80) {
      setErr("Tên thư mục cần 1–80 ký tự.");
      return;
    }
    create.mutate(n, {
      onSuccess: (g) => {
        onChange(g.id);
        setAdding(false);
        setName("");
        setErr(null);
      },
      onError: (e) => setErr(errorMessage(e)),
    });
  };
  return (
    <Field label="Thư mục" optional error={error ?? err} id="cp-folder">
      {(f) =>
        adding ? (
          <div className="inline-create">
            <input
              id={f.id}
              className="input"
              autoFocus
              placeholder="Tên thư mục mới"
              value={name}
              maxLength={80}
              aria-invalid={err ? true : undefined}
              onChange={(e) => {
                setName(e.target.value);
                setErr(null);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  submit();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  e.stopPropagation();
                  setAdding(false);
                }
              }}
            />
            <Button size="sm" variant="primary" loading={create.isPending} onClick={submit}>
              Tạo
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>
              Hủy
            </Button>
          </div>
        ) : (
          <div className="inline-create">
            <Select
              id={f.id}
              ariaDescribedBy={f["aria-describedby"]}
              value={value ?? "__none"}
              onValueChange={(v) => onChange(v === "__none" ? null : v)}
              options={[{ value: "__none", label: "Không thư mục" }, ...groups.map((g) => ({ value: g.id, label: g.name, hint: formatNumber(g.count) }))]}
              className="grow"
            />
            <IconButton label="Tạo thư mục mới" icon={FolderPlus} variant="secondary" onClick={() => setAdding(true)} />
          </div>
        )
      }
    </Field>
  );
}

function ProxyOption({ p }: { p: Proxy }) {
  return (
    <span className="proxy-option">
      <Flag code={p.expected_country} />
      <span className="proto-tag">{PROTOCOL_LABEL[p.protocol]}</span>
      <span className="proxy-option__label">{p.label}</span>
      <span className="proxy-option__host mono">
        {p.host}:{p.port}
      </span>
      {p.expected_country && <span className="proxy-option__cc">{p.expected_country}</span>}
      {p.fixture && <span className="badge badge--fixture">Mẫu</span>}
    </span>
  );
}

function ExistingProxyPicker({ value, onChange, error, active }: { value: Proxy | null; onChange: (p: Proxy | null) => void; error?: string; active: boolean }) {
  const [query, setQuery] = useState("");
  const q = useDebounced(query, 250);
  const proxies = useProxies({ assigned: false, page_size: 100, q: q.trim() || undefined }, active);
  return (
    <Field
      label="Proxy chưa gán"
      error={error}
      hint={
        proxies.data
          ? `${formatNumber(proxies.data.total)} proxy chưa gán cho profile nào. Mỗi proxy chỉ cho một profile.`
          : "Chỉ hiện proxy chưa gán cho profile nào."
      }
    >
      {(f) => (
        <Combobox<Proxy>
          id={f.id}
          ariaDescribedBy={f["aria-describedby"]}
          ariaInvalid={Boolean(error)}
          value={value}
          onChange={onChange}
          items={proxies.data?.items ?? []}
          getKey={(p) => p.id}
          getLabel={(p) => `${p.label} — ${p.host}:${p.port}`}
          renderItem={(p) => <ProxyOption p={p} />}
          query={query}
          onQueryChange={setQuery}
          placeholder="Chọn proxy…"
          searchPlaceholder="Tìm theo nhãn hoặc host…"
          searchLabel="Tìm proxy chưa gán"
          loading={proxies.isFetching}
          errorText={proxies.isError ? proxies.error.message : null}
          emptyText={q ? `Không có proxy chưa gán khớp “${q}”.` : "Không còn proxy chưa gán. Dán proxy mới hoặc thêm ở trang Proxy."}
        />
      )}
    </Field>
  );
}

export function TimezonePicker({ value, onChange, error }: { value: string; onChange: (tz: string) => void; error?: string }) {
  const [query, setQuery] = useState("");
  const all = useMemo(() => allTimezones(), []);
  const items = useMemo(() => {
    const qq = query.trim().toLowerCase().replace(/\s+/g, "_");
    if (!qq) return all;
    return all.filter((tz) => tz.toLowerCase().includes(qq));
  }, [all, query]);
  return (
    <Field label="Múi giờ" required error={error}>
      {(f) => (
        <Combobox<string>
          id={f.id}
          ariaDescribedBy={f["aria-describedby"]}
          ariaInvalid={Boolean(error)}
          value={value}
          onChange={(tz) => onChange(tz ?? DEFAULT_TIMEZONE)}
          items={items}
          getKey={(tz) => tz}
          getLabel={(tz) => tz}
          renderItem={(tz) => (
            <span className="tz-option">
              <span>{tz}</span>
              <span className="mono small muted">UTC{utcOffset(tz)}</span>
            </span>
          )}
          selectedLabel={`${value} (UTC${utcOffset(value)})`}
          query={query}
          onQueryChange={setQuery}
          searchPlaceholder="Gõ để tìm: Ho_Chi_Minh, Tokyo…"
          searchLabel="Tìm múi giờ"
          emptyText="Không có múi giờ khớp."
        />
      )}
    </Field>
  );
}

// --- sheet ----------------------------------------------------------------------------------

type AdvTabId = "browser" | "location" | "fingerprint" | "extras";
type SubmitMode = "create" | "open" | "again";

const ADV_TABS: { id: AdvTabId; label: string; icon: LucideIcon }[] = [
  { id: "browser", label: "Trình duyệt & Mẫu", icon: Compass },
  { id: "location", label: "Vị trí & ngôn ngữ", icon: MapPin },
  { id: "fingerprint", label: "Fingerprint", icon: Fingerprint },
  { id: "extras", label: "Cookie, mở sẵn & ghi chú", icon: Cookie },
];

/** Which advanced tab holds an error field (undefined = Basic section). */
const FIELD_ADV_TAB: Partial<Record<ErrorKey, AdvTabId>> = {
  engine: "browser",
  brand: "browser",
  targetOs: "browser",
  locale: "location",
  timezone: "location",
  lat: "location",
  lon: "location",
  acc: "location",
  device: "fingerprint",
  startUrls: "extras",
};

/** "Profile 004" -> "Profile 005" (a name that ends in no number gets " 2"). */
function bumpName(name: string): string {
  const m = /^(.*?)(\d+)$/.exec(name);
  if (!m) return `${name} 2`;
  return `${m[1] ?? ""}${padCounter(Number(m[2]) + 1)}`;
}

const MAX_COOKIE_BYTES = 2 * 1024 * 1024;

/** A quick, local look at pasted cookies: how many and for which sites (the server parses for real). */
function cookieGlance(text: string): { ok: boolean; count: number; domains: string[] } | null {
  const t = text.trim();
  if (!t) return null;
  try {
    const j = JSON.parse(t) as unknown;
    const list = Array.isArray(j) ? j : j && typeof j === "object" && Array.isArray((j as { cookies?: unknown }).cookies) ? (j as { cookies: unknown[] }).cookies : null;
    if (list) {
      const domains = Array.from(new Set(list.map((c) => String((c as { domain?: string })?.domain ?? "").replace(/^\./, "")).filter(Boolean)));
      return { ok: list.length > 0, count: list.length, domains };
    }
    return { ok: false, count: 0, domains: [] };
  } catch {
    const rows = t.split(/\r?\n/).map((l) => l.replace(/^#HttpOnly_/, "")).filter((l) => l && !l.startsWith("#"));
    const cols = rows.map((l) => l.split("\t")).filter((c) => c.length >= 7);
    const domains = Array.from(new Set(cols.map((c) => (c[0] ?? "").replace(/^\./, "")).filter(Boolean)));
    return { ok: cols.length > 0, count: cols.length, domains };
  }
}

interface ProbeState {
  state: "idle" | "running" | "done" | "error";
  text: string;
  ok?: boolean;
  country?: string | null;
  timezone?: string | null;
  exitIp?: string | null;
  latency?: number | null;
  message?: string;
}
const PROBE_IDLE: ProbeState = { state: "idle", text: "" };

export function CreateProfileSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const isAdmin = useIsAdmin();
  const meta = useMeta();
  const overview = useProfilesOverview(open);
  const operators = useOperators(open && isAdmin);
  const catalog = useDeviceCatalog(open);
  const machinesQuery = useMachines(open);
  const createProfile = useCreateProfile();
  const createProxy = useCreateProxy();
  const probeMut = useProbeProxyText();
  const toast = useToast();
  const runtime = useRuntime();
  const desktop = useDesktopClient();
  const [d, setD] = useState<Draft>(EMPTY);
  const [errors, setErrors] = useState<Errors>({});
  const [apiError, setApiError] = useState<unknown>(null);
  const [createdProxy, setCreatedProxy] = useState<Proxy | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [advTab, setAdvTab] = useState<AdvTabId>("browser");
  const [probe, setProbe] = useState<ProbeState>(PROBE_IDLE);
  const [submitting, setSubmitting] = useState<null | SubmitMode>(null);
  const [lastNumber, setLastNumber] = useState<Record<string, number>>({});
  const [templates, setTemplates] = useState<CreateTemplate[]>(() => readPref<CreateTemplate[]>(TEMPLATES_PREF, [], isTemplates));
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [presetId, setPresetId] = useState<string | null>(null);
  const presetsQuery = usePresets(open);
  const scrollRef = useRef<HTMLFormElement>(null);
  const cookieFile = useRef<HTMLInputElement>(null);
  const tzSet = useMemo(() => new Set(allTimezones()), []);

  const engines = (meta.data?.engines ?? []).filter((e) => e.role !== "scraping");
  const allowExperimental = meta.data?.allow_experimental_engines ?? false;
  const groups = overview.data?.groups ?? [];
  const assignees = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));
  const engineInfo = engines.find((e) => e.engine === d.engine) ?? null;
  const group = groups.find((g) => g.id === d.groupId) ?? null;
  // Desktop machines owned by the current operator (each profile runs on the single machine opening it).
  const machines = (machinesQuery.data?.machines ?? []).filter((m) => m.has_engine && m.owner !== null);
  const ownMachines = machines.filter((m) => m.mine);
  const machine =
    (desktop.is_desktop_client && desktop.worker_id ? machines.find((m) => m.id === desktop.worker_id) : undefined) ??
    ownMachines.find((m) => m.online) ??
    ownMachines[0] ??
    null;
  const localEngines: EngineId[] = machine?.engines?.length
    ? machine.engines
    : desktop.is_desktop_client && desktop.engines.length
      ? (desktop.engines as EngineId[])
      : [];

  const set = useCallback(<K extends keyof Draft>(k: K, v: Draft[K]) => {
    setD((prev) => ({ ...prev, [k]: v }));
    const ek = (
      { engine: "engine", name: "name", groupId: "group", proxy: "proxy", pasteText: "paste", pasteCountry: "pasteCountry", locale: "locale", timezone: "timezone", lat: "lat", lon: "lon", acc: "acc", brand: "brand", targetOs: "targetOs", device: "device", startText: "startUrls" } as Partial<Record<keyof Draft, ErrorKey>>
    )[k];
    if (ek) setErrors((prev) => (prev[ek] ? { ...prev, [ek]: undefined } : prev));
  }, []);

  const chooseEngine = useCallback((e: EngineId) => {
    setD((prev) => ({ ...prev, engine: e, engineTouched: true }));
    setErrors((prev) => (prev.engine ? { ...prev, engine: undefined } : prev));
  }, []);

  const setLoc = <K extends "locale" | "timezone" | "geoEnabled" | "lat" | "lon" | "acc">(k: K, v: Draft[K]) => {
    set(k, v);
    setD((prev) => ({ ...prev, locTouched: true }));
  };

  /** The best usable engine of one family, preferring what the chosen machine already has. */
  const bestEngine = useCallback(
    (family?: BrowserFamily): EngineInfo | undefined => {
      const usable = engines.filter((e) => (!family || engineFamily(e.engine) === family) && !engineBlocked(e, allowExperimental));
      const local = localEngines.length ? usable.filter((e) => localEngines.includes(e.engine)) : usable;
      return preferredEngine(local.length ? local : usable, allowExperimental);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [engines, allowExperimental, localEngines.join("|")],
  );

  // Default engine, until the person picks one: follows the machine / Desktop Client that will run it.
  useEffect(() => {
    if (!open || d.engineTouched || !engines.length) return;
    const first = bestEngine();
    if (first && first.engine !== d.engine) setD((prev) => ({ ...prev, engine: first.engine }));
  }, [open, d.engineTouched, d.engine, engines.length, bestEngine]);

  // --- device: drawn for the engine + OS; drawn again when either changes ---------------------
  const cat = catalog.data;
  useEffect(() => {
    if (!open || !cat || !d.engine) return;
    const key = deviceKeyOf(d.engine, d.targetOs);
    if (d.device && d.deviceKey === key) return;
    const engine = d.engine;
    setD((prev) => ({
      ...prev,
      device: drawDevice(cat, engine, prev.targetOs, prev.device?.kind ?? prev.deviceKind, cat.max_cores[engine]),
      deviceKey: key,
    }));
  }, [open, cat, d.engine, d.targetOs, d.device, d.deviceKey]);
  const redrawDevice = () => {
    if (!cat || !d.engine) return;
    set("device", drawDevice(cat, d.engine, d.targetOs, d.device?.kind ?? null, cat.max_cores[d.engine]));
  };

  // --- name suggestion: "<thư mục> NNN", or "Profile NNN" without a folder ------------------------
  const counterKey = group?.id ?? "__default";
  const nextNumber = Math.max((group ? group.count : (overview.data?.views.all ?? 0)) + 1, (lastNumber[counterKey] ?? 0) + 1);
  const suggestedName = `${group ? group.name : "Profile"} ${padCounter(nextNumber)}`;
  const nameEmpty = d.name === "";
  useEffect(() => {
    if (open && !d.nameTouched) setD((prev) => (prev.name === suggestedName ? prev : { ...prev, name: suggestedName }));
  }, [open, suggestedName, d.nameTouched, nameEmpty]);

  // --- location suggestion: the proxy's country, with the timezone the probe really measured ------
  const proxyCountry =
    d.proxyMode === "existing" ? (d.proxy?.expected_country ?? null) : d.proxyMode === "paste" ? (ISO2.test(d.pasteCountry) ? d.pasteCountry : null) : null;
  const probedTz =
    d.proxyMode === "paste" && probe.state === "done" && probe.ok && probe.timezone && tzSet.has(probe.timezone) && probe.country === proxyCountry
      ? probe.timezone
      : null;
  const suggestion = useMemo(() => {
    const g = countryGeo(proxyCountry);
    return g && probedTz ? { ...g, timezone: probedTz } : g;
  }, [proxyCountry, probedTz]);
  const applySuggestion = useCallback((g: NonNullable<ReturnType<typeof countryGeo>>, touched: boolean) => {
    setD((prev) => ({
      ...prev,
      timezone: g.timezone,
      locale: g.locale,
      geoEnabled: true,
      lat: String(g.lat),
      lon: String(g.lon),
      acc: "1000",
      locTouched: touched,
    }));
    setErrors((prev) => ({ ...prev, locale: undefined, timezone: undefined, lat: undefined, lon: undefined, acc: undefined }));
  }, []);
  useEffect(() => {
    if (suggestion && !d.locTouched) applySuggestion(suggestion, false);
  }, [suggestion, d.locTouched, applySuggestion]);
  const suggestionApplied = Boolean(suggestion && d.timezone === suggestion.timezone && d.locale === suggestion.locale);

  // --- proxy probe before anything is saved -------------------------------------------------------
  const pasteRaw = applyDefaultProtocol(d.pasteText, d.pasteProtocol);
  const pasteParse = d.pasteText.trim() ? parseProxyLine(d.pasteText, d.pasteProtocol) : null;
  const runProbe = async () => {
    if (!pasteParse || !pasteParse.ok || probeMut.isPending) return;
    const text = pasteRaw;
    setProbe({ state: "running", text });
    try {
      const r = await probeMut.mutateAsync(text);
      const c = r.check;
      setProbe({ state: "done", text, ok: c.ok, country: c.country, timezone: c.timezone ?? null, exitIp: c.exit_ip, latency: c.latency_ms, message: r.message });
      // The measured exit country is the truth: fill the "expected country" when it is empty.
      if (c.ok && c.country && ISO2.test(c.country) && !d.pasteCountry) set("pasteCountry", c.country);
    } catch (err) {
      setProbe({ state: "error", text, message: errorMessage(err) });
    }
  };
  const probeFresh = probe.state !== "idle" && probe.text === pasteRaw;

  // --- cookies ------------------------------------------------------------------------------------
  const glance = useMemo(() => cookieGlance(d.cookiesText), [d.cookiesText]);
  const readCookieFile = (file: File | undefined) => {
    if (!file) return;
    if (file.size > MAX_COOKIE_BYTES) {
      toast.notify({ tone: "danger", title: "File cookie quá lớn", description: "Tối đa 2 MB." });
      return;
    }
    void file.text().then((t) => set("cookiesText", t));
  };

  // --- validation ------------------------------------------------------------------------------
  const validate = (): Errors => {
    const e: Errors = {};
    if (!d.engine) e.engine = "Chọn một engine.";
    else if (engineInfo && engineBlocked(engineInfo, allowExperimental)) e.engine = engineBlocked(engineInfo, allowExperimental) ?? undefined;
    const n = d.name.trim();
    if (!n) e.name = "Nhập tên profile.";
    else if (n.length > 120) e.name = "Tên tối đa 120 ký tự.";
    if (d.proxyMode === "existing" && !d.proxy && !createdProxy) e.proxy = "Chọn một proxy, hoặc chọn “Mạng trực tiếp”.";
    if (d.proxyMode === "paste" && !createdProxy) {
      if (!d.pasteText.trim()) e.paste = "Dán một dòng proxy.";
      else if (pasteParse && !pasteParse.ok) e.paste = pasteParse.error;
      if (d.pasteCountry && !ISO2.test(d.pasteCountry)) e.pasteCountry = "Mã quốc gia 2 chữ cái, ví dụ VN, US.";
    }
    if (!LOCALE_PATTERN.test(d.locale.trim())) e.locale = "Ngôn ngữ có dạng vi-VN hoặc en-US.";
    if (splitUrls(d.startText).length > 10) e.startUrls = "Tối đa 10 trang mở sẵn.";
    if (!d.timezone) e.timezone = "Chọn múi giờ.";
    if (d.geoEnabled) {
      const lat = Number(d.lat);
      const lon = Number(d.lon);
      const acc = Number(d.acc);
      if (d.lat.trim() === "" || !Number.isFinite(lat) || lat < -90 || lat > 90) e.lat = "Vĩ độ từ -90 đến 90.";
      if (d.lon.trim() === "" || !Number.isFinite(lon) || lon < -180 || lon > 180) e.lon = "Kinh độ từ -180 đến 180.";
      if (!Number.isFinite(acc) || acc < 1 || acc > 10000) e.acc = "Độ chính xác từ 1 đến 10000 m.";
    }
    return e;
  };

  const advTabHasError = (t: AdvTabId) => (Object.keys(errors) as ErrorKey[]).some((k) => errors[k] && FIELD_ADV_TAB[k] === t);
  const hasAnyAdvError = (Object.keys(errors) as ErrorKey[]).some((k) => errors[k] && Boolean(FIELD_ADV_TAB[k]));

  const focusFirstError = (e: Errors) => {
    const first = (Object.keys(e) as ErrorKey[]).find((k) => e[k]);
    if (!first) return;
    const targetAdv = FIELD_ADV_TAB[first];
    if (targetAdv) {
      setAdvancedOpen(true);
      setAdvTab(targetAdv);
    }
    window.setTimeout(() => {
      const el = scrollRef.current?.querySelector<HTMLElement>(
        `[data-field="${first}"] input, [data-field="${first}"] textarea, [data-field="${first}"] button`,
      );
      el?.focus();
      el?.scrollIntoView({ block: "center" });
    }, 60);
  };

  // --- reset / close ---------------------------------------------------------------------------
  const resetAll = () => {
    setD(EMPTY);
    setErrors({});
    setApiError(null);
    setCreatedProxy(null);
    setAdvancedOpen(false);
    setAdvTab("browser");
    setProbe(PROBE_IDLE);
    setTemplateId(null);
    setPresetId(null);
    createProfile.reset();
    createProxy.reset();
  };
  const change = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(resetAll, 200);
  };

  // --- submit -----------------------------------------------------------------------------------
  const submit = async (mode: SubmitMode) => {
    if (submitting) return;
    setApiError(null);
    const e = validate();
    setErrors(e);
    if (Object.keys(e).length) {
      focusFirstError(e);
      return;
    }
    if (!d.engine) return;
    setSubmitting(mode);
    try {
      let proxyId: string | undefined;
      if (d.proxyMode === "existing") proxyId = createdProxy?.id ?? d.proxy?.id;
      if (d.proxyMode === "paste") {
        let px = createdProxy;
        if (!px) {
          try {
            px = await createProxy.mutateAsync({
              text: pasteRaw,
              label: d.pasteLabel.trim() || undefined,
              expected_country: d.pasteCountry || undefined,
              exit_policy: d.pastePolicy,
            });
          } catch (err) {
            const field = isApiError(err) ? CODE_FIELD[err.code] : undefined;
            const next = { [field ?? "paste"]: errorMessage(err) } as Errors;
            setErrors(next);
            setApiError(err);
            focusFirstError(next);
            return;
          }
          setCreatedProxy(px);
          // The pasted line may contain a password: drop it now that the proxy exists.
          setD((prev) => ({ ...prev, pasteText: "" }));
        }
        proxyId = px.id;
      }
      const req: ProfileCreateRequest = {
        name: d.name.trim(),
        engine: d.engine,
        target_os: d.targetOs,
        locale: d.locale.trim(),
        timezone: d.timezone,
        tags: cleanTags(d.tags),
        note: d.note,
        initialize_now: true,
      };
      if (d.geoEnabled) req.geolocation = { latitude: Number(d.lat), longitude: Number(d.lon), accuracy: Number(d.acc) };
      if (d.engine === "fingerprint_chromium") req.brand = d.brand;
      if (d.device && d.deviceKey === deviceKeyOf(d.engine, d.targetOs)) req.device = d.device;
      if (presetId) req.preset = presetId;
      const startUrls = splitUrls(d.startText);
      if (startUrls.length) req.start_urls = startUrls;
      if (d.groupId) req.group_id = d.groupId;
      if (isAdmin && d.assigneeId) req.assignee_id = d.assigneeId;
      if (proxyId) req.proxy_id = proxyId;
      // No proxy: go straight to the network, so the profile can be opened at once.
      if (!proxyId && d.allowDirect) req.allow_direct_egress = true;
      if (machine && (machine.host_os === d.targetOs || d.engine === "shardx_chromium" || d.engine.startsWith("aliasmode_"))) {
        req.runtime_mode = "desktop";
        req.home_worker_id = machine.id;
      }
      let created;
      let name = req.name;
      for (let attempt = 0; ; attempt++) {
        try {
          created = await createProfile.mutateAsync({ ...req, name });
          break;
        } catch (err) {
          // An automatic name that is already taken: try the next number.
          if (!d.nameTouched && isApiError(err) && err.code === "name_taken" && attempt < 5) {
            name = bumpName(name);
            continue;
          }
          setApiError(err);
          const field = isApiError(err) ? CODE_FIELD[err.code] : undefined;
          if (field) {
            const next = { [field]: errorMessage(err) } as Errors;
            setErrors(next);
            focusFirstError(next);
          }
          return;
        }
      }
      if (d.cookiesText.trim()) {
        try {
          await api.post(`/profiles/${created.id}/cookies/import`, { text: d.cookiesText });
        } catch (err) {
          toast.notify({ tone: "warning", title: `Đã tạo ${created.name}, nhưng chưa nhập được cookie`, description: errorMessage(err) });
        }
      }
      const m = /(\d+)$/.exec(created.name);
      if (m?.[1]) {
        const used = Number(m[1]);
        setLastNumber((prev) => ({ ...prev, [counterKey]: Math.max(prev[counterKey] ?? 0, used) }));
      }
      if (mode === "again") {
        // Keep engine, folder, tags, assignee, OS, location, device kind; clear the rest and draw a new device.
        toast.notify({ tone: "success", title: `Đã tạo ${created.name}`, description: created.state === "ready" ? "Đã sẵn sàng — bấm Mở bất cứ lúc nào." : "Đang khởi tạo…" });
        setCreatedProxy(null);
        setProbe(PROBE_IDLE);
        const nextDevice = cat ? drawDevice(cat, d.engine, d.targetOs, d.device?.kind ?? d.deviceKind, cat.max_cores[d.engine]) : null;
        setD((prev) => ({ ...prev, name: "", nameTouched: false, note: "", proxy: null, pasteText: "", pasteLabel: "", cookiesText: "", device: nextDevice ?? prev.device }));
        setErrors({});
        createProfile.reset();
        createProxy.reset();
        setAdvancedOpen(false);
        setAdvTab("browser");
        window.setTimeout(() => {
          const el = document.getElementById("cp-name") as HTMLInputElement | null;
          el?.focus();
          el?.select();
        }, 80);
        return;
      }
      change(false);
      if (mode === "open") {
        // Made ready at once: open now. Otherwise wait for the worker's identity job, then open.
        if (created.state === "ready") void runtime.open({ id: created.id, name: created.name });
        else runtime.openWhenReady({ id: created.id, name: created.name });
      } else
        toast.notify({
          tone: "success",
          title: `Đã tạo ${created.name}`,
          description: created.state === "ready" ? "Đã sẵn sàng — bấm Mở bất cứ lúc nào." : "Đang khởi tạo: chờ hệ thống sinh identity và lưu bản đầu tiên.",
        });
    } finally {
      setSubmitting(null);
    }
  };

  // --- templates -------------------------------------------------------------------------------
  const saveTemplate = (name: string) => {
    const t: CreateTemplate = {
      id: newId(),
      name: name.trim().slice(0, 40),
      engine: d.engine,
      targetOs: d.targetOs,
      locale: d.locale,
      timezone: d.timezone,
      geoEnabled: d.geoEnabled,
      lat: d.lat,
      lon: d.lon,
      acc: d.acc,
      brand: d.brand,
      deviceKind: d.device?.kind ?? null,
      groupId: d.groupId,
      tags: d.tags,
    };
    const next = [...templates.filter((x) => x.name !== t.name), t].slice(-20);
    setTemplates(next);
    writePref(TEMPLATES_PREF, next);
    setTemplateId(t.id);
    toast.notify({ tone: "success", title: `Đã lưu mẫu “${t.name}”`, description: "Chỉ lưu trên trình duyệt này." });
  };
  const applyTemplate = (id: string) => {
    const t = templates.find((x) => x.id === id);
    if (!t) return;
    setTemplateId(id);
    setD((prev) => ({
      ...prev,
      engine: t.engine ?? prev.engine,
      engineTouched: t.engine ? true : prev.engineTouched,
      targetOs: t.targetOs,
      locale: t.locale,
      timezone: t.timezone,
      geoEnabled: t.geoEnabled,
      lat: t.lat,
      lon: t.lon,
      acc: t.acc,
      brand: t.brand,
      groupId: t.groupId && groups.some((g) => g.id === t.groupId) ? t.groupId : null,
      tags: t.tags,
      locTouched: true,
      device: null,
      deviceKey: "",
      deviceKind: t.deviceKind ?? null,
    }));
    setErrors({});
  };
  const deleteTemplate = (id: string) => {
    const next = templates.filter((x) => x.id !== id);
    setTemplates(next);
    writePref(TEMPLATES_PREF, next);
    if (templateId === id) setTemplateId(null);
  };

  // One click for a marketplace: OS, brand + OS version, locale, timezone, screen
  // class, start pages and tags in one go. Everything stays editable.
  const applyPreset = (p: MarketplacePreset) => {
    const keepsChrome = d.engine !== null && engineFamily(d.engine) === "chrome" && !(engineInfo && engineBlocked(engineInfo, allowExperimental));
    const engine = keepsChrome ? d.engine : (bestEngine("chrome")?.engine ?? d.engine);
    setD((prev) => ({
      ...prev,
      engine,
      engineTouched: true,
      targetOs: machine ? machine.host_os : p.target_os,
      locale: p.locale,
      timezone: p.timezone,
      brand: p.brand,
      deviceKind: p.device_kind,
      device: null,
      deviceKey: "",
      startText: p.start_urls.join("\n"),
      tags: Array.from(new Set([...prev.tags, ...p.tags])),
      locTouched: true,
    }));
    setPresetId((cur) => (cur === p.id ? null : p.id));
    setErrors({});
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submit("open");
  };

  const geoText = d.geoEnabled ? `${d.lat}, ${d.lon} ± ${d.acc} m` : "Không đặt";
  const family: BrowserFamily = d.engine ? engineFamily(d.engine) : "chrome";
  const ready = !meta.isPending && !machinesQuery.isPending;
  const startCount = splitUrls(d.startText).length;

  // --- basic & advanced sections ---------------------------------------------------------------
  const browserTab = (
    <div className="stack-4">
      <div className="preset-bar" role="group" aria-label="Mẫu theo nền tảng">
        <Sparkles className="template-bar__icon" aria-hidden />
        <span className="template-bar__label">Một bấm theo chợ</span>
        <div className="preset-bar__chips">
          {(presetsQuery.data?.items ?? []).map((p) => (
            <button
              key={p.id}
              type="button"
              className={cx("chip chip--preset", presetId === p.id && "is-on")}
              aria-pressed={presetId === p.id}
              title={`${p.note} · ${p.locale} · ${p.timezone} · ${p.screen_hint}`}
              onClick={() => applyPreset(p)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div className="template-bar">
        <LayoutTemplate className="template-bar__icon" aria-hidden />
        <span className="template-bar__label" id="cp-template-label">
          Mẫu tạo nhanh
        </span>
        {templates.length > 0 ? (
          <Select
            size="sm"
            ariaLabel="Chọn mẫu tạo nhanh"
            placeholder="Chọn mẫu…"
            value={templateId ?? undefined}
            onValueChange={applyTemplate}
            options={templates.map((t) => ({ value: t.id, label: t.name, hint: t.engine ? ENGINE_SHORT[t.engine] : undefined }))}
          />
        ) : (
          <span className="muted small">Chưa có mẫu.</span>
        )}
        {templateId && (
          <IconButton size="sm" label="Xóa mẫu đang chọn" icon={Trash2} variant="ghost" onClick={() => deleteTemplate(templateId)} />
        )}
        <span className="grow" />
        <SaveTemplatePopover onSave={saveTemplate} />
      </div>

      <div data-field="engine">
        <BrowserSystemCard
          engines={engines}
          allowExperimental={allowExperimental}
          value={d.engine}
          onChange={chooseEngine}
          os={d.targetOs}
          onOsChange={(nextOs) => set("targetOs", nextOs)}
          catalog={cat}
          device={d.device}
          onDeviceChange={(v) => set("device", v)}
          brand={d.brand}
          onBrandChange={(v) => set("brand", v)}
          onRandomize={
            d.engine && cat
              ? () => set("device", drawDevice(cat, d.engine!, d.targetOs, d.device?.kind ?? null, cat.max_cores[d.engine!]))
              : undefined
          }
          error={errors.engine ?? errors.targetOs}
        />
      </div>
    </div>
  );

  const proxyTab = (
    <div className="stack-4">
      <Segmented<ProxyMode>
        ariaLabel="Cách gán proxy"
        value={d.proxyMode}
        onValueChange={(v) => {
          setD((prev) => ({ ...prev, proxyMode: v, allowDirect: v === "none" ? true : prev.allowDirect }));
          setErrors((prev) => ({ ...prev, proxy: undefined, paste: undefined, pasteCountry: undefined }));
        }}
        options={[
          { value: "none", label: "Mạng trực tiếp", icon: Globe2 },
          { value: "paste", label: "Dán proxy mới", icon: ClipboardPaste },
          { value: "existing", label: "Chọn proxy có sẵn", icon: Network },
        ]}
      />
      {createdProxy && (
        <InlineAlert tone="info" live={false} title={`Đã thêm proxy ${createdProxy.label}`}>
          Lần tạo trước đã thêm proxy này vào danh sách nhưng chưa tạo được profile; lần bấm tiếp theo sẽ dùng lại nó (không thêm trùng).
        </InlineAlert>
      )}
      {d.proxyMode === "none" && (
        <p className="muted small">
          Ra mạng trực tiếp bằng IP máy này — có thể gắn proxy riêng bất cứ lúc nào sau khi tạo.
        </p>
      )}
      {d.proxyMode === "existing" && !createdProxy && (
        <div className="stack-3">
          <div data-field="proxy">
            <ExistingProxyPicker value={d.proxy} onChange={(p) => set("proxy", p)} error={errors.proxy} active={open} />
          </div>
          <ProxyCheckRow proxyId={d.proxy?.id} />
        </div>
      )}
      {d.proxyMode === "paste" && !createdProxy && (
        <div className="stack-3">
          <Field label="Giao thức proxy" hint="Chọn sẵn để dán nhanh host:port:user:pass không cần gõ tiền tố.">
            {() => (
              <Segmented<ProxyProtocol>
                ariaLabel="Giao thức proxy"
                size="sm"
                value={pasteParse?.ok ? pasteParse.protocol : d.pasteProtocol}
                onValueChange={(v) => set("pasteProtocol", v)}
                options={[
                  { value: "http", label: "HTTP" },
                  { value: "https", label: "HTTPS" },
                  { value: "socks5", label: "SOCKS5" },
                ]}
              />
            )}
          </Field>
          <div data-field="paste">
            <Field
              label="Proxy"
              required
              error={errors.paste}
              hint={
                <>
                  Chọn HTTP / HTTPS / SOCKS5 rồi dán <code>host:port:user:pass</code> hoặc <code>socks5://user:pass@host:port</code>. Mật khẩu được che và mã hóa khi lưu.
                </>
              }
            >
              {(f) => (
                <textarea
                  {...f}
                  className={cx("textarea mono", MASK_SUPPORTED && "textarea--masked")}
                  rows={1}
                  value={d.pasteText}
                  maxLength={600}
                  onChange={(e) => set("pasteText", e.target.value.replace(/\n/g, ""))}
                  autoComplete="off"
                  spellCheck={false}
                  data-1p-ignore
                  data-lpignore="true"
                />
              )}
            </Field>
            {pasteParse && pasteParse.ok && (
              <p className="paste-preview" aria-live="polite">
                <CornerDownRight className="paste-preview__icon" aria-hidden />
                <span className="proto-tag">{PROTOCOL_LABEL[pasteParse.protocol]}</span>
                <span className="mono">
                  {pasteParse.host}:{pasteParse.port}
                </span>
                {pasteParse.username && (
                  <>
                    · user <span className="mono">{pasteParse.username}</span>
                  </>
                )}
                · {pasteParse.hasPassword ? "mật khẩu ••••" : "không mật khẩu"}
              </p>
            )}
          </div>
          <div className="row" data-testid="create-proxy-probe">
            <Button size="sm" variant="secondary" icon={Radar} loading={probe.state === "running"} disabled={!pasteParse || !pasteParse.ok} onClick={() => void runProbe()}>
              Kiểm tra proxy
            </Button>
            <span className={cx("small", probeFresh && probe.state !== "running" && (probe.ok ? "text-success" : "text-danger"), !probeFresh && "muted")} role="status" aria-live="polite">
              {probe.state === "running"
                ? "Đang đo IP thoát…"
                : probeFresh && probe.state === "done" && probe.ok
                  ? `OK · IP ${probe.exitIp ?? "?"} · ${probe.country ?? "không rõ quốc gia"}${probe.timezone ? ` · ${probe.timezone}` : ""} · ${probe.latency ?? "?"} ms`
                  : probeFresh && probe.message
                    ? probe.message
                    : "Kiểm được ngay, chưa cần lưu — sẽ tự điền quốc gia và múi giờ thật của proxy."}
            </span>
          </div>
          <div className="grid-3">
            <Field label="Nhãn" optional hint="Trống = host:port">
              {(f) => <input {...f} className="input" value={d.pasteLabel} maxLength={120} onChange={(e) => set("pasteLabel", e.target.value)} />}
            </Field>
            <div data-field="pasteCountry">
              <Field label="Quốc gia mong đợi" optional error={errors.pasteCountry} hint="Mã 2 chữ, dùng để gợi ý vị trí">
                {(f) => (
                  <input
                    {...f}
                    className="input mono input--short"
                    value={d.pasteCountry}
                    maxLength={2}
                    list="cp-country-codes"
                    onChange={(e) => set("pasteCountry", e.target.value.toUpperCase().replace(/[^A-Z]/g, ""))}
                  />
                )}
              </Field>
              <datalist id="cp-country-codes">
                {COUNTRIES.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.name}
                  </option>
                ))}
              </datalist>
            </div>
            <Field label="Chính sách IP" hint={EXIT_POLICY_HINT[d.pastePolicy]}>
              {(f) => (
                <Select
                  id={f.id}
                  value={d.pastePolicy}
                  onValueChange={(v) => set("pastePolicy", v as ExitPolicy)}
                  options={(Object.keys(EXIT_POLICY_LABEL) as ExitPolicy[]).map((x) => ({ value: x, label: EXIT_POLICY_LABEL[x] }))}
                />
              )}
            </Field>
          </div>
        </div>
      )}
    </div>
  );

  const locationTab = (
    <div className="stack-4">
                {suggestion ? (
            <div className={cx("suggest-chip", suggestionApplied && "is-applied")} role="status">
              <Flag code={suggestion.code} />
              <span>
                <strong>Gợi ý theo proxy</strong> · {suggestion.code}: <span className="mono">{suggestion.timezone}</span> ·{" "}
                <span className="mono">{suggestion.locale}</span> · {suggestion.city}
              </span>
              {suggestionApplied ? (
                <span className="suggest-chip__state">
                  <Check aria-hidden /> Đã áp dụng
                </span>
              ) : (
                <Button size="sm" variant="secondary" icon={Sparkles} onClick={() => applySuggestion(suggestion, true)}>
                  Áp dụng
                </Button>
              )}
            </div>
          ) : (
            <p className="muted small">
              {d.proxyMode === "none" ? "Không có proxy nên không có gợi ý." : "Proxy chưa có quốc gia mong đợi nên chưa gợi ý được."} Có thể chọn nhanh theo
              quốc gia:
            </p>
          )}
          <div className="grid-2">
            <Field label="Chọn nhanh theo quốc gia" optional hint="Điền múi giờ, ngôn ngữ và tọa độ thủ đô.">
              {(f) => (
                <Select
                  id={f.id}
                  placeholder="Chọn quốc gia…"
                  value={undefined}
                  onValueChange={(code) => {
                    const g = countryGeo(code);
                    if (g) applySuggestion(g, true);
                  }}
                  options={COUNTRIES.map((c) => ({ value: c.code, label: `${c.name} (${c.code})`, hint: c.timezone }))}
                />
              )}
            </Field>
            <div data-field="locale">
              <Field label="Ngôn ngữ (locale)" required error={errors.locale} hint="Dạng vi-VN hoặc en-US.">
                {(f) => (
                  <>
                    <input
                      {...f}
                      className="input mono"
                      list="cp-locale-suggestions"
                      value={d.locale}
                      maxLength={20}
                      onChange={(e) => setLoc("locale", e.target.value)}
                      autoComplete="off"
                      spellCheck={false}
                    />
                    <datalist id="cp-locale-suggestions">
                      {LOCALE_SUGGESTIONS.map((l) => (
                        <option key={l.value} value={l.value}>
                          {l.label}
                        </option>
                      ))}
                    </datalist>
                  </>
                )}
              </Field>
            </div>
          </div>
          <div data-field="timezone">
            <TimezonePicker value={d.timezone} onChange={(tz) => setLoc("timezone", tz)} error={errors.timezone} />
          </div>
          <div className="geo-box">
            <label className="switch-row">
              <input type="checkbox" className="switch" checked={d.geoEnabled} onChange={(e) => setLoc("geoEnabled", e.target.checked)} />
              <span>
                <span className="switch-row__label">Đặt vị trí cố định (geolocation)</span>
                <span className="switch-row__hint">Trang web hỏi vị trí sẽ nhận tọa độ này. Tắt = không trả tọa độ cố định.</span>
              </span>
            </label>
            {d.geoEnabled && (
              <div className="grid-3">
                <div data-field="lat">
                  <Field label="Vĩ độ" required error={errors.lat}>
                    {(f) => <input {...f} className="input mono" inputMode="decimal" value={d.lat} onChange={(e) => setLoc("lat", e.target.value)} placeholder="10.7769" />}
                  </Field>
                </div>
                <div data-field="lon">
                  <Field label="Kinh độ" required error={errors.lon}>
                    {(f) => <input {...f} className="input mono" inputMode="decimal" value={d.lon} onChange={(e) => setLoc("lon", e.target.value)} placeholder="106.7009" />}
                  </Field>
                </div>
                <div data-field="acc">
                  <Field label="Độ chính xác (m)" error={errors.acc}>
                    {(f) => <input {...f} className="input mono" inputMode="numeric" value={d.acc} onChange={(e) => setLoc("acc", e.target.value)} />}
                  </Field>
                </div>
              </div>
            )}
          </div>
    </div>
  );

  const fingerprintTab = (
    <div className="stack-4">
                {d.engine && cat && d.device && d.deviceKey === deviceKeyOf(d.engine, d.targetOs) ? (
            <DevicePanel
              catalog={cat}
              engine={d.engine}
              os={d.targetOs}
              value={d.device}
              onChange={(v) => set("device", v)}
              error={errors.device}
              browser={browserLabel(engineInfo, d.brand)}
              desktop={machine !== null}
            />
          ) : catalog.isError ? (
            <InlineAlert tone="warning" live={false} title="Không tải được danh sách cấu hình máy">
              Profile vẫn tạo được: hệ thống sẽ chọn ngẫu nhiên một cấu hình máy phù hợp.
            </InlineAlert>
          ) : (
            <LoadingBlock lines={3} label="Đang tải cấu hình máy…" />
          )}
                {machine !== null ? null : d.engine === "fingerprint_chromium" && d.targetOs !== "linux" ? (
            <InlineAlert tone="info" live={false}>
              Đã đo: trang web thấy tên font của {TARGET_OS_LABEL[d.targetOs]}, không thấy font Linux; canvas, WebGL và âm thanh riêng từng
              profile và cố định qua các lần mở. Hình chữ vẫn do máy chạy vẽ.
            </InlineAlert>
          ) : null}
    </div>
  );

  const extrasTab = (
    <div className="stack-4">
      <div className="stack-3">
        <div className="cookie-bar">
          <span className="field__label">Cookie ban đầu (JSON hoặc Netscape)</span>
          <span className="grow" />
          <input ref={cookieFile} type="file" accept=".json,.txt,application/json,text/plain" hidden onChange={(e) => {
            readCookieFile(e.target.files?.[0]);
            e.target.value = "";
          }} />
          <Button size="sm" variant="secondary" icon={Upload} onClick={() => cookieFile.current?.click()}>
            Chọn file
          </Button>
          {d.cookiesText && (
            <Button size="sm" variant="ghost" onClick={() => set("cookiesText", "")}>
              Xóa
            </Button>
          )}
        </div>
        <textarea
          aria-label="Cookie ban đầu"
          className="textarea mono"
          rows={6}
          value={d.cookiesText}
          maxLength={MAX_COOKIE_BYTES}
          placeholder={'[{"domain": ".facebook.com", "name": "c_user", "value": "…"}]  hoặc nội dung cookies.txt (Netscape)'}
          onChange={(e) => set("cookiesText", e.target.value)}
          spellCheck={false}
          autoComplete="off"
        />
        <p className={cx("small", glance ? (glance.ok ? "text-success" : "text-danger") : "muted")} role="status" aria-live="polite">
          {glance
            ? glance.ok
              ? `Nhận diện ${glance.count} cookie${glance.domains.length ? ` · ${glance.domains.slice(0, 4).join(", ")}${glance.domains.length > 4 ? "…" : ""}` : ""}. Cookie được nạp vào profile ở lần mở đầu tiên.`
              : "Chưa nhận ra định dạng cookie (cần mảng JSON hoặc file cookies.txt Netscape)."
            : "Không bắt buộc. Cookie được mã hóa khi lưu và nạp vào profile ở lần mở đầu tiên."}
        </p>
      </div>
            <div data-field="startUrls">
              <Field label="Trang mở sẵn" optional error={errors.startUrls} hint="Mỗi dòng một trang; tự mở thành tab mỗi lần mở profile (tối đa 10).">
                {(f) => (
                  <textarea
                    {...f}
                    className="textarea mono"
                    rows={2}
                    value={d.startText}
                    placeholder={"facebook.com\nbusiness.facebook.com"}
                    onChange={(e) => set("startText", e.target.value)}
                  />
                )}
              </Field>
            </div>
            <Field label="Ghi chú" optional hint="Không ghi mật khẩu, cookie hay mã 2FA vào đây.">
              {(f) => <textarea {...f} className="textarea" rows={2} maxLength={4000} value={d.note} onChange={(e) => set("note", e.target.value)} />}
            </Field>
    </div>
  );

  const advPanel: Record<AdvTabId, ReactNode> = {
    browser: browserTab,
    location: locationTab,
    fingerprint: fingerprintTab,
    extras: extrasTab,
  };

  const proxySummary: ReactNode =
    createdProxy ? (
      <span className="inline-gap">
        <Flag code={createdProxy.expected_country} /> {createdProxy.label} <span className="muted">(đã thêm)</span>
      </span>
    ) : d.proxyMode === "existing" && d.proxy ? (
      <span className="inline-gap">
        <Flag code={d.proxy.expected_country} /> {d.proxy.label}
      </span>
    ) : d.proxyMode === "paste" && pasteParse?.ok ? (
      <span className="inline-gap">
        <Flag code={d.pasteCountry || null} />
        <span className="proto-tag">{PROTOCOL_LABEL[pasteParse.protocol]}</span>
        <span className="mono">
          {pasteParse.host}:{pasteParse.port}
        </span>
        {probeFresh && probe.state === "done" && (
          <Badge tone={probe.ok ? "success" : "danger"} className="badge--compact">
            {probe.ok ? `OK · ${probe.latency ?? "?"} ms` : "Lỗi"}
          </Badge>
        )}
      </span>
    ) : d.proxyMode === "none" ? (
      <Badge tone="neutral" className="badge--compact">
        Mạng trực tiếp
      </Badge>
    ) : (
      <span className="text-warning">Chưa chọn</span>
    );

  const SummaryRow = ({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) => (
    <button type="button" className="create-summary__row" onClick={onClick}>
      <span className="create-summary__label">{label}</span>
      <span className="create-summary__value">{children}</span>
    </button>
  );

  const ua = engineInfo ? buildPreviewUserAgent({ family, browserVersion: engineInfo.browser_version, os: d.targetOs, brand: d.brand }) : "";

  const openAdv = (t: AdvTabId) => {
    setAdvancedOpen(true);
    setAdvTab(t);
  };

  const focusBasic = (id: string) => {
    window.setTimeout(() => {
      const el = document.getElementById(id) as HTMLElement | null;
      el?.focus();
      el?.scrollIntoView({ block: "nearest" });
    }, 20);
  };

  // --- render ----------------------------------------------------------------------------------
  const advSummaryParts = [
    `${d.locale} · ${d.timezone.split("/").pop() ?? d.timezone}`,
    glance?.ok ? `${glance.count} cookie` : null,
    startCount ? `${startCount} trang` : null,
    d.note.trim() ? "Có ghi chú" : null,
  ].filter(Boolean);

  let content: ReactNode;
  if (meta.isPending) content = <LoadingBlock lines={6} label="Đang tải danh sách engine…" />;
  else if (meta.isError) content = <ErrorState error={meta.error} onRetry={() => void meta.refetch()} title="Không tải được danh sách engine" />;
  else
    content = (
      <div className="stack-4">
        <div className="grid-2">
          <div data-field="name">
            <Field
              label="Tên profile"
              required
              error={errors.name}
              id="cp-name"
              hint={d.nameTouched ? "Duy nhất trong workspace, 1–120 ký tự." : "Đã đặt sẵn tên; gõ để đổi."}
            >
              {(f) => (
                <input
                  {...f}
                  className="input"
                  value={d.name}
                  maxLength={120}
                  onChange={(e) => {
                    set("name", e.target.value);
                    setD((prev) => ({ ...prev, nameTouched: true }));
                  }}
                  autoComplete="off"
                />
              )}
            </Field>
          </div>
          <div data-field="group">
            <FolderPicker value={d.groupId} onChange={(g) => set("groupId", g)} groups={groups} error={errors.group} />
          </div>
        </div>

        <section className="create-basic-card" aria-label="Cấu hình Proxy" id="cp-proxy-section">
          <div className="create-basic-card__head">
            <span className="field__label">Proxy</span>
          </div>
          {proxyTab}
        </section>

        <div className={isAdmin ? "grid-2" : undefined}>
          {isAdmin && (
            <Field label="Người phụ trách" optional>
              {(f) => (
                <Select
                  id={f.id}
                  value={d.assigneeId ?? "__none"}
                  onValueChange={(v) => set("assigneeId", v === "__none" ? null : v)}
                  options={[{ value: "__none", label: "Chưa giao" }, ...assignees.map((o) => ({ value: o.id, label: o.name }))]}
                />
              )}
            </Field>
          )}
          <Field label="Tags" optional hint="Enter hoặc dấu phẩy để thêm.">
            {(f) => (
              <TokenInput
                id={f.id}
                ariaDescribedBy={f["aria-describedby"]}
                value={d.tags}
                onChange={(t) => set("tags", t)}
                suggestions={(overview.data?.tags ?? []).map((t) => ({ value: t.tag, count: t.count }))}
              />
            )}
          </Field>
        </div>

        <div className="create-engine-line">
          <span className="muted small">
            Trình duyệt mặc định:{" "}
            <strong className="text-main">
              {engineInfo ? ENGINE_SHORT[engineInfo.engine] : "Aliasmode 159"} · {TARGET_OS_LABEL[d.targetOs]}
            </strong>
          </span>
          <Button size="sm" variant="ghost" onClick={() => openAdv("browser")}>
            Đổi trình duyệt / Mẫu
          </Button>
        </div>

        <section className="adv-box" aria-label="Tùy chỉnh nâng cao">
          <button
            type="button"
            className="adv-toggle"
            aria-expanded={advancedOpen}
            onClick={() => setAdvancedOpen((v) => !v)}
          >
            {advancedOpen ? <ChevronDown className="adv-toggle__icon" aria-hidden /> : <ChevronRight className="adv-toggle__icon" aria-hidden />}
            <span className="adv-toggle__title">Tùy chỉnh nâng cao</span>
            <span className="adv-toggle__meta">{advSummaryParts.join(" · ")}</span>
            {hasAnyAdvError && (
              <span className="create-tab__err" role="img" aria-label="có lỗi">
                !
              </span>
            )}
          </button>
          {advancedOpen && (
            <div className="adv-box__body">
              <div className="create-tabs create-tabs--sub" role="tablist" aria-label="Tùy chỉnh nâng cao">
                {ADV_TABS.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    id={`cp-tab-${t.id}`}
                    aria-selected={advTab === t.id}
                    aria-controls="cp-tabpanel"
                    className={cx("create-tab", advTab === t.id && "is-active", advTabHasError(t.id) && "has-error")}
                    onClick={() => setAdvTab(t.id)}
                  >
                    <t.icon className="create-tab__icon" aria-hidden />
                    <span>{t.label}</span>
                    {advTabHasError(t.id) && (
                      <span className="create-tab__err" role="img" aria-label="có lỗi">
                        !
                      </span>
                    )}
                  </button>
                ))}
              </div>
              <div className="adv-box__panel" role="tabpanel" id="cp-tabpanel" aria-labelledby={`cp-tab-${advTab}`}>
                {advPanel[advTab]}
              </div>
            </div>
          )}
        </section>
      </div>
    );

  return (
    <Sheet
      open={open}
      onOpenChange={change}
      title="Tạo profile"
      description="Điền tên và proxy rồi bấm Tạo & Mở ngay, hoặc mở Tùy chỉnh nâng cao nếu cần."
      width="min(980px, 95vw)"
      className="create-sheet"
      bodyClassName="create-sheet__body"
      onInteractOutside={(e) => e.preventDefault()}
      onOpenAutoFocus={(e) => {
        // The name is already filled in: select it, so typing replaces it and Enter creates.
        e.preventDefault();
        window.setTimeout(() => {
          const el = document.getElementById("cp-name") as HTMLInputElement | null;
          el?.focus();
          el?.select();
        }, 60);
      }}
      footer={
        <>
          <Button variant="ghost" onClick={() => change(false)}>
            Hủy
          </Button>
          <span className="footer-spacer" />
          <Button variant="secondary" icon={Plus} loading={submitting === "again"} disabled={!ready || (Boolean(submitting) && submitting !== "again")} onClick={() => void submit("again")}>
            Tạo và tạo tiếp
          </Button>
          <Button variant="secondary" loading={submitting === "create"} disabled={!ready || (Boolean(submitting) && submitting !== "create")} onClick={() => void submit("create")}>
            Chỉ tạo
          </Button>
          <Button type="submit" form="create-profile-form" variant="primary" icon={Play} loading={submitting === "open"} disabled={!ready || (Boolean(submitting) && submitting !== "open")}>
            Tạo & Mở ngay
          </Button>
        </>
      }
    >
      <form id="create-profile-form" className="create-studio" ref={scrollRef} onSubmit={onSubmit} noValidate>
        <div className="create-studio__main">
          <div className="create-studio__scroll">
            {content}
            {apiError !== null && <ApiErrorAlert error={apiError} title="Chưa tạo được profile" />}
          </div>
        </div>
        {!meta.isPending && !meta.isError && (
          <aside className="create-summary" aria-label="Tóm tắt cấu hình">
            <div className="create-summary__head">
              <span className="strong">Tóm tắt cấu hình</span>
              <Button size="sm" variant="secondary" icon={Dices} onClick={redrawDevice} disabled={!cat || !d.engine} title="Rút lại một cấu hình máy ngẫu nhiên khác">
                Đổi fingerprint
              </Button>
            </div>
            <div className="create-summary__list">
              <SummaryRow label="Tên · Thư mục" onClick={() => focusBasic("cp-name")}>
                <span className="strong">{d.name.trim() || "Chưa nhập"}</span>
                <span className="muted small block">{group?.name ?? "Chưa xếp thư mục"}</span>
              </SummaryRow>
              <SummaryRow label="Trình duyệt" onClick={() => openAdv("browser")}>
                <span className="inline-gap">
                  {engineInfo
                    ? `${engineFamily(engineInfo.engine) === "fox" ? "Fox" : "Chrome"} ${majorVersion(engineInfo.browser_version)} · ${engineInfo.label}`
                    : "—"}
                </span>
              </SummaryRow>
              <SummaryRow label="Hệ điều hành" onClick={() => openAdv("browser")}>
                {TARGET_OS_LABEL[d.targetOs]}
                {d.device?.os_version ? ` · ${d.device.os_version}` : ""}
              </SummaryRow>
              <SummaryRow label="Proxy" onClick={() => focusBasic("cp-proxy-section")}>
                {proxySummary}
              </SummaryRow>
              <SummaryRow label="Vị trí" onClick={() => openAdv("location")}>
                <span className="mono">
                  {d.locale} · {d.timezone} (UTC{utcOffset(d.timezone)})
                </span>
                <span className="muted small block">{geoText}</span>
              </SummaryRow>
              <SummaryRow label="Thiết bị" onClick={() => openAdv("fingerprint")}>
                <span className="small">{deviceSummary(cat, d.targetOs, d.device, machine !== null)}</span>
              </SummaryRow>
              <SummaryRow label="Cookie · Trang mở sẵn" onClick={() => openAdv("extras")}>
                {glance?.ok ? `${glance.count} cookie` : "Không cookie"} · {startCount ? `${startCount} trang` : "không trang mở sẵn"}
              </SummaryRow>
              {ua && (
                <div className="create-summary__ua" title={ua}>
                  <span className="create-summary__label">User-Agent</span>
                  <span className="mono small">{ua}</span>
                </div>
              )}
            </div>
            {desktop.is_desktop_client && desktop.state === "provisioning" ? (
              <InlineAlert tone="info" live={false} title="Máy đang tải trình duyệt">
                Profile sẽ tự khởi tạo xong ngay khi tải xong.
              </InlineAlert>
            ) : (
              <p className="create-summary__ready">
                <Check aria-hidden /> Sẵn sàng tạo & mở ngay
              </p>
            )}
          </aside>
        )}
      </form>
    </Sheet>
  );
}

function SaveTemplatePopover({ onSave }: { onSave: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  return (
    <RPopover.Root
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (o) setName("");
      }}
    >
      <RPopover.Trigger asChild>
        <Button size="sm" variant="ghost" icon={LayoutTemplate}>
          Lưu làm mẫu
        </Button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover popover--form" align="end" sideOffset={6} collisionPadding={8}>
          <div className="stack-3">
            <label className="field__label" htmlFor="cp-template-name">
              Tên mẫu
            </label>
            <input
              id="cp-template-name"
              className="input input--sm"
              autoFocus
              maxLength={40}
              value={name}
              placeholder="Ví dụ: VN shop · Windows"
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (name.trim()) {
                    onSave(name);
                    setOpen(false);
                  }
                }
              }}
            />
            <p className="field__hint">
              Lưu engine, hệ điều hành, loại máy, ngôn ngữ/múi giờ/vị trí, thư mục và tag. Không lưu tên và proxy. Chỉ lưu trên trình duyệt này.
            </p>
            <div className="row-end">
              <Button
                size="sm"
                variant="primary"
                disabled={!name.trim()}
                onClick={() => {
                  onSave(name);
                  setOpen(false);
                }}
              >
                Lưu mẫu
              </Button>
            </div>
          </div>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}
