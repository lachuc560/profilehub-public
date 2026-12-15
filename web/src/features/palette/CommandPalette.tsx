/*
 * ⌘K / Ctrl+K command palette (cmdk inside a Radix dialog).
 * Groups: Đi tới (pages), Thao tác, Profiles (live search after 2 chars),
 * Proxy (admins, live search). Static items are filtered locally (diacritics
 * folded); server results are shown as returned.
 */
import * as RDialog from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import {
  Activity,
  ArrowRight,
  Keyboard,
  LoaderCircle,
  Moon,
  Network,
  Plus,
  Search,
  Server,
  Settings,
  ShieldUser,
  Sun,
  UsersRound,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { usePaletteProfiles, usePaletteProxies } from "../../api/hooks";
import { Avatar } from "../../components/Avatar";
import { StateBadge } from "../../components/Badge";
import { Flag } from "../../components/Flag";
import { Kbd } from "../../components/Kbd";
import { useDebounced } from "../../lib/hooks";
import { PROTOCOL_LABEL } from "../../lib/proxyText";
import { fold } from "../../lib/text";
import { useUi } from "../../lib/ui";
import { useCurrentUser } from "../auth/CurrentUser";
import { isProfilesPath } from "../profiles/filters";

interface StaticItem {
  id: string;
  label: string;
  keywords: string;
  icon: LucideIcon;
  run: () => void;
  hint?: string;
}

export function CommandPalette() {
  const ui = useUi();
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const navigate = useNavigate();
  const location = useLocation();
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim(), 200);
  const profiles = usePaletteProfiles(ui.paletteOpen ? q : "");
  const proxies = usePaletteProxies(ui.paletteOpen ? q : "", true);

  const close = () => {
    ui.setPaletteOpen(false);
    setQuery("");
  };
  const go = (to: string) => {
    close();
    navigate(to);
  };

  const pages: StaticItem[] = [
    { id: "p-profiles", label: "Profiles", keywords: "profiles ho so danh sach", icon: UsersRound, run: () => go("/profiles") },
    { id: "p-proxies", label: "Proxy", keywords: "proxy proxies", icon: Network, run: () => go("/proxies") },
    isAdmin && { id: "p-monitor", label: "Hệ thống · Giám sát", keywords: "he thong giam sat monitor cpu ram", icon: Server, run: () => go("/monitor") },
    isAdmin && { id: "p-machines", label: "Hệ thống · Máy kết nối", keywords: "may ket noi may chay machines workers agent", icon: Server, run: () => go("/machines") },
    isAdmin && { id: "p-ops", label: "Nhân sự & quyền", keywords: "nhan su quyen operators", icon: ShieldUser, run: () => go("/operators") },
    isAdmin && { id: "p-activity", label: "Hoạt động", keywords: "hoat dong nhat ky audit", icon: Activity, run: () => go("/activity") },
    { id: "p-settings", label: "Cài đặt", keywords: "cai dat settings", icon: Settings, run: () => go("/settings") },
  ].filter(Boolean) as StaticItem[];

  const actions: StaticItem[] = [
    {
      id: "a-create",
      label: "Tạo profile",
      keywords: "tao profile moi new",
      icon: Plus,
      hint: "n",
      run: () => {
        close();
        ui.setCreateOpen(true);
      },
    },
    {
      id: "a-proxy",
      label: "Thêm proxy",
      keywords: "them proxy add dan",
      icon: Plus,
      run: () => go("/proxies?add=1"),
    },
    {
      id: "a-theme",
      label: ui.resolvedTheme === "dark" ? "Đổi sang giao diện sáng" : "Đổi sang giao diện tối",
      keywords: "giao dien sang toi theme dark light",
      icon: ui.resolvedTheme === "dark" ? Sun : Moon,
      run: () => {
        ui.setTheme(ui.resolvedTheme === "dark" ? "light" : "dark");
        close();
      },
    },
    {
      id: "a-keys",
      label: "Phím tắt",
      keywords: "phim tat shortcuts keyboard",
      icon: Keyboard,
      hint: "?",
      run: () => {
        close();
        ui.setShortcutsOpen(true);
      },
    },
  ].filter(Boolean) as StaticItem[];

  const match = (it: StaticItem) => {
    const f = fold(query.trim());
    return !f || fold(it.label).includes(f) || it.keywords.includes(f);
  };
  const shownPages = pages.filter(match);
  const shownActions = actions.filter(match);
  const searching = q.length >= 2;
  const profileItems = searching ? (profiles.data?.items ?? []) : [];
  const proxyItems = searching ? (proxies.data?.items ?? []) : [];
  const loading = searching && (profiles.isFetching || proxies.isFetching);

  const openProfile = (id: string) => {
    close();
    const search = isProfilesPath(location.pathname) ? location.search : "";
    navigate({ pathname: `/profiles/${id}`, search }, { state: { fromList: true } });
  };

  return (
    <RDialog.Root
      open={ui.paletteOpen}
      onOpenChange={(o) => {
        ui.setPaletteOpen(o);
        if (!o) setQuery("");
      }}
    >
      <RDialog.Portal>
        <RDialog.Overlay className="overlay overlay--palette" />
        <RDialog.Content className="palette" aria-describedby={undefined}>
          <RDialog.Title className="sr-only">Bảng lệnh</RDialog.Title>
          <Command shouldFilter={false} loop label="Bảng lệnh">
            <div className="palette__search">
              <Search className="palette__search-icon" aria-hidden />
              <Command.Input
                className="palette__input"
                value={query}
                onValueChange={setQuery}
                placeholder="Tìm profile, proxy, thao tác…"
                autoFocus
              />
              {loading && <LoaderCircle className="palette__spin spin" aria-label="Đang tìm" />}
              <Kbd>Esc</Kbd>
            </div>
            <Command.List className="palette__list">
              <Command.Empty className="palette__empty">
                {searching && loading
                  ? "Đang tìm…"
                  : profiles.isError || (isAdmin && proxies.isError)
                    ? // A failed search looked exactly like "no results" before (item 6).
                      "Không tìm được — máy chủ không trả lời. Thử lại sau giây lát."
                    : searching
                      ? `Không có kết quả cho “${q}”.`
                      : "Gõ để tìm."}
              </Command.Empty>

              {profileItems.length > 0 && (
                <Command.Group heading="Profiles" className="palette__group">
                  {profileItems.map((p) => (
                    <Command.Item key={p.id} value={`profile-${p.id}`} className="palette__item" onSelect={() => openProfile(p.id)}>
                      <Avatar name={p.name} size="xs" engine={p.engine} />
                      <span className="palette__item-main">
                        <span className="palette__item-label">{p.name}</span>
                        <span className="palette__item-sub">
                          {p.group?.name ?? "Chưa xếp thư mục"}
                          {p.tags.length ? ` · ${p.tags.slice(0, 2).join(", ")}` : ""}
                        </span>
                      </span>
                      <StateBadge state={p.state} pending={p.pending_operation} />
                    </Command.Item>
                  ))}
                  {profiles.data && profiles.data.total > profileItems.length && (
                    <Command.Item
                      value="profile-more"
                      className="palette__item palette__item--more"
                      onSelect={() => go(`/profiles?q=${encodeURIComponent(q)}`)}
                    >
                      <ArrowRight className="palette__item-icon" aria-hidden />
                      <span className="palette__item-label">Xem tất cả {profiles.data.total} profile khớp “{q}”</span>
                    </Command.Item>
                  )}
                </Command.Group>
              )}

              {proxyItems.length > 0 && (
                <Command.Group heading="Proxy" className="palette__group">
                  {proxyItems.map((x) => (
                    <Command.Item
                      key={x.id}
                      value={`proxy-${x.id}`}
                      className="palette__item"
                      onSelect={() => go(`/proxies?q=${encodeURIComponent(x.label)}`)}
                    >
                      <Flag code={x.expected_country} />
                      <span className="palette__item-main">
                        <span className="palette__item-label">{x.label}</span>
                        <span className="palette__item-sub mono">
                          {PROTOCOL_LABEL[x.protocol]} · {x.host}:{x.port}
                        </span>
                      </span>
                      <span className="palette__item-hint">{x.assigned_profile ? x.assigned_profile.name : "Chưa gán"}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              )}

              {shownActions.length > 0 && (
                <Command.Group heading="Thao tác" className="palette__group">
                  {shownActions.map((a) => (
                    <Command.Item key={a.id} value={a.id} className="palette__item" onSelect={a.run}>
                      <a.icon className="palette__item-icon" aria-hidden />
                      <span className="palette__item-label">{a.label}</span>
                      {a.hint && <Kbd>{a.hint}</Kbd>}
                    </Command.Item>
                  ))}
                </Command.Group>
              )}

              {shownPages.length > 0 && (
                <Command.Group heading="Đi tới" className="palette__group">
                  {shownPages.map((a) => (
                    <Command.Item key={a.id} value={a.id} className="palette__item" onSelect={a.run}>
                      <a.icon className="palette__item-icon" aria-hidden />
                      <span className="palette__item-label">{a.label}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
              )}
            </Command.List>
            <div className="palette__footer" aria-hidden>
              <span>
                <Kbd>↑</Kbd>
                <Kbd>↓</Kbd> chọn
              </span>
              <span>
                <Kbd>Enter</Kbd> mở
              </span>
              <span>Tìm profile theo tên, tag hoặc ID (từ 2 ký tự)</span>
            </div>
          </Command>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
