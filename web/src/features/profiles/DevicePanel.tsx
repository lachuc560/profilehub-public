/*
 * "Thiết bị & fingerprint" in the create sheet: the machine the profile presents.
 *
 * The device is a kind (laptop, office PC, high-end PC) with concrete values
 * drawn from what real machines of that kind report (GET /device-catalog,
 * backend engines/devices.py). "Ngẫu nhiên" draws again; each value can be
 * changed within the kind. Only what the engine really pins is offered; the
 * per-profile noise (canvas, audio, …) is always on and listed, not toggled.
 */
import { Cpu, Dices, Laptop, Monitor, MonitorCog, ShieldCheck } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Button } from "../../components/Button";
import { Select } from "../../components/Select";
import { cx } from "../../lib/cx";
import type { DeviceCatalog, DeviceKind, DeviceKindId, DeviceSpec, EngineId, TargetOs } from "../../api/types";

const KIND_ICON: Record<DeviceKindId, LucideIcon> = { laptop: Laptop, office: Monitor, highend: MonitorCog };

const FIREFOX_OS_TEXT: Record<TargetOs, string> = {
  windows: "Windows 11",
  macos: "macOS (Firefox báo “10.15” cho mọi bản)",
  linux: "Linux x86_64",
};

const PROTECTIONS: Record<EngineId, string[]> = {
  fingerprint_chromium: [
    "Canvas: nhiễu riêng, cố định",
    "Audio: nhiễu riêng, cố định",
    "WebGL: theo seed",
    "Client rects: nhiễu riêng",
    "Tên font theo hệ điều hành giả lập",
    "Có taskbar như máy thật",
    "WebRTC chỉ qua proxy, không lộ IP",
  ],
  shardx_chromium: [
    "Persona: bản capture thiết bị thật (WebGL max params, WebGPU limits, fonts, TLS)",
    "CreepJS: sạch với persona Windows (đo 20/11/2026)",
    "Thanh cuộn và khử răng cưa vẫn theo máy chạy",
  ],
  aliasmode_chromium: [
    "Catalogue phần cứng đồng bộ theo seed (GPU/WebGPU, CPU, RAM, OS release)",
    "Font pack và locale đồng bộ theo --fingerprint-locale",
    "WebRTC UDP block khi dùng proxy, không lộ IP thật",
    "Đo Pixelscan: Consistent · No masking detected (Chromium 159 prerelease)",
  ],
  aliasmode_firefox: [
    "Canvas & Text: seed cố định theo profile (AliasMode C++)",
    "Audio & WebGL: nhiễu/tham số vá trực tiếp tầng C++",
    "WebRTC: ép đi qua proxy khi dùng proxy, không lộ IP thật",
    "Không giới hạn số phiên chạy đồng thời (MPL-2.0)",
  ],
  chromaphore_chromium: [
    "GPU/WebGPU/Audio/Canvas/Fonts: vá C++ theo --fingerprint-seed",
    "Timezone & Accept-Language khớp theo proxy",
    "WebRTC UDP block khi dùng proxy, không lộ IP thật",
    "Đo Pixelscan: 5/5 Consistent · No masking detected (Chromium 158)",
  ],
};

function pick<T extends { weight: number }>(items: T[]): T {
  const total = items.reduce((s, x) => s + x.weight, 0);
  let r = Math.random() * total;
  for (const x of items) {
    r -= x.weight;
    if (r <= 0) return x;
  }
  return items[items.length - 1]!;
}

function fitsCores(kind: DeviceKind, maxCores: number | null) {
  return maxCores === null || kind.cores.some((c) => c.value <= maxCores);
}

/** A random device of `kindId` (any kind, weighted, when null), within the fleet's CPUs. */
export function drawDevice(
  catalog: DeviceCatalog,
  engine: EngineId,
  os: TargetOs,
  kindId: DeviceKindId | null,
  maxCores: number | null,
): DeviceSpec {
  const c = catalog.os[os];
  const kinds = c.kinds.filter((k) => fitsCores(k, maxCores));
  const kind = (kindId && c.kinds.find((k) => k.id === kindId)) || pick(kinds.length ? kinds : c.kinds);
  const cores = kind.cores.filter((x) => maxCores === null || x.value <= maxCores);
  const screen = pick(kind.screens);
  const pins = catalog.pins[engine];
  return {
    kind: kind.id,
    screen: { width: screen.width, height: screen.height },
    cores: pick(cores.length ? cores : kind.cores).value,
    gpu: pins.includes("gpu") ? pick(kind.gpus).id : null,
    os_version: pins.includes("os_version") ? pick(c.os_versions).id : null,
  };
}

/** `desktop`: the profile runs on a real machine (ADR-006), whose own screen it shows. */
export function deviceSummary(
  catalog: DeviceCatalog | undefined,
  os: TargetOs,
  d: DeviceSpec | null,
  desktop = false,
  pins?: string[],
): string {
  if (!catalog || !d) return "Ngẫu nhiên khi tạo";
  const c = catalog.os[os];
  const kind = c.kinds.find((k) => k.id === d.kind)?.label ?? d.kind;
  const gpu = d.gpu ? c.gpus[d.gpu]?.label : null;
  const ver = d.os_version ? c.os_versions.find((v) => v.id === d.os_version)?.label : null;
  const screen = desktop ? "màn hình theo máy" : `${d.screen.width}×${d.screen.height}`;
  const cores = !pins || pins.includes("cores") ? `${d.cores} nhân` : null;
  return [kind, ver, screen, cores, gpu].filter(Boolean).join(" · ");
}

const screenKey = (s: { width: number; height: number }) => `${s.width}x${s.height}`;

/*
 * Every Select handler below ignores a value that is not one of its options:
 * when the kind changes, Radix Select reports "" for the old value while the
 * options are swapped, and applying it (with this render's device) would undo
 * the device just drawn.
 */

export function DevicePanel({
  catalog,
  engine,
  os,
  value,
  onChange,
  error,
  browser,
  desktop = false,
}: {
  catalog: DeviceCatalog;
  engine: EngineId;
  os: TargetOs;
  value: DeviceSpec;
  onChange: (d: DeviceSpec) => void;
  error?: string;
  /** "Firefox 156" / "Chrome 148" etc., for the read-only browser row. */
  browser: string;
  /** Runs on a real machine (ADR-006): the screen is that machine's, not a choice. */
  desktop?: boolean;
}) {
  const c = catalog.os[os];
  const maxCores = catalog.max_cores[engine];
  const kind = c.kinds.find((k) => k.id === value.kind) ?? c.kinds[0]!;
  const pins = catalog.pins[engine];
  const gpu = value.gpu ? c.gpus[value.gpu] : null;
  return (
    <div className="device" data-field="device">
      <fieldset className="fieldset">
        <legend className="field__label">Loại máy</legend>
        <div className="kind-pick" role="radiogroup" aria-label="Loại máy">
          {c.kinds.map((k) => {
            const Icon = KIND_ICON[k.id];
            const blocked = !fitsCores(k, maxCores);
            return (
              <label key={k.id} className={cx("kind-pick__card", value.kind === k.id && "is-selected", blocked && "is-disabled")}>
                <input
                  type="radio"
                  name="cp-kind"
                  value={k.id}
                  checked={value.kind === k.id}
                  disabled={blocked}
                  onChange={() => onChange(drawDevice(catalog, engine, os, k.id, maxCores))}
                />
                <Icon className="kind-pick__icon" aria-hidden />
                <span className="stack-0">
                  <span className="kind-pick__name">{k.label}</span>
                  <span className="kind-pick__hint">{blocked ? `Máy chạy hiện chỉ có ${maxCores} nhân` : k.hint}</span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>

      <div className="device-card">
        <div className="device-card__head">
          <span className="device-card__title">
            <Cpu className="inline-icon" aria-hidden /> Cấu hình máy
          </span>
          <span className="inline-gap">
            <Button size="sm" variant="ghost" onClick={() => onChange(drawDevice(catalog, engine, os, null, maxCores))}>
              Đổi cả loại máy
            </Button>
            <Button size="sm" variant="secondary" icon={Dices} onClick={() => onChange(drawDevice(catalog, engine, os, value.kind, maxCores))}>
              Ngẫu nhiên
            </Button>
          </span>
        </div>
        <div className="device-card__grid">
          <label className="device-card__label" htmlFor="cp-dev-screen">
            Màn hình
          </label>
          {desktop ? (
            <span className="device-card__value">Theo màn hình thật của máy</span>
          ) : (
            <Select
              id="cp-dev-screen"
              size="sm"
              value={screenKey(value.screen)}
              onValueChange={(v) => {
                const s = kind.screens.find((x) => screenKey(x) === v);
                if (s) onChange({ ...value, screen: { width: s.width, height: s.height } });
              }}
              options={kind.screens.map((s) => ({ value: screenKey(s), label: `${s.width} × ${s.height}` }))}
            />
          )}

          <label className="device-card__label" htmlFor="cp-dev-cores">
            CPU (số luồng)
          </label>
          {pins.includes("cores") ? (
            <Select
              id="cp-dev-cores"
              size="sm"
              value={String(value.cores)}
              onValueChange={(v) => {
                if (kind.cores.some((x) => String(x.value) === v)) onChange({ ...value, cores: Number(v) });
              }}
              options={kind.cores.map((x) => ({
                value: String(x.value),
                label: `${x.value} nhân`,
                disabled: maxCores !== null && x.value > maxCores,
                hint: maxCores !== null && x.value > maxCores ? `máy chạy tối đa ${maxCores}` : undefined,
              }))}
            />
          ) : (
            <span className="device-card__fixed">Engine tự chọn đồng bộ theo seed từ catalogue thiết bị thật</span>
          )}

          <span className="device-card__label">GPU</span>
          {pins.includes("gpu") ? (
            <div className="stack-1">
              <Select
                size="sm"
                ariaLabel="GPU"
                value={value.gpu ?? undefined}
                onValueChange={(v) => {
                  if (kind.gpus.some((g) => g.id === v)) onChange({ ...value, gpu: v });
                }}
                options={kind.gpus.map((g) => ({ value: g.id, label: c.gpus[g.id]?.label ?? g.id }))}
              />
              {gpu && (
                <span className="mono small muted break" title="WebGL vendor / renderer đúng như Firefox báo">
                  {gpu.vendor} · {gpu.renderer}
                </span>
              )}
            </div>
          ) : (
            <span className="device-card__fixed">Engine tự chọn theo seed, cố định cho profile (không có tùy chọn chọn GPU)</span>
          )}

          <span className="device-card__label">Hệ điều hành</span>
          {pins.includes("os_version") ? (
            <Select
              size="sm"
              ariaLabel="Phiên bản hệ điều hành"
              value={value.os_version ?? undefined}
              onValueChange={(v) => {
                if (c.os_versions.some((x) => x.id === v)) onChange({ ...value, os_version: v });
              }}
              options={c.os_versions.map((v) => ({ value: v.id, label: v.label }))}
            />
          ) : (
            <span className="device-card__fixed">
              {engine === "aliasmode_chromium"
                ? "Engine tự chọn đồng bộ theo seed (catalogue phần cứng)"
                : FIREFOX_OS_TEXT[os]}
            </span>
          )}

          <span className="device-card__label">Trình duyệt</span>
          <span className="device-card__fixed">{browser} · đúng phiên bản engine đang chạy</span>
        </div>
        {error && (
          <p className="field__error" role="alert">
            {error}
          </p>
        )}
      </div>

      <div className="protect">
        <span className="protect__title">
          <ShieldCheck className="inline-icon" aria-hidden /> Luôn bật cho mọi profile
        </span>
        <ul className="protect__list">
          {PROTECTIONS[engine].map((p) => (
            <li key={p} className="protect__item">
              {p}
            </li>
          ))}
        </ul>
        <details className="protect__why">
          <summary>Vì sao không có các tùy chọn bật/tắt như một số công cụ khác?</summary>
          <ul>
            <li>Tắt nhiễu Canvas/Audio/WebGL: profile sẽ lộ thông số thật của máy chạy, giống hệt nhau giữa các profile, nên dễ bị liên kết.</li>
            <li>Nhập vendor/renderer GPU tùy ý: chuỗi GPU phải khớp với tham số WebGL của chính GPU đó, nên chỉ chọn trong danh sách ghi từ máy thật.</li>
            <li>Địa chỉ MAC: trang web không đọc được, nên tùy chọn này không có tác dụng.</li>
            <li>RAM: fingerprint-chromium tự chọn theo seed của profile (8, 16 hoặc 32 GB) và giữ cố định.</li>
            <li>Phiên bản trình duyệt: luôn là phiên bản thật của engine; khai báo khác sẽ lệch với tính năng thật của trình duyệt.</li>
          </ul>
        </details>
      </div>
    </div>
  );
}
