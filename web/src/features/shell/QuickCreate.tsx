/* "Tạo nhanh": one click, no form. A new profile with everything chosen for the person (this
 * machine, its best browser, no proxy = direct network), ready at once, and then opened. */
import { Zap } from "lucide-react";
import { useState } from "react";
import { isApiError, errorMessage } from "../../api/client";
import { useCreateProfile, useMachines, useMeta, useProfilesOverview } from "../../api/hooks";
import type { EngineId, ProfileCreateRequest } from "../../api/types";
import { Button } from "../../components/Button";
import { useToast } from "../../components/Toast";
import { padCounter } from "../../lib/text";
import { DEFAULT_TIMEZONE } from "../../lib/timezones";
import { engineFamily } from "../profiles/BrowserSystemCard";
import { engineBlocked, preferredEngine } from "../profiles/engineChoice";
import { useRuntime } from "../runtime/RuntimeProvider";
import { useDesktopClient } from "./useDesktopClient";

export function useQuickCreate() {
  const meta = useMeta();
  const machinesQuery = useMachines(true);
  const overview = useProfilesOverview(true);
  const createProfile = useCreateProfile();
  const runtime = useRuntime();
  const toast = useToast();
  const desktop = useDesktopClient(30000);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const machines = (machinesQuery.data?.machines ?? []).filter((m) => m.has_engine && m.owner !== null);
      const machine =
        (desktop.is_desktop_client && desktop.worker_id ? machines.find((m) => m.id === desktop.worker_id) : undefined) ??
        machines.find((m) => m.mine && m.online) ??
        machines.find((m) => m.mine);
      const allow = meta.data?.allow_experimental_engines ?? false;
      const usable = (meta.data?.engines ?? []).filter((e) => e.role !== "scraping" && !engineBlocked(e, allow));
      const local: EngineId[] = machine?.engines?.length ? machine.engines : desktop.is_desktop_client ? (desktop.engines as EngineId[]) : [];
      const onMachine = local.length ? usable.filter((e) => local.includes(e.engine)) : usable;
      const pool = onMachine.length ? onMachine : usable;
      const chrome = pool.filter((e) => engineFamily(e.engine) === "chrome");
      const engine = preferredEngine(chrome.length ? chrome : pool, allow);
      if (!engine) {
        toast.notify({ tone: "danger", title: "Chưa có engine sẵn sàng", description: "Máy chưa có nhân trình duyệt nào dùng được." });
        return;
      }
      let number = (overview.data?.views.all ?? 0) + 1;
      const req: ProfileCreateRequest = {
        name: `Profile ${padCounter(number)}`,
        engine: engine.engine,
        target_os: machine?.host_os ?? "windows",
        locale: "vi-VN",
        timezone: DEFAULT_TIMEZONE,
        tags: [],
        note: "",
        allow_direct_egress: true,
        initialize_now: true,
        ...(machine ? { runtime_mode: "desktop" as const, home_worker_id: machine.id } : {}),
      };
      for (let attempt = 0; ; attempt++) {
        try {
          const created = await createProfile.mutateAsync(req);
          const target = { id: created.id, name: created.name };
          if (created.state === "ready") void runtime.open(target);
          else runtime.openWhenReady(target);
          return;
        } catch (err) {
          if (isApiError(err) && err.code === "name_taken" && attempt < 5) {
            number += 1;
            req.name = `Profile ${padCounter(number)}`;
            continue;
          }
          toast.notify({ tone: "danger", title: "Chưa tạo được profile", description: errorMessage(err) });
          return;
        }
      }
    } finally {
      setBusy(false);
    }
  };

  return {
    run,
    busy,
    disabled: !meta.data || machinesQuery.isPending,
  };
}

export function QuickCreateButton() {
  const { run, busy, disabled } = useQuickCreate();
  return (
    <Button
      variant="secondary"
      icon={Zap}
      loading={busy}
      disabled={disabled}
      onClick={() => void run()}
      title="Tạo nhanh 1 profile và mở trình duyệt ngay (không cần cấu hình)"
    >
      Tạo nhanh
    </Button>
  );
}
