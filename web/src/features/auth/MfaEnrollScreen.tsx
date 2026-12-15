import { Copy, KeyRound, LogOut, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useLogout, useMfaConfirm, useMfaEnroll } from "../../api/hooks";
import type { Me, MfaEnrollment } from "../../api/types";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ApiErrorAlert, InlineAlert } from "../../components/States";
import { AuthLayout } from "./AuthLayout";
import { CodeInput } from "./CodeInput";

function groupSeed(seed: string): string[] {
  return seed.replace(/\s+/g, "").match(/.{1,4}/g) ?? [];
}

/**
 * TOTP enrollment. The seed is returned once by the API and kept only in this
 * component's state (never stored, never logged); the QR code is generated
 * locally. Used on first login and from Cài đặt.
 */
export function MfaEnrollPanel({ onEnrolled }: { onEnrolled?: () => void }) {
  const enroll = useMfaEnroll();
  const confirm = useMfaConfirm();
  const [secret, setSecret] = useState<MfaEnrollment | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [qrFailed, setQrFailed] = useState(false);
  const [code, setCode] = useState("");
  const [codeError, setCodeError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const codeRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!secret) return;
    let alive = true;
    // Generated locally; the qrcode library is loaded only on this screen.
    import("qrcode")
      .then((QRCode) => QRCode.toString(secret.otpauth_uri, { type: "svg", errorCorrectionLevel: "M", margin: 1 }))
      .then((svg) => {
        if (alive) setQr(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
      })
      .catch(() => {
        if (alive) setQrFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [secret]);

  // Drop the seed from memory when leaving this screen.
  useEffect(() => () => setSecret(null), []);

  const start = () => {
    enroll.mutate(undefined, {
      onSuccess: (data) => {
        setSecret(data);
        setQr(null);
        setQrFailed(false);
        setCode("");
        enroll.reset();
        window.setTimeout(() => codeRef.current?.focus(), 50);
      },
    });
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (confirm.isPending) return;
    if (code.length !== 6) {
      setCodeError("Mã gồm 6 chữ số.");
      codeRef.current?.focus();
      return;
    }
    setCodeError(null);
    confirm.mutate(code, {
      onSuccess: () => {
        setSecret(null);
        setQr(null);
        onEnrolled?.();
      },
      onError: () => {
        setCode("");
        codeRef.current?.focus();
      },
    });
  };

  const copySeed = async () => {
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(secret.seed);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      setCopied(false);
    }
  };

  if (!secret) {
    return (
      <div className="stack-4">
        <ol className="steps-list">
          <li>Mở ứng dụng xác thực (Google Authenticator, 1Password, Authy…).</li>
          <li>Tạo mã bí mật bên dưới rồi quét mã QR hoặc nhập mã bí mật.</li>
          <li>Nhập mã 6 số mà ứng dụng hiển thị để xác nhận.</li>
        </ol>
        <InlineAlert tone="info" live={false}>
          Mã bí mật chỉ hiện <strong>một lần</strong> trên màn hình này. Không chụp màn hình hay gửi cho người khác.
        </InlineAlert>
        <div aria-live="assertive">{enroll.isError && <ApiErrorAlert error={enroll.error} title="Không tạo được mã bí mật" />}</div>
        <Button variant="primary" icon={KeyRound} loading={enroll.isPending} onClick={start} className="btn--block">
          Tạo mã bí mật
        </Button>
      </div>
    );
  }

  return (
    <form className="stack-4" onSubmit={submit} noValidate>
      <div className="enroll">
        <div className="enroll__qr">
          {qr ? (
            <img src={qr} width={168} height={168} alt="Mã QR chứa mã bí mật để quét bằng ứng dụng xác thực" />
          ) : (
            <span className="enroll__qr-placeholder">{qrFailed ? "Không tạo được QR; nhập mã bí mật thủ công." : "Đang tạo QR…"}</span>
          )}
        </div>
        <div className="enroll__seed">
          <p className="enroll__seed-label" id="seed-label">
            Mã bí mật (nhập thủ công nếu không quét được)
          </p>
          <p className="enroll__seed-value mono" aria-labelledby="seed-label">
            {groupSeed(secret.seed).map((g, i) => (
              <span key={i} className="enroll__seed-group">
                {g}
              </span>
            ))}
          </p>
          <Button size="sm" variant="secondary" icon={Copy} onClick={() => void copySeed()}>
            {copied ? "Đã sao chép" : "Sao chép mã"}
          </Button>
          <span className="sr-only" aria-live="polite">
            {copied ? "Đã sao chép mã bí mật" : ""}
          </span>
        </div>
      </div>
      <Field label="Mã 6 số từ ứng dụng" error={codeError} hint="Mỗi mã chỉ dùng được một lần; nếu bị từ chối, đợi mã mới (30 giây).">
        {(p) => <CodeInput {...p} ref={codeRef} value={code} onChange={setCode} />}
      </Field>
      <div aria-live="assertive">{confirm.isError && <ApiErrorAlert error={confirm.error} title="Chưa bật được xác thực hai lớp" />}</div>
      <div className="row-between">
        <Button variant="ghost" size="sm" onClick={start} loading={enroll.isPending}>
          Tạo mã khác
        </Button>
        <Button type="submit" variant="primary" icon={ShieldCheck} loading={confirm.isPending}>
          Xác nhận và bật
        </Button>
      </div>
    </form>
  );
}

export function MfaEnrollScreen({ me }: { me: Me }) {
  const logout = useLogout();
  return (
    <AuthLayout
      title="Bật xác thực hai lớp"
      subtitle={
        <>
          Tài khoản <strong>{me.operator.email}</strong> cần mã TOTP trước khi vào ProfileHub.
        </>
      }
      footer={
        <Button variant="ghost" size="sm" icon={LogOut} loading={logout.isPending} onClick={() => logout.mutate()}>
          Đăng xuất
        </Button>
      }
    >
      <MfaEnrollPanel />
    </AuthLayout>
  );
}
