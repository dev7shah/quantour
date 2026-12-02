"use client";

import { useMemo, useState, type KeyboardEvent, type MouseEvent } from "react";
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type ColumnFiltersState,
  type SortingState,
} from "@tanstack/react-table";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Search,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

export interface DataTableProps<TData> {
  data: TData[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  columns: ColumnDef<TData, any>[];
  searchPlaceholder?: string;
  searchColumn?: string;
  enableSearch?: boolean;
  emptyMessage?: string;
  onRowClick?: (row: TData) => void;
  initialSorting?: SortingState;
  compact?: boolean;
  stickyHeader?: boolean;
  maxHeightClassName?: string;
  pageSize?: number;
  className?: string;
}

function isInteractiveTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return Boolean(
    target.closest("button, a, input, select, textarea, [role='button']"),
  );
}

export function DataTable<TData>({
  data,
  columns,
  searchPlaceholder = "Filter rows…",
  searchColumn,
  enableSearch = false,
  emptyMessage = "No matching records available for the selected scope.",
  onRowClick,
  initialSorting = [],
  compact = false,
  stickyHeader = true,
  maxHeightClassName,
  pageSize,
  className,
}: DataTableProps<TData>) {
  const [sorting, setSorting] = useState<SortingState>(initialSorting);
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([]);
  const [globalFilter, setGlobalFilter] = useState("");

  const searchValue = useMemo(() => {
    if (searchColumn) {
      const found = columnFilters.find((f) => f.id === searchColumn);
      return typeof found?.value === "string" ? found.value : "";
    }
    return globalFilter;
  }, [searchColumn, columnFilters, globalFilter]);

  const handleSearchChange = (value: string) => {
    if (searchColumn) {
      setColumnFilters(value ? [{ id: searchColumn, value }] : []);
    } else {
      setGlobalFilter(value);
    }
  };

  const hasPagination = typeof pageSize === "number" && pageSize > 0;

  const table = useReactTable({
    data,
    columns,
    state: {
      sorting,
      columnFilters,
      globalFilter,
    },
    initialState: hasPagination
      ? {
          pagination: {
            pageIndex: 0,
            pageSize,
          },
        }
      : undefined,
    onSortingChange: setSorting,
    onColumnFiltersChange: setColumnFilters,
    onGlobalFilterChange: setGlobalFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    ...(hasPagination
      ? { getPaginationRowModel: getPaginationRowModel() }
      : {}),
  });

  const rows = table.getRowModel().rows;
  const filteredTotal = table.getFilteredRowModel().rows.length;

  return (
    <div
      className={cn(
        "flex flex-col overflow-hidden rounded-md border border-[#E2E8F0] bg-white",
        className,
      )}
    >
      {enableSearch ? (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] bg-slate-50/60 px-3 py-2">
          <div className="relative w-full max-w-xs">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-slate-400" />
            <Input
              value={searchValue}
              onChange={(e) => handleSearchChange(e.target.value)}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
              className="h-7 bg-white pl-8 text-xs"
            />
          </div>
          <div className="font-mono text-[11px] text-[#475569] tabular-nums">
            {filteredTotal} record{filteredTotal === 1 ? "" : "s"}
          </div>
        </div>
      ) : null}

      <div
        className={cn(
          "w-full overflow-x-auto",
          maxHeightClassName ? cn("overflow-y-auto", maxHeightClassName) : "",
        )}
      >
        <table className="w-full border-collapse text-left text-xs tabular-nums">
          <thead
            className={cn(
              "border-b border-[#E2E8F0] bg-slate-50 text-[11px] font-semibold tracking-wider text-[#475569] uppercase",
              stickyHeader && "sticky top-0 z-10",
            )}
          >
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  const canSort = header.column.getCanSort();
                  const sorted = header.column.getIsSorted();
                  const metaAlign = (
                    header.column.columnDef.meta as
                      | { align?: "left" | "right" | "center" }
                      | undefined
                  )?.align;

                  return (
                    <th
                      key={header.id}
                      scope="col"
                      className={cn(
                        "whitespace-nowrap select-none",
                        compact ? "px-2.5 py-2" : "px-3.5 py-2.5",
                        metaAlign === "right" && "text-right",
                        metaAlign === "center" && "text-center",
                      )}
                    >
                      {header.isPlaceholder ? null : canSort ? (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className={cn(
                            "inline-flex cursor-pointer items-center gap-1 rounded-sm font-semibold text-[#475569] transition-colors hover:text-[#0F172A] focus-visible:outline-2 focus-visible:outline-[#1D4ED8]",
                            metaAlign === "right" && "flex-row-reverse",
                          )}
                        >
                          <span>
                            {flexRender(
                              header.column.columnDef.header,
                              header.getContext(),
                            )}
                          </span>
                          {sorted === "asc" ? (
                            <ArrowUp className="size-3 text-[#1D4ED8]" />
                          ) : sorted === "desc" ? (
                            <ArrowDown className="size-3 text-[#1D4ED8]" />
                          ) : (
                            <ArrowUpDown className="size-3 text-slate-400" />
                          )}
                        </button>
                      ) : (
                        flexRender(
                          header.column.columnDef.header,
                          header.getContext(),
                        )
                      )}
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>

          <tbody className="divide-y divide-[#E2E8F0] bg-white">
            {rows.length === 0 ? (
              <tr>
                <td
                  colSpan={Math.max(columns.length, 1)}
                  className="px-4 py-8 text-center text-xs text-[#475569]"
                >
                  {emptyMessage}
                </td>
              </tr>
            ) : (
              rows.map((row) => {
                const interactive = Boolean(onRowClick);

                const handleClick = (e: MouseEvent<HTMLTableRowElement>) => {
                  if (!onRowClick) return;
                  if (isInteractiveTarget(e.target)) return;
                  onRowClick(row.original);
                };

                const handleKeyDown = (
                  e: KeyboardEvent<HTMLTableRowElement>,
                ) => {
                  if (!onRowClick) return;
                  if (e.target !== e.currentTarget) return;
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onRowClick(row.original);
                  }
                };

                return (
                  <tr
                    key={row.id}
                    tabIndex={interactive ? 0 : undefined}
                    onClick={interactive ? handleClick : undefined}
                    onKeyDown={interactive ? handleKeyDown : undefined}
                    className={cn(
                      "transition-colors",
                      interactive
                        ? "cursor-pointer hover:bg-blue-50/50 focus-visible:bg-blue-50/70 focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-[#1D4ED8]"
                        : "hover:bg-slate-50/70",
                    )}
                  >
                    {row.getVisibleCells().map((cell) => {
                      const metaAlign = (
                        cell.column.columnDef.meta as
                          | { align?: "left" | "right" | "center" }
                          | undefined
                      )?.align;
                      return (
                        <td
                          key={cell.id}
                          className={cn(
                            "align-middle text-[#0F172A]",
                            compact ? "px-2.5 py-2" : "px-3.5 py-2.5",
                            metaAlign === "right" && "text-right",
                            metaAlign === "center" && "text-center",
                          )}
                        >
                          {flexRender(
                            cell.column.columnDef.cell,
                            cell.getContext(),
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {hasPagination && filteredTotal > (pageSize ?? 0) ? (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] bg-slate-50/60 px-3 py-2 text-[11px] text-[#475569]">
          <span className="font-mono tabular-nums">
            Page {table.getState().pagination.pageIndex + 1} of{" "}
            {Math.max(1, table.getPageCount())} · {filteredTotal} rows
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="xs"
              disabled={!table.getCanPreviousPage()}
              onClick={() => table.previousPage()}
              aria-label="Previous page"
            >
              <ChevronLeft className="size-3" />
              <span>Prev</span>
            </Button>
            <Button
              variant="outline"
              size="xs"
              disabled={!table.getCanNextPage()}
              onClick={() => table.nextPage()}
              aria-label="Next page"
            >
              <span>Next</span>
              <ChevronRight className="size-3" />
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
