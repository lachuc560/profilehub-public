import * as RTooltip from "@radix-ui/react-tooltip";
import { cloneElement, useEffect, useRef, useState, type FocusEvent, type PointerEvent, type ReactElement, type ReactNode } from "react";

export const TooltipProvider = RTooltip.Provider;

type Side = "top" | "bottom" | "left" | "right";

export function Tip({
  content,
  children,
  side = "top",
  defaultOpen,
}: {
  content: ReactNode;
  children: ReactElement;
  side?: Side;
  defaultOpen?: boolean;
}) {
  return (
    <RTooltip.Root defaultOpen={defaultOpen}>
      <RTooltip.Trigger asChild>{children}</RTooltip.Trigger>
      <RTooltip.Portal>
        <RTooltip.Content className="tooltip" side={side} sideOffset={6} collisionPadding={8}>
          {content}
          <RTooltip.Arrow className="tooltip__arrow" width={10} height={5} />
        </RTooltip.Content>
      </RTooltip.Portal>
    </RTooltip.Root>
  );
}

type TriggerProps = {
  onPointerEnter?: (e: PointerEvent) => void;
  onPointerLeave?: (e: PointerEvent) => void;
  onFocus?: (e: FocusEvent) => void;
};

/**
 * Same as Tip, but the Radix tooltip is only mounted after the first hover
 * (300 ms) or keyboard focus. Used inside table rows so a 100-row page does
 * not mount hundreds of tooltip roots up front.
 */
export function LazyTip({ content, children, side = "top" }: { content: ReactNode; children: ReactElement<TriggerProps>; side?: Side }) {
  const [armed, setArmed] = useState<false | "hover" | "focus">(false);
  const timer = useRef<number | undefined>(undefined);
  const refocused = useRef(false);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  if (armed) {
    // Mounting the tooltip remounts the trigger; give focus back if it had it.
    const child =
      armed === "focus"
        ? cloneElement(children as ReactElement<TriggerProps & { ref?: (el: HTMLElement | null) => void }>, {
            ref: (el: HTMLElement | null) => {
              if (el && !refocused.current) {
                refocused.current = true;
                el.focus();
              }
            },
          })
        : children;
    return (
      <Tip content={content} side={side} defaultOpen>
        {child}
      </Tip>
    );
  }
  const p = children.props;
  return cloneElement(children, {
    onPointerEnter: (e: PointerEvent) => {
      p.onPointerEnter?.(e);
      if (e.pointerType === "touch") return;
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setArmed("hover"), 300);
    },
    onPointerLeave: (e: PointerEvent) => {
      p.onPointerLeave?.(e);
      window.clearTimeout(timer.current);
    },
    onFocus: (e: FocusEvent) => {
      p.onFocus?.(e);
      if (e.target === e.currentTarget && (e.target as HTMLElement).matches(":focus-visible")) setArmed("focus");
    },
  });
}
