import { Compass, Flame, Globe, RefreshCw } from "lucide-react";
import type { Brand, DeviceCatalog, DeviceSpec, EngineId, EngineInfo, TargetOs } from "../../api/types";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { Segmented } from "../../components/Segmented";
import { Select } from "../../components/Select";
import { cx } from "../../lib/cx";
import { TARGET_OS_LABEL } from "../../lib/labels";

export type BrowserFamily = "chrome" | "fox";

const FAMILY_TIE_BREAK: Record<EngineId, number> = {
  aliasmode_chromium: 4,
  chromaphore_chromium: 3,
  shardx_chromium: 2,
  fingerprint_chromium: 1,
  aliasmode_firefox: 4,
};

export function engineFamily(engine: EngineId): BrowserFamily {
  return engine.includes("firefox") ? "fox" : "chrome";
}

export function majorVersion(browserVersion: string): number {
  const m = /^\s*(\d+)/.exec(browserVersion || "");
  return m ? Number(m[1]) : 0;
}

export function sortFamilyEngines(engines: EngineInfo[], family: BrowserFamily): EngineInfo[] {
  return engines
    .filter((e) => engineFamily(e.engine) === family)
    .slice()
    .sort((a, b) => {
      const diff = majorVersion(b.browser_version) - majorVersion(a.browser_version);
      if (diff !== 0) return diff;
      return (FAMILY_TIE_BREAK[b.engine] ?? 0) - (FAMILY_TIE_BREAK[a.engine] ?? 0);
    });
}

export function engineBlockedReason(e: EngineInfo, allowExperimental: boolean): string | null {
  if (!e.enabled_for_new) return "Tạm ngừng tạo mới";
  if (e.readiness === "experimental" && !allowExperimental) return "Đang thử nghiệm";
  return null;
}

function kernelShortLabel(e: EngineInfo, isNewest: boolean): string {
  const maj = majorVersion(e.browser_version);
  const tag =
    e.engine === "aliasmode_chromium" || e.engine === "aliasmode_firefox"
      ? "Aliasmode"
      : e.engine === "chromaphore_chromium"
        ? "Chromaphore"
        : e.engine === "shardx_chromium"
          ? "ShardX"
          : "Fingerprint";
  return `${maj || e.browser_version} · ${isNewest ? `Mới nhất (${tag})` : tag}`;
}

export function buildPreviewUserAgent({
  family,
  browserVersion,
  os,
  brand = "Chrome",
}: {
  family: BrowserFamily;
  browserVersion: string;
  os: TargetOs;
  brand?: Brand;
}): string {
  const maj = majorVersion(browserVersion) || (family === "fox" ? 159 : 159);
  const cleanVer = (browserVersion || "").split("-")[0] || `${maj}.0.0.0`;
  if (family === "fox") {
    const plat =
      os === "macos"
        ? "Macintosh; Intel Mac OS X 10.15; rv:"
        : os === "linux"
          ? "X11; Linux x86_64; rv:"
          : "Windows NT 10.0; Win64; x64; rv:";
    return `Mozilla/5.0 (${plat}${maj}.0) Gecko/20100101 Firefox/${maj}.0`;
  }
  const plat =
    os === "macos"
      ? "Macintosh; Intel Mac OS X 10_15_7"
      : os === "linux"
        ? "X11; Linux x86_64"
        : "Windows NT 10.0; Win64; x64";
  const edgeSuffix = brand === "Edge" ? ` Edg/${cleanVer}` : "";
  return `Mozilla/5.0 (${plat}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${cleanVer} Safari/537.36${edgeSuffix}`;
}

export function BrowserSystemCard({
  engines,
  allowExperimental,
  value,
  onChange,
  os,
  onOsChange,
  osLocked = false,
  osLockNote,
  catalog,
  device,
  onDeviceChange,
  brand = "Chrome",
  onBrandChange,
  onRandomize,
  compact = false,
  error,
}: {
  engines: EngineInfo[];
  allowExperimental: boolean;
  value: EngineId | null;
  onChange: (e: EngineId) => void;
  os: TargetOs;
  onOsChange?: (os: TargetOs) => void;
  osLocked?: boolean;
  osLockNote?: string;
  catalog?: DeviceCatalog;
  device?: DeviceSpec | null;
  onDeviceChange?: (d: DeviceSpec) => void;
  brand?: Brand;
  onBrandChange?: (b: Brand) => void;
  onRandomize?: () => void;
  compact?: boolean;
  error?: string;
}) {
  const selectedEngine = engines.find((e) => e.engine === value) ?? engines[0] ?? null;
  const family: BrowserFamily = selectedEngine ? engineFamily(selectedEngine.engine) : "chrome";

  const chromeEngines = sortFamilyEngines(engines, "chrome");
  const foxEngines = sortFamilyEngines(engines, "fox");
  const familyEngines = family === "fox" ? foxEngines : chromeEngines;

  const newestChrome = chromeEngines.find((e) => !engineBlockedReason(e, allowExperimental)) ?? chromeEngines[0];
  const newestFox = foxEngines.find((e) => !engineBlockedReason(e, allowExperimental)) ?? foxEngines[0];

  const switchFamily = (nextFamily: BrowserFamily) => {
    if (nextFamily === family) return;
    const pool = nextFamily === "fox" ? foxEngines : chromeEngines;
    const pick = pool.find((e) => !engineBlockedReason(e, allowExperimental)) ?? pool[0];
    if (pick) onChange(pick.engine);
  };

  const pins = selectedEngine && catalog ? catalog.pins[selectedEngine.engine] ?? [] : [];
  const osVersions = catalog ? catalog.os[os].os_versions : [];
  const canPickOsVersion = pins.includes("os_version") && Boolean(device) && Boolean(onDeviceChange);

  const uaPreview = selectedEngine
    ? buildPreviewUserAgent({
        family,
        browserVersion: selectedEngine.browser_version,
        os,
        brand,
      })
    : "";

  return (
    <section className="bs-card" aria-label="Trình duyệt và hệ thống">
      <div className="bs-head">
        <Compass className="inline-icon" aria-hidden />
        <span>Trình duyệt &amp; Hệ thống</span>
      </div>

      <div className="bs-grid-2">
        <div className="field">
          <span className="field__label">Trình duyệt</span>
          <div className="bs-family" role="radiogroup" aria-label="Loại trình duyệt">
            <button
              type="button"
              role="radio"
              aria-checked={family === "chrome"}
              className={cx("bs-family__btn", family === "chrome" && "is-selected")}
              disabled={chromeEngines.length === 0}
              onClick={() => switchFamily("chrome")}
            >
              <Globe size={15} aria-hidden />
              <span>Chrome</span>
              {newestChrome && (
                <span className="bs-family__ver">v{majorVersion(newestChrome.browser_version)}</span>
              )}
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={family === "fox"}
              className={cx("bs-family__btn", family === "fox" && "is-selected")}
              disabled={foxEngines.length === 0}
              onClick={() => switchFamily("fox")}
            >
              <Flame size={15} aria-hidden />
              <span>Fox</span>
              {newestFox && <span className="bs-family__ver">v{majorVersion(newestFox.browser_version)}</span>}
            </button>
          </div>
        </div>

        <Field label="Phiên bản nhân" error={error}>
          {(f) => (
            <Select
              id={f.id}
              ariaLabel="Phiên bản nhân"
              value={selectedEngine?.engine ?? ""}
              onValueChange={(v) => {
                if (v) onChange(v as EngineId);
              }}
              options={familyEngines.map((e, idx) => {
                const blocked = engineBlockedReason(e, allowExperimental);
                return {
                  value: e.engine,
                  label: kernelShortLabel(e, idx === 0),
                  disabled: Boolean(blocked),
                  hint: blocked ?? e.browser_version,
                };
              })}
            />
          )}
        </Field>
      </div>

      {!compact && onOsChange && (
        <div className="bs-grid-2" style={{ marginTop: "12px" }}>
          <Field label="Hệ điều hành" hint={osLocked ? osLockNote : undefined}>
            {(f) => (
              <Select<TargetOs>
                id={f.id}
                ariaLabel="Hệ điều hành"
                value={os}
                disabled={osLocked}
                onValueChange={(v) => onOsChange(v)}
                options={(["windows", "macos", "linux"] as TargetOs[]).map((o) => ({
                  value: o,
                  label: TARGET_OS_LABEL[o],
                }))}
              />
            )}
          </Field>

          <Field label="Phiên bản HĐH">
            {(f) =>
              canPickOsVersion && device && onDeviceChange ? (
                <Select
                  id={f.id}
                  ariaLabel="Phiên bản hệ điều hành"
                  value={device.os_version ?? osVersions[0]?.id ?? ""}
                  onValueChange={(v) => {
                    if (osVersions.some((o) => o.id === v)) onDeviceChange({ ...device, os_version: v });
                  }}
                  options={osVersions.map((v) => ({ value: v.id, label: v.label }))}
                />
              ) : (
                <input
                  id={f.id}
                  className="input input--readonly"
                  readOnly
                  value="Tự đồng bộ theo nhân trình duyệt"
                />
              )
            }
          </Field>
        </div>
      )}

      {!compact && selectedEngine?.engine === "fingerprint_chromium" && onBrandChange && (
        <div style={{ marginTop: "12px" }}>
          <Field label="Brand trình duyệt" hint="Thương hiệu mà nhân Fingerprint khai báo.">
            {(f) => (
              <Segmented<Brand>
                id={f.id}
                ariaLabel="Brand"
                value={brand}
                onValueChange={onBrandChange}
                options={[
                  { value: "Chrome", label: "Chrome" },
                  { value: "Edge", label: "Edge" },
                ]}
              />
            )}
          </Field>
        </div>
      )}

      {!compact && uaPreview && (
        <div className="bs-ua">
          <div className="bs-ua__head">
            <span className="field__label">User-Agent</span>
            {onRandomize && (
              <Button size="sm" variant="ghost" icon={RefreshCw} onClick={onRandomize}>
                Đổi ngẫu nhiên
              </Button>
            )}
          </div>
          <p className="bs-ua__text mono">{uaPreview}</p>
        </div>
      )}
    </section>
  );
}
