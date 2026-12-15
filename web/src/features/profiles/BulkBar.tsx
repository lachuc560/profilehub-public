import { ArchiveRestore, Copy, FolderInput, LoaderCircle, Play, Square, Tag, Tags, Trash2, UserPlus, X } from "lucide-react";
import type { ProfileSummary } from "../../api/types";
import { BULK_MAX } from "../../api/types";
import { Button, DisabledAction, IconButton } from "../../components/Button";
import { Tip } from "../../components/Tooltip";
import { formatNumber } from "../../lib/format";
import { stateInfo } from "../../lib/labels";
import { toTarget, useProfileActions, type OpenTarget } from "./actions";
import { useCurrentUser } from "../auth/CurrentUser";
import type { CloseTarget } from "../runtime/RuntimeProvider";

/** Why bulk "Mở" does not try this row (from the row data; the API still judges the rest). */
function openSkip(p: ProfileSummary, isAdmin: boolean): string | null {
  if (p.holder || p.state === "starting" || p.state === "running" || p.state === "closing") {
    return p.holder ? `đang mở bởi ${p.holder.name}` : stateInfo(p.state, p.pending_operation).label.toLowerCase();
  }
  if (!isAdmin && p.permissions?.can_run === false) return "không có quyền mở";
  if (!p.proxy && !p.allow_direct_egress) return "chưa có proxy";
  if (p.state !== "ready") return stateInfo(p.state, p.pending_operation).label.toLowerCase();
  return null;
}

/** Floating bar for the current selection (bottom center). */
export function BulkBar({
  selected,
  isAdmin,
  inTrash,
  onClear,
}: {
  selected: ReadonlyMap<string, ProfileSummary>;
  isAdmin: boolean;
  inTrash: boolean;
  onClear: () => void;
}) {
  const { start, copyIds, openMany, closeMany, progress } = useProfileActions();
  const me = useCurrentUser().operator;
  const n = selected.size;
  if (n === 0 && !progress) return null;
  const targets = () => Array.from(selected.values()).map(toTarget);
  const openTargets: OpenTarget[] = Array.from(selected.values()).map((p) => ({ id: p.id, name: p.name, skip: openSkip(p, isAdmin) }));
  const openable = openTargets.filter((t) => !t.skip).length;
  const closeTargets: CloseTarget[] = Array.from(selected.values())
    .filter((p) => (p.state === "running" || p.state === "starting") && (isAdmin || p.holder?.id === me.id || p.permissions?.can_run !== false))
    .map((p) => ({ id: p.id, name: p.name, holder: p.holder ?? null, queued: false }));
  const canTrashAll = isAdmin || Array.from(selected.values()).every((p) => Boolean(p.self_owned));
  return (
    <div className="bulkbar" role="region" aria-label="Thao tác hàng loạt">
      <span className="bulkbar__count" aria-live="polite">
        {progress ? (
          <>
            <LoaderCircle className="spin bulkbar__spin" aria-hidden />
            {progress.label}: {formatNumber(progress.done)}/{formatNumber(progress.total)}
          </>
        ) : (
          <>
            <strong className="num">{formatNumber(n)}</strong> đã chọn
            {n > BULK_MAX && <span className="bulkbar__note"> · chạy {Math.ceil(n / BULK_MAX)} đợt</span>}
          </>
        )}
      </span>
      <span className="bulkbar__sep" aria-hidden />
      <div className="bulkbar__actions">
        {!inTrash && canTrashAll && (
          <Button size="sm" variant="ghost" icon={FolderInput} disabled={Boolean(progress)} onClick={() => start("move", targets())}>
            Chuyển thư mục
          </Button>
        )}
        {!inTrash && (
          <Button size="sm" variant="ghost" icon={Tag} disabled={Boolean(progress)} onClick={() => start("add_tags", targets())}>
            Gắn tag
          </Button>
        )}
        {!inTrash && (
          <Button size="sm" variant="ghost" icon={Tags} disabled={Boolean(progress)} onClick={() => start("remove_tags", targets())}>
            Bỏ tag
          </Button>
        )}
        {!inTrash && isAdmin && (
          <Button size="sm" variant="ghost" icon={UserPlus} disabled={Boolean(progress)} onClick={() => start("assign", targets())}>
            Giao cho…
          </Button>
        )}
        <Button size="sm" variant="ghost" icon={Copy} onClick={() => copyIds(targets())}>
          Copy ID
        </Button>
        {canTrashAll && !inTrash && (
          <Button size="sm" variant="danger-ghost" icon={Trash2} disabled={Boolean(progress)} onClick={() => start("trash", targets())}>
            Đưa vào thùng rác
          </Button>
        )}
        {canTrashAll && inTrash && (
          <>
            <Button size="sm" variant="ghost" icon={ArchiveRestore} disabled={Boolean(progress)} onClick={() => start("restore", targets())}>
              Khôi phục
            </Button>
            <Button size="sm" variant="danger-ghost" icon={Trash2} disabled={Boolean(progress)} onClick={() => start("purge", targets())}>
              Xóa vĩnh viễn
            </Button>
          </>
        )}
        {!inTrash && closeTargets.length > 0 && (
          <Button size="sm" variant="secondary" icon={Square} disabled={Boolean(progress)} onClick={() => closeMany(closeTargets)}>
            {closeTargets.length === n ? "Đóng" : `Đóng ${formatNumber(closeTargets.length)}/${formatNumber(n)}`}
          </Button>
        )}
        {!inTrash &&
          (openable === 0 ? (
            <DisabledAction label="Mở" icon={Play} reason="Không có profile nào sẵn sàng để mở trong các profile đã chọn" />
          ) : (
            <Tip
              content={
                openable === n
                  ? `Mở lần lượt ${formatNumber(n)} profile; dừng khi hết lượt mở cùng lúc`
                  : `Mở lần lượt ${formatNumber(openable)} profile sẵn sàng; bỏ qua ${formatNumber(n - openable)}`
              }
            >
              <Button size="sm" variant="secondary" icon={Play} disabled={Boolean(progress)} onClick={() => openMany(openTargets)}>
                {openable === n ? "Mở" : `Mở ${formatNumber(openable)}/${formatNumber(n)}`}
              </Button>
            </Tip>
          ))}
      </div>
      <IconButton size="sm" label="Bỏ chọn (Esc)" icon={X} onClick={onClear} />
    </div>
  );
}
