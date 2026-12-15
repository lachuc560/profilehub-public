import { forwardRef } from "react";
import type { FieldControlProps } from "../../components/Field";

/** 6-digit TOTP input: numeric keypad, one-time-code autofill, digits only. */
export const CodeInput = forwardRef<
  HTMLInputElement,
  FieldControlProps & { value: string; onChange: (v: string) => void; autoFocus?: boolean }
>(function CodeInput({ value, onChange, ...rest }, ref) {
  return (
    <input
      {...rest}
      ref={ref}
      className="input input--code"
      type="text"
      inputMode="numeric"
      pattern="[0-9]*"
      autoComplete="one-time-code"
      maxLength={7}
      spellCheck={false}
      value={value}
      onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 6))}
    />
  );
});
