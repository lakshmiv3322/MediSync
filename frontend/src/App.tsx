import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  Bot,
  CalendarClock,
  LayoutDashboard,
  Menu,
  PlayCircle,
  RefreshCw,
  ShoppingCart,
  Sliders,
  TrendingUp,
  X,
} from "lucide-react";
import {
  api,
  type AuditLogOut,
  type ExpiryRiskOut,
  type FacilityOut,
  type MedicineOut,
  type NetworkSummaryOut,
  type ProcurementPlanOut,
  type ProposalPlanOut,
  type ScenarioOut,
  type StockoutRiskOut,
} from "./lib/api";
import { DemoWalkthroughModal } from "./components/DemoWalkthroughModal";
import { RiskDetailDrawer } from "./components/RiskDetailDrawer";
import { ErrorState, LoadingState } from "./components/StateFeedback";
import { AskAIPage } from "./pages/AskAIPage";
import { CommandCenterPage } from "./pages/CommandCenterPage";
import { ExpiryIntelligencePage } from "./pages/ExpiryIntelligencePage";
import { ImpactPage } from "./pages/ImpactPage";
import { ProcurementPage } from "./pages/ProcurementPage";
import { RedistributionPage } from "./pages/RedistributionPage";
import { SimulatorPage } from "./pages/SimulatorPage";
import { StockoutRiskPage } from "./pages/StockoutRiskPage";

type NavTab =
  | "command"
  | "risk"
  | "expiry"
  | "redistribution"
  | "procurement"
  | "simulator"
  | "impact"
  | "ask";

const NAV_ITEMS: Array<{ id: NavTab; label: string; Icon: typeof LayoutDashboard }> = [
  { id: "command", label: "Command Center", Icon: LayoutDashboard },
  { id: "risk", label: "Stockout Risk", Icon: AlertTriangle },
  { id: "expiry", label: "Expiry Intelligence", Icon: CalendarClock },
  { id: "redistribution", label: "Redistribution", Icon: ArrowLeftRight },
  { id: "procurement", label: "Procurement", Icon: ShoppingCart },
  { id: "simulator", label: "Simulator", Icon: Sliders },
  { id: "impact", label: "Impact", Icon: TrendingUp },
  { id: "ask", label: "Ask AI", Icon: Bot },
];

export default function App() {
  const [activeTab, setActiveTab] = useState<NavTab>("command");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const [scenarios, setScenarios] = useState<ScenarioOut[]>([]);
  const [summary, setSummary] = useState<NetworkSummaryOut | null>(null);
  const [facilities, setFacilities] = useState<FacilityOut[]>([]);
  const [medicines, setMedicines] = useState<MedicineOut[]>([]);
  const [risks, setRisks] = useState<StockoutRiskOut[]>([]);
  const [expiries, setExpiries] = useState<ExpiryRiskOut[]>([]);
  const [proposalPlan, setProposalPlan] = useState<ProposalPlanOut | null>(null);
  const [procurementPlan, setProcurementPlan] = useState<ProcurementPlanOut | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLogOut[]>([]);

  const [loading, setLoading] = useState(true);
  const [switchingScenario, setSwitchingScenario] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [liveNotice, setLiveNotice] = useState<string>("");

  const [riskFacilityPreFilter, setRiskFacilityPreFilter] = useState("");
  const [drawerTarget, setDrawerTarget] = useState<{
    facilityId: string;
    medicineId: string;
  } | null>(null);
  const [walkthroughOpen, setWalkthroughOpen] = useState(false);

  const refreshAll = useCallback(async (notice?: string) => {
    setError(null);
    try {
      // Warm forecasts + proposal plan sequentially before remaining reads so cold servers
      // never spike memory/SQLite locks across 9 simultaneous requests on first boot.
      const [scenList, sum] = await Promise.all([api.getScenarios(), api.getSummary()]);
      const propPlan = await api.getProposals();
      const [facList, medList, riskList, expList, procPlan, audits] = await Promise.all([
        api.getFacilities(),
        api.getMedicines(),
        api.getRisks(),
        api.getExpiry(),
        api.getProcurement(),
        api.getAudit(),
      ]);

      setScenarios(scenList);
      setSummary(sum);
      setFacilities(facList);
      setMedicines(medList);
      setRisks(riskList);
      setExpiries(expList);
      setProposalPlan(propPlan);
      setProcurementPlan(procPlan);
      setAuditLogs(audits);
      if (notice) setLiveNotice(notice);
    } catch (err: unknown) {
      const msg =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Failed to load MediSync data from backend API.";
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  // Keep page <title> aligned with active view
  useEffect(() => {
    const label = NAV_ITEMS.find((i) => i.id === activeTab)?.label ?? "Dashboard";
    document.title = `${label} | MediSync Supply Intelligence`;
  }, [activeTab]);

  const activeScenario = scenarios.find((s) => s.is_active)?.name ?? summary?.active_scenario ?? "full_network";

  async function handleScenarioChange(name: string) {
    if (name === activeScenario || switchingScenario) return;
    setSwitchingScenario(true);
    setError(null);
    try {
      await api.loadScenario(name);
      setDrawerTarget(null);
      setRiskFacilityPreFilter("");
      await refreshAll(`Loaded scenario '${name}'.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : `Failed to load scenario '${name}'.`);
    } finally {
      setSwitchingScenario(false);
    }
  }

  async function handleRunDemoWalkthrough() {
    if (activeScenario !== "demo_canonical") {
      setSwitchingScenario(true);
      try {
        await api.loadScenario("demo_canonical");
        await refreshAll("Switched to canonical A/B/C demo scenario.");
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Failed to switch to canonical demo.");
        setSwitchingScenario(false);
        return;
      } finally {
        setSwitchingScenario(false);
      }
    }
    setWalkthroughOpen(true);
  }

  function handleNavigate(tab: NavTab, facilityFilter?: string) {
    if (facilityFilter !== undefined) {
      setRiskFacilityPreFilter(facilityFilter);
    }
    setActiveTab(tab);
    setMobileNavOpen(false);
  }

  return (
    <div className="min-h-screen bg-slate-100 text-slate-900">
      <a
        href="#main-content"
        className="visually-hidden fixed left-3 top-3 z-50 rounded-lg bg-sky-700 px-3 py-2 text-xs font-semibold text-white shadow-lg"
      >
        Skip to main content
      </a>

      <div className="flex min-h-screen">
        {/* Left Navigation Sidebar */}
        <aside
          className={`fixed inset-y-0 left-0 z-30 flex w-64 flex-col border-r border-slate-200 bg-slate-900 text-slate-100 transition-transform lg:static lg:translate-x-0 ${
            mobileNavOpen ? "translate-x-0" : "-translate-x-full"
          }`}
        >
          <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500 text-white">
                <Activity className="h-5 w-5" aria-hidden="true" />
              </div>
              <div>
                <p className="text-base font-bold tracking-tight text-white">MediSync</p>
                <p className="text-[11px] text-slate-400">Supply Intelligence</p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setMobileNavOpen(false)}
              aria-label="Close navigation menu"
              className="rounded p-1 text-slate-400 hover:text-white lg:hidden"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </button>
          </div>

          <nav aria-label="Primary" className="flex-1 space-y-1 p-3">
            {NAV_ITEMS.map(({ id, label, Icon }) => {
              const active = activeTab === id;
              const badgeCount =
                id === "risk" && summary
                  ? summary.critical_stockouts
                  : id === "redistribution" && proposalPlan
                  ? proposalPlan.summary.pending_count + proposalPlan.summary.modified_count
                  : undefined;

              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => handleNavigate(id)}
                  aria-current={active ? "page" : undefined}
                  className={`flex min-h-[42px] w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm font-medium transition ${
                    active
                      ? "bg-sky-600 text-white shadow-sm"
                      : "text-slate-300 hover:bg-slate-800 hover:text-white"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{label}</span>
                  </span>
                  {badgeCount !== undefined && badgeCount > 0 && (
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                        active
                          ? "bg-white/20 text-white"
                          : id === "risk"
                          ? "bg-red-600 text-white"
                          : "bg-amber-500 text-slate-950"
                      }`}
                    >
                      {badgeCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {summary && (
            <div className="border-t border-slate-800 p-4 text-xs text-slate-400">
              <p className="font-semibold text-slate-200">
                {summary.total_facilities} Facilities · {summary.total_medicines} Medicines
              </p>
              <p className="mt-0.5">Reference date: {summary.reference_date}</p>
              <p className="mt-0.5">Seeded deterministic engine (seed=42)</p>
            </div>
          )}
        </aside>

        {/* Main Content Column */}
        <div className="flex min-w-0 flex-1 flex-col">
          {/* Top Header & KPI Controls */}
          <header className="sticky top-0 z-20 border-b border-slate-200 bg-white px-4 py-3 shadow-sm sm:px-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setMobileNavOpen(true)}
                  aria-label="Open navigation menu"
                  className="inline-flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg border border-slate-300 text-slate-700 lg:hidden"
                >
                  <Menu className="h-5 w-5" aria-hidden="true" />
                </button>
                <div>
                  <h1 className="text-lg font-bold text-slate-900">
                    {NAV_ITEMS.find((i) => i.id === activeTab)?.label}
                  </h1>
                  <p className="text-xs text-slate-600">
                    Predict → Decide → Explain → Approve
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <div className="flex items-center gap-2">
                  <label htmlFor="scenario-select" className="text-xs font-semibold text-slate-700">
                    Scenario
                  </label>
                  <select
                    id="scenario-select"
                    disabled={switchingScenario}
                    value={activeScenario}
                    onChange={(e) => void handleScenarioChange(e.target.value)}
                    className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-900"
                  >
                    <option value="full_network">Full Network (8 Facilities × 15 Meds)</option>
                    <option value="demo_canonical">Canonical Demo (A/B/C &amp; X/Y/Z)</option>
                  </select>
                </div>

                <button
                  type="button"
                  disabled={switchingScenario}
                  onClick={() => void handleRunDemoWalkthrough()}
                  className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  <PlayCircle className="h-4 w-4" aria-hidden="true" />
                  Run demo walkthrough
                </button>

                <button
                  type="button"
                  onClick={() => void refreshAll("Refreshed live supply intelligence.")}
                  aria-label="Refresh dashboard data"
                  className="inline-flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            {liveNotice && (
              <div
                role="status"
                aria-live="polite"
                className="mt-2.5 flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-900"
              >
                <span>{liveNotice}</span>
                <button
                  type="button"
                  onClick={() => setLiveNotice("")}
                  aria-label="Dismiss status notice"
                  className="text-emerald-800 hover:text-emerald-950"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </header>

          <main id="main-content" tabIndex={-1} className="flex-1 p-4 sm:p-6">
            {loading || switchingScenario ? (
              <LoadingState
                label={
                  switchingScenario
                    ? "Switching scenario & computing forecasts..."
                    : "Loading MediSync supply intelligence..."
                }
              />
            ) : error ? (
              <ErrorState message={error} onRetry={() => void refreshAll()} />
            ) : !summary || !proposalPlan || !procurementPlan ? (
              <ErrorState message="Incomplete response from backend API." onRetry={() => void refreshAll()} />
            ) : (
              <>
                {activeTab === "command" && (
                  <CommandCenterPage
                    summary={summary}
                    facilities={facilities}
                    risks={risks}
                    proposalPlan={proposalPlan}
                    onInspectRisk={(facilityId, medicineId) =>
                      setDrawerTarget({ facilityId, medicineId })
                    }
                    onNavigate={(tab, facFilter) => handleNavigate(tab, facFilter)}
                  />
                )}
                {activeTab === "risk" && (
                  <StockoutRiskPage
                    risks={risks}
                    facilities={facilities}
                    initialFacilityFilter={riskFacilityPreFilter}
                    onSelectRisk={(facilityId, medicineId) =>
                      setDrawerTarget({ facilityId, medicineId })
                    }
                  />
                )}
                {activeTab === "expiry" && (
                  <ExpiryIntelligencePage expiries={expiries} facilities={facilities} />
                )}
                {activeTab === "redistribution" && (
                  <RedistributionPage
                    plan={proposalPlan}
                    auditLogs={auditLogs}
                    onMutated={refreshAll}
                  />
                )}
                {activeTab === "procurement" && <ProcurementPage plan={procurementPlan} />}
                {activeTab === "simulator" && (
                  <SimulatorPage facilities={facilities} medicines={medicines} />
                )}
                {activeTab === "impact" && <ImpactPage activeScenario={activeScenario} />}
                {activeTab === "ask" && <AskAIPage />}
              </>
            )}
          </main>
        </div>
      </div>

      <RiskDetailDrawer
        target={drawerTarget}
        onClose={() => setDrawerTarget(null)}
      />

      {proposalPlan && (
        <DemoWalkthroughModal
          open={walkthroughOpen}
          onClose={() => setWalkthroughOpen(false)}
          risks={risks}
          expiries={expiries}
          proposalPlan={proposalPlan}
          onJumpToRiskDetail={(facilityId, medicineId) =>
            setDrawerTarget({ facilityId, medicineId })
          }
          onJumpToTab={(tab) => handleNavigate(tab)}
        />
      )}
    </div>
  );
}
