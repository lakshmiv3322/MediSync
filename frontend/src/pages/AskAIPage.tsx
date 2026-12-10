import { useRef, useState } from "react";
import { Bot, Send, ShieldCheck, Sparkles, User } from "lucide-react";
import { api, type AskResponseOut } from "../lib/api";
import { ErrorState } from "../components/StateFeedback";

const EXAMPLE_PROMPTS = [
  "Which facilities may run out of antibiotics this week?",
  "What is expiring in the next 30 days?",
  "Show pending transfers for Medicine X",
  "Which procurement orders are critical?",
  "Give me a network summary of critical stockouts",
];

interface ChatEntry {
  id: number;
  question: string;
  response?: AskResponseOut;
  error?: string;
}

export function AskAIPage() {
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState<ChatEntry[]>([]);
  const formRef = useRef<HTMLFormElement>(null);

  async function submitQuestion(text: string) {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    const entryId = Date.now();
    setLoading(true);
    setQuestion("");
    setHistory((prev) => [...prev, { id: entryId, question: trimmed }]);

    try {
      const res = await api.ask(trimmed);
      setHistory((prev) =>
        prev.map((item) => (item.id === entryId ? { ...item, response: res } : item))
      );
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Query failed.";
      setHistory((prev) =>
        prev.map((item) => (item.id === entryId ? { ...item, error: msg } : item))
      );
    } finally {
      setLoading(false);
    }
  }

  function handleFormSubmit(e: React.FormEvent) {
    e.preventDefault();
    void submitQuestion(question);
  }

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex items-start gap-3">
          <div className="rounded-lg bg-sky-100 p-2 text-sky-700">
            <Bot className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Ask MediSync Supply Intelligence
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">
              Questions are translated into a safe structured filter over live forecasting, expiry, redistribution, and procurement outputs—never raw SQL—and verified against numerical guardrails.
            </p>
          </div>
        </div>

        <div className="mt-4">
          <p className="text-xs font-semibold text-slate-700">Try an example question:</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {EXAMPLE_PROMPTS.map((chip) => (
              <button
                key={chip}
                type="button"
                disabled={loading}
                onClick={() => void submitQuestion(chip)}
                className="min-h-[32px] rounded-full border border-sky-200 bg-sky-50 px-3 py-1 text-xs font-medium text-sky-900 transition hover:bg-sky-100 disabled:opacity-50"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
      </section>

      <div className="space-y-4">
        {history.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-600">
            Select an example prompt chip above or ask a question below about stockouts, expiry risks, transfers, or procurement.
          </div>
        ) : (
          history.map((entry) => (
            <div key={entry.id} className="space-y-3">
              <div className="flex items-start justify-end gap-2.5">
                <div className="max-w-xl rounded-xl bg-sky-700 px-4 py-2.5 text-sm text-white shadow-sm">
                  {entry.question}
                </div>
                <div className="rounded-full bg-slate-200 p-2 text-slate-700">
                  <User className="h-4 w-4" aria-hidden="true" />
                </div>
              </div>

              {entry.error ? (
                <ErrorState message={entry.error} />
              ) : !entry.response ? (
                <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
                  Querying supply-chain engine...
                </div>
              ) : (
                <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-900">
                      {entry.response.source === "gemini" ? (
                        <Sparkles className="h-4 w-4 text-sky-600" aria-hidden="true" />
                      ) : (
                        <Bot className="h-4 w-4 text-slate-700" aria-hidden="true" />
                      )}
                      MediSync Intelligence
                    </span>
                    <div className="flex flex-wrap items-center gap-2 text-[11px]">
                      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-medium text-emerald-800">
                        <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                        {entry.response.source === "gemini"
                          ? "Gemini Grounded"
                          : "Deterministic Grounded"}
                      </span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-slate-700">
                        domain: {String(entry.response.applied_filter.domain)} · {entry.response.matched_count} matched
                      </span>
                    </div>
                  </div>

                  <p className="mt-3 text-sm leading-relaxed text-slate-900">
                    {entry.response.answer}
                  </p>

                  {entry.response.results.length > 0 && (
                    <div className="mt-3 overflow-x-auto rounded-lg border border-slate-200">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead className="bg-slate-50 font-semibold text-slate-700">
                          <tr>
                            {Object.keys(entry.response.results[0]).slice(0, 6).map((col) => (
                              <th key={col} scope="col" className="px-3 py-2">
                                {col.replace(/_/g, " ")}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {entry.response.results.slice(0, 8).map((row, idx) => (
                            <tr key={idx}>
                              {Object.keys(entry.response!.results[0])
                                .slice(0, 6)
                                .map((col) => (
                                  <td key={col} className="px-3 py-2 text-slate-800">
                                    {String(row[col] ?? "—")}
                                  </td>
                                ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          ))
        )}
      </div>

      <form
        ref={formRef}
        onSubmit={handleFormSubmit}
        className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      >
        <label htmlFor="ask-input" className="block text-xs font-semibold text-slate-700">
          Ask a supply-chain question
        </label>
        <div className="mt-2 flex flex-col gap-2 sm:flex-row">
          <textarea
            id="ask-input"
            rows={2}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                // IME-safe check (native isComposing + Safari keyCode 229 fallback)
                if (e.nativeEvent.isComposing || e.keyCode === 229) {
                  return;
                }
                formRef.current?.requestSubmit();
              }
            }}
            placeholder="e.g. Which facilities have expiring Insulin or need Amoxicillin this week?"
            className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          />
          <button
            type="submit"
            disabled={loading || question.trim().length < 2}
            className="inline-flex min-h-[40px] items-center justify-center gap-2 rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            {loading ? "Asking..." : "Ask AI"}
          </button>
        </div>
      </form>
    </div>
  );
}
