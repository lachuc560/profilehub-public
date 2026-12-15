import * as RToggleGroup from "@radix-ui/react-toggle-group";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cx } from "../lib/cx";

export interface SegmentedOption<V extends string> {
  value: V;
  label: ReactNode;
  icon?: LucideIcon;
  disabled?: boolean;
  title?: string;
}

/** Single-choice segmented control (Radix ToggleGroup, roving focus, never empty). */
export function Segmented<V extends string>({
  value,
  onValueChange,
  options,
  ariaLabel,
  size = "md",
  className,
  id,
}: {
  value: V;
  onValueChange: (v: V) => void;
  options: SegmentedOption<V>[];
  ariaLabel: string;
  size?: "sm" | "md";
  className?: string;
  id?: string;
}) {
  return (
    <RToggleGroup.Root
      id={id}
      type="single"
      value={value}
      onValueChange={(v) => {
        if (v) onValueChange(v as V);
      }}
      aria-label={ariaLabel}
      className={cx("segmented", `segmented--${size}`, className)}
    >
      {options.map((o) => (
        <RToggleGroup.Item key={o.value} value={o.value} className="segmented__item" disabled={o.disabled} title={o.title}>
          {o.icon && <o.icon className="segmented__icon" aria-hidden />}
          <span>{o.label}</span>
        </RToggleGroup.Item>
      ))}
    </RToggleGroup.Root>
  );
}
