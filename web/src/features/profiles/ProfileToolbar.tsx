import * as RDropdown from "@radix-ui/react-dropdown-menu";
import * as RPopover from "@radix-ui/react-popover";
import { Bookmark, Check, ChevronDown, Columns3, Rows2, Rows4, Search, SlidersHorizontal, X } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useOperators, useProfilesOverview } from "../../api/hooks";
import { LIFECYCLE_STATES, type EngineId, type LifecycleState, type StateCounts, type TargetOs } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Button } from "../../components/Button";
import { Segmented } from "../../components/Segmented";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { useDebounced } from "../../lib/hooks";
import { ENGINE_GLYPH, ENGINE_IDS, ENGINE_SHORT, platformLabel, stateFilterLabel, stateInfo, TARGET_OS_IDS, TARGET_OS_LABEL, VIEW_LABEL } from "../../lib/labels";
import { useUi, type Density } from "../../lib/ui";
import { useIsAdmin } from "../auth/CurrentUser";
import { OPTIONAL_COLUMNS, type ColumnId } from "./ProfileTable";
import { hasAnyFilter, useSavedViews, type ProfileFilters } from "./filters";

const ALL = "__all";

function SearchBox({ value, onCommit }: { value: string; onCommit: (q: string) => void }) {
  const [input, setInput] = useState(value);
  const debounced = useDebounced(input, 300);
  const pushed = useRef(value);

  useEffect(() => {
    if (debounced !== pushed.current) {
      pushed.current = debounced;
      onCommit(debounced);
    }
  }, [debounced, onCommit]);

  useEffect(() => {
    if (value !== pushed.current) {
      pushed.current = value;
      setInput(value);
    }
  }, [value]);

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      pushed.current = input;
      onCommit(input);
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (input) setInput("");
      else e.currentTarget.blur();
    }
  };

  return (
    <div className="searchbox">
      <Search className="searchbox__icon" aria-hidden />
      <input
        type="search"
        className="input input--search"
        aria-label="Tìm profile theo tên, tag hoặc ID"
        placeholder="Tìm theo tên, tag hoặc ID"
        value={input}
        onChange={(e) => setInput(e.target.value.slice(0, 120))}
        onKeyDown={onKeyDown}
        autoComplete="off"
        spellCheck={false}
        data-page-search
      />
      {input ? (
        <button type="button" className="searchbox__clear" aria-label="Xóa nội dung tìm" onClick={() => setInput("")}>
          <X aria-hidden />
        </button>
      ) : (
        <kbd className="kbd searchbox__kbd" aria-hidden>
          /
        </kbd>
      )}
    </div>
  );
}

interface FilterOption {
  value: string;
  label: string;
  count?: number;
  icon?: ReactNode;
}

/** Chip-styled single-select filter (the API takes one value per parameter). */
function FilterMenu({
  label,
  value,
  options,
  onChange,
  allLabel,
  emptyText,
}: {
  label: string;
  value: string | undefined;
  options: FilterOption[];
  onChange: (v: string | undefined) => void;
  allLabel: string;
  emptyText?: string;
}) {
  const current = options.find((o) => o.value === value);
  return (
    <RDropdown.Root modal={false}>
      <RDropdown.Trigger asChild>
        <button type="button" className={cx("filter-chip", value && "is-active")} aria-label={current ? `${label}: ${current.label}` : label}>
          <span className="filter-chip__label">{label}</span>
          {current && <span className="filter-chip__value">{current.label}</span>}
          <ChevronDown className="filter-chip__chev" aria-hidden />
        </button>
      </RDropdown.Trigger>
      <RDropdown.Portal>
        <RDropdown.Content className="menu menu--filter" align="start" sideOffset={6} collisionPadding={8}>
          <RDropdown.Label className="menu__group-label">{label}</RDropdown.Label>
          <RDropdown.RadioGroup value={value ?? ALL} onValueChange={(v) => onChange(v === ALL ? undefined : v)}>
            <RDropdown.RadioItem value={ALL} className="menu__item">
              <span className="menu__icon" aria-hidden />
              <span className="menu__text">
                <span className="menu__label">{allLabel}</span>
              </span>
              <RDropdown.ItemIndicator className="menu__check">
                <Check aria-hidden />
              </RDropdown.ItemIndicator>
            </RDropdown.RadioItem>
            {options.length > 0 && <RDropdown.Separator className="menu__sep" />}
            {options.map((o) => (
              <RDropdown.RadioItem key={o.value} value={o.value} className="menu__item" textValue={o.label}>
                <span className="menu__icon" aria-hidden>
                  {o.icon}
                </span>
                <span className="menu__text">
                  <span className="menu__label">{o.label}</span>
                </span>
                {o.count !== undefined && <span className="menu__count num">{formatNumber(o.count)}</span>}
                <RDropdown.ItemIndicator className="menu__check">
                  <Check aria-hidden />
                </RDropdown.ItemIndicator>
              </RDropdown.RadioItem>
            ))}
          </RDropdown.RadioGroup>
          {options.length === 0 && emptyText && <p className="menu__empty">{emptyText}</p>}
        </RDropdown.Content>
      </RDropdown.Portal>
    </RDropdown.Root>
  );
}

function SaveViewButton({ filters }: { filters: ProfileFilters }) {
  const { save } = useSavedViews();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const canSave = hasAnyFilter(filters) || filters.sort !== "name";
  return (
    <RPopover.Root
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (o) {
          setName("");
          setSaved(null);
        }
      }}
    >
      <RPopover.Trigger asChild>
        <Button size="sm" variant="ghost" icon={Bookmark} disabled={!canSave} title={canSave ? undefined : "Chọn bộ lọc trước khi lưu"}>
          Lưu chế độ xem
        </Button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover popover--form" align="end" sideOffset={6} collisionPadding={8}>
          <form
            className="stack-3"
            onSubmit={(e) => {
              e.preventDefault();
              const n = name.trim();
              if (!n) return;
              save(n, filters);
              setSaved(n);
              window.setTimeout(() => setOpen(false), 700);
            }}
          >
            <label className="field__label" htmlFor="save-view-name">
              Tên chế độ xem
            </label>
            <input
              id="save-view-name"
              className="input input--sm"
              autoFocus
              maxLength={40}
              value={name}
              placeholder="Ví dụ: VN shop cần xử lý"
              onChange={(e) => setName(e.target.value)}
            />
            <p className="field__hint">Lưu bộ lọc và cách sắp xếp hiện tại. Chỉ lưu trên trình duyệt này.</p>
            <div className="row-end">
              <Button size="sm" variant="primary" type="submit" disabled={!name.trim()} icon={saved ? Check : undefined}>
                {saved ? "Đã lưu" : "Lưu"}
              </Button>
            </div>
            <span className="sr-only" role="status">
              {saved ? `Đã lưu chế độ xem ${saved}` : ""}
            </span>
          </form>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}

function ColumnsMenu({ hidden, onToggle }: { hidden: Set<ColumnId>; onToggle: (c: ColumnId) => void }) {
  return (
    <RDropdown.Root modal={false}>
      <RDropdown.Trigger asChild>
        <Button size="sm" variant="ghost" icon={Columns3} aria-label="Chọn cột hiển thị">
          Cột
        </Button>
      </RDropdown.Trigger>
      <RDropdown.Portal>
        <RDropdown.Content className="menu" align="end" sideOffset={6} collisionPadding={8}>
          <RDropdown.Label className="menu__group-label">Cột hiển thị</RDropdown.Label>
          {OPTIONAL_COLUMNS.map((c) => (
            <RDropdown.CheckboxItem
              key={c.id}
              className="menu__item"
              checked={!hidden.has(c.id)}
              onCheckedChange={() => onToggle(c.id)}
              onSelect={(e) => e.preventDefault()}
            >
              <span className="menu__icon menu__checkbox" aria-hidden>
                <RDropdown.ItemIndicator>
                  <Check />
                </RDropdown.ItemIndicator>
              </span>
              <span className="menu__text">
                <span className="menu__label">{c.label}</span>
              </span>
            </RDropdown.CheckboxItem>
          ))}
        </RDropdown.Content>
      </RDropdown.Portal>
    </RDropdown.Root>
  );
}

export interface ActiveChip {
  key: string;
  label: string;
  onRemove: () => void;
}

export function ProfileToolbar({
  filters,
  update,
  clear,
  counts,
  hidden,
  onToggleColumn,
}: {
  filters: ProfileFilters;
  update: (patch: Partial<ProfileFilters>) => void;
  clear: () => void;
  counts: StateCounts | undefined;
  hidden: Set<ColumnId>;
  onToggleColumn: (c: ColumnId) => void;
}) {
  const ui = useUi();
  const isAdmin = useIsAdmin();
  const overview = useProfilesOverview();
  const operators = useOperators(isAdmin);
  const o = overview.data;
  const ops = operators.data ?? [];
  const groupName = filters.group_id ? (o?.groups.find((g) => g.id === filters.group_id)?.name ?? "Thư mục") : null;
  const assigneeName = filters.assignee_id ? (ops.find((x) => x.id === filters.assignee_id)?.name ?? "Nhân sự") : null;
  const extraFilterCount =
    (isAdmin && filters.engine ? 1 : 0) +
    (filters.target_os ? 1 : 0) +
    (filters.platform ? 1 : 0) +
    (filters.tag ? 1 : 0);

  const chips: ActiveChip[] = [];
  if (filters.view !== "all") chips.push({ key: "view", label: `Chế độ xem: ${VIEW_LABEL[filters.view]}`, onRemove: () => update({ view: "all" }) });
  if (groupName) chips.push({ key: "group", label: `Thư mục: ${groupName}`, onRemove: () => update({ group_id: undefined }) });
  if (filters.ungrouped) chips.push({ key: "ungrouped", label: "Thư mục: Chưa xếp thư mục", onRemove: () => update({ ungrouped: false }) });
  if (filters.q.trim()) chips.push({ key: "q", label: `Tìm: “${filters.q.trim()}”`, onRemove: () => update({ q: "" }) });
  if (filters.state) chips.push({ key: "state", label: `Trạng thái: ${stateFilterLabel(filters.state)}`, onRemove: () => update({ state: undefined }) });
  if (filters.engine) chips.push({ key: "engine", label: `Engine: ${ENGINE_SHORT[filters.engine]}`, onRemove: () => update({ engine: undefined }) });
  if (filters.platform) chips.push({ key: "platform", label: `Nền tảng: ${platformLabel(filters.platform)}`, onRemove: () => update({ platform: undefined }) });
  if (filters.target_os) chips.push({ key: "os", label: `Hệ điều hành: ${TARGET_OS_LABEL[filters.target_os]}`, onRemove: () => update({ target_os: undefined }) });
  if (assigneeName) chips.push({ key: "assignee", label: `Phụ trách: ${assigneeName}`, onRemove: () => update({ assignee_id: undefined }) });
  if (filters.tag) chips.push({ key: "tag", label: `Tag: ${filters.tag}`, onRemove: () => update({ tag: undefined }) });

  const stateOptions: FilterOption[] = LIFECYCLE_STATES.map((s: LifecycleState) => {
    const info = stateInfo(s, s === "maintenance" ? "initial" : null);
    return {
      value: s,
      label: stateFilterLabel(s),
      count: counts ? (counts[s] ?? 0) : undefined,
      icon: <info.icon className={cx("menu__tone-icon", `tone-${info.tone}`)} />,
    };
  });

  return (
    <div className="ptoolbar">
      <div className="ptoolbar__row" role="search" aria-label="Lọc profile">
        <SearchBox value={filters.q} onCommit={(q) => update({ q })} />
        <div className="ptoolbar__filters">
          <FilterMenu
            label="Trạng thái"
            allLabel="Mọi trạng thái"
            value={filters.state}
            options={stateOptions}
            onChange={(v) => update({ state: v as LifecycleState | undefined })}
          />
          {isAdmin ? (
            <FilterMenu
              label="Phụ trách"
              allLabel="Mọi người"
              value={filters.assignee_id}
              options={ops.map((x) => ({ value: x.id, label: x.name, icon: <Avatar name={x.name} size="xs" /> }))}
              onChange={(v) => update({ assignee_id: v })}
            />
          ) : (
            <FilterMenu
              label="Engine"
              allLabel="Mọi engine"
              value={filters.engine}
              options={ENGINE_IDS.map((e) => ({
                value: e,
                label: ENGINE_SHORT[e],
                count: o?.engines[e] ?? (o ? 0 : undefined),
                icon: <span className={cx("engine-glyph", `engine-glyph--${e}`)}>{ENGINE_GLYPH[e]}</span>,
              }))}
              onChange={(v) => update({ engine: v as EngineId | undefined })}
            />
          )}
          <RPopover.Root>
            <RPopover.Trigger asChild>
              <button
                type="button"
                className={cx("filter-chip", extraFilterCount > 0 && "is-active")}
                aria-label="Lọc thêm"
              >
                <SlidersHorizontal className="filter-chip__icon" aria-hidden />
                <span className="filter-chip__label">Lọc thêm</span>
                {extraFilterCount > 0 && <span className="filter-chip__value num">{extraFilterCount}</span>}
                <ChevronDown className="filter-chip__chev" aria-hidden />
              </button>
            </RPopover.Trigger>
            <RPopover.Portal>
              <RPopover.Content className="popover popover--form" align="start" sideOffset={6} collisionPadding={8}>
                <div className="stack-3">
                  <div className="more-filters__grid">
                    {isAdmin && (
                      <FilterMenu
                        label="Engine"
                        allLabel="Mọi engine"
                        value={filters.engine}
                        options={ENGINE_IDS.map((e) => ({
                          value: e,
                          label: ENGINE_SHORT[e],
                          count: o?.engines[e] ?? (o ? 0 : undefined),
                          icon: <span className={cx("engine-glyph", `engine-glyph--${e}`)}>{ENGINE_GLYPH[e]}</span>,
                        }))}
                        onChange={(v) => update({ engine: v as EngineId | undefined })}
                      />
                    )}
                    <FilterMenu
                      label="Hệ điều hành"
                      allLabel="Mọi hệ điều hành"
                      value={filters.target_os}
                      options={TARGET_OS_IDS.map((os) => ({ value: os, label: TARGET_OS_LABEL[os] }))}
                      onChange={(v) => update({ target_os: v as TargetOs | undefined })}
                    />
                    <FilterMenu
                      label="Nền tảng"
                      allLabel="Mọi nền tảng"
                      value={filters.platform}
                      options={(o?.platforms ?? []).map((p) => ({ value: p.platform, label: platformLabel(p.platform), count: p.count }))}
                      onChange={(v) => update({ platform: v })}
                      emptyText="Chưa có tài khoản nào được gắn."
                    />
                    <FilterMenu
                      label="Tag"
                      allLabel="Mọi tag"
                      value={filters.tag}
                      options={(o?.tags ?? []).map((t) => ({ value: t.tag, label: t.tag, count: t.count }))}
                      onChange={(v) => update({ tag: v })}
                      emptyText="Chưa có tag nào."
                    />
                  </div>
                  <div className="more-filters__foot">
                    <SaveViewButton filters={filters} />
                  </div>
                </div>
              </RPopover.Content>
            </RPopover.Portal>
          </RPopover.Root>
        </div>
        <div className="ptoolbar__end">
          <ColumnsMenu hidden={hidden} onToggle={onToggleColumn} />
          <Segmented<Density>
            size="sm"
            ariaLabel="Mật độ dòng"
            value={ui.density}
            onValueChange={ui.setDensity}
            options={[
              { value: "comfortable", label: <span className="sr-only">Thoải mái</span>, icon: Rows2, title: "Thoải mái (dòng 48px)" },
              { value: "compact", label: <span className="sr-only">Gọn</span>, icon: Rows4, title: "Gọn (dòng 36px)" },
            ]}
          />
        </div>
      </div>
      {chips.length > 0 && (
        <div className="ptoolbar__chips" aria-label="Bộ lọc đang dùng">
          {chips.map((c) => (
            <span key={c.key} className="active-chip">
              <span className="active-chip__label">{c.label}</span>
              <button type="button" className="active-chip__remove" aria-label={`Bỏ lọc ${c.label}`} onClick={c.onRemove}>
                <X aria-hidden />
              </button>
            </span>
          ))}
          <button type="button" className="link-btn" onClick={clear}>
            Xóa tất cả
          </button>
        </div>
      )}
    </div>
  );
}
