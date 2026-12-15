/*
 * Profile actions shared by the row kebab, the right-click menu, the quick
 * panel and the bulk bar. Every write goes through POST /profiles/bulk (also
 * for one profile), in chunks of 100, so each row gets its own result.
 * Results are reported as they are: a refusal from the API is shown with its
 * message, never hidden behind a success toast. Bulk "Mở" opens one profile
 * at a time through POST /profiles/{id}/open and stops at the quota.
 */
import {
  ArchiveRestore,
  Copy,
  FolderInput,
  FolderX,
  PanelRightOpen,
  Pencil,
  Tag as TagIcon,
  TagsIcon,
  Trash2,
  UserMinus,
  UserPlus,
} from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { errorMessage, isApiError, isAuthLoss } from "../../api/client";
import { bulkApi, useAfterProfileWrite, useOperators, useProfilesOverview } from "../../api/hooks";
import { BULK_MAX, isAdminOperator, type BulkAction, type BulkResultRow, type ProfileSummary } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Button } from "../../components/Button";
import { Checkbox } from "../../components/Checkbox";
import { Modal } from "../../components/Dialog";
import type { MenuEntry } from "../../components/Menu";
import { InlineAlert } from "../../components/States";
import { TokenInput } from "../../components/TokenInput";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { cleanTags } from "../../lib/text";
import { useCurrentUser } from "../auth/CurrentUser";
import { useRuntime, type CloseTarget } from "../runtime/RuntimeProvider";

export type ActionKind = "move" | "add_tags" | "remove_tags" | "assign" | "trash" | "restore" | "purge";

export interface ActionTarget {
  id: string;
  name: string;
  tags: string[];
  groupId: string | null;
  assigneeId: string | null;
}

export function toTarget(p: Pick<ProfileSummary, "id" | "name" | "tags" | "group" | "assignee">): ActionTarget {
  return { id: p.id, name: p.name, tags: p.tags, groupId: p.group?.id ?? null, assigneeId: p.assignee?.id ?? null };
}

const KIND_ACTION: Record<ActionKind, BulkAction> = {
  move: "move_group",
  add_tags: "add_tags",
  remove_tags: "remove_tags",
  assign: "set_assignee",
  trash: "delete",
  restore: "restore",
  purge: "purge",
};

const TITLE: Record<ActionKind, string> = {
  move: "Chuyển thư mục",
  add_tags: "Gắn tag",
  remove_tags: "Bỏ tag",
  assign: "Giao người phụ trách",
  trash: "Đưa vào thùng rác",
  restore: "Khôi phục từ thùng rác",
  purge: "Xóa vĩnh viễn",
};

const CONFIRM: Record<ActionKind, string> = {
  move: "Chuyển",
  add_tags: "Gắn tag",
  remove_tags: "Bỏ tag",
  assign: "Lưu người phụ trách",
  trash: "Đưa vào thùng rác",
  restore: "Khôi phục",
  purge: "Xóa vĩnh viễn",
};

const REPORT_DESC = "Lý do do máy chủ trả về cho từng profile. Các profile thành công đã được cập nhật.";
const OPEN_REPORT_DESC =
  "Lý do do máy chủ trả về cho từng profile. “Bỏ qua” là profile không gửi yêu cầu mở vì danh sách cho thấy chưa mở được; “Chưa thử” là profile sau điểm dừng.";

export interface BulkOutcome {
  kind: ActionKind | "open";
  okIds: string[];
  failed: BulkResultRow[];
}

/** A selected profile for bulk "Mở"; `skip` is why it is not tried (from the row data). */
export interface OpenTarget {
  id: string;
  name: string;
  skip: string | null;
}

interface Progress {
  label: string;
  done: number;
  total: number;
}

interface ActionsContextValue {
  start: (kind: ActionKind, targets: ActionTarget[]) => void;
  copyIds: (targets: { id: string }[]) => void;
  openMany: (targets: OpenTarget[]) => void;
  closeMany: (targets: CloseTarget[]) => void;
  progress: Progress | null;
}

const ActionsContext = createContext<ActionsContextValue | null>(null);

export function useProfileActions(): ActionsContextValue {
  const v = useContext(ActionsContext);
  if (!v) throw new Error("useProfileActions outside ProfileActionsProvider");
  return v;
}

function chunks<T>(list: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}

interface DialogState {
  kind: ActionKind;
  targets: ActionTarget[];
}

export function ProfileActionsProvider({ children, onSettled }: { children: ReactNode; onSettled?: (o: BulkOutcome) => void }) {
  const toast = useToast();
  const after = useAfterProfileWrite();
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [inlineError, setInlineError] = useState<string | null>(null);
  const [report, setReport] = useState<{
    title: string;
    description: string;
    failed: BulkResultRow[];
    names: Map<string, string>;
    total: number;
  } | null>(null);
  const runtime = useRuntime();
  const settledRef = useRef(onSettled);
  settledRef.current = onSettled;

  const start = useCallback((kind: ActionKind, targets: ActionTarget[]) => {
    if (targets.length === 0) return;
    setInlineError(null);
    setDialog({ kind, targets });
  }, []);

  const copyIds = useCallback(
    (targets: { id: string }[]) => {
      const text = targets.map((t) => t.id).join("\n");
      const done = () =>
        toast.notify({ tone: "success", title: targets.length === 1 ? "Đã copy ID" : `Đã copy ${formatNumber(targets.length)} ID` });
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(text).then(done, () =>
          toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard", description: "Không copy được ID." }),
        );
      } else {
        toast.notify({ tone: "danger", title: "Trình duyệt không hỗ trợ clipboard" });
      }
    },
    [toast],
  );

  const run = useCallback(
    async (kind: ActionKind, targets: ActionTarget[], params: { group_id?: string | null; tags?: string[]; assignee_id?: string | null }, successText: string) => {
      const ids = targets.map((t) => t.id);
      const results: BulkResultRow[] = [];
      setProgress({ label: TITLE[kind], done: 0, total: ids.length });
      for (const chunk of chunks(ids, BULK_MAX)) {
        try {
          const r = await bulkApi.run({ ids: chunk, action: KIND_ACTION[kind], params });
          results.push(...r.results);
        } catch (e) {
          // The whole request was refused (e.g. folder not found, network):
          // every row of this chunk failed with the same reason.
          for (const id of chunk) results.push({ id, ok: false, code: isApiError(e) ? e.code : "error", message: errorMessage(e) });
          if (isAuthLoss(e)) break;
        }
        setProgress({ label: TITLE[kind], done: Math.min(ids.length, results.length), total: ids.length });
      }
      after();
      setProgress(null);
      const failed = results.filter((r) => !r.ok);
      const okIds = results.filter((r) => r.ok).map((r) => r.id);
      // Rows never answered (stopped early) count as failed too.
      const answered = new Set(results.map((r) => r.id));
      for (const id of ids) if (!answered.has(id)) failed.push({ id, ok: false, code: "not_run", message: "Chưa chạy (đã dừng vì lỗi phiên đăng nhập)." });
      settledRef.current?.({ kind, okIds, failed });
      const names = new Map(targets.map((t) => [t.id, t.name]));

      if (failed.length === 0) {
        setDialog(null);
        toast.notify({ tone: "success", title: successText });
        return;
      }
      if (targets.length === 1) {
        setInlineError(failed[0]?.message ?? "Không thực hiện được.");
        return;
      }
      setDialog(null);
      toast.notify({
        tone: okIds.length ? "warning" : "danger",
        title: `Xong ${formatNumber(okIds.length)}/${formatNumber(ids.length)}`,
        description: `${formatNumber(failed.length)} profile không thực hiện được; các profile lỗi vẫn đang được chọn.`,
        action: { label: "Xem chi tiết", onClick: () => setReport({ title: TITLE[kind], description: REPORT_DESC, failed, names, total: ids.length }) },
      });
    },
    [after, toast],
  );

  const openMany = useCallback(
    async (targets: OpenTarget[]) => {
      const names = new Map(targets.map((t) => [t.id, t.name]));
      const failed: BulkResultRow[] = targets.filter((t) => t.skip).map((t) => ({ id: t.id, ok: false, code: "skipped", message: `Bỏ qua: ${t.skip}` }));
      const todo = targets.filter((t) => !t.skip);
      const okIds: string[] = [];
      let placed = 0;
      let queued = 0;
      let stopped: string | null = null;
      setProgress({ label: "Mở", done: 0, total: todo.length });
      for (const [i, t] of todo.entries()) {
        if (stopped) {
          failed.push({ id: t.id, ok: false, code: "not_run", message: `Chưa thử: ${stopped}` });
          continue;
        }
        const r = await runtime.open(t, { quiet: true });
        if (r.kind === "placed" || r.kind === "queued") {
          okIds.push(t.id);
          if (r.kind === "placed") placed += 1;
          else queued += 1;
        } else if (r.kind === "not_placed") {
          failed.push({ id: t.id, ok: false, code: "not_placed", message: "Máy chủ nhận yêu cầu nhưng không xếp được máy chạy." });
        } else {
          failed.push({ id: t.id, ok: false, code: r.code, message: r.message });
          if (r.code === "quota_exceeded") stopped = "đã dừng vì hết lượt mở cùng lúc.";
          else if (r.code === "preferred_worker_busy") stopped = "máy chạy đã đạt giới hạn mở cùng lúc.";
          else if (r.authLoss) stopped = "đã dừng vì lỗi phiên đăng nhập.";
        }
        setProgress({ label: "Mở", done: i + 1, total: todo.length });
      }
      setProgress(null);
      settledRef.current?.({ kind: "open", okIds, failed });
      const refused = failed.filter((f) => f.code !== "skipped" && f.code !== "not_run").length;
      const skipped = failed.length - refused;
      const parts = [`${formatNumber(placed)} đang mở`, `${formatNumber(queued)} chờ slot`, `${formatNumber(refused)} bị từ chối`];
      const notes = [
        stopped === null ? null : `Dừng ở profile hết lượt: ${formatNumber(failed.filter((f) => f.code === "not_run").length)} profile chưa thử.`,
        skipped && stopped === null ? `${formatNumber(skipped)} profile bỏ qua (chưa sẵn sàng, chưa có proxy hoặc đang mở).` : null,
        failed.length ? "Profile chưa mở vẫn đang được chọn." : null,
      ].filter(Boolean);
      toast.notify({
        tone: failed.length === 0 ? "success" : okIds.length ? "warning" : "danger",
        title: `Mở ${formatNumber(targets.length)} profile: ${parts.join(", ")}`,
        description: notes.join(" ") || undefined,
        action: failed.length ? { label: "Xem chi tiết", onClick: () => setReport({ title: "Mở", description: OPEN_REPORT_DESC, failed, names, total: targets.length }) } : undefined,
      });
    },
    [runtime, toast],
  );

  const closeMany = useCallback(
    async (targets: CloseTarget[]) => {
      if (targets.length === 0) return;
      const names = new Map(targets.map((t) => [t.id, t.name]));
      const failed: BulkResultRow[] = [];
      const okIds: string[] = [];
      setProgress({ label: "Đóng", done: 0, total: targets.length });
      for (const [i, t] of targets.entries()) {
        const r = await runtime.closeQuiet(t);
        if (r.ok) {
          okIds.push(t.id);
        } else {
          failed.push({ id: t.id, ok: false, code: r.code ?? "error", message: r.message ?? "Không đóng được." });
          if (r.authLoss) {
            for (const rest of targets.slice(i + 1)) {
              failed.push({ id: rest.id, ok: false, code: "not_run", message: "Chưa thử: lỗi phiên đăng nhập." });
            }
            break;
          }
        }
        setProgress({ label: "Đóng", done: i + 1, total: targets.length });
      }
      setProgress(null);
      settledRef.current?.({ kind: "open", okIds, failed });
      toast.notify({
        tone: failed.length === 0 ? "success" : okIds.length ? "warning" : "danger",
        title: `Đã gửi lệnh đóng ${formatNumber(okIds.length)}/${formatNumber(targets.length)} profile`,
        description: failed.length ? `${formatNumber(failed.length)} profile không đóng được.` : "Cookie & dữ liệu phiên đang được lưu lên đám mây.",
        action: failed.length ? { label: "Xem chi tiết", onClick: () => setReport({ title: "Đóng", description: REPORT_DESC, failed, names, total: targets.length }) } : undefined,
      });
    },
    [runtime, toast],
  );

  const value = useMemo(
    () => ({ start, copyIds, openMany: (t: OpenTarget[]) => void openMany(t), closeMany: (t: CloseTarget[]) => void closeMany(t), progress }),
    [start, copyIds, openMany, closeMany, progress],
  );

  return (
    <ActionsContext.Provider value={value}>
      {children}
      {dialog && (
        <ActionDialog
          key={`${dialog.kind}-${dialog.targets.length}-${dialog.targets[0]?.id ?? ""}`}
          state={dialog}
          busy={progress}
          error={inlineError}
          onClose={() => {
            setDialog(null);
            setInlineError(null);
          }}
          onRun={(params, text) => {
            setInlineError(null);
            void run(dialog.kind, dialog.targets, params, text);
          }}
        />
      )}
      <Modal
        open={report !== null}
        onOpenChange={(o) => {
          if (!o) setReport(null);
        }}
        title={report ? `${report.title}: ${formatNumber(report.failed.length)}/${formatNumber(report.total)} không thực hiện được` : ""}
        description={report?.description}
        size="md"
      >
        {report && (
          <ul className="result-list">
            {report.failed.map((r) => (
              <li key={r.id} className="result-list__item">
                <Avatar name={report.names.get(r.id) ?? r.id} size="sm" />
                <span className="stack-0">
                  <span className="result-list__name">{report.names.get(r.id) ?? r.id}</span>
                  <span className="result-list__msg">{r.message ?? "Không thực hiện được."}</span>
                </span>
                {r.code && <code className="result-list__code">{r.code}</code>}
              </li>
            ))}
          </ul>
        )}
      </Modal>
    </ActionsContext.Provider>
  );
}

// --- dialog ---------------------------------------------------------------------------

function TargetSummary({ targets }: { targets: ActionTarget[] }) {
  if (targets.length === 1) {
    const t = targets[0];
    return (
      <p className="action-target">
        <Avatar name={t?.name ?? ""} size="xs" /> <strong>{t?.name}</strong>
      </p>
    );
  }
  const names = targets.slice(0, 3).map((t) => t.name);
  return (
    <p className="action-target">
      <strong>{formatNumber(targets.length)} profile</strong>
      <span className="muted">
        {" "}
        · {names.join(", ")}
        {targets.length > 3 ? `, +${formatNumber(targets.length - 3)}` : ""}
      </span>
    </p>
  );
}

function OptionList<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { value: T; label: string; sub?: string; avatar?: string; icon?: typeof FolderX }[];
  value: T | null;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div className="option-list" role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <label key={o.value} className={cx("option-list__item", value === o.value && "is-selected")}>
          <input type="radio" name={label} value={o.value} checked={value === o.value} onChange={() => onChange(o.value)} />
          {o.avatar ? <Avatar name={o.avatar} size="xs" /> : o.icon ? <o.icon className="option-list__icon" aria-hidden /> : null}
          <span className="option-list__label">{o.label}</span>
          {o.sub && <span className="option-list__sub num">{o.sub}</span>}
        </label>
      ))}
    </div>
  );
}

const NONE = "__none";

function ActionDialog({
  state,
  busy,
  error,
  onClose,
  onRun,
}: {
  state: DialogState;
  busy: Progress | null;
  error: string | null;
  onClose: () => void;
  onRun: (params: { group_id?: string | null; tags?: string[]; assignee_id?: string | null }, successText: string) => void;
}) {
  const { kind, targets } = state;
  const overview = useProfilesOverview(kind === "move" || kind === "add_tags");
  const operators = useOperators(kind === "assign");
  const single = targets.length === 1 ? targets[0] : null;
  const [folder, setFolder] = useState<string | null>(single?.groupId ?? null);
  const [assignee, setAssignee] = useState<string | null>(single?.assigneeId ?? null);
  const [tags, setTags] = useState<string[]>([]);
  const [removeTags, setRemoveTags] = useState<Set<string>>(new Set());
  const [localError, setLocalError] = useState<string | null>(null);
  const n = targets.length;
  const countText = n === 1 ? "profile" : `${formatNumber(n)} profile`;

  const tagUsage = useMemo(() => {
    const m = new Map<string, number>();
    for (const t of targets) for (const tag of t.tags) m.set(tag, (m.get(tag) ?? 0) + 1);
    return Array.from(m.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [targets]);

  const groups = overview.data?.groups ?? [];
  const ops = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));

  const submit = () => {
    setLocalError(null);
    if (kind === "move") {
      const name = folder ? (groups.find((g) => g.id === folder)?.name ?? "thư mục") : null;
      onRun({ group_id: folder }, name ? `Đã chuyển ${countText} vào “${name}”` : `Đã bỏ thư mục của ${countText}`);
    } else if (kind === "add_tags") {
      const clean = cleanTags(tags);
      if (!clean.length) return setLocalError("Nhập ít nhất một tag.");
      onRun({ tags: clean }, `Đã gắn ${clean.length} tag cho ${countText}`);
    } else if (kind === "remove_tags") {
      if (!removeTags.size) return setLocalError("Chọn ít nhất một tag để bỏ.");
      onRun({ tags: Array.from(removeTags) }, `Đã bỏ ${removeTags.size} tag khỏi ${countText}`);
    } else if (kind === "assign") {
      const name = assignee ? (ops.find((o) => o.id === assignee)?.name ?? "người phụ trách") : null;
      onRun({ assignee_id: assignee }, name ? `Đã giao ${countText} cho ${name}` : `Đã bỏ người phụ trách của ${countText}`);
    } else if (kind === "trash") {
      onRun({}, `Đã chuyển ${countText} vào thùng rác`);
    } else if (kind === "purge") {
      onRun({}, `Đã xóa vĩnh viễn ${countText}`);
    } else {
      onRun({}, `Đã khôi phục ${countText}`);
    }
  };

  let body: ReactNode = null;
  if (kind === "move") {
    body = (
      <OptionList
        label="Thư mục đích"
        value={folder ?? NONE}
        onChange={(v) => setFolder(v === NONE ? null : v)}
        options={[
          { value: NONE, label: "Không thư mục", icon: FolderX },
          ...groups.map((g) => ({ value: g.id, label: g.name, sub: formatNumber(g.count), icon: FolderInput })),
        ]}
      />
    );
  } else if (kind === "add_tags") {
    body = (
      <div className="stack-2">
        <label className="field__label" htmlFor="bulk-tags">
          Tag cần gắn
        </label>
        <TokenInput
          id="bulk-tags"
          value={tags}
          onChange={setTags}
          autoFocus
          suggestions={(overview.data?.tags ?? []).map((t) => ({ value: t.tag, count: t.count }))}
        />
        <p className="field__hint">Enter hoặc dấu phẩy để thêm. Tag đã có trên profile được giữ nguyên.</p>
      </div>
    );
  } else if (kind === "remove_tags") {
    body = tagUsage.length ? (
      <fieldset className="fieldset stack-2">
        <legend className="field__label">Tag trên các profile đã chọn</legend>
        <div className="check-grid">
          {tagUsage.map(([tag, count]) => (
            <Checkbox
              key={tag}
              checked={removeTags.has(tag)}
              onCheckedChange={(v) =>
                setRemoveTags((prev) => {
                  const next = new Set(prev);
                  if (v) next.add(tag);
                  else next.delete(tag);
                  return next;
                })
              }
              label={
                <>
                  {tag} <span className="muted num">({formatNumber(count)})</span>
                </>
              }
            />
          ))}
        </div>
      </fieldset>
    ) : (
      <InlineAlert tone="info" live={false}>
        Các profile đã chọn không có tag nào.
      </InlineAlert>
    );
  } else if (kind === "assign") {
    body = (
      <OptionList
        label="Người phụ trách"
        value={assignee ?? NONE}
        onChange={(v) => setAssignee(v === NONE ? null : v)}
        options={[
          { value: NONE, label: "Chưa giao (bỏ người phụ trách)", icon: UserMinus },
          ...ops.map((o) => ({ value: o.id, label: o.name, avatar: o.name })),
        ]}
      />
    );
  } else if (kind === "trash") {
    body = (
      <p>
        Profile vào thùng rác và khôi phục được sau. Máy chủ chỉ cho xóa profile đang <strong>Sẵn sàng</strong> hoặc chưa khởi tạo xong;
        profile khác sẽ bị từ chối và được liệt kê lại.
      </p>
    );
  } else if (kind === "purge") {
    body = (
      <p>
        Profile sẽ bị <strong>xóa vĩnh viễn</strong> khỏi cơ sở dữ liệu và không thể khôi phục. Các profile đã từng có snapshot bất biến (artifact)
        sẽ được giữ lại để bảo toàn tính toàn vẹn dữ liệu.
      </p>
    );
  } else {
    body = (
      <p>
        Profile quay lại danh sách. Nếu proxy cũ đã gán cho profile khác, profile sẽ ở trạng thái “Xung đột gán proxy” cho tới khi chọn
        proxy mới.
      </p>
    );
  }

  const running = busy !== null;
  const pct = busy ? Math.round((busy.done / Math.max(1, busy.total)) * 100) : 0;
  const danger = kind === "trash" || kind === "purge";

  return (
    <Modal
      open
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      title={TITLE[kind]}
      size="sm"
      role={danger ? "alertdialog" : "dialog"}
      onSubmit={(e) => {
        e.preventDefault();
        if (!running) submit();
      }}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {running ? "Ẩn" : "Hủy"}
          </Button>
          <Button type="submit" variant={danger ? "danger" : "primary"} loading={running} icon={KIND_ICON[kind]}>
            {CONFIRM[kind]}
          </Button>
        </>
      }
    >
      <div className="stack-4">
        <TargetSummary targets={targets} />
        {body}
        {running && (
          <div className="progress" role="status" aria-live="polite">
            <div className="progress__bar">
              <span className="progress__fill" style={{ width: `${pct}%` }} />
            </div>
            <span className="progress__text num">
              Đang xử lý {formatNumber(busy.done)}/{formatNumber(busy.total)}…
            </span>
          </div>
        )}
        {(localError || error) && (
          <InlineAlert tone="danger" title={error ? "Không thực hiện được" : undefined}>
            {localError ?? error}
          </InlineAlert>
        )}
      </div>
    </Modal>
  );
}

const KIND_ICON: Record<ActionKind, typeof TagIcon> = {
  move: FolderInput,
  add_tags: TagIcon,
  remove_tags: TagsIcon,
  assign: UserPlus,
  trash: Trash2,
  restore: ArchiveRestore,
  purge: Trash2,
};

// --- menu model ---------------------------------------------------------------------------

/** The row menu (kebab + right click + quick panel), one definition. */
export function useProfileMenu(openPanel: (id: string, edit?: boolean) => void) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const { start, copyIds } = useProfileActions();
  return useCallback(
    (p: ProfileSummary, inTrash: boolean, { inPanel = false }: { inPanel?: boolean } = {}): MenuEntry[] => {
      const t = [toTarget(p)];
      const entries: MenuEntry[] = [];
      if (!inPanel) entries.push({ id: "open", label: "Xem chi tiết", icon: PanelRightOpen, onSelect: () => openPanel(p.id), shortcut: "Enter" });
      if (!inTrash) {
        if (!inPanel) entries.push({ id: "edit", label: "Sửa nhanh", icon: Pencil, onSelect: () => openPanel(p.id, true) });
        if (isAdmin || p.self_owned) entries.push({ id: "move", label: "Chuyển thư mục…", icon: FolderInput, onSelect: () => start("move", t) });
        entries.push({ id: "tag", label: "Gắn tag…", icon: TagIcon, onSelect: () => start("add_tags", t) });
        if (isAdmin) entries.push({ id: "assign", label: "Giao người phụ trách…", icon: UserPlus, onSelect: () => start("assign", t) });
      }
      entries.push({ id: "copy", label: "Copy ID", icon: Copy, onSelect: () => copyIds(t) });
      if ((isAdmin || p.self_owned) && !inTrash)
        entries.push({ id: "trash", label: "Đưa vào thùng rác", icon: Trash2, danger: true, separatorBefore: true, onSelect: () => start("trash", t) });
      if ((isAdmin || p.self_owned) && inTrash) {
        entries.push({ id: "restore", label: "Khôi phục", icon: ArchiveRestore, separatorBefore: true, onSelect: () => start("restore", t) });
        entries.push({ id: "purge", label: "Xóa vĩnh viễn", icon: Trash2, danger: true, onSelect: () => start("purge", t) });
      }
      return entries;
    },
    [isAdmin, start, copyIds, openPanel],
  );
}
