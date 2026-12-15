/*
 * One menu model rendered either as a dropdown (kebab button) or a context
 * menu (right click on a table row), so both always offer the same actions.
 */
import * as RContext from "@radix-ui/react-context-menu";
import * as RDropdown from "@radix-ui/react-dropdown-menu";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cx } from "../lib/cx";

export interface MenuEntry {
  id: string;
  label: string;
  icon?: LucideIcon;
  onSelect?: () => void;
  danger?: boolean;
  /** Shown disabled with this reason as secondary text. */
  disabledReason?: string;
  shortcut?: string;
  separatorBefore?: boolean;
}

function Inner({ e }: { e: MenuEntry }) {
  return (
    <>
      {e.icon ? <e.icon className="menu__icon" aria-hidden /> : <span className="menu__icon" aria-hidden />}
      <span className="menu__text">
        <span className="menu__label">{e.label}</span>
        {e.disabledReason && <span className="menu__reason">{e.disabledReason}</span>}
      </span>
      {e.shortcut && <span className="menu__shortcut">{e.shortcut}</span>}
    </>
  );
}

export function DropdownEntries({ entries }: { entries: MenuEntry[] }) {
  return (
    <>
      {entries.map((e) => [
        e.separatorBefore ? <RDropdown.Separator key={`${e.id}-sep`} className="menu__sep" /> : null,
        <RDropdown.Item
          key={e.id}
          className={cx("menu__item", e.danger && "menu__item--danger")}
          disabled={Boolean(e.disabledReason)}
          onSelect={() => e.onSelect?.()}
        >
          <Inner e={e} />
        </RDropdown.Item>,
      ])}
    </>
  );
}

export function ContextEntries({ entries }: { entries: MenuEntry[] }) {
  return (
    <>
      {entries.map((e) => [
        e.separatorBefore ? <RContext.Separator key={`${e.id}-sep`} className="menu__sep" /> : null,
        <RContext.Item
          key={e.id}
          className={cx("menu__item", e.danger && "menu__item--danger")}
          disabled={Boolean(e.disabledReason)}
          onSelect={() => e.onSelect?.()}
        >
          <Inner e={e} />
        </RContext.Item>,
      ])}
    </>
  );
}

export function DropdownMenu({
  trigger,
  entries,
  label,
  align = "end",
  onOpenChange,
  header,
}: {
  trigger: ReactNode;
  entries: MenuEntry[];
  label?: string;
  align?: "start" | "end" | "center";
  onOpenChange?: (o: boolean) => void;
  header?: ReactNode;
}) {
  return (
    <RDropdown.Root modal={false} onOpenChange={onOpenChange}>
      <RDropdown.Trigger asChild>{trigger}</RDropdown.Trigger>
      <RDropdown.Portal>
        <RDropdown.Content className="menu" align={align} sideOffset={4} collisionPadding={8} aria-label={label}>
          {header}
          <DropdownEntries entries={entries} />
        </RDropdown.Content>
      </RDropdown.Portal>
    </RDropdown.Root>
  );
}
