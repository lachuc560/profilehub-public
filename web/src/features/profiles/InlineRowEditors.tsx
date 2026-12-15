/* Inline row popovers for the Profiles table (note, folder, proxy, assignee). */
import * as RPopover from "@radix-ui/react-popover";
import { Check, ChevronDown, Globe2, Pencil, Search, StickyNote, X } from "lucide-react";
import { useState, type MouseEvent } from "react";
import { errorMessage } from "../../api/client";
import { useOperators, usePatchProfile, useProfilesOverview, useProxies, useSetProfileProxy } from "../../api/hooks";
import { isAdminOperator, type ProfilePatchRequest, type ProfileSummary } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Button } from "../../components/Button";
import { Flag } from "../../components/Flag";
import { LazyTip } from "../../components/Tooltip";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { PROTOCOL_LABEL } from "../../lib/proxyText";
import { AssigneeCell, ProxyCell } from "./cells";

function stopClick(e: MouseEvent) {
  e.stopPropagation();
}

export function InlineNoteButton({ p, disabled }: { p: ProfileSummary; disabled: boolean }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(p.note ?? "");
  const patch = usePatchProfile(p.id);
  const toast = useToast();

  if (disabled) {
    if (!p.note) return null;
    return (
      <LazyTip content={<span className="tooltip__note">{p.note.length > 240 ? `${p.note.slice(0, 237)}…` : p.note}</span>}>
        <span className="pcell__note" aria-label={`Ghi chú: ${p.note.slice(0, 120)}`} role="img">
          <StickyNote aria-hidden />
        </span>
      </LazyTip>
    );
  }

  const save = async () => {
    try {
      await patch.mutateAsync({ note: draft });
      toast.notify({ tone: "success", title: "Đã lưu ghi chú" });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không lưu được ghi chú", description: errorMessage(err) });
    }
  };

  return (
    <RPopover.Root
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        if (v) setDraft(p.note ?? "");
      }}
    >
      <RPopover.Trigger asChild>
        <button
          type="button"
          data-no-row-click
          onClick={stopClick}
          className={cx("inline-trigger inline-trigger--note", p.note ? "has-note" : "is-empty")}
          title={p.note ? p.note.slice(0, 200) : "Thêm ghi chú"}
          aria-label={p.note ? `Sửa ghi chú cho ${p.name}` : `Thêm ghi chú cho ${p.name}`}
        >
          <StickyNote aria-hidden />
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content
          className="popover popover--form inline-popover"
          align="start"
          sideOffset={6}
          collisionPadding={8}
          onClick={stopClick}
        >
          <div className="stack-3">
            <span className="field__label">Ghi chú · {p.name}</span>
            <textarea
              className="textarea"
              rows={3}
              maxLength={4000}
              autoFocus
              value={draft}
              placeholder="Nhập ghi chú (Ctrl+Enter để lưu)…"
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                  e.preventDefault();
                  void save();
                }
              }}
            />
            <div className="row-end">
              <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
                Hủy
              </Button>
              <Button size="sm" variant="primary" loading={patch.isPending} onClick={() => void save()}>
                Lưu
              </Button>
            </div>
          </div>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}

export function InlineFolderChip({ p, canChange }: { p: ProfileSummary; canChange: boolean }) {
  const [open, setOpen] = useState(false);
  const overview = useProfilesOverview(open);
  const patch = usePatchProfile(p.id);
  const toast = useToast();
  const groups = overview.data?.groups ?? [];

  if (!canChange) {
    return <span className={cx("pcell__folder", !p.group && "is-none")}>{p.group ? p.group.name : "Chưa xếp thư mục"}</span>;
  }

  const pick = async (groupId: string | null) => {
    if ((p.group?.id ?? null) === groupId) {
      setOpen(false);
      return;
    }
    try {
      await patch.mutateAsync({ group_id: groupId });
      toast.notify({ tone: "success", title: "Đã chuyển thư mục" });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không chuyển được thư mục", description: errorMessage(err) });
    }
  };

  return (
    <RPopover.Root open={open} onOpenChange={setOpen}>
      <RPopover.Trigger asChild>
        <button
          type="button"
          data-no-row-click
          onClick={stopClick}
          className={cx("inline-trigger inline-trigger--folder", !p.group && "is-none")}
          title="Bấm để chuyển thư mục"
          aria-label={`Chuyển thư mục cho ${p.name}`}
        >
          <span>{p.group ? p.group.name : "Chưa xếp thư mục"}</span>
          <ChevronDown className="inline-trigger__chev" aria-hidden />
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover inline-popover" align="start" sideOffset={6} collisionPadding={8} onClick={stopClick}>
          <div className="inline-popover__head">Chuyển thư mục</div>
          <div className="inline-popover__list">
            <button
              type="button"
              className={cx("inline-popover__item", !p.group && "is-selected")}
              disabled={patch.isPending}
              onClick={() => void pick(null)}
            >
              <span className="muted">Chưa xếp thư mục</span>
              {!p.group && <Check className="inline-popover__check" aria-hidden />}
            </button>
            {groups.map((g) => (
              <button
                key={g.id}
                type="button"
                className={cx("inline-popover__item", p.group?.id === g.id && "is-selected")}
                disabled={patch.isPending}
                onClick={() => void pick(g.id)}
              >
                <span>{g.name}</span>
                {p.group?.id === g.id && <Check className="inline-popover__check" aria-hidden />}
              </button>
            ))}
          </div>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}

export function InlineProxyCell({ p, canChange, isLive }: { p: ProfileSummary; canChange: boolean; isLive: boolean }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const freeProxies = useProxies({ assigned: false, page_size: 100 }, open);
  const setProxy = useSetProfileProxy();
  const patch = usePatchProfile(p.id);
  const toast = useToast();

  if (!canChange || isLive) {
    return (
      <div title={isLive ? "Đóng profile trước khi đổi proxy" : undefined}>
        <ProxyCell proxy={p.proxy} allowDirect={p.allow_direct_egress} />
      </div>
    );
  }

  const items = (freeProxies.data?.items ?? []).filter((px) => {
    const s = q.trim().toLowerCase();
    if (!s) return true;
    return `${px.label} ${px.host} ${px.expected_country ?? ""} ${px.protocol}`.toLowerCase().includes(s);
  });

  const pickProxy = async (proxyId: string) => {
    try {
      await setProxy.mutateAsync({ profileId: p.id, proxyId });
      toast.notify({ tone: "success", title: "Đã gắn proxy" });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không gắn được proxy", description: errorMessage(err) });
    }
  };

  const setDirect = async () => {
    try {
      await patch.mutateAsync({ proxy_id: null, allow_direct_egress: true } as ProfilePatchRequest);
      toast.notify({ tone: "success", title: "Đã chuyển sang mạng trực tiếp" });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không đổi được proxy", description: errorMessage(err) });
    }
  };

  const busy = setProxy.isPending || patch.isPending;

  return (
    <RPopover.Root
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        if (v) setQ("");
      }}
    >
      <RPopover.Trigger asChild>
        <button
          type="button"
          data-no-row-click
          onClick={stopClick}
          className="inline-trigger inline-trigger--cell"
          title="Bấm để đổi nhanh proxy"
          aria-label={`Đổi proxy cho ${p.name}`}
        >
          <ProxyCell proxy={p.proxy} allowDirect={p.allow_direct_egress} />
          <Pencil className="inline-trigger__edit" aria-hidden />
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover inline-popover inline-popover--wide" align="start" sideOffset={6} collisionPadding={8} onClick={stopClick}>
          <div className="inline-popover__head">Đổi nhanh proxy · {p.name}</div>
          <div className="inline-popover__search">
            <Search size={13} aria-hidden />
            <input
              type="search"
              className="input input--sm"
              placeholder="Tìm proxy trống…"
              value={q}
              autoFocus
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <div className="inline-popover__list">
            {freeProxies.isPending ? (
              <p className="muted small inline-popover__empty">Đang tải proxy trống…</p>
            ) : items.length === 0 ? (
              <p className="muted small inline-popover__empty">Không có proxy trống phù hợp.</p>
            ) : (
              items.map((px) => (
                <button
                  key={px.id}
                  type="button"
                  className="inline-popover__item"
                  disabled={busy}
                  onClick={() => void pickProxy(px.id)}
                >
                  <span className="inline-gap">
                    <Flag code={px.expected_country} />
                    <span className="proto-tag">{PROTOCOL_LABEL[px.protocol]}</span>
                    <span>{px.label}</span>
                  </span>
                  <span className="mono small muted">
                    {px.host}:{px.port}
                  </span>
                </button>
              ))
            )}
          </div>
          {(p.proxy || !p.allow_direct_egress) && (
            <div className="inline-popover__foot">
              <Button size="sm" variant="ghost" icon={p.proxy ? X : Globe2} disabled={busy} onClick={() => void setDirect()}>
                {p.proxy ? "Bỏ proxy (Mạng trực tiếp)" : "Dùng mạng trực tiếp"}
              </Button>
            </div>
          )}
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}

export function InlineAssigneeCell({ p, canChange }: { p: ProfileSummary; canChange: boolean }) {
  const [open, setOpen] = useState(false);
  const operators = useOperators(open);
  const patch = usePatchProfile(p.id);
  const toast = useToast();

  if (!canChange) {
    return <AssigneeCell assignee={p.assignee} />;
  }

  const ops = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));

  const pick = async (assigneeId: string | null) => {
    if ((p.assignee?.id ?? null) === assigneeId) {
      setOpen(false);
      return;
    }
    try {
      await patch.mutateAsync({ assignee_id: assigneeId });
      toast.notify({ tone: "success", title: "Đã cập nhật phụ trách" });
      setOpen(false);
    } catch (err) {
      toast.notify({ tone: "danger", title: "Không cập nhật được phụ trách", description: errorMessage(err) });
    }
  };

  return (
    <RPopover.Root open={open} onOpenChange={setOpen}>
      <RPopover.Trigger asChild>
        <button
          type="button"
          data-no-row-click
          onClick={stopClick}
          className="inline-trigger inline-trigger--cell"
          title="Bấm để giao / đổi người phụ trách"
          aria-label={`Đổi phụ trách cho ${p.name}`}
        >
          <AssigneeCell assignee={p.assignee} />
          <Pencil className="inline-trigger__edit" aria-hidden />
        </button>
      </RPopover.Trigger>
      <RPopover.Portal>
        <RPopover.Content className="popover inline-popover" align="start" sideOffset={6} collisionPadding={8} onClick={stopClick}>
          <div className="inline-popover__head">Người phụ trách</div>
          <div className="inline-popover__list">
            <button
              type="button"
              className={cx("inline-popover__item", !p.assignee && "is-selected")}
              disabled={patch.isPending}
              onClick={() => void pick(null)}
            >
              <span className="muted">Chưa giao</span>
              {!p.assignee && <Check className="inline-popover__check" aria-hidden />}
            </button>
            {operators.isPending ? (
              <p className="muted small inline-popover__empty">Đang tải…</p>
            ) : (
              ops.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  className={cx("inline-popover__item", p.assignee?.id === o.id && "is-selected")}
                  disabled={patch.isPending}
                  onClick={() => void pick(o.id)}
                >
                  <span className="inline-gap">
                    <Avatar name={o.name} size="xs" />
                    <span>{o.name}</span>
                  </span>
                  {p.assignee?.id === o.id && <Check className="inline-popover__check" aria-hidden />}
                </button>
              ))
            )}
          </div>
        </RPopover.Content>
      </RPopover.Portal>
    </RPopover.Root>
  );
}
