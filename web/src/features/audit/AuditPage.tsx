import { FilterX, ScrollText } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAudit } from "../../api/hooks";
import type { AuditItem } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { ResultBadge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { Pagination } from "../../components/Pagination";
import { Segmented } from "../../components/Segmented";
import { EmptyState, ErrorState, InlineAlert, LoadingNote, Skeleton } from "../../components/States";
import { LazyTip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { formatDateTime, formatFull, formatRelative } from "../../lib/format";
import { AUDIT_ACTION_PREFIXES, auditActionLabel } from "../../lib/labels";
import { isPageSize, readPref, writePref, type PageSize } from "../../lib/prefs";
import { summarizeDetails } from "../../lib/text";
import { useUi } from "../../lib/ui";
import { PageHeader } from "../shell/AppShell";

const ALL = "__all";

function actorText(e: AuditItem): string {
  if (e.actor_name) return e.actor_name;
  if (e.actor_kind === "cli") return "CLI";
  if (e.actor_kind === "system") return "Hệ thống";
  if (e.actor_kind === "agent") return "Worker";
  return "Không rõ";
}

/** "Hôm nay", "Hôm qua", "29/09/2026" group headers. */
function dayLabel(iso: string): string {
  const d = new Date(iso);
  const today = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(today) - start(d)) / 86_400_000);
  if (diff === 0) return "Hôm nay";
  if (diff === 1) return "Hôm qua";
  return formatDateTime(iso).slice(0, 10);
}

export function AuditPage() {
  const ui = useUi();
  const [action, setAction] = useState<string>(ALL);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(() => readPref<PageSize>("audit.pageSize", 50, isPageSize));
  useEffect(() => setPage(1), [action, pageSize]);
  const list = useAudit({ action: action === ALL ? undefined : action, page, page_size: pageSize });
  const items = list.data?.items ?? [];

  let lastDay = "";

  return (
    <>
      <PageHeader title="Hoạt động" count={list.data?.total ?? null} countLabel="sự kiện" subtitle="mới nhất trước" />
      <div className="page">
        <section className="table-card" aria-label="Nhật ký hoạt động">
          <div className="ptoolbar">
            <div className="ptoolbar__row" role="search" aria-label="Lọc hoạt động">
              <Segmented<string>
                size="sm"
                ariaLabel="Lọc theo loại hành động"
                value={action}
                onValueChange={setAction}
                options={[{ value: ALL, label: "Tất cả" }, ...AUDIT_ACTION_PREFIXES]}
                className="segmented--wrap"
              />
              {action !== ALL && (
                <Button size="sm" variant="ghost" icon={FilterX} onClick={() => setAction(ALL)}>
                  Xóa bộ lọc
                </Button>
              )}
            </div>
          </div>
          {list.isError && !list.data ? (
            <ErrorState error={list.error} onRetry={() => void list.refetch()} title="Không tải được nhật ký hoạt động" />
          ) : (
            <>
              <div className={cx("ptable-wrap", list.isFetching && !list.isPending && "is-refreshing")}>
                <div className="table-progress" aria-hidden={!list.isFetching} />
                <table className="ptable ptable--audit" aria-busy={list.isFetching} aria-label="Nhật ký hoạt động">
                  <thead>
                    <tr>
                      <th scope="col" className="col-time">
                        Thời gian
                      </th>
                      <th scope="col">Người thực hiện</th>
                      <th scope="col">Hành động</th>
                      <th scope="col">Profile</th>
                      <th scope="col">Kết quả</th>
                      <th scope="col" className="col-details">
                        Chi tiết
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.isPending &&
                      Array.from({ length: 14 }, (_, i) => (
                        <tr key={i} aria-hidden className="prow prow--skeleton">
                          {Array.from({ length: 6 }, (_, j) => (
                            <td key={j}>
                              <Skeleton width={`${45 + (((i + j) * 9) % 45)}%`} />
                            </td>
                          ))}
                        </tr>
                      ))}
                    {!list.isPending && items.length === 0 && (
                      <tr className="prow--empty">
                        <td colSpan={6}>
                          <EmptyState icon={ScrollText} title={action === ALL ? "Chưa có hoạt động" : "Không có hoạt động thuộc loại này"} compact>
                            Mọi đăng nhập, thay đổi profile, proxy, nhân sự và quyền đều được ghi ở đây.
                          </EmptyState>
                        </td>
                      </tr>
                    )}
                    {!list.isPending &&
                      items.flatMap((e) => {
                        const summary = summarizeDetails(e.details);
                        const actor = actorText(e);
                        const day = dayLabel(e.at);
                        const rows = [];
                        if (day !== lastDay) {
                          lastDay = day;
                          rows.push(
                            <tr key={`day-${e.id}`} className="day-row">
                              <th scope="rowgroup" colSpan={6}>
                                {day}
                              </th>
                            </tr>,
                          );
                        }
                        rows.push(
                          <tr key={e.id} className={cx("prow", e.result !== "ok" && "is-failed")}>
                            <td className="col-time">
                              <LazyTip content={formatFull(e.at)}>
                                <time dateTime={e.at}>{ui.timeMode === "relative" ? formatRelative(e.at) : formatDateTime(e.at).slice(11)}</time>
                              </LazyTip>
                            </td>
                            <td>
                              <span className="person">
                                <Avatar name={actor} size="xs" />
                                <span className="person__name">{actor}</span>
                              </span>
                            </td>
                            <td>
                              <span className="cell-2">
                                <span>{auditActionLabel(e.action)}</span>
                                <span className="cell-sub mono">{e.action}</span>
                              </span>
                            </td>
                            <td>
                              {e.profile_id ? (
                                <Link to={`/profiles/${e.profile_id}`} className="link">
                                  {e.profile_name ?? "Profile"}
                                </Link>
                              ) : (
                                <span className="cell-empty">—</span>
                              )}
                            </td>
                            <td>
                              <ResultBadge result={e.result} />
                            </td>
                            <td className="col-details">
                              {summary ? (
                                <span className="mono small details-text" title={summary}>
                                  {summary}
                                </span>
                              ) : (
                                <span className="cell-empty">—</span>
                              )}
                            </td>
                          </tr>,
                        );
                        return rows;
                      })}
                  </tbody>
                </table>
              </div>
              {list.isPending && <LoadingNote label="Đang tải nhật ký…" />}
              {list.isError && list.data && (
                <InlineAlert tone="danger" title="Không làm mới được nhật ký">
                  {list.error.message}
                </InlineAlert>
              )}
              <div className="table-card__footer">
                <Pagination
                  page={page}
                  pageSize={pageSize}
                  total={list.data?.total ?? 0}
                  onPage={setPage}
                  onPageSize={(s) => {
                    setPageSize(s);
                    writePref("audit.pageSize", s);
                  }}
                  label="sự kiện"
                />
              </div>
            </>
          )}
        </section>
      </div>
    </>
  );
}
