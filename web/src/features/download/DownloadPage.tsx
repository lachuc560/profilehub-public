/* Public Download landing page (BitBrowser-style) with top-right Login CTA. */
import { ArrowRight, Check, Copy, Download, LogIn } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useClientInstallers, useMe } from "../../api/hooks";
import { BrandMark } from "../../components/Brand";
import { cx } from "../../lib/cx";

function formatSizeMb(bytes?: number): string {
  if (!bytes || bytes <= 0) return "";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function WindowsIcon() {
  return (
    <svg viewBox="0 0 24 24" className="dl-card__svg" aria-hidden>
      <path
        fill="currentColor"
        d="M3 4.8L10.7 3.7V11.3H3V4.8ZM11.8 3.6L21 2.2V11.3H11.8V3.6ZM3 12.4H10.7V20L3 18.9V12.4ZM11.8 12.4H21V21.5L11.8 20.2V12.4Z"
      />
    </svg>
  );
}

function AppleIcon() {
  return (
    <svg viewBox="0 0 24 24" className="dl-card__svg" aria-hidden>
      <path
        fill="currentColor"
        d="M16.4 12.7c0-2.1 1.7-3.1 1.8-3.2-1-1.4-2.5-1.6-3-1.7-1.3-.1-2.5.8-3.1.8-.6 0-1.6-.8-2.7-.7-1.4 0-2.6.8-3.3 2-.1.2-1.4 2.5-.4 6 .7 1.7 1.6 3.5 2.8 3.5 1.1 0 1.5-.7 2.8-.7 1.3 0 1.7.7 2.8.7 1.2 0 2-1.6 2.7-3.3.8-1.5 1.1-3 1.1-3.1-.1 0-1.5-.6-1.5-2.3ZM14.3 6.3c.6-.7 1-1.7.9-2.7-.9 0-2 .6-2.6 1.3-.5.6-1 1.6-.9 2.6 1 .1 2-.5 2.6-1.2Z"
      />
    </svg>
  );
}

export function DownloadPage() {
  const installers = useClientInstallers(true);
  const me = useMe();
  const items = installers.data ?? [];
  const winExe = items.find((i) => i.id === "windows-exe") ?? items.find((i) => i.id === "windows-zip");
  const macArmDmg = items.find((i) => i.id === "macos-arm64-dmg") ?? items.find((i) => i.id === "macos-zip");
  const macX64Dmg = items.find((i) => i.id === "macos-x64-dmg") ?? items.find((i) => i.id === "macos-zip");
  const isMac = typeof navigator !== "undefined" && /Mac|Macintosh/i.test(navigator.userAgent);
  const signedIn = Boolean(me.data?.mfa.passed);
  const [copiedMacCmd, setCopiedMacCmd] = useState(false);

  const macCommand = "xattr -cr /Applications/ProfileHub.app && open /Applications/ProfileHub.app";

  const copyMacCommand = () => {
    const markCopied = () => {
      setCopiedMacCmd(true);
      window.setTimeout(() => setCopiedMacCmd(false), 1800);
    };
    const fallbackCopy = () => {
      const ta = document.createElement("textarea");
      ta.value = macCommand;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        if (document.execCommand("copy")) markCopied();
      } finally {
        document.body.removeChild(ta);
      }
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(macCommand).then(markCopied).catch(fallbackCopy);
    } else {
      fallbackCopy();
    }
  };

  const cards = [
    {
      id: "win",
      title: "Windows (64 bit)",
      req: "Dành cho Windows 10 / 11 (64-bit)",
      meta: winExe ? `Cài tự động 1-click · ${formatSizeMb(winExe.size)}` : "Đang tải thông tin bộ cài…",
      href: winExe?.download_url ?? "/api/v1/client/installers/windows-exe",
      filename: winExe?.filename ?? "ProfileHub-Setup-Windows-x64.exe",
      recommended: !isMac,
      icon: <WindowsIcon />,
    },
    {
      id: "mac-arm",
      title: "macOS (Apple Silicon)",
      req: "Dành cho macOS 12 Monterey trở lên",
      meta: macArmDmg ? `Chip M1 / M2 / M3 / M4 · ${formatSizeMb(macArmDmg.size)}` : "Chip Apple M-series (.dmg)",
      href: macArmDmg?.download_url ?? "/api/v1/client/installers/macos-arm64-dmg",
      filename: macArmDmg?.filename ?? "ProfileHub-Client-macos-arm64.dmg",
      recommended: isMac,
      icon: <AppleIcon />,
    },
    {
      id: "mac-intel",
      title: "macOS (Intel)",
      req: "Dành cho macOS 12 Monterey trở lên",
      meta: macX64Dmg ? `Chip Intel (x86_64) · ${formatSizeMb(macX64Dmg.size)}` : "Chip Intel (.dmg)",
      href: macX64Dmg?.download_url ?? "/api/v1/client/installers/macos-x64-dmg",
      filename: macX64Dmg?.filename ?? "ProfileHub-Client-macos-x86_64.dmg",
      recommended: false,
      icon: <AppleIcon />,
    },
  ];

  return (
    <div className="dl-page">
      <header className="dl-nav">
        <div className="dl-nav__inner">
          <Link to="/download" className="dl-brand">
            <BrandMark size={28} />
            <span className="dl-brand__text">
              <strong>ProfileHub</strong>
              <span>Anti-Detect Browser</span>
            </span>
          </Link>

          <Link to={signedIn ? "/profiles" : "/login"} className="btn btn--primary btn--md dl-login-btn">
            {signedIn ? (
              <>
                Vào quản lý
                <ArrowRight className="btn__icon" aria-hidden />
              </>
            ) : (
              <>
                <LogIn className="btn__icon" aria-hidden />
                Đăng nhập
              </>
            )}
          </Link>
        </div>
      </header>

      <main className="dl-hero">
        <div className="dl-hero__inner">
          <span className="dl-hero__eyebrow">Phiên bản Desktop · Kết nối máy chủ 24/7</span>
          <h1 className="dl-hero__title">Tải xuống ProfileHub Desktop</h1>
          <p className="dl-hero__sub">
            Cài đặt ứng dụng trên Windows hoặc macOS để mở trình duyệt Aliasmode 159 / Firefox trực tiếp trên máy tính, tự đồng bộ
            cookie & lịch sử làm việc lên đám mây.
          </p>

          <div className="dl-cards">
            {cards.map((c) => (
              <article key={c.id} className={cx("dl-card", c.recommended && "is-recommended")}>
                {c.recommended && <span className="dl-card__badge">Khuyên dùng cho máy bạn</span>}
                <div className="dl-card__icon">{c.icon}</div>
                <h2 className="dl-card__name">{c.title}</h2>
                <p className="dl-card__req">{c.req}</p>
                <p className="dl-card__meta">{c.meta}</p>
                <a
                  href={c.href}
                  download={c.filename}
                  className={cx("btn btn--md dl-card__btn", c.recommended ? "btn--primary" : "btn--secondary")}
                >
                  <Download className="btn__icon" aria-hidden />
                  Tải xuống
                </a>
              </article>
            ))}
          </div>

          <section className="dl-guide" aria-labelledby="dl-guide-title">
            <div className="dl-guide__head">
              <h2 id="dl-guide-title" className="dl-guide__title">
                Hướng dẫn cài đặt nhanh
              </h2>
              <p className="dl-guide__sub">Không cần cài Python, Node.js hay quyền quản trị phức tạp.</p>
            </div>

            <div className="dl-guide__grid">
              <article className={cx("dl-guide__card", !isMac && "is-highlighted")}>
                <header className="dl-guide__card-head">
                  <span className="dl-guide__icon">
                    <WindowsIcon />
                  </span>
                  <div className="dl-guide__card-title">
                    <h3>Windows (10 / 11 · 64-bit)</h3>
                    <span className="dl-guide__pill">~30 giây</span>
                  </div>
                </header>

                <ol className="dl-steps">
                  <li>
                    Bấm <strong>Tải xuống</strong> ở thẻ <strong>Windows (64 bit)</strong> để tải file{" "}
                    <code>ProfileHub-Setup-Windows-x64.exe</code>.
                  </li>
                  <li>
                    Mở trực tiếp file <code>.exe</code> vừa tải <em>(không cần giải nén, không cần quyền Admin)</em>.
                  </li>
                  <li>
                    Nếu hiện màn hình xanh <strong>Windows protected your PC</strong> (SmartScreen): bấm{" "}
                    <strong>More info (Thông tin thêm)</strong> → <strong>Run anyway (Vẫn chạy)</strong>.
                  </li>
                  <li>
                    Chọn thư mục cài đặt <em>(có thể chọn ổ D, E để không tốn dung lượng ổ C)</em> rồi bấm <strong>Cài đặt</strong>,
                    mở <strong>ProfileHub</strong> trên Desktop và đăng nhập <em>(lần đầu app tự tải nhân Aliasmode 159)</em>.
                  </li>
                </ol>

                <div className="dl-guide__note">
                  Nếu máy từng cài bản cũ, chỉ cần chạy file <code>.exe</code> mới để cài đè — ứng dụng tự kết nối sang máy chủ mới.
                </div>
              </article>

              <article className={cx("dl-guide__card", isMac && "is-highlighted")}>
                <header className="dl-guide__card-head">
                  <span className="dl-guide__icon">
                    <AppleIcon />
                  </span>
                  <div className="dl-guide__card-title">
                    <h3>macOS (Apple Silicon &amp; Intel)</h3>
                    <span className="dl-guide__pill">~1–2 phút</span>
                  </div>
                </header>

                <ol className="dl-steps">
                  <li>
                    Bấm <strong>Tải xuống</strong> ở thẻ <strong>macOS (Apple Silicon)</strong> (chip M1–M4) hoặc{" "}
                    <strong>macOS (Intel)</strong> để tải file <code>.dmg</code>.
                  </li>
                  <li>
                    Mở đúp file <code>.dmg</code> vừa tải, kéo biểu tượng <strong>ProfileHub.app</strong> thả vào thư mục{" "}
                    <strong>Applications</strong>.
                  </li>
                  <li>
                    Mở <strong>ProfileHub</strong> từ <strong>Applications</strong>. Nếu macOS báo không xác minh được nhà phát triển:
                    vào <strong>System Settings → Privacy &amp; Security</strong> bấm <strong>Open Anyway</strong>, hoặc chạy lệnh trong{" "}
                    <strong>Terminal</strong>:
                    <div className="dl-cmd">
                      <code>{macCommand}</code>
                      <button type="button" className="dl-cmd__copy" onClick={copyMacCommand}>
                        {copiedMacCmd ? <Check className="dl-cmd__icon" aria-hidden /> : <Copy className="dl-cmd__icon" aria-hidden />}
                        <span>{copiedMacCmd ? "Đã chép" : "Sao chép"}</span>
                      </button>
                    </div>
                  </li>
                  <li>
                    Đăng nhập tài khoản — ứng dụng tự tải nhân <strong>Aliasmode 159</strong> ngay trên máy Mac.
                  </li>
                </ol>

                <div className="dl-guide__note">
                  Đóng gói sẵn dưới dạng file <code>.dmg</code> chuẩn macOS (Apple Silicon M1–M4 &amp; Intel), không cần cài Python hay
                  chạy script thủ công.
                </div>
              </article>
            </div>
          </section>
        </div>
      </main>

      <footer className="dl-footer">
        <span>ProfileHub Anti-Detect Browser</span>
        <Link to={signedIn ? "/profiles" : "/login"} className="dl-footer__link">
          {signedIn ? "Mở bảng điều khiển →" : "Đăng nhập vào bảng điều khiển →"}
        </Link>
      </footer>
    </div>
  );
}
