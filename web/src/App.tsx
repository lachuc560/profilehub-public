import { ShieldAlert, SearchX } from "lucide-react";
import { lazy, Suspense, type ReactNode } from "react";
import { Link, Navigate, Route, Routes } from "react-router-dom";
import { AuthGate } from "./features/auth/AuthGate";
import { useIsAdmin } from "./features/auth/CurrentUser";
import { DownloadPage } from "./features/download/DownloadPage";
import { ProfilesPage } from "./features/profiles/ProfilesPage";
import { AppShell, PageHeader } from "./features/shell/AppShell";
import { EmptyState, LoadingBlock } from "./components/States";
import { ToastProvider } from "./components/Toast";
import { TooltipProvider } from "./components/Tooltip";
import { UiProvider } from "./lib/ui";

// Secondary pages load on demand; Profiles (the daily screen) ships in the main chunk.
const ProxiesPage = lazy(() => import("./features/proxies/ProxiesPage").then((m) => ({ default: m.ProxiesPage })));
const OperatorsPage = lazy(() => import("./features/operators/OperatorsPage").then((m) => ({ default: m.OperatorsPage })));
const AuditPage = lazy(() => import("./features/audit/AuditPage").then((m) => ({ default: m.AuditPage })));
const SettingsPage = lazy(() => import("./features/settings/SettingsPage").then((m) => ({ default: m.SettingsPage })));
const RemotePage = lazy(() => import("./features/remote/RemotePage").then((m) => ({ default: m.RemotePage })));
const MachinesPage = lazy(() => import("./features/machines/MachinesPage").then((m) => ({ default: m.MachinesPage })));
const SystemMonitorPage = lazy(() => import("./features/monitor/SystemMonitorPage").then((m) => ({ default: m.SystemMonitorPage })));

function PageFallback() {
  return (
    <div className="page">
      <div className="card">
        <LoadingBlock lines={6} label="Đang tải trang…" />
      </div>
    </div>
  );
}

function AdminOnly({ children }: { children: ReactNode }) {
  const isAdmin = useIsAdmin();
  if (isAdmin) return <>{children}</>;
  return (
    <>
      <PageHeader title="Không có quyền" />
      <div className="page">
        <EmptyState icon={ShieldAlert} title="Trang này chỉ dành cho quản trị viên">
          Tài khoản của bạn là nhân viên. Liên hệ quản trị nếu bạn cần quyền này.
        </EmptyState>
      </div>
    </>
  );
}

function NotFound() {
  return (
    <>
      <PageHeader title="Không tìm thấy trang" />
      <div className="page">
        <EmptyState
          icon={SearchX}
          title="Đường dẫn này không tồn tại"
          action={
            <Link to="/profiles" className="btn btn--secondary btn--md">
              Về danh sách profile
            </Link>
          }
        >
          Kiểm tra lại địa chỉ hoặc quay về trang chính.
        </EmptyState>
      </div>
    </>
  );
}

export function App() {
  return (
    <UiProvider>
      <TooltipProvider delayDuration={300} skipDelayDuration={150}>
        <ToastProvider>
          <Routes>
            <Route path="/download" element={<DownloadPage />} />
            <Route
              path="/login"
              element={
                <AuthGate forceLogin>
                  <Navigate to="/profiles" replace />
                </AuthGate>
              }
            />
            <Route
              path="/*"
              element={
                <AuthGate>
                  <AppShell>
                    <Suspense fallback={<PageFallback />}>
                      <Routes>
                        <Route path="/" element={<Navigate to="/profiles" replace />} />
                        {/* One route so the list keeps its state while the quick panel opens/closes. */}
                        <Route path="/profiles/*" element={<ProfilesPage />} />
                        <Route path="/proxies" element={<ProxiesPage />} />
                        <Route path="/remote" element={<RemotePage />} />
                        <Route path="/remote/:runtimeId" element={<RemotePage />} />
                        <Route
                          path="/machines"
                          element={
                            <AdminOnly>
                              <MachinesPage />
                            </AdminOnly>
                          }
                        />
                        <Route
                          path="/monitor"
                          element={
                            <AdminOnly>
                              <SystemMonitorPage />
                            </AdminOnly>
                          }
                        />
                        <Route
                          path="/operators"
                          element={
                            <AdminOnly>
                              <OperatorsPage />
                            </AdminOnly>
                          }
                        />
                        <Route
                          path="/activity"
                          element={
                            <AdminOnly>
                              <AuditPage />
                            </AdminOnly>
                          }
                        />
                        <Route path="/settings" element={<SettingsPage />} />
                        <Route path="*" element={<NotFound />} />
                      </Routes>
                    </Suspense>
                  </AppShell>
                </AuthGate>
              }
            />
          </Routes>
        </ToastProvider>
      </TooltipProvider>
    </UiProvider>
  );
}
