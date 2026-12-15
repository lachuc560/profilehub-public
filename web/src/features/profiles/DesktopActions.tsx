import { Archive, ArrowRightLeft, Cookie, Download, Upload, X } from "lucide-react";
import { useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import {
  exportCookies,
  exportProfileBundle,
  useCancelCookieImport,
  useCookieImports,
  useGroups,
  useImportCookies,
  useImportProfileBundle,
  useMachines,
  useTransferProfile,
} from "../../api/hooks";
import type { ProfileDetail, ProfileImportResponse } from "../../api/types";
import { Field } from "../../components/Field";
import { Button, IconButton } from "../../components/Button";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Select } from "../../components/Select";
import { ApiErrorAlert, InlineAlert } from "../../components/States";
import { useToast } from "../../components/Toast";
import { useCurrentUser } from "../auth/CurrentUser";
import { useDesktopClient } from "../shell/useDesktopClient";
import { formatRelative } from "../../lib/format";
import { TARGET_OS_LABEL } from "../../lib/labels";

/*
 * Desktop profiles (ADR-006, D3): an admin moves a closed profile to another
 * machine of the same OS; cookies go out as a file and come in from one.
 */

export function TransferMachine({ p }: { p: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<string | undefined>(undefined);
  const machines = useMachines(isAdmin && open);
  const transfer = useTransferProfile(p.id);
  const toast = useToast();
  if (!isAdmin || p.runtime_mode !== "desktop" || !p.home_machine) return null;
  const choices = (machines.data?.machines ?? []).filter(
    (m) => m.owner !== null && m.host_os === p.target_os && m.id !== p.home_machine?.id && m.has_engine,
  );
  const busy = p.state !== "ready";
  return (
    <>
      <Button size="sm" variant="ghost" icon={ArrowRightLeft} onClick={() => setOpen(true)} disabled={busy} title={busy ? "Đóng profile trước khi chuyển máy" : undefined}>
        Chuyển máy
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(o) => {
          setOpen(o);
          if (!o) setTarget(undefined);
        }}
        title="Chuyển profile sang máy khác"
        confirmLabel="Chuyển máy"
        danger={false}
        onConfirm={async () => {
          if (!target) throw new Error("Chọn máy nhận profile.");
          const d = await transfer.mutateAsync(target);
          toast.notify({ tone: "success", title: `Đã chuyển ${d.name}`, description: `Từ giờ chỉ mở trên máy của ${d.home_machine?.owner.name ?? "người nhận"}.` });
        }}
      >
        <div className="stack-3">
          <p>
            Hiện ở máy của <strong>{p.home_machine.owner.name}</strong> ({TARGET_OS_LABEL[p.home_machine.host_os]}). Chỉ chuyển sang máy cùng hệ
            điều hành.
          </p>
          {choices.length ? (
            <Select
              ariaLabel="Máy nhận"
              value={target}
              onValueChange={(v) => {
                if (choices.some((m) => m.id === v)) setTarget(v);
              }}
              placeholder="Chọn máy nhận…"
              options={choices.map((m) => ({
                value: m.id,
                label: `Máy của ${m.owner?.name ?? "nhân sự"}${m.online ? "" : " (đang tắt)"}`,
              }))}
            />
          ) : machines.isError ? (
            // A failed machine list used to read as "no suitable machine" (item 6).
            <InlineAlert tone="danger" live={false} title="Không tải được danh sách máy">
              Máy chủ không trả lời. Đóng hộp thoại rồi thử lại; nếu vẫn lỗi, kiểm tra kết nối tới ProfileHub.
            </InlineAlert>
          ) : (
            <InlineAlert tone="warning" live={false} title="Không có máy phù hợp">
              Chưa có máy {TARGET_OS_LABEL[p.target_os]} nào khác được ghép, hoặc máy đó chưa cài engine
              (agent báo engine sau khi cài xong).
            </InlineAlert>
          )}
          <InlineAlert tone="info" live={false}>
            Cookie và dữ liệu đi theo profile. Màn hình, font và giọng đọc sẽ là của máy mới, nên nền tảng thấy như đổi máy: chỉ chuyển khi cần.
          </InlineAlert>
        </div>
      </ConfirmDialog>
    </>
  );
}

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ExportBundleSection({ p }: { p: ProfileDetail }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [includeProxy, setIncludeProxy] = useState(false);
  const [passphrase, setPassphrase] = useState("");
  const [exporting, setExporting] = useState(false);
  if (!p.permissions.can_export_session) return null;
  const busy = p.state !== "ready";

  const doExport = async () => {
    setExporting(true);
    try {
      const { blob, filename } = await exportProfileBundle(p.id, {
        include_proxy: includeProxy,
        passphrase: passphrase.trim() || undefined,
      });
      const safe = p.name.replace(/[^\p{L}\p{N}_-]+/gu, "-").slice(0, 60) || "profile";
      downloadBlob(filename ?? `${safe}.phprofile`, blob);
      toast.notify({
        tone: "success",
        title: "Đã xuất trọn gói profile (.phprofile)",
        description: "Giữ nguyên cookie, localStorage, tab, fingerprint & cấu hình.",
      });
      setPassphrase("");
      setOpen(false);
    } catch (e) {
      toast.notify({ tone: "danger", title: "Chưa xuất được file profile", description: errorMessage(e) });
    } finally {
      setExporting(false);
    }
  };

  return (
    <section className="qp-section">
      <h3 className="qp-section__title">
        <Archive className="qp-section__icon" aria-hidden />
        Chuyển giao trọn gói (.phprofile)
      </h3>
      <p className="muted small">
        Xuất toàn bộ profile (fingerprint, cấu hình, cookie, localStorage, tab, lịch sử...) ra một file <span className="mono">.phprofile</span> để
        chuyển sang người khác hoặc máy ProfileHub khác mà không mất dữ liệu.
      </p>
      <div className="inline-gap">
        <Button
          size="sm"
          icon={Download}
          disabled={busy}
          onClick={() => setOpen(true)}
          title={busy ? "Đóng profile trước khi xuất" : undefined}
        >
          Xuất file .phprofile
        </Button>
      </div>
      <Modal
        open={open}
        onOpenChange={(o) => {
          setOpen(o);
          if (!o) setPassphrase("");
        }}
        title="Xuất trọn gói profile (.phprofile)"
        description="File chứa toàn bộ phiên đăng nhập và cấu hình của profile. Bạn có thể đặt mật khẩu mã hóa nếu gửi qua mạng."
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Hủy
            </Button>
            <Button variant="primary" icon={Download} loading={exporting} onClick={() => void doExport()}>
              Tải file .phprofile
            </Button>
          </>
        }
      >
        <div className="stack-3">
          {p.proxy && (
            <label className="check-row">
              <input
                type="checkbox"
                checked={includeProxy}
                onChange={(e) => setIncludeProxy(e.target.checked)}
              />
              <span className="stack-0">
                <span>Đính kèm cấu hình proxy ({p.proxy.label})</span>
                <span className="muted small">Bao gồm host, port và tài khoản proxy để máy nhận gắn lại ngay.</span>
              </span>
            </label>
          )}
          <Field
            label="Mật khẩu bảo vệ file (tùy chọn)"
            hint="Để trống nếu dùng nội bộ. Nếu đặt mật khẩu, file sẽ được mã hóa AES-256-GCM."
          >
            {(f) => (
              <input
                {...f}
                type="password"
                className="input"
                value={passphrase}
                onChange={(e) => setPassphrase(e.target.value)}
                placeholder="Nhập mật khẩu nếu muốn mã hóa…"
                autoComplete="new-password"
              />
            )}
          </Field>
        </div>
      </Modal>
    </section>
  );
}

const NONE_VALUE = "__none__";

export function ImportBundleDialog({
  open,
  onOpenChange,
  onImported,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onImported?: (res: ProfileImportResponse) => void;
}) {
  const toast = useToast();
  const desktop = useDesktopClient();
  const groups = useGroups();
  const importBundle = useImportProfileBundle();
  const fileRef = useRef<HTMLInputElement>(null);

  const [file, setFile] = useState<File | null>(null);
  const [passphrase, setPassphrase] = useState("");
  const [name, setName] = useState("");
  const [groupId, setGroupId] = useState<string>(NONE_VALUE);
  const [importProxy, setImportProxy] = useState(true);
  const [allowDirect, setAllowDirect] = useState(false);

  const reset = () => {
    setFile(null);
    setPassphrase("");
    setName("");
    setGroupId(NONE_VALUE);
    setImportProxy(true);
    setAllowDirect(false);
    importBundle.reset();
  };

  const handleOpenChange = (o: boolean) => {
    onOpenChange(o);
    if (!o) reset();
  };

  const submit = async () => {
    if (!file) return;
    try {
      const res = await importBundle.mutateAsync({
        file,
        passphrase: passphrase.trim() || undefined,
        name: name.trim() || undefined,
        home_worker_id: desktop.is_desktop_client && desktop.worker_id ? desktop.worker_id : undefined,
        group_id: groupId === NONE_VALUE ? undefined : groupId,
        import_proxy: importProxy,
        allow_direct_egress: allowDirect ? true : undefined,
      });
      toast.notify({
        tone: res.warnings.length ? "warning" : "success",
        title: `Đã nhập profile ${res.profile.name}`,
        description: res.warnings.length
          ? res.warnings.join(" ")
          : res.session_imported
            ? "Đã khôi phục đầy đủ fingerprint, cookie và phiên đăng nhập."
            : "Đã tạo profile theo đúng fingerprint trong file.",
      });
      handleOpenChange(false);
      onImported?.(res);
    } catch {
      // Inline ApiErrorAlert displays exact message
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={handleOpenChange}
      title="Nhập profile trọn gói (.phprofile)"
      description="Khôi phục nguyên vẹn fingerprint, cookie, localStorage, tab và cấu hình từ file .phprofile."
      size="md"
      footer={
        <>
          <Button variant="ghost" onClick={() => handleOpenChange(false)}>
            Hủy
          </Button>
          <Button
            variant="primary"
            icon={Upload}
            disabled={!file}
            loading={importBundle.isPending}
            onClick={() => void submit()}
          >
            Nhập profile
          </Button>
        </>
      }
    >
      <div className="stack-3">
        <div className="field">
          <span className="field__label">File .phprofile *</span>
          <div className="inline-gap">
            <input
              ref={fileRef}
              type="file"
              accept=".phprofile,.zip"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0] ?? null;
                setFile(f);
                e.target.value = "";
              }}
            />
            <Button size="sm" variant="secondary" icon={Upload} onClick={() => fileRef.current?.click()}>
              {file ? "Đổi file khác…" : "Chọn file .phprofile…"}
            </Button>
            {file && <span className="mono small">{file.name}</span>}
          </div>
        </div>

        <Field label="Tên profile mới (tùy chọn)" hint="Để trống sẽ giữ tên gốc trong file (tự thêm hậu tố nếu trùng).">
          {(f) => (
            <input
              {...f}
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Giữ nguyên tên trong file…"
            />
          )}
        </Field>

        <Field label="Mật khẩu giải mã (nếu file có đặt mật khẩu)">
          {(f) => (
            <input
              {...f}
              type="password"
              className="input"
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
              placeholder="Để trống nếu file không mã hóa…"
              autoComplete="off"
            />
          )}
        </Field>

        {(groups.data ?? []).length > 0 && (
          <Field label="Thư mục (tùy chọn)">
            {() => (
              <Select
                ariaLabel="Thư mục"
                value={groupId}
                onValueChange={setGroupId}
                options={[
                  { value: NONE_VALUE, label: "Chưa xếp thư mục" },
                  ...(groups.data ?? []).map((g) => ({ value: g.id, label: g.name })),
                ]}
              />
            )}
          </Field>
        )}

        <label className="check-row">
          <input type="checkbox" checked={importProxy} onChange={(e) => setImportProxy(e.target.checked)} />
          <span className="stack-0">
            <span>Nhập kèm proxy nếu file có đính kèm</span>
            <span className="muted small">Nếu proxy chưa được profile nào dùng, hệ thống tự gắn lại cho profile mới.</span>
          </span>
        </label>

        <label className="check-row">
          <input type="checkbox" checked={allowDirect} onChange={(e) => setAllowDirect(e.target.checked)} />
          <span className="stack-0">
            <span>Cho ra mạng trực tiếp nếu chưa có proxy</span>
          </span>
        </label>

        {importBundle.isError && <ApiErrorAlert error={importBundle.error} title="Không nhập được profile" />}
      </div>
    </Modal>
  );
}

export function CookiesSection({ p }: { p: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const canExport = p.permissions.can_export_session;
  const canImport = isAdmin || p.permissions.can_edit_config;
  const imports = useCookieImports(p.id, canImport);
  const cancel = useCancelCookieImport(p.id);
  const toast = useToast();
  const [exporting, setExporting] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  if (!canExport && !canImport) return null;
  const open = p.state !== "ready";

  const doExport = async () => {
    setExporting(true);
    try {
      const out = await exportCookies(p.id);
      const safe = p.name.replace(/[^\p{L}\p{N}_-]+/gu, "-").slice(0, 60) || "profile";
      download(`cookies-${safe}-r${out.rev ?? 0}.json`, JSON.stringify(out.cookies, null, 2));
      toast.notify({ tone: "success", title: `Đã xuất ${out.cookies.length} cookie`, description: "File chứa phiên đăng nhập: giữ kín, xóa khi dùng xong." });
    } catch (e) {
      toast.notify({ tone: "danger", title: "Chưa xuất được cookie", description: errorMessage(e) });
    } finally {
      setExporting(false);
    }
  };

  return (
    <section className="qp-section">
      <h3 className="qp-section__title">
        <Cookie className="qp-section__icon" aria-hidden />
        Cookie
      </h3>
      <p className="muted small">
        Xuất: cookie của phiên đã lưu gần nhất (định dạng Playwright / Cookie-Editor). Nhập: file JSON hoặc cookies.txt, nạp vào lần mở sau và lưu cùng
        profile từ đó.
      </p>
      <div className="inline-gap">
        {canExport && (
          <Button size="sm" icon={Download} loading={exporting} disabled={open} onClick={() => void doExport()} title={open ? "Đóng profile trước khi xuất" : undefined}>
            Xuất cookies
          </Button>
        )}
        {canImport && (
          <Button size="sm" icon={Upload} onClick={() => setImportOpen(true)}>
            Nhập cookies
          </Button>
        )}
      </div>
      {(imports.data ?? []).length > 0 && (
        <ul className="cookie-imports">
          {(imports.data ?? []).map((i) => (
            <li key={i.id} className="cookie-imports__row">
              <span>
                <strong>{i.count}</strong> cookie · {i.domains.slice(0, 3).join(", ")}
                {i.domains.length > 3 ? ` +${i.domains.length - 3}` : ""}
                <span className="muted small block">
                  Chờ lần mở sau · {i.created_by ?? "?"} · {formatRelative(i.created_at)}
                </span>
              </span>
              <IconButton size="sm" label="Hủy lần nhập này" icon={X} variant="ghost" onClick={() => cancel.mutate(i.id)} />
            </li>
          ))}
        </ul>
      )}
      <ImportDialog p={p} open={importOpen} onOpenChange={setImportOpen} />
    </section>
  );
}

function ImportDialog({ p, open, onOpenChange }: { p: ProfileDetail; open: boolean; onOpenChange: (o: boolean) => void }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const importCookies = useImportCookies(p.id);
  const toast = useToast();
  const close = (o: boolean) => {
    if (!o) {
      setText("");  // cookie values never linger in the page
      setError(null);
    }
    onOpenChange(o);
  };
  const submit = async () => {
    setError(null);
    try {
      const r = await importCookies.mutateAsync(text);
      toast.notify({ tone: "success", title: `Đã nhận ${r.count} cookie`, description: "Nạp vào trình duyệt ở lần mở sau." });
      close(false);
    } catch (e) {
      setError(e);
    }
  };
  return (
    <Modal
      open={open}
      onOpenChange={close}
      title={`Nhập cookies cho ${p.name}`}
      size="md"
      modalLock
      footer={
        <>
          <Button variant="secondary" onClick={() => close(false)}>
            Hủy
          </Button>
          <Button variant="primary" loading={importCookies.isPending} disabled={!text.trim()} onClick={() => void submit()}>
            Nhập
          </Button>
        </>
      }
    >
      <div className="stack-3">
        <p className="muted small">
          Dán JSON (Playwright, Cookie-Editor, EditThisCookie) hoặc nội dung cookies.txt, hoặc chọn file. Cookie được mã hóa trên máy chủ và nạp vào trình
          duyệt ở lần mở sau{p.state !== "ready" ? " (profile đang mở: đóng rồi mở lại)" : ""}.
        </p>
        <textarea
          className="textarea mono small"
          rows={10}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder='[{"name": "...", "value": "...", "domain": ".example.com", "path": "/"}]'
          aria-label="Cookie"
          spellCheck={false}
          autoComplete="off"
        />
        <div className="inline-gap">
          <input
            ref={fileRef}
            type="file"
            accept=".json,.txt,application/json,text/plain"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void f.text().then(setText);
              e.target.value = "";
            }}
          />
          <Button size="sm" variant="ghost" icon={Upload} onClick={() => fileRef.current?.click()}>
            Chọn file…
          </Button>
        </div>
        {error !== null && <ApiErrorAlert error={error} title="Chưa nhập được" />}
      </div>
    </Modal>
  );
}
