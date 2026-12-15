import { LogOut, ShieldCheck } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { useLogout, useMfaVerify } from "../../api/hooks";
import type { Me } from "../../api/types";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { ApiErrorAlert } from "../../components/States";
import { AuthLayout } from "./AuthLayout";
import { CodeInput } from "./CodeInput";

export function MfaVerifyScreen({ me }: { me: Me }) {
  const verify = useMfaVerify();
  const logout = useLogout();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLInputElement>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (verify.isPending) return;
    if (code.length !== 6) {
      setError("Mã gồm 6 chữ số.");
      ref.current?.focus();
      return;
    }
    setError(null);
    verify.mutate(code, {
      onError: () => {
        setCode("");
        ref.current?.focus();
      },
    });
  };

  return (
    <AuthLayout
      title="Xác thực hai lớp"
      subtitle={
        <>
          Nhập mã 6 số trong ứng dụng xác thực cho <strong>{me.operator.email}</strong>.
        </>
      }
      footer={
        <Button variant="ghost" size="sm" icon={LogOut} loading={logout.isPending} onClick={() => logout.mutate()}>
          Đăng nhập bằng tài khoản khác
        </Button>
      }
    >
      <form className="stack-4" onSubmit={submit} noValidate>
        <Field label="Mã xác thực" error={error} hint="Mỗi mã chỉ dùng được một lần; nếu bị từ chối, đợi mã mới (30 giây).">
          {(p) => <CodeInput {...p} ref={ref} value={code} onChange={setCode} autoFocus />}
        </Field>
        <div aria-live="assertive">{verify.isError && <ApiErrorAlert error={verify.error} title="Mã không được chấp nhận" />}</div>
        <Button type="submit" variant="primary" icon={ShieldCheck} loading={verify.isPending} className="btn--block">
          Xác nhận
        </Button>
      </form>
    </AuthLayout>
  );
}
