import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react";
import { formatNumber } from "../lib/format";
import { PAGE_SIZES, type PageSize } from "../lib/prefs";
import { IconButton } from "./Button";
import { Select } from "./Select";

export function Pagination({
  page,
  pageSize,
  total,
  onPage,
  onPageSize,
  label = "dòng",
}: {
  page: number;
  pageSize: number;
  total: number;
  onPage: (p: number) => void;
  onPageSize?: (s: PageSize) => void;
  label?: string;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <nav className="pagination" aria-label="Phân trang">
      <p className="pagination__range" aria-live="polite">
        {total === 0 ? (
          `0 ${label}`
        ) : (
          <>
            <strong>
              {formatNumber(from)}–{formatNumber(to)}
            </strong>{" "}
            trên {formatNumber(total)} {label}
          </>
        )}
      </p>
      <div className="pagination__controls">
        {onPageSize && (
          <label className="pagination__size">
            <span className="pagination__size-label">Mỗi trang</span>
            <Select<string>
              size="sm"
              ariaLabel="Số dòng mỗi trang"
              value={String(pageSize)}
              onValueChange={(v) => onPageSize(Number(v) as PageSize)}
              options={PAGE_SIZES.map((s) => ({ value: String(s), label: String(s) }))}
            />
          </label>
        )}
        <IconButton size="sm" variant="ghost" label="Trang đầu" icon={ChevronsLeft} disabled={page <= 1} onClick={() => onPage(1)} />
        <IconButton
          size="sm"
          variant="ghost"
          label="Trang trước"
          icon={ChevronLeft}
          disabled={page <= 1}
          onClick={() => onPage(page - 1)}
        />
        <span className="pagination__page">
          Trang <strong>{formatNumber(Math.min(page, pages))}</strong> / {formatNumber(pages)}
        </span>
        <IconButton
          size="sm"
          variant="ghost"
          label="Trang sau"
          icon={ChevronRight}
          disabled={page >= pages}
          onClick={() => onPage(page + 1)}
        />
        <IconButton
          size="sm"
          variant="ghost"
          label="Trang cuối"
          icon={ChevronsRight}
          disabled={page >= pages}
          onClick={() => onPage(pages)}
        />
      </div>
    </nav>
  );
}
