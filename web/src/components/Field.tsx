import { useId, type ReactNode } from "react";
import { CircleAlert } from "lucide-react";
import { cx } from "../lib/cx";

export interface FieldControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  "aria-required"?: true;
}

/**
 * Label + control + hint + error, wired with ids. The error message is a
 * live region so it is announced when it appears.
 */
export function Field({
  label,
  hint,
  error,
  required,
  optional,
  className,
  children,
  id: idProp,
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  required?: boolean;
  optional?: boolean;
  className?: string;
  id?: string;
  children: (props: FieldControlProps) => ReactNode;
}) {
  const autoId = useId();
  const id = idProp ?? `f${autoId}`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [errorId, hintId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cx("field", error && "field--invalid", className)}>
      <label className="field__label" htmlFor={id}>
        {label}
        {required && (
          <span className="field__req" aria-hidden>
            {" "}
            *
          </span>
        )}
        {optional && <span className="field__opt"> (không bắt buộc)</span>}
      </label>
      {children({
        id,
        "aria-describedby": describedBy,
        "aria-invalid": error ? true : undefined,
        "aria-required": required ? true : undefined,
      })}
      {hint && (
        <p className="field__hint" id={hintId}>
          {hint}
        </p>
      )}
      <div aria-live="polite" className="field__error-slot">
        {error && (
          <p className="field__error" id={errorId}>
            <CircleAlert className="field__error-icon" aria-hidden />
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

/** Fieldset-style group for radios/checkboxes. */
export function FieldGroup({
  legend,
  hint,
  error,
  children,
  className,
}: {
  legend: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  children: ReactNode;
  className?: string;
}) {
  const id = useId();
  return (
    <fieldset className={cx("field", "fieldset", error && "field--invalid", className)} aria-describedby={hint ? `${id}-hint` : undefined}>
      <legend className="field__label">{legend}</legend>
      {children}
      {hint && (
        <p className="field__hint" id={`${id}-hint`}>
          {hint}
        </p>
      )}
      <div aria-live="polite" className="field__error-slot">
        {error && (
          <p className="field__error">
            <CircleAlert className="field__error-icon" aria-hidden />
            {error}
          </p>
        )}
      </div>
    </fieldset>
  );
}
