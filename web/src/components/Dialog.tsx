import * as RDialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { cx } from "../lib/cx";
import { Button, IconButton } from "./Button";
import { InlineAlert } from "./States";
import { actionHint, errorMessage, isApiError } from "../api/client";

interface BaseProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  /** Wraps body + footer in a <form>. */
  onSubmit?: (e: FormEvent<HTMLFormElement>) => void;
  role?: "dialog" | "alertdialog";
  className?: string;
  /** Prevent closing on outside click (forms with unsaved input). */
  modalLock?: boolean;
}

function Inner({
  title,
  description,
  children,
  footer,
  onSubmit,
  headerExtra,
}: Pick<BaseProps, "title" | "description" | "children" | "footer" | "onSubmit"> & { headerExtra?: ReactNode }) {
  const body = (
    <>
      <div className="modal__body">{children}</div>
      {footer && <div className="modal__footer">{footer}</div>}
    </>
  );
  return (
    <>
      <div className="modal__header">
        <div className="modal__heading">
          <RDialog.Title className="modal__title">{title}</RDialog.Title>
          {description && <RDialog.Description className="modal__desc">{description}</RDialog.Description>}
        </div>
        {headerExtra}
        <RDialog.Close asChild>
          <IconButton label="Đóng" icon={X} tooltip={false} />
        </RDialog.Close>
      </div>
      {onSubmit ? (
        <form className="modal__form" onSubmit={onSubmit} noValidate>
          {body}
        </form>
      ) : (
        body
      )}
    </>
  );
}

export function Modal({
  open,
  onOpenChange,
  size = "md",
  role = "dialog",
  className,
  modalLock,
  ...rest
}: BaseProps & { size?: "sm" | "md" | "lg" }) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        <RDialog.Overlay className="overlay" />
        <RDialog.Content
          className={cx("modal", `modal--${size}`, className)}
          role={role}
          onPointerDownOutside={modalLock ? (e) => e.preventDefault() : undefined}
          onInteractOutside={modalLock ? (e) => e.preventDefault() : undefined}
          {...(rest.description ? {} : { "aria-describedby": undefined })}
        >
          <Inner {...rest} />
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}

/**
 * Destructive / consequential confirmation. Shows the API error inline and
 * keeps the dialog open so the user can read it.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  children,
  confirmLabel,
  onConfirm,
  danger = true,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  children: ReactNode;
  confirmLabel: string;
  onConfirm: () => Promise<unknown>;
  danger?: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const change = (o: boolean) => {
    if (!o) setError(null);
    onOpenChange(o);
  };
  const run = async () => {
    setPending(true);
    setError(null);
    try {
      await onConfirm();
      onOpenChange(false);
    } catch (e) {
      setError(e);
    } finally {
      setPending(false);
    }
  };
  const hint = isApiError(error) ? actionHint(error.action) : null;
  return (
    <Modal
      open={open}
      onOpenChange={change}
      title={title}
      size="sm"
      role="alertdialog"
      footer={
        <>
          <RDialog.Close asChild>
            <Button variant="secondary">Hủy</Button>
          </RDialog.Close>
          <Button variant={danger ? "danger" : "primary"} loading={pending} onClick={() => void run()}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="confirm-body">{children}</div>
      {error !== null && (
        <InlineAlert tone="danger" title="Không thực hiện được">
          {errorMessage(error)}
          {hint && <span className="alert__hint"> Gợi ý: {hint}.</span>}
        </InlineAlert>
      )}
    </Modal>
  );
}
