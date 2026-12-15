import { useCallback, useEffect, useState } from "react";

export interface DesktopClientStatus {
  is_desktop_client: boolean;
  state: "idle" | "provisioning" | "pairing" | "running" | "stopping" | "error";
  worker_id: string | null;
  operator_id: string | null;
  operator_name: string | null;
  engines: string[];
  detected_executables?: string[];
  error: string | null;
  progress_pct?: number | null;
  progress_label?: string | null;
  server_url?: string;
  capacity_slots?: number;
  client_version?: string | null;
}

const DEFAULT_STATUS: DesktopClientStatus = {
  is_desktop_client: false,
  state: "idle",
  worker_id: null,
  operator_id: null,
  operator_name: null,
  engines: [],
  error: null,
  progress_pct: null,
  progress_label: null,
};

export function useDesktopClient(pollMs = 10000) {
  const [status, setStatus] = useState<DesktopClientStatus>(DEFAULT_STATUS);
  const [checked, setChecked] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [checkingUpdate, setCheckingUpdate] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch("/__desktop/status", { cache: "no-store" });
      if (!res.ok) return;
      const ct = res.headers.get("content-type") || "";
      if (!ct.includes("application/json")) return;
      const data = (await res.json()) as Partial<DesktopClientStatus>;
      if (data && data.is_desktop_client) {
        setStatus({
          is_desktop_client: true,
          state: data.state ?? "idle",
          worker_id: data.worker_id ?? null,
          operator_id: data.operator_id ?? null,
          operator_name: data.operator_name ?? null,
          engines: Array.isArray(data.engines) ? data.engines : [],
          detected_executables: Array.isArray(data.detected_executables) ? data.detected_executables : [],
          error: data.error ?? null,
          progress_pct: typeof data.progress_pct === "number" ? data.progress_pct : null,
          progress_label: typeof data.progress_label === "string" ? data.progress_label : null,
          server_url: data.server_url,
          capacity_slots: typeof data.capacity_slots === "number" ? data.capacity_slots : undefined,
          client_version: data.client_version ?? null,
        });
      }
    } catch {
      // Not running inside Desktop Client (regular browser) — keep default false.
    } finally {
      setChecked(true);
    }
  }, []);

  const reconnect = useCallback(async () => {
    setReconnecting(true);
    try {
      const res = await fetch("/__desktop/reconnect", { method: "POST" });
      if (res.ok) {
        const data = (await res.json()) as Partial<DesktopClientStatus>;
        if (data && data.is_desktop_client) {
          setStatus((prev) => ({
            ...prev,
            ...data,
            is_desktop_client: true,
            engines: Array.isArray(data.engines) ? data.engines : prev.engines,
          }));
        }
      }
    } finally {
      setReconnecting(false);
    }
  }, []);

  const updateServerUrl = useCallback(async (serverUrl: string) => {
    setSavingConfig(true);
    try {
      const res = await fetch("/__desktop/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ server_url: serverUrl }),
      });
      const data = (await res.json().catch(() => null)) as
        | (Partial<DesktopClientStatus> & { error?: { message?: string } })
        | null;
      if (!res.ok) {
        throw new Error(data?.error?.message || "Không lưu được địa chỉ máy chủ.");
      }
      if (data && data.is_desktop_client) {
        setStatus((prev) => ({
          ...prev,
          ...data,
          is_desktop_client: true,
          engines: Array.isArray(data.engines) ? data.engines : prev.engines,
        }));
      }
      return data;
    } finally {
      setSavingConfig(false);
    }
  }, []);

  const updateCapacitySlots = useCallback(async (slots: number) => {
    setSavingConfig(true);
    try {
      const res = await fetch("/__desktop/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ capacity_slots: slots }),
      });
      const data = (await res.json().catch(() => null)) as
        | (Partial<DesktopClientStatus> & { error?: { message?: string } })
        | null;
      if (!res.ok) {
        throw new Error(data?.error?.message || "Không lưu được giới hạn slot.");
      }
      if (data && data.is_desktop_client) {
        setStatus((prev) => ({
          ...prev,
          ...data,
          is_desktop_client: true,
          engines: Array.isArray(data.engines) ? data.engines : prev.engines,
        }));
      }
      return data;
    } finally {
      setSavingConfig(false);
    }
  }, []);

  const checkUpdate = useCallback(async () => {
    setCheckingUpdate(true);
    try {
      const res = await fetch("/__desktop/check-update", { method: "POST" });
      const data = (await res.json().catch(() => null)) as
        | { updated?: boolean; version?: string; remote_version?: string; client_version?: string | null; error?: { message?: string } }
        | null;
      if (!res.ok) {
        throw new Error(data?.error?.message || "Không kiểm tra được cập nhật.");
      }
      if (data?.client_version !== undefined) {
        setStatus((prev) => ({ ...prev, client_version: data.client_version ?? prev.client_version }));
      }
      return data;
    } finally {
      setCheckingUpdate(false);
    }
  }, []);

  const intervalMs = status.state === "provisioning" || status.state === "pairing" ? Math.min(pollMs, 1500) : pollMs;

  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => {
      void refresh();
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs, refresh]);

  return {
    ...status,
    checked,
    reconnecting,
    savingConfig,
    checkingUpdate,
    refresh,
    reconnect,
    updateServerUrl,
    updateCapacitySlots,
    checkUpdate,
  };
}
