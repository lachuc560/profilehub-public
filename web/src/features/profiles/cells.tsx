/* Table cells for the profile list. Pure, cheap, memo-friendly. */
import { StickyNote } from "lucide-react";
import type { ReactNode } from "react";
import type { ProfileAccountRef, ProfileSummary } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge, FixtureBadge, StateBadge } from "../../components/Badge";
import { Flag } from "../../components/Flag";
import { LazyTip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { formatFull, formatRelative, formatShort } from "../../lib/format";
import { countryName } from "../../lib/geo";
import {
  ENGINE_SHORT,
  LOGIN_STATE_LABEL,
  loginTone,
  platformLabel,
  stateInfo,
  TARGET_OS_LABEL,
} from "../../lib/labels";
import { PROTOCOL_LABEL } from "../../lib/proxyText";
import type { TimeMode } from "../../lib/ui";
import { RunNoteText } from "../runtime/RunControl";
import type { RunNote } from "../runtime/runState";

/** "Lưu 3 giờ trước" / "Lưu 29/09 05:34", the other form in the tooltip. */
export function TimeText({ at, prefix, mode }: { at: string; prefix?: string; mode: TimeMode }) {
  const main = mode === "relative" ? formatRelative(at) : formatShort(at);
  const other = mode === "relative" ? formatFull(at) : `${formatRelative(at)} · ${formatFull(at)}`;
  return (
    <LazyTip content={other}>
      <time dateTime={at} className="time-text">
        {prefix ? `${prefix} ` : ""}
        {main}
      </time>
    </LazyTip>
  );
}

export function ProfileCell({
  p,
  inlineFolder,
  inlineNote,
}: {
  p: ProfileSummary;
  inlineFolder?: ReactNode;
  inlineNote?: ReactNode;
}) {
  const tags = p.tags.slice(0, 2);
  const more = p.tags.length - tags.length;
  return (
    <div className="pcell">
      <Avatar name={p.name} engine={p.engine} />
      <div className="pcell__text">
        <div className="pcell__line1">
          <span className="pcell__name" title={p.name}>
            {p.name}
          </span>
          {p.fixture && <FixtureBadge />}
          {inlineNote !== undefined ? (
            inlineNote
          ) : (
            p.note && (
              <LazyTip content={<span className="tooltip__note">{p.note.length > 240 ? `${p.note.slice(0, 237)}…` : p.note}</span>}>
                <span className="pcell__note" aria-label={`Ghi chú: ${p.note.slice(0, 120)}`} role="img">
                  <StickyNote aria-hidden />
                </span>
              </LazyTip>
            )
          )}
        </div>
        <div className="pcell__line2 cell-sub">
          {inlineFolder !== undefined ? (
            inlineFolder
          ) : (
            <span className={cx("pcell__folder", !p.group && "is-none")}>{p.group ? p.group.name : "Chưa xếp thư mục"}</span>
          )}
          {p.fingerprint?.short && (
            <>
              <span className="sep" aria-hidden>
                ·
              </span>
              <LazyTip
                content={
                  <span className="stack-1">
                    <span className="mono">FP {p.fingerprint.short}</span>
                    <span>
                      {p.fingerprint.specs.os} · {p.fingerprint.specs.brand} {p.fingerprint.specs.platform_version} ·{" "}
                      {p.fingerprint.specs.cores} nhân · {p.fingerprint.specs.screen?.width ?? "?"}×
                      {p.fingerprint.specs.screen?.height ?? "?"}
                    </span>
                    <span>
                      {p.fingerprint.specs.locale} · {p.fingerprint.specs.timezone} · seed {p.fingerprint.seed}
                    </span>
                    {p.fingerprint.specs.gpu && (
                      <span className="mono small">
                        {p.fingerprint.specs.persona ? `${p.fingerprint.specs.persona} · ` : ""}
                        {p.fingerprint.specs.gpu}
                      </span>
                    )}
                    {p.fingerprint.specs.user_agent && <span className="mono small">{p.fingerprint.specs.user_agent}</span>}
                  </span>
                }
              >
                <span className="mini-tag" aria-label={`Fingerprint ${p.fingerprint.short}`}>
                  FP {p.fingerprint.short.slice(0, 8)}
                </span>
              </LazyTip>
            </>
          )}
          {tags.length > 0 && (
            <>
              <span className="sep" aria-hidden>
                ·
              </span>
              <span className="pcell__tags" title={p.tags.join(", ")}>
                {tags.map((t) => (
                  <span key={t} className="mini-tag">
                    {t}
                  </span>
                ))}
                {more > 0 && <span className="mini-tag mini-tag--more">+{more}</span>}
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** Status badge + one line: the runtime note (queue, holder, closing) or the last save. */
export function StatusCell({ p, mode, note }: { p: ProfileSummary; mode: TimeMode; note?: RunNote | null }) {
  const info = stateInfo(p.state, p.pending_operation);
  return (
    <div className="cell-2">
      <StateBadge state={p.state} pending={p.pending_operation} title={info.description} />
      <span className="cell-sub">
        {note ? (
          <RunNoteText note={note} />
        ) : p.holder ? (
          <span className="run-note" title={`Người mở phiên: ${p.holder.name}`}>
            Người mở: {p.holder.name}
          </span>
        ) : p.last_commit_at ? (
          <TimeText at={p.last_commit_at} prefix="Lưu Telegram" mode={mode} />
        ) : (
          "Chưa có bản lưu"
        )}
      </span>
    </div>
  );
}

const PLATFORM_ABBR: Record<string, string> = {
  facebook: "Fb",
  instagram: "Ig",
  tiktok: "Tt",
  shopee: "Sh",
  lazada: "Lz",
  google: "G",
  zalo: "Za",
  x: "X",
  youtube: "Yt",
  amazon: "Am",
};

export function platformAbbr(p: string): string {
  return PLATFORM_ABBR[p] ?? (p.slice(0, 1).toUpperCase() + p.slice(1, 2));
}

function AccountChip({ a }: { a: ProfileAccountRef }) {
  const tone = loginTone(a.login_state);
  const label = a.login_state ? LOGIN_STATE_LABEL[a.login_state] : "Chưa ai đánh dấu";
  return (
    <LazyTip
      content={
        <span className="stack-0">
          <strong>
            {platformLabel(a.platform)} · {a.handle}
          </strong>
          <span>Nhân sự đánh dấu: {label}</span>
        </span>
      }
    >
      <span className="acc-chip">
        <span className="acc-chip__abbr" aria-hidden>
          {platformAbbr(a.platform)}
        </span>
        <span className={cx("dot", `dot--${tone}`)} aria-hidden />
        <span className="sr-only">
          {platformLabel(a.platform)} {a.handle}: {label}.
        </span>
      </span>
    </LazyTip>
  );
}

export function AccountsCell({ accounts }: { accounts: ProfileAccountRef[] | undefined }) {
  const list = accounts ?? [];
  if (list.length === 0) return <span className="cell-empty">—</span>;
  const shown = list.slice(0, 3);
  const more = list.length - shown.length;
  return (
    <span className="acc-chips">
      {shown.map((a) => (
        <AccountChip key={a.id} a={a} />
      ))}
      {more > 0 && (
        <LazyTip content={list.slice(3).map((a) => `${platformLabel(a.platform)} · ${a.handle}`).join(", ")}>
          <span className="acc-chip acc-chip--more">+{more}</span>
        </LazyTip>
      )}
    </span>
  );
}

export function ProxyCell({ proxy, allowDirect }: { proxy: ProfileSummary["proxy"]; allowDirect?: boolean }) {
  if (!proxy && allowDirect) {
    return (
      <Badge tone="neutral" className="badge--compact" title="Ra mạng trực tiếp bằng IP của máy chạy">
        Mạng trực tiếp
      </Badge>
    );
  }
  if (!proxy) {
    return (
      <Badge tone="warning" className="badge--compact" title="Chưa gán proxy: chưa đủ cấu hình để mở">
        Chưa có proxy
      </Badge>
    );
  }
  const country = proxy.country ?? null;
  const check = proxy.last_check ?? null;
  return (
    <div className="cell-2 proxy-cell">
      <span className="proxy-cell__line">
        <Flag code={country} />
        <span className="proxy-cell__cc" title={country ? countryName(country) : "Chưa đặt quốc gia"}>
          {country ?? "—"}
        </span>
        {proxy.protocol && <span className="proto-tag">{PROTOCOL_LABEL[proxy.protocol]}</span>}
        <span className="proxy-cell__label" title={`${proxy.label} — ${proxy.display}`}>
          {proxy.label}
        </span>
      </span>
      <span className="cell-sub">
        {check ? (
          <span className={check.ok ? "text-success" : "text-danger"}>
            {check.ok ? "Kiểm OK" : "Kiểm lỗi"} · {formatRelative(check.at)}
          </span>
        ) : (
          "Chưa kiểm"
        )}
      </span>
    </div>
  );
}

export function EngineCell({ p }: { p: ProfileSummary }) {
  return (
    <div className="cell-2">
      <span className="engine-cell">
        <span className="engine-cell__name">{ENGINE_SHORT[p.engine]}</span>
        <span className="os-tag">{TARGET_OS_LABEL[p.target_os]}</span>
      </span>
      <span className="cell-sub" title={p.engine_build_id}>
        {p.engine === "aliasmode_firefox" ? "Firefox" : "Chromium"}
      </span>
    </div>
  );
}

export function AssigneeCell({ assignee }: { assignee: ProfileSummary["assignee"] }) {
  if (!assignee) return <span className="cell-empty">Chưa giao</span>;
  return (
    <span className="person">
      <Avatar name={assignee.name} size="xs" />
      <span className="person__name" title={assignee.name}>
        {assignee.name}
      </span>
    </span>
  );
}
