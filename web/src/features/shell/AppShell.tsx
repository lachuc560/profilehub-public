import { Copy, Download, FlaskConical, Monitor, X } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { formatInstallerMb, useClientInstallers, useMeta } from "../../api/hooks";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Dialog";
import { useToast } from "../../components/Toast";
import { useHotkeys } from "../../lib/hotkeys";
import { readSessionFlag, writeSessionFlag } from "../../lib/prefs";
import { useUi } from "../../lib/ui";
import { CommandPalette } from "../palette/CommandPalette";
import { RuntimeProvider } from "../runtime/RuntimeProvider";
import { ShortcutsDialog } from "./ShortcutsDialog";
import { Sidebar } from "./Sidebar";
import { useDesktopClient } from "./useDesktopClient";

export { PageHeader } from "./Topbar";

const BatchCreateSheet = lazy(() => import("../profiles/BatchCreateSheet").then((m) => ({ default: m.BatchCreateSheet })));
const CreateProfileSheet = lazy(() => import("../profiles/CreateProfileSheet").then((m) => ({ default: m.CreateProfileSheet })));
const ImportBundleDialog = lazy(() => import("../profiles/DesktopActions").then((m) => ({ default: m.ImportBundleDialog })));

/** Moves focus to the page heading when the top-level section changes. */
function useSectionFocus() {
  const { pathname } = useLocation();
  const section = pathname.split("/")[1] ?? "";
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    document.getElementById("page-title")?.focus({ preventScroll: false });
  }, [section]);
}

function FixtureBanner() {
  const meta = useMeta();
  const [hidden, setHidden] = useState(() => readSessionFlag("fixtureBannerHidden"));
  if (!meta.data?.has_fixture_data || hidden) return null;
  return (
    <div className="fixture-banner" role="note">
      <FlaskConical className="fixture-banner__icon" aria-hidden />
      <p className="fixture-banner__text">
        <strong>Dữ liệu mẫu (fixture)</strong>: trạng thái không đến từ runtime thật. Các dòng có nhãn “Mẫu” do script DEV sinh ra.
      </p>
      <button
        type="button"
        className="fixture-banner__close"
        aria-label="Ẩn thông báo dữ liệu mẫu trong phiên này"
        onClick={() => {
          writeSessionFlag("fixtureBannerHidden", true);
          setHidden(true);
        }}
      >
        <X aria-hidden />
      </button>
    </div>
  );
}

function DesktopAppBanner() {
  const desktop = useDesktopClient(30000);
  const installers = useClientInstallers(desktop.checked && !desktop.is_desktop_client);
  const toast = useToast();
  const [hidden, setHidden] = useState(() => readSessionFlag("desktopBannerHidden"));
  const [guideOpen, setGuideOpen] = useState(false);

  if (!desktop.checked || desktop.is_desktop_client || hidden) return null;

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const items = installers.data ?? [];
  const winExe = items.find((i) => i.id === "windows-exe") ?? items.find((i) => i.id === "windows-zip");
  const macZip = items.find((i) => i.id === "macos-zip");
  const isMac = typeof navigator !== "undefined" && /Mac|Macintosh/i.test(navigator.userAgent);
  const primary = isMac ? (macZip ?? winExe) : (winExe ?? macZip);
  const secondary = isMac ? winExe : macZip;

  return (
    <>
      <div className="desktop-banner" role="note">
        <Monitor className="desktop-banner__icon" aria-hidden />
        <p className="desktop-banner__text">
          <strong>Đang xem trên trình duyệt Web.</strong> Để mở và chạy trình duyệt antidetect trên máy này, hãy mở bằng ứng dụng{" "}
          <strong>ProfileHub Desktop</strong>.
        </p>
        <div className="desktop-banner__actions">
          {primary && (
            <a href={primary.download_url} download={primary.filename} className="btn btn--primary btn--sm">
              <Download className="btn__icon" aria-hidden />
              {primary.id === "macos-zip" ? "Tải macOS" : "Tải Windows (.exe)"}
            </a>
          )}
          {secondary && (
            <a href={secondary.download_url} download={secondary.filename} className="btn btn--primary btn--sm">
              <Download className="btn__icon" aria-hidden />
              {secondary.id === "macos-zip" ? "Tải macOS" : "Tải Windows (.exe)"}
            </a>
          )}
          <Button size="sm" variant="secondary" onClick={() => setGuideOpen(true)}>
            Xem hướng dẫn
          </Button>
        </div>
        <button
          type="button"
          className="fixture-banner__close"
          aria-label="Ẩn thông báo ứng dụng Desktop trong phiên này"
          onClick={() => {
            writeSessionFlag("desktopBannerHidden", true);
            setHidden(true);
          }}
        >
          <X aria-hidden />
        </button>
      </div>
      <Modal
        open={guideOpen}
        onOpenChange={setGuideOpen}
        title="Mở bằng ứng dụng ProfileHub Desktop"
        size="sm"
        footer={
          <Button variant="primary" onClick={() => setGuideOpen(false)}>
            Đã hiểu
          </Button>
        }
      >
        <div className="stack-3">
          <p className="muted small">
            Trình duyệt Web chỉ dùng để quản lý danh sách. Khi bấm <strong>Mở</strong>, hệ thống cần ứng dụng{" "}
            <strong>ProfileHub Desktop</strong> cài trên máy tính để tải nhân và mở trình duyệt trực tiếp trên màn hình của bạn.
          </p>
          {(winExe || macZip) && (
            <div className="row" style={{ flexWrap: "wrap", gap: "8px" }}>
              {winExe && (
                <a href={winExe.download_url} download={winExe.filename} className="btn btn--primary btn--sm">
                  <Download className="btn__icon" aria-hidden />
                  Tải Windows .exe ({formatInstallerMb(winExe.size)})
                </a>
              )}
              {macZip && (
                <a href={macZip.download_url} download={macZip.filename} className="btn btn--primary btn--sm">
                  <Download className="btn__icon" aria-hidden />
                  Tải macOS ({formatInstallerMb(macZip.size)})
                </a>
              )}
            </div>
          )}
          <ul className="stack-2 small">
            <li>
              <strong>Windows:</strong> Tải file <code>ProfileHub-Setup-Windows-x64.exe</code> và chạy trực tiếp để cài tự động (không cần giải nén).
            </li>
            <li>
              <strong>macOS:</strong> Giải nén <code>ProfileHub-Client-macOS-installer.zip</code> và mở{" "}
              <code>Install-ProfileHub-macOS.command</code>.
            </li>
          </ul>
          {origin && (
            <div className="row">
              <code className="mono small" style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
                {origin}
              </code>
              <Button
                size="sm"
                variant="secondary"
                icon={Copy}
                onClick={() =>
                  navigator.clipboard
                    ?.writeText(origin)
                    .then(() => toast.notify({ tone: "success", title: "Đã copy địa chỉ máy chủ" }))
                    .catch(() => toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard" }))
                }
              >
                Copy URL
              </Button>
            </div>
          )}
        </div>
      </Modal>
    </>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const ui = useUi();
  const navigate = useNavigate();
  const location = useLocation();
  const [createMounted, setCreateMounted] = useState(false);
  const [batchMounted, setBatchMounted] = useState(false);
  const [importMounted, setImportMounted] = useState(false);
  useSectionFocus();

  useEffect(() => {
    if (ui.createOpen) setCreateMounted(true);
  }, [ui.createOpen]);
  useEffect(() => {
    if (ui.batchOpen) setBatchMounted(true);
  }, [ui.batchOpen]);
  useEffect(() => {
    if (ui.importOpen) setImportMounted(true);
  }, [ui.importOpen]);

  useHotkeys({
    "mod+k": () => ui.setPaletteOpen(!ui.paletteOpen),
    "?": () => ui.setShortcutsOpen(true),
    n: (e) => {
      e.preventDefault();
      ui.setCreateOpen(true);
    },
    "/": (e) => {
      const el = document.querySelector<HTMLInputElement>("[data-page-search]");
      e.preventDefault();
      if (el) {
        el.focus();
        el.select();
      } else ui.setPaletteOpen(true);
    },
  });

  return (
    <RuntimeProvider>
      <div className={ui.sidebarCollapsed ? "shell is-collapsed" : "shell"}>
        <a href="#main" className="skip-link">
          Bỏ qua tới nội dung chính
        </a>
        <Sidebar />
        <div className="main-col">
          <FixtureBanner />
          <DesktopAppBanner />
          <main id="main" className="main" tabIndex={-1}>
            {children}
          </main>
        </div>
        <CommandPalette />
        <ShortcutsDialog />
        {createMounted && (
          <Suspense fallback={null}>
            <CreateProfileSheet open={ui.createOpen} onOpenChange={ui.setCreateOpen} />
          </Suspense>
        )}
        {batchMounted && (
          <Suspense fallback={null}>
            <BatchCreateSheet open={ui.batchOpen} onOpenChange={ui.setBatchOpen} />
          </Suspense>
        )}
        {importMounted && (
          <Suspense fallback={null}>
            <ImportBundleDialog
              open={ui.importOpen}
              onOpenChange={ui.setImportOpen}
              onImported={(res) => {
                navigate({ pathname: `/profiles/${res.profile.id}`, search: location.search });
              }}
            />
          </Suspense>
        )}
      </div>
    </RuntimeProvider>
  );
}
