import { X } from "lucide-react";
import { useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { cx } from "../lib/cx";
import { formatNumber } from "../lib/format";
import { fold } from "../lib/text";

export interface TokenSuggestion {
  value: string;
  count?: number;
}

/**
 * Tag input: Enter / comma / Tab adds a tag, Backspace on empty removes the
 * last one; suggestions (e.g. existing tags with counts) appear as a listbox.
 * Max 20 tags × 40 characters, same as the API.
 */
export function TokenInput({
  id,
  value,
  onChange,
  suggestions = [],
  placeholder = "Thêm tag…",
  ariaLabel,
  ariaDescribedBy,
  max = 20,
  autoFocus,
}: {
  id?: string;
  value: string[];
  onChange: (tags: string[]) => void;
  suggestions?: TokenSuggestion[];
  placeholder?: string;
  ariaLabel?: string;
  ariaDescribedBy?: string;
  max?: number;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const matches = useMemo(() => {
    const q = fold(text.trim());
    const chosen = new Set(value);
    return suggestions.filter((s) => !chosen.has(s.value) && (!q || fold(s.value).includes(q))).slice(0, 8);
  }, [suggestions, text, value]);

  const add = (raw: string) => {
    const t = raw.trim().replace(/,+$/, "").slice(0, 40);
    if (!t || value.includes(t) || value.length >= max) {
      setText("");
      return;
    }
    onChange([...value, t]);
    setText("");
    setActive(0);
    // Close suggestions after a pick; typing or ArrowDown opens them again.
    setOpen(false);
  };

  const remove = (t: string) => {
    onChange(value.filter((x) => x !== t));
    inputRef.current?.focus();
  };

  const showList = open && matches.length > 0;

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" && matches.length) {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(matches.length - 1, a + 1));
    } else if (e.key === "ArrowUp" && matches.length) {
      e.preventDefault();
      setActive((a) => Math.max(0, a - 1));
    } else if (e.key === "Enter") {
      if (showList && matches[active] && !text.trim().length) {
        e.preventDefault();
        add(matches[active].value);
      } else if (showList && matches[active] && fold(matches[active].value).startsWith(fold(text.trim()))) {
        e.preventDefault();
        add(matches[active].value);
      } else if (text.trim()) {
        e.preventDefault();
        add(text);
      }
    } else if ((e.key === "," || e.key === "Tab") && text.trim()) {
      e.preventDefault();
      add(text);
    } else if (e.key === "Backspace" && !text && value.length) {
      onChange(value.slice(0, -1));
    } else if (e.key === "Escape" && open) {
      e.stopPropagation();
      setOpen(false);
    }
  };

  return (
    <div className="token-input" onClick={() => inputRef.current?.focus()}>
      <ul className="token-input__tokens" aria-label="Tag đã chọn">
        {value.map((t) => (
          <li key={t} className="token">
            <span className="token__text">{t}</span>
            <button
              type="button"
              className="token__remove"
              aria-label={`Bỏ tag ${t}`}
              onClick={(e) => {
                e.stopPropagation();
                remove(t);
              }}
            >
              <X aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      <input
        ref={inputRef}
        id={id}
        className="token-input__field"
        value={text}
        placeholder={value.length >= max ? `Tối đa ${max} tag` : placeholder}
        disabled={value.length >= max}
        onChange={(e) => {
          setText(e.target.value.slice(0, 40));
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => {
          window.setTimeout(() => setOpen(false), 120);
          if (text.trim()) add(text);
        }}
        onKeyDown={onKeyDown}
        role="combobox"
        aria-label={ariaLabel}
        aria-describedby={ariaDescribedBy}
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList ? `${listId}-${active}` : undefined}
        autoComplete="off"
        spellCheck={false}
        autoFocus={autoFocus}
      />
      {showList && (
        <ul className="token-input__list" id={listId} role="listbox" aria-label="Gợi ý tag">
          {matches.map((m, i) => (
            <li
              key={m.value}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={cx("token-input__option", i === active && "is-active")}
              onMouseDown={(e) => e.preventDefault()}
              onMouseMove={() => setActive(i)}
              onClick={() => add(m.value)}
            >
              <span>{m.value}</span>
              {m.count !== undefined && <span className="token-input__count num">{formatNumber(m.count)}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
