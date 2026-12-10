import { useEffect, useMemo } from "react";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
  useMap,
} from "react-leaflet";
import L from "leaflet";
import type { FacilityOut, StockoutRiskOut, TransferProposalOut } from "../lib/api";
import { RiskBadge } from "./RiskBadge";

const RISK_PRIORITY: Record<string, number> = {
  Critical: 0,
  High: 1,
  Medium: 2,
  Low: 3,
};

const RISK_COLOR: Record<string, string> = {
  Critical: "#dc2626",
  High: "#d97706",
  Medium: "#0284c7",
  Low: "#059669",
};

function FitBounds({ facilities }: { facilities: FacilityOut[] }) {
  const map = useMap();
  useEffect(() => {
    if (facilities.length === 0) return;
    const bounds = L.latLngBounds(facilities.map((f) => [f.latitude, f.longitude]));
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 11 });
  }, [facilities, map]);
  return null;
}

export function NetworkMap({
  facilities,
  risks,
  proposals,
  onSelectFacility,
}: {
  facilities: FacilityOut[];
  risks: StockoutRiskOut[];
  proposals: TransferProposalOut[];
  onSelectFacility?: (facilityId: string) => void;
}) {
  const facilityMap = useMemo(
    () => new Map(facilities.map((f) => [f.id, f])),
    [facilities]
  );

  const worstRiskByFacility = useMemo(() => {
    const map = new Map<string, StockoutRiskOut>();
    for (const r of risks) {
      const prev = map.get(r.facility_id);
      if (!prev || RISK_PRIORITY[r.risk_level] < RISK_PRIORITY[prev.risk_level]) {
        map.set(r.facility_id, r);
      } else if (
        prev &&
        RISK_PRIORITY[r.risk_level] === RISK_PRIORITY[prev.risk_level] &&
        r.risk_score > prev.risk_score
      ) {
        map.set(r.facility_id, r);
      }
    }
    return map;
  }, [risks]);

  const activeTransfers = useMemo(
    () => proposals.filter((p) => p.status === "Pending" || p.status === "Modified"),
    [proposals]
  );

  // Deduplicate transfer corridors for clean arrows while keeping all proposals in popup
  const routeArcs = useMemo(() => {
    const grouped = new Map<
      string,
      { from: FacilityOut; to: FacilityOut; items: TransferProposalOut[] }
    >();
    for (const p of activeTransfers) {
      const from = facilityMap.get(p.from_facility_id);
      const to = facilityMap.get(p.to_facility_id);
      if (!from || !to) continue;
      const key = `${from.id}->${to.id}`;
      const existing = grouped.get(key);
      if (existing) {
        existing.items.push(p);
      } else {
        grouped.set(key, { from, to, items: [p] });
      }
    }
    return Array.from(grouped.values());
  }, [activeTransfers, facilityMap]);

  const defaultCenter: [number, number] =
    facilities.length > 0
      ? [facilities[0].latitude, facilities[0].longitude]
      : [18.5204, 73.8567];

  return (
    <div className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Regional Supply &amp; Transfer Network
          </h2>
          <p className="text-xs text-slate-600">
            Facilities colored by highest stockout risk; dashed lines show active transfer proposals.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-700">
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-red-600" aria-hidden="true" /> Critical
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-600" aria-hidden="true" /> High
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-sky-600" aria-hidden="true" /> Medium
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" aria-hidden="true" /> Low
          </span>
        </div>
      </div>

      <div className="h-[360px] w-full bg-slate-100">
        <MapContainer
          center={defaultCenter}
          zoom={9}
          scrollWheelZoom={false}
          className="h-full w-full"
        >
          <TileLayer
            attribution="&copy; OpenStreetMap contributors"
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitBounds facilities={facilities} />

          {routeArcs.map(({ from, to, items }) => {
            const midLat = (from.latitude + to.latitude) / 2;
            const midLon = (from.longitude + to.longitude) / 2;
            const totalUnits = items.reduce((acc, i) => acc + i.quantity, 0);
            return (
              <div key={`${from.id}->${to.id}`}>
                <Polyline
                  positions={[
                    [from.latitude, from.longitude],
                    [to.latitude, to.longitude],
                  ]}
                  pathOptions={{
                    color: "#0369a1",
                    weight: 3,
                    opacity: 0.85,
                    dashArray: "6 5",
                  }}
                >
                  <Popup>
                    <div className="space-y-1 text-xs">
                      <p className="font-semibold text-slate-900">
                        {from.id} → {to.id} ({totalUnits} units)
                      </p>
                      {items.map((p) => (
                        <p key={p.id} className="text-slate-700">
                          {p.id}: {p.medicine_name} — {p.quantity} units ({p.transit_time_hours}h)
                        </p>
                      ))}
                    </div>
                  </Popup>
                </Polyline>
                <CircleMarker
                  center={[midLat, midLon]}
                  radius={5}
                  pathOptions={{
                    color: "#0369a1",
                    fillColor: "#38bdf8",
                    fillOpacity: 0.95,
                    weight: 2,
                  }}
                >
                  <Tooltip direction="top" opacity={0.95}>
                    {from.id} → {to.id}: {totalUnits} units ({items.length} transfer{items.length > 1 ? "s" : ""})
                  </Tooltip>
                </CircleMarker>
              </div>
            );
          })}

          {facilities.map((fac) => {
            const worst = worstRiskByFacility.get(fac.id);
            const level = worst?.risk_level ?? "Low";
            const color = RISK_COLOR[level] ?? "#059669";
            const radius =
              fac.facility_type === "medical_store"
                ? 11
                : fac.facility_type === "district_hospital"
                ? 10
                : 8;

            return (
              <CircleMarker
                key={fac.id}
                center={[fac.latitude, fac.longitude]}
                radius={radius}
                pathOptions={{
                  color: "#0f172a",
                  weight: 2,
                  fillColor: color,
                  fillOpacity: 0.9,
                }}
              >
                <Tooltip direction="top" offset={[0, -6]}>
                  <span className="font-semibold">{fac.name}</span> — {level}
                </Tooltip>
                <Popup>
                  <div className="min-w-[190px] space-y-1.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-slate-900">{fac.name}</span>
                      <RiskBadge level={level} />
                    </div>
                    <p className="text-slate-600">
                      Type: <span className="uppercase">{fac.facility_type.replace("_", " ")}</span>{" "}
                      | Cold chain: {fac.cold_chain_capable ? "Yes" : "No"}
                    </p>
                    <p className="text-slate-700">
                      Stock: {fac.total_stock_units.toLocaleString()} /{" "}
                      {fac.storage_capacity.toLocaleString()} ({fac.capacity_utilization_pct}%)
                    </p>
                    {worst && (
                      <p className="text-slate-800">
                        Top risk: <strong>{worst.medicine_name}</strong> ({worst.days_of_cover_expected}d cover)
                      </p>
                    )}
                    {onSelectFacility && (
                      <button
                        type="button"
                        onClick={() => onSelectFacility(fac.id)}
                        className="mt-1 inline-block rounded bg-sky-600 px-2 py-1 text-xs font-medium text-white hover:bg-sky-700"
                      >
                        View facility risks
                      </button>
                    )}
                  </div>
                </Popup>
              </CircleMarker>
            );
          })}
        </MapContainer>
      </div>
    </div>
  );
}
