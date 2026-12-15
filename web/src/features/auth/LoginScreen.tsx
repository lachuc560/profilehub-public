import { Download, LogIn } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useClientInstallers, useLogin } from "../../api/hooks";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ApiErrorAlert } from "../../components/States";
import { useDesktopClient } from "../shell/useDesktopClient";
import { AuthLayout } from "./AuthLayout";

export function LoginScreen() {
  const login = useLogin();
  const desktop = useDesktopClient(60000);
  const installers = useClientInstallers(desktop.checked && !desktop.is_desktop_client);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<{ email?: string; password?: string }>({});
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (login.isPending) return;
    const next: typeof errors = {};
    if (!email.trim()) next.email = "Nhập email công việc.";
    if (!password) next.password = "Nhập mật khẩu.";
    setErrors(next);
    if (next.email) return emailRef.current?.focus();
    if (next.password) return passwordRef.current?.focus();
    login.mutate({ email: email.trim(), password });
  };

  return (
    <AuthLayout title="Đăng nhập" subtitle="Dùng tài khoản do quản trị viên cấp cho bạn.">
      <form className="stack-4" onSubmit={submit} noValidate>
        <Field label="Email" error={errors.email}>
          {(p) => (
            <input
              {...p}
              ref={emailRef}
              className="input"
              type="email"
              autoComplete="username"
              inputMode="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (errors.email) setErrors((x) => ({ ...x, email: undefined }));
              }}
              autoFocus
            />
          )}
        </Field>
        <Field label="Mật khẩu" error={errors.password}>
          {(p) => (
            <input
              {...p}
              ref={passwordRef}
              className="input"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (errors.password) setErrors((x) => ({ ...x, password: undefined }));
              }}
            />
          )}
        </Field>
        <div aria-live="assertive">{login.isError && <ApiErrorAlert error={login.error} title="Không đăng nhập được" />}</div>
        <Button type="submit" variant="primary" icon={LogIn} loading={login.isPending} className="btn--block">
          Đăng nhập
        </Button>
      </form>
      {desktop.checked && !desktop.is_desktop_client && (installers.data?.length ?? 0) > 0 && (
        <div className="login-downloads">
          <span className="muted small">Tải ứng dụng máy tính:</span>
          <div className="login-downloads__links">
            {installers.data
              ?.filter((i) => i.id === "windows-exe" || i.id === "macos-zip")
              .map((i) => (
                <a key={i.id} href={i.download_url} download={i.filename} className="btn btn--secondary btn--sm">
                  <Download className="btn__icon" aria-hidden />
                  {i.id === "windows-exe" ? "Windows (.exe)" : "macOS"}
                </a>
              ))}
          </div>
          <Link to="/download" className="login-downloads__more">
            Xem trang tải xuống đầy đủ →
          </Link>
        </div>
      )}
    </AuthLayout>
  );
}
