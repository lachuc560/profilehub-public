import * as RSelect from "@radix-ui/react-select";
import { Check, ChevronDown, ChevronUp } from "lucide-react";
import type { ReactNode } from "react";
import { cx } from "../lib/cx";

export interface SelectOption<V extends string> {
  value: V;
  label: string;
  hint?: ReactNode;
  disabled?: boolean;
}

/** Radix Select. Item values cannot be "", so callers use a sentinel such as "__all". */
export function Select<V extends string>({
  value,
  onValueChange,
  options,
  placeholder,
  id,
  ariaLabel,
  ariaDescribedBy,
  ariaInvalid,
  size = "md",
  className,
  disabled,
}: {
  value: V | undefined;
  onValueChange: (v: V) => void;
  options: SelectOption<V>[];
  placeholder?: string;
  id?: string;
  ariaLabel?: string;
  ariaDescribedBy?: string;
  ariaInvalid?: boolean;
  size?: "sm" | "md";
  className?: string;
  disabled?: boolean;
}) {
  return (
    <RSelect.Root value={value} onValueChange={(v) => onValueChange(v as V)} disabled={disabled}>
      <RSelect.Trigger
        id={id}
        className={cx("select-trigger", `select-trigger--${size}`, className)}
        aria-label={ariaLabel}
        aria-describedby={ariaDescribedBy}
        aria-invalid={ariaInvalid || undefined}
      >
        <RSelect.Value placeholder={placeholder} />
        <RSelect.Icon asChild>
          <ChevronDown className="select-trigger__chevron" aria-hidden />
        </RSelect.Icon>
      </RSelect.Trigger>
      <RSelect.Portal>
        <RSelect.Content className="select-content" position="popper" sideOffset={4} collisionPadding={8}>
          <RSelect.ScrollUpButton className="select-scroll">
            <ChevronUp aria-hidden />
          </RSelect.ScrollUpButton>
          <RSelect.Viewport className="select-viewport">
            {options.map((o) => (
              <RSelect.Item key={o.value} value={o.value} disabled={o.disabled} className="select-item" textValue={o.label}>
                <RSelect.ItemIndicator className="select-item__check">
                  <Check aria-hidden />
                </RSelect.ItemIndicator>
                <RSelect.ItemText>{o.label}</RSelect.ItemText>
                {o.hint !== undefined && <span className="select-item__hint">{o.hint}</span>}
              </RSelect.Item>
            ))}
          </RSelect.Viewport>
          <RSelect.ScrollDownButton className="select-scroll">
            <ChevronDown aria-hidden />
          </RSelect.ScrollDownButton>
        </RSelect.Content>
      </RSelect.Portal>
    </RSelect.Root>
  );
}
