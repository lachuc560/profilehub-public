import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useMe } from "../../api/hooks";
import { BrandMark } from "../../components/Brand";
import { ErrorState, LoadingNote } from "../../components/States";
import { DownloadPage } from "../download/DownloadPage";
import { useDesktopClient } from "../shell/useDesktopClient";
import { AuthLayout } from "./AuthLayout";
import { MeContext } from "./CurrentUser";
import { LoginScreen } from "./LoginScreen";
import { MfaEnrollScreen } from "./MfaEnrollScreen";
import { MfaVerifyScreen } from "./MfaVerifyScreen";

/**
 * Decides what to show from GET /auth/me: public Download page on web `/`,
 * login, MFA enrollment, MFA code, or the app.
 */
export function AuthGate({ children, forceLogin = false }: { children: ReactNode; forceLogin?: boolean }) {
  const me = useMe();
  const desktop = useDesktopClient(60000);
  const location = useLocation();
  if (me.isPending) {
    return (
      <div className="splash">
        <BrandMark size={32} />
        <LoadingNote label="Đang kiểm tra phiên đăng nhập…" />
      </div>
    );
  }
  if (me.isError) {
    return (
      <AuthLayout title="Không kết nối được">
        <ErrorState error={me.error} onRetry={() => void me.refetch()} title="Không kiểm tra được phiên đăng nhập" />
      </AuthLayout>
    );
  }
  const data = me.data;
  if (!data) {
    if (!forceLogin && location.pathname === "/") {
      if (!desktop.checked) {
        return (
          <div className="splash">
            <BrandMark size={32} />
            <LoadingNote label="Đang tải…" />
          </div>
        );
      }
      if (!desktop.is_desktop_client) return <DownloadPage />;
    }
    return <LoginScreen />;
  }
  if (!data.mfa.passed) {
    return data.mfa.enabled ? <MfaVerifyScreen me={data} /> : <MfaEnrollScreen me={data} />;
  }
  return <MeContext.Provider value={data}>{children}</MeContext.Provider>;
}
