import { forwardRef, useId, type ButtonHTMLAttributes, type MouseEvent, type ReactNode } from "react";
import { LoaderCircle, type LucideIcon } from "lucide-react";
import { cx } from "../lib/cx";
import { Tip } from "./Tooltip";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "danger-ghost";
export type ButtonSize = "sm" | "md";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: LucideIcon;
  iconRight?: LucideIcon;
  /** Shows a spinner and ignores clicks, but keeps focus on the button. */
  loading?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = "secondary",
    size = "md",
    icon: Icon,
    iconRight: IconRight,
    loading = false,
    className,
    children,
    type = "button",
    onClick,
    ...rest
  },
  ref,
) {
  const handleClick = (e: MouseEvent<HTMLButtonElement>) => {
    if (loading) {
      e.preventDefault();
      return;
    }
    onClick?.(e);
  };
  return (
    <button
      ref={ref}
      type={type}
      className={cx("btn", `btn--${variant}`, `btn--${size}`, loading && "is-loading", className)}
      aria-disabled={loading || undefined}
      onClick={handleClick}
      {...rest}
    >
      {loading ? <LoaderCircle className="btn__icon spin" aria-hidden /> : Icon ? <Icon className="btn__icon" aria-hidden /> : null}
      {children !== undefined && children !== null && <span className="btn__label">{children}</span>}
      {IconRight && <IconRight className="btn__icon" aria-hidden />}
    </button>
  );
});

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  label: string;
  icon: LucideIcon;
  variant?: ButtonVariant;
  size?: ButtonSize;
  tooltip?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, icon: Icon, variant = "ghost", size = "md", tooltip = true, className, type = "button", ...rest },
  ref,
) {
  const btn = (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      className={cx("btn", "btn--icon", `btn--${variant}`, `btn--${size}`, className)}
      {...rest}
    >
      <Icon className="btn__icon" aria-hidden />
    </button>
  );
  return tooltip ? <Tip content={label}>{btn}</Tip> : btn;
});

/**
 * An action that exists but cannot run yet. It stays focusable (aria-disabled)
 * so keyboard users reach the tooltip, and the reason is also exposed via
 * aria-describedby.
 */
export function DisabledAction({
  label,
  reason,
  icon: Icon,
  size = "sm",
  showReason = false,
}: {
  label: ReactNode;
  reason: string;
  icon?: LucideIcon;
  size?: ButtonSize;
  showReason?: boolean;
}) {
  const id = useId();
  return (
    <span className="disabled-action">
      <Tip content={reason}>
        <button
          type="button"
          className={cx("btn", "btn--secondary", `btn--${size}`, "is-disabled")}
          aria-disabled="true"
          aria-describedby={id}
          onClick={(e) => e.preventDefault()}
        >
          {Icon && <Icon className="btn__icon" aria-hidden />}
          <span className="btn__label">{label}</span>
        </button>
      </Tip>
      <span id={id} className={showReason ? "disabled-action__reason" : "sr-only"}>
        {reason}
      </span>
    </span>
  );
}
