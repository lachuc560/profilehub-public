/*
 * Tạo nhiều profile cùng lúc (POST /profiles/batch, all or none).
 *
 * One proxy line = one profile (or a plain count without proxies). Names are
 * "<tiền tố> NNN". Every profile gets its own random device (DevicePanel's
 * drawDevice, the same catalog as the single form), shown in a preview table
 * before anything is created; "Ngẫu nhiên lại" draws them all again. The
 * country sets the proxies' expected country and the location (timezone,
 * language, position) of every profile.
 */
import { Dices, Layers } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useCreateProfilesBatch, useDeviceCatalog, useMachines, useMeta, useOperators, useProfilesOverview } from "../../api/hooks";
import { useIsAdmin } from "../auth/CurrentUser";
import {
  isAdminOperator,
  type Brand,
  type DeviceKindId,
  type DeviceSpec,
  type EngineId,
  type ExitPolicy,
  type ProfileBatchRequest,
  type TargetOs,
} from "../../api/types";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Segmented } from "../../components/Segmented";
import { Select } from "../../components/Select";
import { Sheet } from "../../components/Sheet";
import { ApiErrorAlert, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { TokenInput } from "../../components/TokenInput";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { COUNTRIES, countryGeo } from "../../lib/geo";
import { EXIT_POLICY_LABEL } from "../../lib/labels";
import { parseProxyLine } from "../../lib/proxyText";
import { cleanTags, padCounter, splitUrls } from "../../lib/text";
import { DEFAULT_TIMEZONE, LOCALE_PATTERN } from "../../lib/timezones";
import { useDesktopClient } from "../shell/useDesktopClient";
import { BrowserSystemCard } from "./BrowserSystemCard";
import { FolderPicker, preferredEngine, TimezonePicker } from "./CreateProfileSheet";
import { deviceSummary, drawDevice } from "./DevicePanel";

const MAX = 100;
/** The pasted lines may hold passwords: shown masked, as in the single form. */
const MASK_SUPPORTED = typeof CSS !== "undefined" && CSS.supports?.("-webkit-text-security", "disc");
const NONE = "__none";
type KindMode = "mixed" | DeviceKindId;

export function BatchCreateSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const isAdmin = useIsAdmin();
  const meta = useMeta();
  const catalog = useDeviceCatalog(open);
  const overview = useProfilesOverview(open);
  const operators = useOperators(open && isAdmin);
  const machinesQuery = useMachines(open);
  const create = useCreateProfilesBatch();
  const toast = useToast();

  const [engine, setEngine] = useState<EngineId | null>(null);
  const [os, setOs] = useState<TargetOs>("windows");
  const [brand, setBrand] = useState<Brand>("Chrome");
  const [kindMode, setKindMode] = useState<KindMode>("mixed");
  const [prefix, setPrefix] = useState("Profile");
  const [start, setStart] = useState("1");
  const [useProxies, setUseProxies] = useState(true);
  const [proxyText, setProxyText] = useState("");
  const [count, setCount] = useState("5");
  const [country, setCountry] = useState<string>("VN");
  const [exitPolicy, setExitPolicy] = useState<ExitPolicy>("static_ip");
  const [locale, setLocale] = useState("vi-VN");
  const [timezone, setTimezone] = useState(DEFAULT_TIMEZONE);
  const [groupId, setGroupId] = useState<string | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [startText, setStartText] = useState("");
  const [assigneeId, setAssigneeId] = useState<string | null>(null);
  const [devices, setDevices] = useState<DeviceSpec[]>([]);
  const [error, setError] = useState<unknown>(null);

  const engines = (meta.data?.engines ?? []).filter((e) => e.role !== "scraping");
  const allowExperimental = meta.data?.allow_experimental_engines ?? false;
  const groups = overview.data?.groups ?? [];
  const assignees = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));
  const machines = (machinesQuery.data?.machines ?? []).filter((m) => m.has_engine && m.owner !== null);
  const desktop = useDesktopClient();
  const defaultMachine =
    (desktop.is_desktop_client && desktop.worker_id ? machines.find((m) => m.id === desktop.worker_id) : undefined) ??
    machines.find((m) => m.mine && m.online) ??
    machines.find((m) => m.mine);
  const localEngines: EngineId[] = defaultMachine?.engines?.length
    ? defaultMachine.engines
    : desktop.is_desktop_client && desktop.engines.length
      ? (desktop.engines as EngineId[])
      : [];
  const cat = catalog.data;

  useEffect(() => {
    if (!open || engine || !engines.length) return;
    const pool = localEngines.length ? engines.filter((e) => localEngines.includes(e.engine)) : engines;
    const first = preferredEngine(pool.length ? pool : engines, allowExperimental);
    if (first) setEngine(first.engine);
  }, [open, engine, engines, allowExperimental, localEngines.join("|")]);

  const lines = useMemo(
    () =>
      proxyText
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean),
    [proxyText],
  );
  const parsed = useMemo(() => lines.map((l) => parseProxyLine(l)), [lines]);
  const badLines = parsed.map((p, i) => (p.ok ? null : `Dòng ${i + 1}: ${p.error}`)).filter(Boolean) as string[];
  const dupLines = useMemo(() => {
    const seen = new Set<string>();
    const dups: number[] = [];
    parsed.forEach((p, i) => {
      if (!p.ok) return;
      if (seen.has(p.key)) dups.push(i + 1);
      seen.add(p.key);
    });
    return dups;
  }, [parsed]);
  const n = useProxies ? lines.length : Math.min(Math.max(Number(count) || 0, 0), MAX);
  const startN = Math.max(Number(start) || 1, 1);
  const names = useMemo(() => Array.from({ length: n }, (_, i) => `${prefix.trim()} ${padCounter(startN + i)}`), [n, prefix, startN]);
  const geo = countryGeo(country);

  // One device per profile; drawn again when the engine, OS, kind or count changes.
  const redraw = () => {
    if (!cat || !engine) return;
    const max = cat.max_cores[engine];
    setDevices(Array.from({ length: n }, () => drawDevice(cat, engine, os, kindMode === "mixed" ? null : kindMode, max)));
  };
  useEffect(redraw, [cat, engine, os, kindMode, n]);

  const problems: string[] = [];
  if (!engine) problems.push("Chọn engine.");
  if (!prefix.trim()) problems.push("Nhập tiền tố tên.");
  if (n < 1) problems.push(useProxies ? "Dán ít nhất một dòng proxy." : "Số lượng từ 1.");
  if (n > MAX) problems.push(`Mỗi lần tối đa ${MAX} profile.`);
  if (useProxies && badLines.length) problems.push(...badLines.slice(0, 3));
  if (useProxies && dupLines.length) problems.push(`Proxy trùng ở dòng ${dupLines.join(", ")}: mỗi proxy chỉ cho một profile.`);
  if (!geo && !LOCALE_PATTERN.test(locale.trim())) problems.push("Ngôn ngữ có dạng vi-VN hoặc en-US.");
  if (splitUrls(startText).length > 10) problems.push("Tối đa 10 trang mở sẵn.");

  const reset = () => {
    setProxyText("");
    setError(null);
    create.reset();
  };
  const change = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(reset, 200);
  };

  const submit = () => {
    if (problems.length || !engine || devices.length !== n) return;
    setError(null);
    const body: ProfileBatchRequest = {
      engine,
      target_os: os,
      locale: geo ? geo.locale : locale.trim(),
      timezone: geo ? geo.timezone : timezone,
      tags: cleanTags(tags),
      note: "",
      exit_policy: exitPolicy,
      start_urls: splitUrls(startText),
      items: names.map((name, i) => ({
        name,
        device: devices[i],
        ...(useProxies ? { proxy_text: lines[i] } : {}),
      })),
    };
    if (geo) {
      body.geolocation = { latitude: geo.lat, longitude: geo.lon, accuracy: 1000 };
      body.proxy_country = geo.code;
    }
    if (engine === "fingerprint_chromium") body.brand = brand;
    if (groupId) body.group_id = groupId;
    if (isAdmin && assigneeId) body.assignee_id = assigneeId;
    if (!useProxies) body.allow_direct_egress = true;
    body.initialize_now = true;
    if (defaultMachine && (defaultMachine.host_os === os || engine === "shardx_chromium")) {
      (body as unknown as Record<string, unknown>).runtime_mode = "desktop";
      (body as unknown as Record<string, unknown>).home_worker_id = defaultMachine.id;
    }
    create.mutate(body, {
      onSuccess: (out) => {
        toast.notify({
          tone: "success",
          title: `Đã tạo ${out.count} profile`,
          description: "Profile đã sẵn sàng để mở (nếu chưa, máy chạy sẽ sinh fingerprint trong giây lát).",
        });
        setStart(String(startN + out.count));
        change(false);
      },
      onError: (e) => setError(e),
    });
  };

  const kinds = cat?.os[os].kinds ?? [];
  let body;
  if (meta.isPending || catalog.isPending) body = <LoadingBlock lines={6} label="Đang tải…" />;
  else if (meta.isError || catalog.isError)
    // A failed load used to fall through to an empty form, which looks like "nothing to
    // choose" instead of "the request failed" (review 20/11, item 6).
    body = (
      <ErrorState
        title="Không tải được cấu hình"
        error={meta.error ?? catalog.error}
        onRetry={() => {
          void meta.refetch();
          void catalog.refetch();
        }}
      />
    );
  else
    body = (
      <div className="batch stack-5">
        <BrowserSystemCard
          engines={engines}
          allowExperimental={allowExperimental}
          value={engine}
          onChange={setEngine}
          os={os}
          onOsChange={setOs}
          catalog={cat}
          brand={brand}
          onBrandChange={setBrand}
        />
        <div className="batch__grid">
          <Field label="Loại máy" hint="“Trộn ngẫu nhiên”: mỗi profile một loại máy khác nhau, theo tỉ lệ máy thật.">
            {(f) => (
              <Select<KindMode>
                id={f.id}
                value={kindMode}
                onValueChange={setKindMode}
                options={[{ value: "mixed", label: "Trộn ngẫu nhiên" }, ...kinds.map((k) => ({ value: k.id as KindMode, label: k.label }))]}
              />
            )}
          </Field>
        </div>

        <div className="batch__grid">
          <Field label="Tiền tố tên" required hint={names[0] ? `Ví dụ: ${names[0]}${names.length > 1 ? ` … ${names[names.length - 1]}` : ""}` : undefined}>
            {(f) => <input {...f} className="input" value={prefix} maxLength={100} onChange={(e) => setPrefix(e.target.value)} />}
          </Field>
          <Field label="Bắt đầu từ số">
            {(f) => <input {...f} className="input mono" inputMode="numeric" value={start} onChange={(e) => setStart(e.target.value.replace(/\D/g, ""))} />}
          </Field>
          <FolderPicker value={groupId} onChange={setGroupId} groups={groups} />
          {isAdmin && (
            <Field label="Người phụ trách" optional>
              {(f) => (
                <Select
                  id={f.id}
                  value={assigneeId ?? NONE}
                  onValueChange={(v) => setAssigneeId(v === NONE ? null : v)}
                  options={[{ value: NONE, label: "Chưa giao" }, ...assignees.map((o) => ({ value: o.id, label: o.name }))]}
                />
              )}
            </Field>
          )}
        </div>
        <div className="batch__grid">
          <Field label="Tags" optional>
            {(f) => <TokenInput id={f.id} value={tags} onChange={setTags} />}
          </Field>
          <Field label="Trang mở sẵn" optional hint="Mỗi dòng một trang; tự mở thành tab mỗi lần mở profile (tối đa 10).">
            {(f) => (
              <textarea
                {...f}
                className="textarea mono"
                rows={2}
                value={startText}
                placeholder={"facebook.com\nbusiness.facebook.com"}
                onChange={(e) => setStartText(e.target.value)}
              />
            )}
          </Field>
        </div>

        <fieldset className="fieldset">
          <legend className="field__label">Proxy</legend>
          <Segmented<"list" | "none">
            ariaLabel="Proxy"
            value={useProxies ? "list" : "none"}
            onValueChange={(v) => setUseProxies(v === "list")}
            options={[
              { value: "list", label: "Dán danh sách (mỗi dòng một profile)" },
              { value: "none", label: "Không dùng proxy" },
            ]}
          />
          {useProxies ? (
            <textarea
              className={cx("textarea mono batch__proxies", MASK_SUPPORTED && "textarea--masked")}
              rows={6}
              spellCheck={false}
              autoComplete="off"
              data-1p-ignore
              data-lpignore="true"
              placeholder={"host:port:user:pass\nsocks5://user:pass@host:port\n…"}
              aria-label="Danh sách proxy, mỗi dòng một proxy"
              value={proxyText}
              onChange={(e) => setProxyText(e.target.value)}
            />
          ) : (
            <Field label="Số lượng" hint={`1–${MAX}. Chạy mạng trực tiếp (không cần proxy), tạo xong mở được ngay.`}>
              {(f) => <input {...f} className="input mono batch__count" inputMode="numeric" value={count} onChange={(e) => setCount(e.target.value.replace(/\D/g, ""))} />}
            </Field>
          )}
        </fieldset>

        <div className="batch__grid">
          <Field label="Quốc gia" hint="Đặt quốc gia của proxy, múi giờ, ngôn ngữ và vị trí cho tất cả profile.">
            {(f) => (
              <Select
                id={f.id}
                value={country || NONE}
                onValueChange={(v) => setCountry(v === NONE ? "" : v)}
                options={[{ value: NONE, label: "Tự nhập múi giờ, ngôn ngữ" }, ...COUNTRIES.map((c) => ({ value: c.code, label: c.name, hint: c.timezone }))]}
              />
            )}
          </Field>
          {useProxies && (
            <Field label="Kiểu IP của proxy">
              {(f) => (
                <Select<ExitPolicy>
                  id={f.id}
                  value={exitPolicy}
                  onValueChange={setExitPolicy}
                  options={(Object.keys(EXIT_POLICY_LABEL) as ExitPolicy[]).map((k) => ({ value: k, label: EXIT_POLICY_LABEL[k] }))}
                />
              )}
            </Field>
          )}
          {!geo && (
            <>
              <Field label="Ngôn ngữ (locale)" required>
                {(f) => <input {...f} className="input mono" value={locale} onChange={(e) => setLocale(e.target.value)} />}
              </Field>
              <TimezonePicker value={timezone} onChange={setTimezone} />
            </>
          )}
        </div>

        <section className="batch__preview" aria-label="Xem trước">
          <div className="batch__preview-head">
            <span className="strong">
              <Layers className="inline-icon" aria-hidden /> Xem trước {n} profile
            </span>
            <Button size="sm" variant="secondary" icon={Dices} onClick={redraw} disabled={!n}>
              Ngẫu nhiên lại cấu hình
            </Button>
          </div>
          {n > 0 && cat ? (
            <div className="batch__table-wrap">
              <table className="batch__table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Tên</th>
                    {useProxies && <th>Proxy</th>}
                    <th>Thiết bị</th>
                  </tr>
                </thead>
                <tbody>
                  {names.slice(0, MAX).map((name, i) => {
                    const p = parsed[i];
                    return (
                      <tr key={i} className={useProxies && p && !p.ok ? "is-bad" : undefined}>
                        <td className="num muted">{i + 1}</td>
                        <td>{name}</td>
                        {useProxies && (
                          <td className="mono small">
                            {p?.ok ? `${p.protocol}://${p.username ? `${p.username}:***@` : ""}${p.host}:${p.port}` : <span className="text-danger">{p?.error}</span>}
                          </td>
                        )}
                        <td className="small">{deviceSummary(cat, os, devices[i] ?? null)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted small">Chưa có profile nào để tạo.</p>
          )}
        </section>

        {problems.length > 0 && n > 0 && (
          <InlineAlert tone="warning" live={false} title="Cần sửa trước khi tạo">
            {problems.map((p) => (
              <span key={p} className="block">
                {p}
              </span>
            ))}
          </InlineAlert>
        )}
        {error !== null && <ApiErrorAlert error={error} title="Chưa tạo được (không profile nào được tạo)" />}
      </div>
    );

  return (
    <Sheet
      open={open}
      onOpenChange={change}
      title="Tạo nhiều profile"
      description="Mỗi profile một proxy và một cấu hình máy ngẫu nhiên riêng. Tạo tất cả hoặc không tạo profile nào."
      width="min(1040px, 94vw)"
      onInteractOutside={(e) => e.preventDefault()}
      footer={
        <>
          <Button variant="ghost" onClick={() => change(false)}>
            Hủy
          </Button>
          <span className="footer-spacer" />
          <Button variant="primary" icon={Layers} loading={create.isPending} disabled={problems.length > 0 || create.isPending} onClick={submit}>
            Tạo {n > 0 ? n : ""} profile
          </Button>
        </>
      }
    >
      {body}
    </Sheet>
  );
}
