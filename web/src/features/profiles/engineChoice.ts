import type { EngineId, EngineInfo } from "../../api/types";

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
