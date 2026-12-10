"""Natural-language supply-chain query engine (NL -> safe structured filter -> grounded answer)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import Facility, Medicine
from app.services.explainer import (
    _default_gemini_json_caller,
    call_llm_json,
    verify_numbers_against_packet,
)
from app.services.procurement import compute_and_persist_procurement_plan
from app.services.proposal_workflow import ensure_proposals_generated, get_proposal_plan
from app.services.risk_engine import compute_network_intelligence
from app.services.scenario_service import get_active_scenario_state


class NLQueryFilter(BaseModel):
    """Safe structured filter schema over engine outputs (never raw SQL)."""

    domain: Literal["risk", "expiry", "proposals", "procurement", "summary"] = "risk"
    facility_id: str | None = None
    medicine_id: str | None = None
    category_contains: str | None = None
    medicine_name_contains: str | None = None
    risk_levels: list[Literal["Critical", "High", "Medium", "Low"]] | None = None
    max_days_of_cover: float | None = Field(default=None, ge=0.0)
    expiry_classifications: list[Literal["Safe", "Watch", "At-Risk", "Will-Expire"]] | None = None
    max_days_to_expiry: int | None = Field(default=None, ge=0)
    proposal_statuses: list[Literal["Pending", "Approved", "Rejected", "Modified"]] | None = None
    criticality_tier: int | None = Field(default=None, ge=1, le=3)
    cold_chain_only: bool | None = None
    limit: int = Field(default=15, ge=1, le=50)


class _NLGroundedAnswerSchema(BaseModel):
    """Structured single-field answer returned by the LLM from filtered rows."""

    answer: str


NL_FILTER_SYSTEM_PROMPT = (
    "You convert natural-language supply-chain questions into a safe JSON filter over MediSync engine outputs. "
    "NEVER output SQL. Choose one domain from ['risk', 'expiry', 'proposals', 'procurement', 'summary'] "
    "and populate only relevant filter fields using the provided catalog of facility IDs and medicine IDs/categories."
)

NL_ANSWER_SYSTEM_PROMPT = (
    "You answer healthcare supply-chain questions strictly from the provided filtered engine rows. "
    "Cite ONLY numbers, dates, and facility/medicine names present in the returned rows and matched_count. "
    "If matched_count is 0, state clearly that no matching records were found. "
    "Return JSON: {\"answer\": \"...\"}."
)


def _parse_question_deterministically(
    question: str,
    facilities: list[Facility],
    medicines: list[Medicine],
) -> NLQueryFilter:
    """Deterministic keyword and regex fallback converting NL question to NLQueryFilter."""
    q = question.lower().strip()

    # 1. Determine target domain
    if any(w in q for w in ("expir", "wast", "shelf life", "shelf-life", "will-expire", "at-risk")):
        domain: Literal["risk", "expiry", "proposals", "procurement", "summary"] = "expiry"
    elif any(w in q for w in ("transfer", "proposal", "redistribut", "dispatch", "move")):
        domain = "proposals"
    elif any(w in q for w in ("procure", "purchase", "buy", "reorder", "order")):
        domain = "procurement"
    elif any(w in q for w in ("summary", "overview", "kpi", "dashboard")):
        domain = "summary"
    else:
        domain = "risk"

    # 2. Extract facility ID (match exact ID or distinctive name tokens)
    facility_id: str | None = None
    for fac in facilities:
        if re.search(rf"\bfacility\s+{re.escape(fac.id.lower())}\b", q) or re.search(
            rf"\b{re.escape(fac.id.lower())}\b", q
        ):
            facility_id = fac.id
            break
    if facility_id is None:
        for fac in facilities:
            tokens = [t for t in re.split(r"[\s()/,-]+", fac.name.lower()) if len(t) >= 4 and t not in ("district", "rural", "regional", "facility", "clinic", "hospital", "medical", "store")]
            if any(tok in q for tok in tokens):
                facility_id = fac.id
                break

    # 3. Extract medicine ID, name, or category
    medicine_id: str | None = None
    medicine_name_contains: str | None = None
    category_contains: str | None = None

    for med in medicines:
        if re.search(rf"\bmedicine\s+{re.escape(med.id.lower())}\b", q) or re.search(
            rf"\b{re.escape(med.id.lower())}\b", q
        ):
            medicine_id = med.id
            break

    if medicine_id is None:
        category_keywords = {
            "antibiotic": "Antibiotic",
            "antimalarial": "Antimalarial",
            "malaria": "Antimalarial",
            "maternal": "Maternal",
            "endocrine": "Endocrine",
            "antivenom": "Antivenom",
            "snake": "Antivenom",
            "rehydration": "Rehydration",
            "fluid": "IV Fluids",
            "respiratory": "Respiratory",
            "analgesic": "Analgesic",
            "pain": "Analgesic",
            "chronic": "Chronic",
        }
        for kw, cat_val in category_keywords.items():
            if kw in q:
                category_contains = cat_val
                break

    if medicine_id is None and category_contains is None:
        for med in medicines:
            med_tokens = [
                t for t in re.split(r"[\s()/,-]+", med.name.lower())
                if len(t) >= 3 and t not in ("medicine", "injection", "human", "regular", "oral", "salts", "tablets", "500mg", "400mg", "20mg")
            ]
            if any(tok in q for tok in med_tokens):
                medicine_name_contains = med_tokens[0]
                break

    # 4. Time window parsing ("this week", "next N days", "within N days", "today")
    days_window: int | None = None
    m_days = re.search(r"(?:next|within|in)\s+(\d+)\s*days?", q)
    if m_days:
        days_window = int(m_days.group(1))
    elif "this week" in q or "7 days" in q:
        days_window = 7
    elif "today" in q or "24 hours" in q:
        days_window = 1
    elif "this month" in q or "30 days" in q:
        days_window = 30

    max_days_of_cover: float | None = None
    max_days_to_expiry: int | None = None
    if domain == "risk":
        if days_window is not None:
            max_days_of_cover = float(days_window)
        elif any(w in q for w in ("run out", "stockout", "shortage", "short", "risk")):
            max_days_of_cover = 14.0 if "soon" in q else None
    elif domain == "expiry":
        if days_window is not None:
            max_days_to_expiry = days_window
        elif "expiring" in q:
            max_days_to_expiry = 30

    # 5. Categorical filters
    risk_levels: list[Literal["Critical", "High", "Medium", "Low"]] | None = None
    found_levels: list[Literal["Critical", "High", "Medium", "Low"]] = []
    for lvl in ("Critical", "High", "Medium", "Low"):
        if re.search(rf"\b{lvl.lower()}\b", q):
            found_levels.append(lvl)
    if found_levels:
        risk_levels = found_levels

    expiry_classes: list[Literal["Safe", "Watch", "At-Risk", "Will-Expire"]] | None = None
    found_exp: list[Literal["Safe", "Watch", "At-Risk", "Will-Expire"]] = []
    for cls_name in ("Will-Expire", "At-Risk", "Watch", "Safe"):
        if cls_name.lower() in q or cls_name.lower().replace("-", " ") in q:
            found_exp.append(cls_name)
    if found_exp:
        expiry_classes = found_exp

    proposal_statuses: list[Literal["Pending", "Approved", "Rejected", "Modified"]] | None = None
    found_props: list[Literal["Pending", "Approved", "Rejected", "Modified"]] = []
    for st in ("Pending", "Approved", "Rejected", "Modified"):
        if re.search(rf"\b{st.lower()}\b", q):
            found_props.append(st)
    if found_props:
        proposal_statuses = found_props

    criticality_tier: int | None = None
    if "tier 1" in q or "life-saving" in q or "life saving" in q:
        criticality_tier = 1
    elif "tier 2" in q:
        criticality_tier = 2
    elif "tier 3" in q:
        criticality_tier = 3

    cold_chain_only: bool | None = True if "cold chain" in q or "cold-chain" in q else None

    return NLQueryFilter(
        domain=domain,
        facility_id=facility_id,
        medicine_id=medicine_id,
        category_contains=category_contains,
        medicine_name_contains=medicine_name_contains,
        risk_levels=risk_levels,
        max_days_of_cover=max_days_of_cover,
        expiry_classifications=expiry_classes,
        max_days_to_expiry=max_days_to_expiry,
        proposal_statuses=proposal_statuses,
        criticality_tier=criticality_tier,
        cold_chain_only=cold_chain_only,
        limit=15,
    )


def _execute_structured_filter(
    db: Session,
    qfilter: NLQueryFilter,
) -> tuple[int, list[dict[str, Any]]]:
    """Run validated NLQueryFilter strictly against Python engine outputs (never SQL)."""
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}
    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date

    def _matches_med(med_id: str, cat: str, med_name: str, tier: int, cold_req: bool) -> bool:
        if qfilter.medicine_id and med_id != qfilter.medicine_id:
            return False
        if qfilter.category_contains and qfilter.category_contains.lower() not in cat.lower():
            return False
        if qfilter.medicine_name_contains and qfilter.medicine_name_contains.lower() not in med_name.lower():
            return False
        if qfilter.criticality_tier is not None and tier != qfilter.criticality_tier:
            return False
        if qfilter.cold_chain_only is True and not cold_req:
            return False
        return True

    if qfilter.domain == "risk":
        _, risk_items, _ = compute_network_intelligence(db)
        matched = []
        for r in risk_items:
            if qfilter.facility_id and r.facility_id != qfilter.facility_id:
                continue
            if not _matches_med(
                r.medicine_id, r.category, r.medicine_name, r.criticality_tier, r.cold_chain_required
            ):
                continue
            if qfilter.risk_levels and r.risk_level not in qfilter.risk_levels:
                continue
            if qfilter.max_days_of_cover is not None and r.days_of_cover_expected > qfilter.max_days_of_cover:
                continue
            matched.append(
                {
                    "facility_id": r.facility_id,
                    "facility_name": r.facility_name,
                    "medicine_id": r.medicine_id,
                    "medicine_name": r.medicine_name,
                    "category": r.category,
                    "criticality_tier": r.criticality_tier,
                    "current_stock": r.current_stock,
                    "days_of_cover": r.days_of_cover_expected,
                    "predicted_stockout_date": (
                        r.predicted_stockout_date.isoformat() if r.predicted_stockout_date else None
                    ),
                    "units_short_30d": r.units_short_30d,
                    "risk_score": r.risk_score,
                    "risk_level": r.risk_level,
                }
            )
        return len(matched), matched[: qfilter.limit]

    if qfilter.domain == "expiry":
        _, _, expiry_items = compute_network_intelligence(db)
        matched = []
        for e in expiry_items:
            if qfilter.facility_id and e.facility_id != qfilter.facility_id:
                continue
            med = medicines.get(e.medicine_id)
            cold_req = med.cold_chain_required if med else False
            if not _matches_med(e.medicine_id, e.category, e.medicine_name, e.criticality_tier, cold_req):
                continue
            if qfilter.expiry_classifications and e.classification not in qfilter.expiry_classifications:
                continue
            if qfilter.max_days_to_expiry is not None and e.days_to_expiry > qfilter.max_days_to_expiry:
                continue
            matched.append(
                {
                    "batch_id": e.batch_id,
                    "facility_id": e.facility_id,
                    "facility_name": e.facility_name,
                    "medicine_id": e.medicine_id,
                    "medicine_name": e.medicine_name,
                    "category": e.category,
                    "quantity": e.quantity,
                    "expiry_date": e.expiry_date.isoformat(),
                    "days_to_expiry": e.days_to_expiry,
                    "projected_wastage_units": e.projected_wastage_units,
                    "value_at_risk": e.value_at_risk,
                    "classification": e.classification,
                    "recommended_action": e.recommended_action,
                }
            )
        return len(matched), matched[: qfilter.limit]

    if qfilter.domain == "proposals":
        plan = get_proposal_plan(db)
        matched = []
        for p in plan.proposals:
            if qfilter.facility_id and p.from_facility_id != qfilter.facility_id and p.to_facility_id != qfilter.facility_id:
                continue
            med = medicines.get(p.medicine_id)
            cat = med.category if med else ""
            if not _matches_med(p.medicine_id, cat, p.medicine_name, p.criticality_tier, p.cold_chain_required):
                continue
            if qfilter.proposal_statuses and p.status not in qfilter.proposal_statuses:
                continue
            matched.append(
                {
                    "id": p.id,
                    "from_facility_id": p.from_facility_id,
                    "from_facility_name": p.from_facility_name,
                    "to_facility_id": p.to_facility_id,
                    "to_facility_name": p.to_facility_name,
                    "medicine_id": p.medicine_id,
                    "medicine_name": p.medicine_name,
                    "quantity": p.quantity,
                    "transit_time_hours": p.transit_time_hours,
                    "cost": p.cost,
                    "expiry_waste_avoided": p.expiry_waste_avoided,
                    "status": p.status,
                }
            )
        return len(matched), matched[: qfilter.limit]

    if qfilter.domain == "procurement":
        ensure_proposals_generated(db)
        proc = compute_and_persist_procurement_plan(db)
        matched = []
        for r in proc.recommendations:
            if qfilter.facility_id and r.facility_id != qfilter.facility_id:
                continue
            med = medicines.get(r.medicine_id)
            cat = med.category if med else ""
            cold_req = med.cold_chain_required if med else False
            if not _matches_med(r.medicine_id, cat, r.medicine_name, r.criticality_tier, cold_req):
                continue
            if qfilter.risk_levels and r.urgency not in qfilter.risk_levels:
                continue
            matched.append(
                {
                    "id": r.id,
                    "facility_id": r.facility_id,
                    "facility_name": r.facility_name,
                    "medicine_id": r.medicine_id,
                    "medicine_name": r.medicine_name,
                    "current_stock": r.current_stock,
                    "planned_transfer_in_qty": r.planned_transfer_in_qty,
                    "effective_inventory": r.effective_inventory,
                    "reorder_point": r.reorder_point,
                    "recommended_order_date": r.recommended_order_date.isoformat(),
                    "recommended_qty": r.recommended_qty,
                    "estimated_cost": r.estimated_cost,
                    "urgency": r.urgency,
                }
            )
        return len(matched), matched[: qfilter.limit]

    # Summary domain
    _, risk_items, expiry_items = compute_network_intelligence(db)
    fac_count = db.scalar(select(func.count()).select_from(Facility)) or 0
    med_count = db.scalar(select(func.count()).select_from(Medicine)) or 0
    expiring_classes = {"At-Risk", "Will-Expire"}
    summary_row = {
        "active_scenario": active.name if active else None,
        "reference_date": ref_date.isoformat(),
        "total_facilities": int(fac_count),
        "total_medicines": int(med_count),
        "critical_stockouts": sum(1 for r in risk_items if r.risk_level == "Critical"),
        "high_risk_stockouts": sum(1 for r in risk_items if r.risk_level == "High"),
        "units_at_risk": round(sum(e.projected_wastage_units for e in expiry_items if e.classification in expiring_classes), 2),
        "value_of_expiring_stock": round(sum(e.value_at_risk for e in expiry_items if e.classification in expiring_classes), 2),
    }
    return 1, [summary_row]


def _deterministic_nl_answer(
    domain: str,
    matched_count: int,
    rows: list[dict[str, Any]],
) -> str:
    """Build a strictly grounded deterministic answer from matched engine rows."""
    if matched_count == 0 or not rows:
        return f"No matching records found in the {domain} engine outputs for your query."

    if domain == "risk":
        top_items = ", ".join(
            f"{r['facility_name']} ({r['medicine_name']}: {r['days_of_cover']}d cover, {r['risk_level']})"
            for r in rows[:5]
        )
        return f"Found {matched_count} matching stockout risk item(s). Top results: {top_items}."

    if domain == "expiry":
        top_items = ", ".join(
            f"{r['batch_id']} at {r['facility_name']} ({r['medicine_name']}: {r['quantity']} units, expires in {r['days_to_expiry']}d, {r['classification']})"
            for r in rows[:5]
        )
        return f"Found {matched_count} matching inventory batch(es). Top items: {top_items}."

    if domain == "proposals":
        top_items = ", ".join(
            f"{r['id']} ({r['from_facility_id']}->{r['to_facility_id']} {r['medicine_name']}: {r['quantity']} units, {r['status']})"
            for r in rows[:5]
        )
        return f"Found {matched_count} matching transfer proposal(s): {top_items}."

    if domain == "procurement":
        top_items = ", ".join(
            f"{r['facility_name']} ({r['medicine_name']}: order {r['recommended_qty']} units on {r['recommended_order_date']}, {r['urgency']})"
            for r in rows[:5]
        )
        return f"Found {matched_count} procurement recommendation(s): {top_items}."

    s = rows[0]
    return (
        f"Network summary ({s['active_scenario']} as of {s['reference_date']}): "
        f"{s['critical_stockouts']} critical stockouts, {s['high_risk_stockouts']} high-risk pairs, "
        f"and {s['units_at_risk']} units at expiry risk (INR {s['value_of_expiring_stock']})."
    )


def answer_natural_language_query(
    db: Session,
    question: str,
) -> dict[str, Any]:
    """Translate a natural-language question into a safe structured filter and grounded answer."""
    facilities = list(db.scalars(select(Facility).order_by(Facility.id)).all())
    medicines = list(db.scalars(select(Medicine).order_by(Medicine.id)).all())

    from app.services import explainer as explainer_mod

    has_key = bool(settings.gemini_api_key and settings.gemini_api_key.strip())
    using_custom_caller = explainer_mod._ACTIVE_LLM_CALLER is not _default_gemini_json_caller
    llm_active = has_key or using_custom_caller

    qfilter: NLQueryFilter | None = None
    filter_fallback_reason: str | None = None

    if llm_active:
        try:
            catalog_context = {
                "facilities": [{"id": f.id, "name": f.name, "type": f.facility_type} for f in facilities],
                "medicines": [{"id": m.id, "name": m.name, "category": m.category, "tier": m.criticality_tier} for m in medicines],
            }
            filter_prompt = (
                f"Question: {question}\n\n"
                f"Active Network Catalog:\n{json.dumps(catalog_context)}"
            )
            raw_filter = call_llm_json(
                NL_FILTER_SYSTEM_PROMPT,
                filter_prompt,
                NLQueryFilter.model_json_schema(),
            )
            qfilter = NLQueryFilter.model_validate_json(raw_filter)
        except Exception as exc:
            filter_fallback_reason = f"Filter translation fell back to deterministic parser ({type(exc).__name__})."

    if qfilter is None:
        qfilter = _parse_question_deterministically(question, facilities, medicines)

    matched_count, rows = _execute_structured_filter(db, qfilter)

    answer_packet = {
        "question": question,
        "domain": qfilter.domain,
        "applied_filter": qfilter.model_dump(),
        "matched_count": matched_count,
        "returned_rows": rows,
    }

    answer_text: str | None = None
    source = "deterministic_fallback"
    guardrail_triggered = False
    fallback_reason = filter_fallback_reason

    if llm_active:
        try:
            answer_prompt = (
                f"User Question: {question}\n\n"
                f"Engine Query Results (use ONLY these values):\n{json.dumps(answer_packet, indent=2)}"
            )
            raw_ans = call_llm_json(
                NL_ANSWER_SYSTEM_PROMPT,
                answer_prompt,
                _NLGroundedAnswerSchema.model_json_schema(),
            )
            parsed_ans = _NLGroundedAnswerSchema.model_validate_json(raw_ans)
            is_valid, bad_tokens = verify_numbers_against_packet([parsed_ans.answer], answer_packet)
            if is_valid:
                answer_text = parsed_ans.answer
                source = "gemini"
            else:
                guardrail_triggered = True
                fallback_reason = (
                    f"Guardrail rejected unverified number(s) in NL answer: {bad_tokens}"
                )
        except Exception as exc:
            fallback_reason = f"LLM answer call failed ({type(exc).__name__}); used deterministic summary."
    else:
        fallback_reason = "GEMINI_API_KEY not configured; used deterministic query & summary."

    if answer_text is None:
        answer_text = _deterministic_nl_answer(qfilter.domain, matched_count, rows)
        source = "deterministic_fallback"

    return {
        "question": question,
        "answer": answer_text,
        "applied_filter": qfilter.model_dump(),
        "matched_count": matched_count,
        "results": rows,
        "source": source,
        "guardrail_triggered": guardrail_triggered,
        "fallback_reason": fallback_reason,
    }
