import type { EngineId } from "../api/types";
import { initials, paletteSlot } from "../lib/avatar";
import { cx } from "../lib/cx";
import { ENGINE_GLYPH, ENGINE_SHORT } from "../lib/labels";
import { LazyTip } from "./Tooltip";

/**
 * Rounded-square initials avatar; color hashed from the name (8 AA pairs).
 * With `engine`, a small C/F glyph sits on the corner (tooltip = engine name).
 */
export function Avatar({
  name,
  size = "md",
  engine,
  className,
}: {
  name: string;
  size?: "xs" | "sm" | "md" | "lg";
  engine?: EngineId;
  className?: string;
}) {
  const slot = paletteSlot(name);
  return (
    <span className={cx("avatar", `avatar--${size}`, className)} data-slot={slot} aria-hidden={engine ? undefined : true}>
      <span className="avatar__initials" aria-hidden>
        {initials(name)}
      </span>
      {engine && <EngineGlyph engine={engine} />}
    </span>
  );
}

export function EngineGlyph({ engine, standalone = false }: { engine: EngineId; standalone?: boolean }) {
  return (
    <LazyTip content={ENGINE_SHORT[engine]}>
      <span
        className={cx("engine-glyph", `engine-glyph--${engine}`, standalone && "engine-glyph--standalone")}
        role="img"
        aria-label={`Engine ${ENGINE_SHORT[engine]}`}
        tabIndex={standalone ? 0 : -1}
      >
        {ENGINE_GLYPH[engine]}
      </span>
    </LazyTip>
  );
}
