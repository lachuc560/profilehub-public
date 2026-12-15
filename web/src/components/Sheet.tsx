import * as RDialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { CSSProperties, ReactNode } from "react";
import { cx } from "../lib/cx";
import { IconButton } from "./Button";

/**
 * Right-side sheet (Radix Dialog). Modal by default (overlay + focus trap);
 * `modal={false}` keeps the page behind it usable (the profile quick panel).
 * The caller renders its own header via `header`, or passes `title`.
 */
export function Sheet({
  open,
  onOpenChange,
  title,
  description,
  header,
  children,
  footer,
  width,
  modal = true,
  className,
  bodyClassName,
  onInteractOutside,
  onCloseAutoFocus,
  onEscapeKeyDown,
  onOpenAutoFocus,
  ariaLabel,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title?: ReactNode;
  description?: ReactNode;
  header?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  width?: string;
  modal?: boolean;
  className?: string;
  bodyClassName?: string;
  onInteractOutside?: (e: Event) => void;
  onCloseAutoFocus?: (e: Event) => void;
  onEscapeKeyDown?: (e: KeyboardEvent) => void;
  onOpenAutoFocus?: (e: Event) => void;
  ariaLabel?: string;
}) {
  const style = width ? ({ "--sheet-w": width } as CSSProperties) : undefined;
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange} modal={modal}>
      <RDialog.Portal>
        {modal && <RDialog.Overlay className="overlay overlay--sheet" />}
        <RDialog.Content
          className={cx("sheet", !modal && "sheet--floating", className)}
          style={style}
          aria-label={ariaLabel}
          onInteractOutside={onInteractOutside}
          onCloseAutoFocus={onCloseAutoFocus}
          onEscapeKeyDown={onEscapeKeyDown}
          onOpenAutoFocus={onOpenAutoFocus}
          {...(description ? {} : { "aria-describedby": undefined })}
        >
          {header ?? (
            <div className="sheet__header">
              <div className="sheet__heading">
                <RDialog.Title className="sheet__title">{title}</RDialog.Title>
                {description && <RDialog.Description className="sheet__desc">{description}</RDialog.Description>}
              </div>
              <RDialog.Close asChild>
                <IconButton label="Đóng" icon={X} tooltip={false} />
              </RDialog.Close>
            </div>
          )}
          <div className={cx("sheet__body", bodyClassName)}>{children}</div>
          {footer && <div className="sheet__footer">{footer}</div>}
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}

export const SheetTitle = RDialog.Title;
export const SheetDescription = RDialog.Description;
export const SheetClose = RDialog.Close;
