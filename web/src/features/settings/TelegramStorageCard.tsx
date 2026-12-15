import { Check, Cloud, QrCode, Send, Unplug, Wifi } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { errorMessage } from "../../api/client";
import {
  useDisconnectTelegramStorage,
  usePollTelegramQr,
  useStartTelegramQr,
  useStorageConfig,
  useSubmitTelegramPassword,
  useTestTelegramStorage,
  useUpdateStorageConfig,
} from "../../api/hooks";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Segmented } from "../../components/Segmented";
import { ApiErrorAlert, InlineAlert, LoadingBlock } from "../../components/States";
import { useToast } from "../../components/Toast";
import { formatNumber } from "../../lib/format";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function TelegramQrModal({
  open,
  onOpenChange,
  savedApiId,
  hasSavedHash,
  onConnected,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  savedApiId: number | null;
  hasSavedHash: boolean;
  onConnected: () => void;
}) {
  const toast = useToast();
  const startQr = useStartTelegramQr();
  const submitPw = useSubmitTelegramPassword();
  const [apiId, setApiId] = useState(savedApiId ? String(savedApiId) : "");
  const [apiHash, setApiHash] = useState("");
  const [loginId, setLoginId] = useState<string | null>(null);
  const [qrDataUri, setQrDataUri] = useState<string | null>(null);
  const [pw, setPw] = useState("");

  useEffect(() => {
    if (savedApiId && !apiId) setApiId(String(savedApiId));
  }, [savedApiId, apiId]);

  const poll = usePollTelegramQr(
    loginId,
    open && Boolean(loginId),
  );
  const status = poll.data?.status ?? (loginId ? "waiting_scan" : null);
  const qrUrl = poll.data?.qr_url ?? startQr.data?.qr_url ?? null;

  useEffect(() => {
    if (!qrUrl) {
      setQrDataUri(null);
      return;
    }
    let alive = true;
    import("qrcode")
      .then((QR) => QR.toString(qrUrl, { type: "svg", errorCorrectionLevel: "M", margin: 1 }))
      .then((svg) => {
        if (alive) setQrDataUri(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [qrUrl]);

  useEffect(() => {
    if (status === "connected" && open) {
      toast.notify({
        tone: "success",
        title: "Đã kết nối Telegram",
        description: poll.data?.user ? `Tài khoản: ${poll.data.user.display_name}` : undefined,
      });
      onConnected();
      onOpenChange(false);
    }
  }, [status, open, poll.data?.user, onConnected, onOpenChange, toast]);

  const handleClose = (next: boolean) => {
    onOpenChange(next);
    if (!next) {
      setLoginId(null);
      setQrDataUri(null);
      setPw("");
      startQr.reset();
      submitPw.reset();
    }
  };

  const onStart = (e: FormEvent) => {
    e.preventDefault();
    const idNum = Number(apiId.trim());
    startQr.mutate(
      {
        api_id: Number.isFinite(idNum) && idNum > 0 ? idNum : undefined,
        api_hash: apiHash.trim() || undefined,
      },
      {
        onSuccess: (res) => setLoginId(res.login_id),
      },
    );
  };

  const onSubmitPw = (e: FormEvent) => {
    e.preventDefault();
    if (!loginId || !pw) return;
    submitPw.mutate({ loginId, password: pw });
  };

  return (
    <Modal open={open} onOpenChange={handleClose} title="Kết nối Telegram bằng mã QR">
      <div className="stack-4">
        <InlineAlert tone="info" live={false}>
          Lấy <code>API ID</code> và <code>API Hash</code> miễn phí tại{" "}
          <a href="https://my.telegram.org" target="_blank" rel="noreferrer">
            my.telegram.org
          </a>{" "}
          (mục API development tools). Khuyến nghị dùng tài khoản Telegram phụ.
        </InlineAlert>

        {!loginId ? (
          <form onSubmit={onStart} className="stack-3">
            <Field label="API ID" required>
              {(f) => (
                <input
                  {...f}
                  type="text"
                  className="input mono"
                  value={apiId}
                  onChange={(e) => setApiId(e.target.value)}
                  placeholder="Ví dụ: 20401234"
                  required
                />
              )}
            </Field>
            <Field label="API Hash" required={!hasSavedHash} hint={hasSavedHash ? "Để trống để dùng lại API Hash đã lưu." : undefined}>
              {(f) => (
                <input
                  {...f}
                  type="password"
                  className="input mono"
                  value={apiHash}
                  onChange={(e) => setApiHash(e.target.value)}
                  placeholder={hasSavedHash ? "•••••••• (đã lưu)" : "32 ký tự hex từ my.telegram.org"}
                  required={!hasSavedHash}
                />
              )}
            </Field>
            {startQr.error && <ApiErrorAlert error={startQr.error} />}
            <div className="modal__foot">
              <Button type="button" variant="ghost" onClick={() => handleClose(false)}>
                Hủy
              </Button>
              <Button type="submit" variant="primary" icon={QrCode} loading={startQr.isPending}>
                Tạo mã QR
              </Button>
            </div>
          </form>
        ) : status === "password_required" ? (
          <form onSubmit={onSubmitPw} className="stack-3">
            <InlineAlert tone="info" live={false}>
              Tài khoản Telegram này bật xác thực 2 bước (Cloud Password). Nhập mật khẩu để hoàn tất kết nối.
            </InlineAlert>
            <Field label="Mật khẩu 2FA Telegram" required>
              {(f) => (
                <input
                  {...f}
                  type="password"
                  className="input"
                  value={pw}
                  onChange={(e) => setPw(e.target.value)}
                  autoFocus
                  required
                />
              )}
            </Field>
            {submitPw.error && <ApiErrorAlert error={submitPw.error} />}
            <div className="modal__foot">
              <Button type="button" variant="ghost" onClick={() => handleClose(false)}>
                Hủy
              </Button>
              <Button type="submit" variant="primary" loading={submitPw.isPending}>
                Xác nhận
              </Button>
            </div>
          </form>
        ) : (
          <div className="stack-3" style={{ alignItems: "center", textAlign: "center" }}>
            {qrDataUri ? (
              <img
                src={qrDataUri}
                alt="Telegram QR Login"
                style={{ width: 220, height: 220, borderRadius: 12, border: "1px solid var(--border)", padding: 8, background: "#fff" }}
              />
            ) : (
              <LoadingBlock lines={4} label="Đang tạo mã QR…" />
            )}
            <p className="small muted">
              Mở Telegram trên điện thoại → <strong>Settings → Devices → Link Desktop Device</strong> → quét mã QR trên.
            </p>
            {(status === "expired" || status === "error") && (
              <InlineAlert tone="danger" live={false}>
                {poll.data?.error || "Mã QR đã hết hạn. Bấm Thử lại để tạo mã mới."}
              </InlineAlert>
            )}
            <div className="modal__foot" style={{ width: "100%" }}>
              <Button type="button" variant="ghost" onClick={() => handleClose(false)}>
                Đóng
              </Button>
              {(status === "expired" || status === "error") && (
                <Button type="button" variant="secondary" onClick={() => setLoginId(null)}>
                  Thử lại
                </Button>
              )}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}

export function TelegramStorageCard() {
  const toast = useToast();
  const cfgQ = useStorageConfig();
  const update = useUpdateStorageConfig();
  const testConn = useTestTelegramStorage();
  const disconnect = useDisconnectTelegramStorage();
  const [qrOpen, setQrOpen] = useState(false);
  const [keepInput, setKeepInput] = useState("3");
  const [chatInput, setChatInput] = useState("me");

  const cfg = cfgQ.data;
  useEffect(() => {
    if (cfg) {
      setKeepInput(String(cfg.keep_versions));
      setChatInput(cfg.telegram_chat_id || "me");
    }
  }, [cfg]);

  if (cfgQ.isLoading) {
    return (
      <section className="card">
        <LoadingBlock lines={4} label="Đang tải cấu hình lưu trữ…" />
      </section>
    );
  }
  if (cfgQ.error || !cfg) {
    return (
      <section className="card">
        <ApiErrorAlert error={cfgQ.error} />
      </section>
    );
  }

  return (
    <section className="card" aria-labelledby="tg-storage-title">
      <div className="card__head">
        <div>
          <h2 className="card__title" id="tg-storage-title">
            <Send className="inline-icon" aria-hidden /> Lưu trữ đám mây (Telegram / S3)
          </h2>
          <p className="muted small">Chọn nơi lưu bản sao snapshot mã hóa của các profile khi đóng.</p>
        </div>
        <Badge tone={cfg.backend === "telegram" ? "success" : "neutral"} dot>
          {cfg.backend === "telegram" ? "Đang dùng Telegram" : "Đang dùng S3 / SeaweedFS"}
        </Badge>
      </div>

      {!cfg.connected ? (
        <div
          style={{
            border: "1.5px solid var(--accent)",
            borderRadius: "var(--r-lg)",
            padding: "20px",
            display: "flex",
            flexDirection: "column",
            gap: "14px",
            background: "var(--surface)",
          }}
        >
          <div className="inline-gap" style={{ gap: 12 }}>
            <span
              style={{
                width: 42,
                height: 42,
                borderRadius: 10,
                background: "var(--bg-subtle)",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Send size={20} />
            </span>
            <div>
              <div style={{ fontWeight: 600, fontSize: 15 }}>Telegram</div>
              <div className="muted small">Kết nối bằng điện thoại</div>
            </div>
          </div>

          <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 8 }}>
            <li className="inline-gap small">
              <Check size={15} style={{ color: "var(--success-fg)" }} /> Quét mã QR bằng Telegram trên điện thoại
            </li>
            <li className="inline-gap small">
              <Check size={15} style={{ color: "var(--success-fg)" }} /> Tệp lớn hơn 1,9 GB tự chia nhỏ rồi ghép lại
            </li>
            <li className="inline-gap small">
              <Check size={15} style={{ color: "var(--success-fg)" }} /> Tự xoá bản cũ, giữ số phiên bản bạn chọn
            </li>
          </ul>

          <Button
            variant="secondary"
            size="md"
            icon={QrCode}
            onClick={() => setQrOpen(true)}
            style={{ width: "100%", justifyContent: "center" }}
          >
            Kết nối Telegram
          </Button>
        </div>
      ) : (
        <div className="stack-4">
          <dl className="dl dl--compact">
            <div className="dl__row">
              <dt>Tài khoản Telegram</dt>
              <dd>
                <strong>{cfg.telegram_display_name}</strong>{" "}
                {cfg.telegram_username && <span className="muted">@{cfg.telegram_username}</span>}
              </dd>
            </div>
            <div className="dl__row">
              <dt>Đã lưu trên Telegram</dt>
              <dd>
                {formatNumber(cfg.objects)} bản · {formatBytes(cfg.total_bytes)}
              </dd>
            </div>
          </dl>

          <Field label="Nơi lưu mặc định cho snapshot mới">
            {() => (
              <Segmented<"s3" | "telegram">
                ariaLabel="Nơi lưu mặc định"
                value={cfg.backend}
                onValueChange={(val) =>
                  update.mutate(
                    { backend: val },
                    {
                      onSuccess: () => toast.notify({ tone: "success", title: `Đã chuyển sang ${val === "telegram" ? "Telegram" : "S3"}` }),
                      onError: (e) => toast.notify({ tone: "danger", title: errorMessage(e) }),
                    },
                  )
                }
                options={[
                  { value: "telegram", label: "Telegram Cloud" },
                  { value: "s3", label: "S3 / SeaweedFS" },
                ]}
              />
            )}
          </Field>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr auto", gap: 10, alignItems: "end" }}>
            <Field label="Giữ số phiên bản (1–50)">
              {(f) => (
                <input
                  {...f}
                  type="number"
                  min={1}
                  max={50}
                  className="input"
                  value={keepInput}
                  onChange={(e) => setKeepInput(e.target.value)}
                />
              )}
            </Field>
            <Field label="Kênh lưu (me = Saved Messages)">
              {(f) => (
                <input
                  {...f}
                  type="text"
                  className="input mono"
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                />
              )}
            </Field>
            <Button
              variant="secondary"
              loading={update.isPending}
              onClick={() =>
                update.mutate(
                  { keep_versions: Number(keepInput) || 3, chat_id: chatInput },
                  {
                    onSuccess: () => toast.notify({ tone: "success", title: "Đã lưu cấu hình Telegram" }),
                    onError: (e) => toast.notify({ tone: "danger", title: errorMessage(e) }),
                  },
                )
              }
            >
              Lưu
            </Button>
          </div>

          <div className="inline-gap">
            <Button
              size="sm"
              variant="secondary"
              icon={Wifi}
              loading={testConn.isPending}
              onClick={() =>
                testConn.mutate(undefined, {
                  onSuccess: (r) => toast.notify({ tone: "success", title: `Telegram OK (${r.display_name})` }),
                  onError: (e) => toast.notify({ tone: "danger", title: errorMessage(e) }),
                })
              }
            >
              Kiểm tra kết nối
            </Button>
            <Button
              size="sm"
              variant="secondary"
              icon={Cloud}
              onClick={() => setQrOpen(true)}
            >
              Đổi tài khoản QR
            </Button>
            <Button
              size="sm"
              variant="danger"
              icon={Unplug}
              loading={disconnect.isPending}
              onClick={() =>
                disconnect.mutate(undefined, {
                  onSuccess: () => toast.notify({ tone: "info", title: "Đã ngắt kết nối Telegram (quay về S3)" }),
                })
              }
            >
              Ngắt kết nối
            </Button>
          </div>
        </div>
      )}

      <TelegramQrModal
        open={qrOpen}
        onOpenChange={setQrOpen}
        savedApiId={cfg.telegram_api_id}
        hasSavedHash={cfg.has_api_credentials}
        onConnected={() => void cfgQ.refetch()}
      />
    </section>
  );
}
