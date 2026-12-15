import * as RCheckbox from "@radix-ui/react-checkbox";
import { Check, Minus } from "lucide-react";
import { useId, type MouseEvent, type ReactNode } from "react";
import { cx } from "../lib/cx";

export type CheckState = boolean | "indeterminate";

export function Checkbox({
  checked,
  onCheckedChange,
  label,
  ariaLabel,
  description,
  disabled,
  id: idProp,
  className,
  onClick,
}: {
  checked: CheckState;
  onCheckedChange: (v: boolean) => void;
  label?: ReactNode;
  ariaLabel?: string;
  description?: ReactNode;
  disabled?: boolean;
  id?: string;
  className?: string;
  /** Raw click (e.g. to read shiftKey); preventDefault() skips the toggle. */
  onClick?: (e: MouseEvent<HTMLButtonElement>) => void;
}) {
  const auto = useId();
  const id = idProp ?? `cb${auto}`;
  const box = (
    <RCheckbox.Root
      id={id}
      className="checkbox"
      checked={checked}
      onCheckedChange={(v) => onCheckedChange(v === true)}
      aria-label={label ? undefined : ariaLabel}
      aria-describedby={description ? `${id}-desc` : undefined}
      disabled={disabled}
      onClick={onClick}
    >
      <RCheckbox.Indicator className="checkbox__indicator">
        {checked === "indeterminate" ? <Minus aria-hidden /> : <Check aria-hidden />}
      </RCheckbox.Indicator>
    </RCheckbox.Root>
  );
  if (!label) return box;
  return (
    <div className={cx("check-row", disabled && "is-disabled", className)}>
      {box}
      <div className="check-row__text">
        <label htmlFor={id} className="check-row__label">
          {label}
        </label>
        {description && (
          <p className="check-row__desc" id={`${id}-desc`}>
            {description}
          </p>
        )}
      </div>
    </div>
  );
}
