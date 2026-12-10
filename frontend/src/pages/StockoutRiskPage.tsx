import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Search } from "lucide-react";
import type { FacilityOut, StockoutRiskOut } from "../lib/api";
import { RiskBadge, TierBadge } from "../components/RiskBadge";
import { EmptyState } from "../components/StateFeedback";

type SortColumn =
  | "facility_name"
  | "medicine_name"
  | "current_stock"
  | "days_of_cover_expected"
  | "predicted_stockout_date"
  | "units_short_30d"
  | "risk_score";

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

export function StockoutRiskPage({
  risks,
  facilities,
  initialFacilityFilter = "",
  onSelectRisk,
}: {
  risks: StockoutRiskOut[];
  facilities: FacilityOut[];
  initialFacilityFilter?: string;
  onSelectRisk: (facilityId: string, medicineId: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [levelFilter, setLevelFilter] = useState<string>("All");
  const [facilityFilter, setFacilityFilter] = useState<string>(initialFacilityFilter);
  const [sortCol, setSortCol] = useState<SortColumn>("risk_score");
  const [sortDir, setSortDir] = useState<"ascending" | "descending">("descending");
  const [sortAnnouncement, setSortAnnouncement] = useState("");

  const filteredAndSorted = useMemo(() => {
    const q = search.trim().toLowerCase();
    const filtered = risks.filter((r) => {
      if (levelFilter !== "All" && r.risk_level !== levelFilter) return false;
      if (facilityFilter && r.facility_id !== facilityFilter) return false;
      if (q) {
        const hay = `${r.facility_name} ${r.facility_id} ${r.medicine_name} ${r.medicine_id} ${r.category}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const factor = sortDir === "ascending" ? 1 : -1;
    return [...filtered].sort((a, b) => {
      if (
        sortCol === "current_stock" ||
        sortCol === "days_of_cover_expected" ||
        sortCol === "units_short_30d" ||
        sortCol === "risk_score"
      ) {
        return factor * (a[sortCol] - b[sortCol]);
      }
      if (sortCol === "predicted_stockout_date") {
        const da = a.predicted_stockout_date ?? "9999-12-31";
        const db = b.predicted_stockout_date ?? "9999-12-31";
        return factor * collator.compare(da, db);
      }
      return factor * collator.compare(a[sortCol], b[sortCol]);
    });
  }, [risks, search, levelFilter, facilityFilter, sortCol, sortDir]);

  function handleSort(col: SortColumn, label: string) {
    const nextDir =
      sortCol === col && sortDir === "ascending" ? "descending" : "ascending";
    setSortCol(col);
    setSortDir(nextDir);
    setSortAnnouncement(`Sorted by ${label}, ${nextDir}, ${filteredAndSorted.length} rows`);
  }

  function renderSortIcon(col: SortColumn) {
    if (sortCol !== col) {
      return <ArrowUpDown className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />;
    }
    return sortDir === "ascending" ? (
      <ArrowUp className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
    ) : (
      <ArrowDown className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="min-w-[200px] flex-1">
          <label htmlFor="risk-search" className="block text-xs font-semibold text-slate-700">
            Search facility or medicine
          </label>
          <div className="relative mt-1">
            <Search
              className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400"
              aria-hidden="true"
            />
            <input
              id="risk-search"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="e.g. Amoxicillin, Junnar, Insulin..."
              className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900"
            />
          </div>
        </div>

        <div>
          <label htmlFor="risk-level-select" className="block text-xs font-semibold text-slate-700">
            Risk level
          </label>
          <select
            id="risk-level-select"
            value={levelFilter}
            onChange={(e) => setLevelFilter(e.target.value)}
            className="mt-1 min-h-[38px] rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          >
            <option value="All">All levels</option>
            <option value="Critical">Critical</option>
            <option value="High">High</option>
            <option value="Medium">Medium</option>
            <option value="Low">Low</option>
          </select>
        </div>

        <div>
          <label htmlFor="risk-fac-select" className="block text-xs font-semibold text-slate-700">
            Facility
          </label>
          <select
            id="risk-fac-select"
            value={facilityFilter}
            onChange={(e) => setFacilityFilter(e.target.value)}
            className="mt-1 min-h-[38px] rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          >
            <option value="">All facilities</option>
            {facilities.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name} ({f.id})
              </option>
            ))}
          </select>
        </div>
      </div>

      <div role="status" className="visually-hidden">
        {sortAnnouncement}
      </div>

      {filteredAndSorted.length === 0 ? (
        <EmptyState
          title="No matching stockout risks"
          description="Try clearing the search query or risk level filter."
          action={
            <button
              type="button"
              onClick={() => {
                setSearch("");
                setLevelFilter("All");
                setFacilityFilter("");
              }}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-700"
            >
              Reset filters
            </button>
          }
        />
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="risk-table-caption"
          className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm"
        >
          <table className="min-w-[880px] w-full border-collapse text-left text-sm">
            <caption id="risk-table-caption" className="px-4 py-3 text-left text-xs font-medium text-slate-600">
              Predictive 30-day stockout risk assessments ({filteredAndSorted.length} items). Activate a row to inspect forecasts and AI reasoning.
            </caption>
            <thead className="border-y border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-700">
              <tr>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "facility_name" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("facility_name", "Facility")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Facility</span>
                    {renderSortIcon("facility_name")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "medicine_name" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("medicine_name", "Medicine")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Medicine</span>
                    {renderSortIcon("medicine_name")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "current_stock" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("current_stock", "Stock")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Stock</span>
                    {renderSortIcon("current_stock")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "days_of_cover_expected" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("days_of_cover_expected", "Days of Cover")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Days of Cover</span>
                    {renderSortIcon("days_of_cover_expected")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "predicted_stockout_date" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("predicted_stockout_date", "Predicted Stockout Date")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Predicted Stockout</span>
                    {renderSortIcon("predicted_stockout_date")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "units_short_30d" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("units_short_30d", "30d Shortage")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>30d Short</span>
                    {renderSortIcon("units_short_30d")}
                  </button>
                </th>
                <th
                  scope="col"
                  className="sortable-th"
                  aria-sort={sortCol === "risk_score" ? sortDir : undefined}
                >
                  <button
                    type="button"
                    aria-description="Sortable"
                    onClick={() => handleSort("risk_score", "Risk Score")}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left"
                  >
                    <span>Risk</span>
                    {renderSortIcon("risk_score")}
                  </button>
                </th>
                <th scope="col" className="px-4 py-2.5">
                  Drilldown
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredAndSorted.map((r) => (
                <tr
                  key={`${r.facility_id}-${r.medicine_id}`}
                  onClick={() => onSelectRisk(r.facility_id, r.medicine_id)}
                  className="cursor-pointer transition hover:bg-sky-50/50"
                >
                  <td className="px-4 py-3 font-medium text-slate-900">
                    <div>{r.facility_name}</div>
                    <div className="text-xs text-slate-500">{r.facility_id}</div>
                  </td>
                  <td className="px-4 py-3">
                    <div className="font-medium text-slate-900">{r.medicine_name}</div>
                    <div className="mt-0.5 flex items-center gap-1.5">
                      <TierBadge tier={r.criticality_tier} />
                    </div>
                  </td>
                  <td className="px-4 py-3 tabular-nums text-slate-800">
                    <div>{r.current_stock}</div>
                    {r.incoming_stock_30d > 0 && (
                      <div className="text-xs text-emerald-700">
                        +{r.incoming_stock_30d} incoming
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    <div className="font-semibold text-slate-900">
                      {r.days_of_cover_expected}d
                    </div>
                    <div className="text-xs text-slate-500">
                      [{r.days_of_cover_pessimistic}–{r.days_of_cover_optimistic}d]
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs tabular-nums text-slate-700">
                    {r.predicted_stockout_date ? (
                      <div>
                        <div className="font-semibold text-slate-900">
                          {r.predicted_stockout_date}
                        </div>
                        <div className="text-slate-500">
                          {r.stockout_date_earliest} to {r.stockout_date_latest}
                        </div>
                      </div>
                    ) : (
                      <span className="text-slate-500">No 30d stockout</span>
                    )}
                  </td>
                  <td className="px-4 py-3 tabular-nums font-medium text-slate-800">
                    {r.units_short_30d > 0 ? `${r.units_short_30d}` : "0"}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-col items-start gap-1">
                      <RiskBadge level={r.risk_level} />
                      <span className="text-xs font-medium text-slate-600">
                        Score: {r.risk_score}
                      </span>
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectRisk(r.facility_id, r.medicine_id);
                      }}
                      className="min-h-[32px] rounded-lg border border-sky-300 bg-sky-50 px-2.5 py-1 text-xs font-semibold text-sky-900 hover:bg-sky-100"
                    >
                      Inspect
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
