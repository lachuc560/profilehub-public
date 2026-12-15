import { useEffect, type ReactNode } from "react";
import { BrandMark } from "../../components/Brand";

export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEffect(() => {
    document.title = `${title} · ProfileHub`;
  }, [title]);
  return (
    <div className="auth">
      <main className="auth__card" aria-labelledby="auth-title">
        <div className="auth__brand">
          <BrandMark />
          <span className="auth__brand-name">ProfileHub</span>
        </div>
        <h1 className="auth__title" id="auth-title">
          {title}
        </h1>
        {subtitle && <div className="auth__subtitle">{subtitle}</div>}
        {children}
        {footer && <div className="auth__footer">{footer}</div>}
      </main>
      <p className="auth__note">Công cụ nội bộ. Mọi thao tác đều được ghi nhật ký.</p>
    </div>
  );
}
