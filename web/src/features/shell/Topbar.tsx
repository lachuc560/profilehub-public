import * as RDropdown from "@radix-ui/react-dropdown-menu";
import { Check, ChevronDown, Keyboard, Layers, LogOut, Monitor, Moon, Plus, Search, Settings, Sun, Upload, Zap } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useLogout } from "../../api/hooks";
import { Avatar } from "../../components/Avatar";
import { Button } from "../../components/Button";
import { Kbd } from "../../components/Kbd";
import { formatNumber } from "../../lib/format";
import { MOD_LABEL } from "../../lib/hotkeys";
import { ROLE_LABEL } from "../../lib/labels";
import { THEME_LABEL, useUi, type ThemePref } from "../../lib/ui";
import { useCurrentUser } from "../auth/CurrentUser";
import { useQuickCreate } from "./QuickCreate";

const THEME_ICON = { light: Sun, dark: Moon, system: Monitor } as const;

function UserMenu() {
  const me = useCurrentUser();
  const logout = useLogout();
  const ui = useUi();
  const navigate = useNavigate();
  return (
    <RDropdown.Root modal={false}>
      <RDropdown.Trigger asChild>
        <button type="button" className="user-trigger" aria-label={`Tài khoản: ${me.operator.name}`}>
          <Avatar name={me.operator.name} size="sm" />
          <span className="user-trigger__text">
            <span className="user-trigger__name">{me.operator.name}</span>
            <span className="user-trigger__role">{ROLE_LABEL[me.operator.role]}</span>
          </span>
          <ChevronDown className="user-trigger__chev" aria-hidden />
        </button>
      </RDropdown.Trigger>
      <RDropdown.Portal>
        <RDropdown.Content className="menu menu--user" align="end" sideOffset={6} collisionPadding={8}>
          <div className="menu__header">
            <Avatar name={me.operator.name} size="md" />
            <span className="stack-0">
              <span className="menu__header-name">{me.operator.name}</span>
              <span className="menu__header-sub">{me.operator.email}</span>
              <span className="menu__header-sub">{ROLE_LABEL[me.operator.role]}</span>
            </span>
          </div>
          <RDropdown.Separator className="menu__sep" />
          <RDropdown.Label className="menu__group-label">Giao diện</RDropdown.Label>
          <RDropdown.RadioGroup value={ui.theme} onValueChange={(v) => ui.setTheme(v as ThemePref)}>
            {(["light", "dark", "system"] as ThemePref[]).map((t) => {
              const Icon = THEME_ICON[t];
              return (
                <RDropdown.RadioItem key={t} value={t} className="menu__item" onSelect={(e) => e.preventDefault()}>
                  <Icon className="menu__icon" aria-hidden />
                  <span className="menu__text">
                    <span className="menu__label">{THEME_LABEL[t]}</span>
                  </span>
                  <RDropdown.ItemIndicator className="menu__check">
                    <Check aria-hidden />
                  </RDropdown.ItemIndicator>
                </RDropdown.RadioItem>
              );
            })}
          </RDropdown.RadioGroup>
          <RDropdown.Separator className="menu__sep" />
          <RDropdown.Item className="menu__item" onSelect={() => ui.setShortcutsOpen(true)}>
            <Keyboard className="menu__icon" aria-hidden />
            <span className="menu__text">
              <span className="menu__label">Phím tắt</span>
            </span>
            <span className="menu__shortcut">?</span>
          </RDropdown.Item>
          <RDropdown.Item className="menu__item" onSelect={() => navigate("/settings")}>
            <Settings className="menu__icon" aria-hidden />
            <span className="menu__text">
              <span className="menu__label">Cài đặt</span>
            </span>
          </RDropdown.Item>
          <RDropdown.Separator className="menu__sep" />
          <RDropdown.Item
            className="menu__item"
            onSelect={() => logout.mutate()}
            disabled={logout.isPending}
          >
            <LogOut className="menu__icon" aria-hidden />
            <span className="menu__text">
              <span className="menu__label">{logout.isPending ? "Đang đăng xuất…" : "Đăng xuất"}</span>
              {logout.isError && <span className="menu__hint">Không đăng xuất được — phiên vẫn còn hiệu lực, thử lại.</span>}
            </span>
          </RDropdown.Item>
        </RDropdown.Content>
      </RDropdown.Portal>
    </RDropdown.Root>
  );
}

/**
 * Page top bar: title + total, the command palette trigger, the page's
 * primary action ("+ Tạo profile" by default for admins) and the user menu.
 */
export function PageHeader({
  title,
  count,
  countLabel,
  subtitle,
  actions,
  hideCreate,
}: {
  title: string;
  count?: number | null;
  countLabel?: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
  hideCreate?: boolean;
}) {
  const ui = useUi();
  const quickCreate = useQuickCreate();
  useEffect(() => {
    document.title = `${title} · ProfileHub`;
  }, [title]);
  return (
    <header className="topbar">
      <div className="topbar__title">
        <h1 className="page-title" id="page-title" tabIndex={-1}>
          {title}
        </h1>
        {count !== undefined && count !== null && (
          <span className="topbar__count num" aria-label={`${formatNumber(count)} ${countLabel ?? ""}`}>
            {formatNumber(count)}
          </span>
        )}
        {subtitle && <span className="topbar__subtitle">{subtitle}</span>}
      </div>
      <button type="button" className="search-trigger" onClick={() => ui.setPaletteOpen(true)} aria-keyshortcuts="Meta+K Control+K">
        <Search className="search-trigger__icon" aria-hidden />
        <span className="search-trigger__text">Tìm profile, proxy, thao tác…</span>
        <Kbd>{MOD_LABEL}K</Kbd>
      </button>
      <div className="topbar__actions">
        {actions}
        {!hideCreate && (
          <div className="create-split" role="group" aria-label="Tạo hoặc nhập profile">
            <Button variant="primary" icon={Plus} onClick={() => ui.setCreateOpen(true)} aria-keyshortcuts="n">
              Tạo profile
            </Button>
            <RDropdown.Root modal={false}>
              <RDropdown.Trigger asChild>
                <button type="button" className="btn btn--primary btn--md create-split__caret" aria-label="Cách tạo profile khác">
                  <ChevronDown className="btn__icon" aria-hidden />
                </button>
              </RDropdown.Trigger>
              <RDropdown.Portal>
                <RDropdown.Content className="menu" align="end" sideOffset={6} collisionPadding={8}>
                  <RDropdown.Item
                    className="menu__item"
                    disabled={quickCreate.busy || quickCreate.disabled}
                    onSelect={() => void quickCreate.run()}
                  >
                    <Zap className="menu__icon" aria-hidden />
                    <span className="menu__text">
                      <span className="menu__label">{quickCreate.busy ? "Đang tạo nhanh…" : "Tạo nhanh 1 chạm"}</span>
                      <span className="menu__hint">Tạo &amp; mở ngay, không cần cấu hình</span>
                    </span>
                  </RDropdown.Item>
                  <RDropdown.Item className="menu__item" onSelect={() => ui.setBatchOpen(true)}>
                    <Layers className="menu__icon" aria-hidden />
                    <span className="menu__text">
                      <span className="menu__label">Tạo hàng loạt</span>
                      <span className="menu__hint">Tạo nhiều profile cùng lúc</span>
                    </span>
                  </RDropdown.Item>
                  <RDropdown.Item className="menu__item" onSelect={() => ui.setImportOpen(true)}>
                    <Upload className="menu__icon" aria-hidden />
                    <span className="menu__text">
                      <span className="menu__label">Nhập file (.phprofile)</span>
                      <span className="menu__hint">Nhập trọn gói profile đã xuất</span>
                    </span>
                  </RDropdown.Item>
                </RDropdown.Content>
              </RDropdown.Portal>
            </RDropdown.Root>
          </div>
        )}
      </div>
      <UserMenu />
    </header>
  );
}
