import * as RPopover from "@radix-ui/react-popover";
import { Check, ChevronDown, LoaderCircle, Search } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cx } from "../lib/cx";

interface Row<T> {
  key: string;
  item: T | null;
  label: string;
}

/**
 * Searchable single-select (ARIA combobox + listbox inside a popover).
 * Filtering is done by the caller (client-side or server-side) through
 * `query` / `onQueryChange`.
 */
export function Combobox<T>({
  id,
  value,
  onChange,
  items,
  getKey,
  getLabel,
  renderItem,
  query,
  onQueryChange,
  placeholder = "Chọn…",
  searchPlaceholder = "Tìm…",
  searchLabel = "Tìm trong danh sách",
  emptyText = "Không có kết quả.",
  loading,
  errorText,
  noneLabel,
  ariaDescribedBy,
  ariaInvalid,
  footer,
  selectedLabel,
}: {
  id?: string;
  value: T | null;
  onChange: (v: T | null) => void;
  items: T[];
  getKey: (t: T) => string;
  getLabel: (t: T) => string;
  renderItem?: (t: T) => ReactNode;
  query: string;
  onQueryChange: (q: string) => void;
  placeholder?: string;
  searchPlaceholder?: string;
  searchLabel?: string;
  emptyText?: ReactNode;
  loading?: boolean;
  errorText?: string | null;
  /** When set, the first option clears the value. */
  noneLabel?: string;
  ariaDescribedBy?: string;
  ariaInvalid?: boolean;
  footer?: ReactNode;
  /** Label shown on the trigger (defaults to getLabel(value)). */
  selectedLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const rows: Row<T>[] = [
    ...(noneLabel ? [{ key: "__none", item: null, label: noneLabel }] : []),
    ...items.map((t) => ({ key: getKey(t), item: t, label: getLabel(t) })),
  ];
  const selectedKey = value === null ? (noneLabel ? "__none" : null) : getKey(value);

  useEffect(() => {
    if (!open) return;
    const idx = rows.findIndex((r) => r.key === selectedKey);
    setActive(idx >= 0 ? idx : 0);
    // Only when the popover opens: start on the selected row.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (active >= rows.length) setActive(Math.max(0, rows.length - 1));
  }, [rows.length, active]);

  useEffect(() => {
    if (!open) return;
    const el = document.getElementById(`${listId}-opt-${active}`);
    el?.scrollIntoView({ block: "nearest" });
  }, [active, open, listId]);

  const choose = (row: Row<T>) => {
    onChange(row.item);
    setOpen(false);
    if (query) onQueryChange("");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(rows.length - 1, a + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(0, a - 1));
    } else if (e.key === "PageDown") {
      e.preventDefault();
      setActive((a) => Math.min(rows.length - 1, a + 8));
    } else if (e.key === "PageUp") {
      e.preventDefault();
      setActive((a) => Math.max(0, a - 8));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const row = rows[active];
      if (row) choose(row);
    }
  };

  const triggerText = value !== null ? (selectedLabel ?? getLabel(value)) : noneLabel && selectedKey === "__none" ? noneLabel : null;

  return (
    <RPopover.Root
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        // Start the next search from scratch.
        if (!o && query) onQueryChange("");
      }}
    >
      <RPopover.Trigger asChild>
        <button
          id={id}
          type="button"
          className={cx("select-trigger", "combobox-trigger", !triggerText && "is-placeholder")}
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-describedby={ariaDescribedBy}
          aria-invalid={ariaInvalid || undefined}
        >
          <span className="combobox-trigger__text">{triggerText ?? placeholder}</span>
          <ChevronDown className="select-trigger__chevron" aria-hidden />
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content
          className="combobox-content"
          align="start"
          sideOffset={4}
          collisionPadding={8}
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            inputRef.current?.focus();
          }}
        >
          <div className="combobox-search">
            <Search className="combobox-search__icon" aria-hidden />
            <input
              ref={inputRef}
              type="search"
              className="combobox-search__input"
              role="combobox"
              aria-label={searchLabel}
              aria-autocomplete="list"
              aria-expanded="true"
              aria-controls={listId}
              aria-activedescendant={rows.length ? `${listId}-opt-${active}` : undefined}
              placeholder={searchPlaceholder}
              value={query}
              onChange={(e) => {
                onQueryChange(e.target.value);
                setActive(0);
              }}
              onKeyDown={onKeyDown}
              autoComplete="off"
              spellCheck={false}
            />
            {loading && <LoaderCircle className="combobox-search__spin spin" aria-label="Đang tải" />}
          </div>
          <ul className="combobox-list" role="listbox" id={listId} aria-label={searchLabel}>
            {rows.map((row, i) => (
              <li
                key={row.key}
                id={`${listId}-opt-${i}`}
                role="option"
                aria-selected={row.key === selectedKey}
                className={cx(
                  "combobox-option",
                  i === active && "is-active",
                  row.key === selectedKey && "is-selected",
                  row.item === null && "is-none",
                )}
                onMouseDown={(e) => e.preventDefault()}
                onMouseMove={() => setActive(i)}
                onClick={() => choose(row)}
              >
                <Check className="combobox-option__check" aria-hidden />
                <span className="combobox-option__body">{row.item !== null && renderItem ? renderItem(row.item) : row.label}</span>
              </li>
            ))}
          </ul>
          {errorText ? (
            <p className="combobox-empty" role="alert">
              {errorText}
            </p>
          ) : (
            rows.length === (noneLabel ? 1 : 0) &&
            !loading && (
              <p className="combobox-empty" role="status">
                {emptyText}
              </p>
            )
          )}
          {footer && <div className="combobox-footer">{footer}</div>}
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}
