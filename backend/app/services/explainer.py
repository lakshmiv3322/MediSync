"""AI Decision Intelligence service: evidence packets, Gemini explanation, and numerical guardrails."""

from __future__ import annotations

from datetime import date, timedelta
import json
import re
from typing import Any, Callable

from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    DailyConsumption,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
    TransferProposal,
)
from app.services.policy import REDISTRIBUTION_HORIZON_DAYS, compute_donor_safety_stock
from app.services.risk_engine import compute_network_intelligence, compute_pair_intelligence
from app.services.scenario_service import get_active_scenario_state

# In-memory cache keyed by (db_url, scenario_name, loaded_at, kind, target_key, state_sig)
_EXPLANATION_CACHE: dict[tuple[str, ...], dict[str, Any]] = {}


def clear_explanation_cache() -> None:
    """Clear cached AI explanations (e.g., on scenario reload or tests)."""
    _EXPLANATION_CACHE.clear()


class StructuredExplanationSchema(BaseModel):
    """Strict output schema expected from Gemini and deterministic fallback."""

    headline: str
    root_causes: list[str] = Field(min_length=1)
    affected_facilities: list[str] = Field(min_length=1)
    recommended_action: str
    risk_if_ignored: str
    confidence_note: str


# Pluggable LLM caller so unit tests can mock Gemini responses deterministically
LLMJsonCaller = Callable[[str, str, dict[str, Any]], str]


def _default_gemini_json_caller(
    system_instruction: str,
    user_prompt: str,
    response_json_schema: dict[str, Any],
) -> str:
    """Call Google Gemini API via google-genai SDK with structured JSON output."""
    if not settings.gemini_api_key or not settings.gemini_api_key.strip():
        raise RuntimeError("GEMINI_API_KEY is not configured")

    client = genai.Client(api_key=settings.gemini_api_key.strip())
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1,
            response_mime_type="application/json",
            response_json_schema=response_json_schema,
        ),
    )
    if not response.text:
        raise RuntimeError("Empty response from Gemini API")
    return response.text


_ACTIVE_LLM_CALLER: LLMJsonCaller = _default_gemini_json_caller


def set_llm_caller(caller: LLMJsonCaller | None) -> None:
    """Override the LLM JSON caller (used by tests to inject mock LLMs)."""
    global _ACTIVE_LLM_CALLER
    _ACTIVE_LLM_CALLER = caller if caller is not None else _default_gemini_json_caller


def call_llm_json(
    system_instruction: str,
    user_prompt: str,
    response_json_schema: dict[str, Any],
) -> str:
    """Invoke the currently configured LLM JSON caller."""
    return _ACTIVE_LLM_CALLER(system_instruction, user_prompt, response_json_schema)


_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])(-?\d+(?:,\d{3})*(?:\.\d+)?)")


def _collect_packet_grounding(packet: Any) -> tuple[set[float], set[str], set[str]]:
    """Collect all valid numeric values, ISO date strings, and digit-bearing labels from packet."""
    allowed_numbers: set[float] = set()
    allowed_dates: set[str] = set()
    allowed_tokens: set[str] = set()

    def _add_num(val: float) -> None:
        allowed_numbers.add(val)
        allowed_numbers.add(round(val, 2))
        allowed_numbers.add(round(val, 1))
        allowed_numbers.add(float(round(val)))
        if val < 0:
            pos = abs(val)
            allowed_numbers.add(pos)
            allowed_numbers.add(round(pos, 2))
            allowed_numbers.add(round(pos, 1))
            allowed_numbers.add(float(round(pos)))

    def _walk(obj: Any) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            _add_num(float(obj))
            return
        if isinstance(obj, date):
            allowed_dates.add(obj.isoformat())
            return
        if isinstance(obj, str):
            for dt_match in _ISO_DATE_RE.findall(obj):
                allowed_dates.add(dt_match)
            # Capture verbatim identifiers or option labels containing digits
            if any(ch.isdigit() for ch in obj):
                allowed_tokens.add(obj)
                for part in re.findall(r"\b[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b", obj):
                    if any(c.isalpha() for c in part) and any(c.isdigit() for c in part):
                        allowed_tokens.add(part)
                for opt in re.findall(r"Option\s+\d+", obj):
                    allowed_tokens.add(opt)
                for tier in re.findall(r"Tier\s+\d+", obj):
                    allowed_tokens.add(tier)
                for dose in re.findall(r"\b\d+(?:\.\d+)?\s*(?:mg|ml|mL|g|IU|iu)\b", obj):
                    allowed_tokens.add(dose)
            return
        if isinstance(obj, dict):
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, (list, tuple, set)):
            for item in obj:
                _walk(item)

    _walk(packet)
    return allowed_numbers, allowed_dates, allowed_tokens


def verify_numbers_against_packet(
    texts: list[str],
    packet: Any,
) -> tuple[bool, list[str]]:
    """Verify every number and ISO date in ``texts`` exists in ``packet``.

    Returns:
        (is_valid, list_of_unverified_tokens)
    """
    allowed_numbers, allowed_dates, allowed_tokens = _collect_packet_grounding(packet)
    sorted_tokens = sorted(allowed_tokens, key=len, reverse=True)

    unverified: list[str] = []

    for raw_text in texts:
        if not raw_text:
            continue
        masked = str(raw_text)

        # 1. Verify and mask ISO dates first
        for dt_str in _ISO_DATE_RE.findall(masked):
            if dt_str not in allowed_dates:
                unverified.append(dt_str)
        for dt_str in allowed_dates:
            masked = masked.replace(dt_str, " ")

        # 2. Mask verbatim packet identifiers / dosages / option names containing digits
        for tok in sorted_tokens:
            if len(tok) >= 3 and tok in masked:
                masked = masked.replace(tok, " ")

        # 3. Verify every remaining numeric token against packet numbers
        for match in _NUMBER_TOKEN_RE.finditer(masked):
            raw_num = match.group(1)
            cleaned = raw_num.replace(",", "")
            try:
                val = float(cleaned)
            except ValueError:
                unverified.append(raw_num)
                continue

            if not any(abs(val - allowed) <= 1e-4 for allowed in allowed_numbers):
                unverified.append(raw_num)

    return len(unverified) == 0, unverified


def _compute_trend_change_pct(
    db: Session,
    facility_id: str,
    medicine_id: str,
    reference_date: date,
    avg_daily_forecast: float,
) -> tuple[float, float]:
    """Return (previous_30d_avg_daily, trend_change_pct vs previous 30 days)."""
    prev_start = reference_date - timedelta(days=59)
    prev_end = reference_date - timedelta(days=30)
    prev_avg = db.scalar(
        select(func.avg(DailyConsumption.quantity))
        .where(DailyConsumption.facility_id == facility_id)
        .where(DailyConsumption.medicine_id == medicine_id)
        .where(DailyConsumption.consumption_date >= prev_start)
        .where(DailyConsumption.consumption_date <= prev_end)
    )
    prev_avg_val = round(float(prev_avg or 0.0), 3)
    if prev_avg_val > 0.01:
        trend_pct = round(((avg_daily_forecast - prev_avg_val) / prev_avg_val) * 100.0, 1)
    else:
        trend_pct = 0.0
    return prev_avg_val, trend_pct


def build_risk_evidence_packet(
    db: Session,
    facility_id: str,
    medicine_id: str,
) -> dict[str, Any]:
    """Assemble a complete grounded evidence packet for a (facility, medicine) risk item."""
    from app.services.proposal_workflow import ensure_proposals_generated

    ensure_proposals_generated(db)

    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date

    intel = compute_pair_intelligence(db, facility_id, medicine_id)
    fac = db.get(Facility, facility_id)
    med = db.get(Medicine, medicine_id)
    if fac is None or med is None:
        raise KeyError((facility_id, medicine_id))

    a = intel.assessment
    prev_avg, trend_pct = _compute_trend_change_pct(
        db, facility_id, medicine_id, ref_date, a.avg_daily_forecast
    )

    orders = list(
        db.scalars(
            select(IncomingOrder)
            .where(IncomingOrder.facility_id == facility_id)
            .where(IncomingOrder.medicine_id == medicine_id)
            .order_by(IncomingOrder.expected_arrival_date.asc())
        ).all()
    )
    orders_payload = [
        {
            "order_id": o.id,
            "quantity": o.quantity,
            "expected_arrival_date": o.expected_arrival_date.isoformat(),
            "days_until_arrival": (o.expected_arrival_date - ref_date).days,
            "status": o.status,
        }
        for o in orders
    ]

    batches_payload = [
        {
            "batch_id": b.batch_id,
            "quantity": b.quantity,
            "expiry_date": b.expiry_date.isoformat(),
            "days_to_expiry": b.days_to_expiry,
            "expected_consumed_before_expiry": b.expected_consumed_before_expiry,
            "projected_wastage_units": b.projected_wastage_units,
            "value_at_risk": b.value_at_risk,
            "classification": b.classification,
            "recommended_action": b.recommended_action,
        }
        for b in intel.batch_expiries
    ]

    # Related transfer proposals for this facility & medicine
    props = list(
        db.scalars(
            select(TransferProposal)
            .where(TransferProposal.medicine_id == medicine_id)
            .where(
                (TransferProposal.to_facility_id == facility_id)
                | (TransferProposal.from_facility_id == facility_id)
            )
            .order_by(TransferProposal.id.asc())
        ).all()
    )
    all_facs = {f.id: f for f in db.scalars(select(Facility)).all()}
    related_proposals = [
        {
            "proposal_id": p.id,
            "direction": "incoming" if p.to_facility_id == facility_id else "outgoing",
            "from_facility_id": p.from_facility_id,
            "from_facility_name": all_facs[p.from_facility_id].name,
            "to_facility_id": p.to_facility_id,
            "to_facility_name": all_facs[p.to_facility_id].name,
            "quantity": p.quantity,
            "transit_time_hours": p.transit_time_hours,
            "cost": p.cost,
            "expiry_waste_avoided": p.expiry_waste_avoided,
            "status": p.status,
        }
        for p in props
    ]

    # Network surplus context for this medicine
    _, all_risks, _ = compute_network_intelligence(db)
    surplus_donors = [
        {
            "facility_id": r.facility_id,
            "facility_name": r.facility_name,
            "current_stock": r.current_stock,
            "days_of_cover": r.days_of_cover_expected,
        }
        for r in all_risks
        if r.medicine_id == medicine_id
        and r.facility_id != facility_id
        and r.days_of_cover_expected >= 25.0
    ][:3]

    lower_avg = round(
        sum(pt.lower_80 for pt in intel.forecast.points) / len(intel.forecast.points), 3
    ) if intel.forecast.points else 0.0
    upper_avg = round(
        sum(pt.upper_80 for pt in intel.forecast.points) / len(intel.forecast.points), 3
    ) if intel.forecast.points else 0.0

    expiring_units = round(sum(b.projected_wastage_units for b in intel.batch_expiries), 2)
    expiring_value = round(sum(b.value_at_risk for b in intel.batch_expiries), 2)
    lead_gap_days = round(max(0.0, float(med.supplier_lead_time_days) - a.days_of_cover_expected), 1)
    unmet_value = round(a.units_short_30d * med.unit_cost, 2)

    return {
        "packet_type": "risk",
        "reference_date": ref_date.isoformat(),
        "facility": {
            "id": fac.id,
            "name": fac.name,
            "facility_type": fac.facility_type,
            "cold_chain_capable": fac.cold_chain_capable,
            "storage_capacity": fac.storage_capacity,
        },
        "medicine": {
            "id": med.id,
            "name": med.name,
            "category": med.category,
            "criticality_tier": med.criticality_tier,
            "unit_cost": med.unit_cost,
            "cold_chain_required": med.cold_chain_required,
            "supplier_lead_time_days": med.supplier_lead_time_days,
        },
        "stock": {
            "current_stock": a.current_stock,
            "incoming_stock_30d": a.incoming_stock_30d,
            "incoming_orders": orders_payload,
            "expiry_batches": batches_payload,
        },
        "forecast": {
            "method": a.forecast_method,
            "forecast_horizon_days": 30,
            "prior_window_days": 30,
            "confidence_interval_pct": 80,
            "avg_daily_forecast": a.avg_daily_forecast,
            "lower_80_daily": lower_avg,
            "upper_80_daily": upper_avg,
            "forecast_30d_total": a.forecast_30d_total,
            "previous_30d_avg_daily": prev_avg,
            "trend_change_pct": trend_pct,
        },
        "risk": {
            "days_of_cover_expected": a.days_of_cover_expected,
            "days_of_cover_pessimistic": a.days_of_cover_pessimistic,
            "days_of_cover_optimistic": a.days_of_cover_optimistic,
            "predicted_stockout_date": a.predicted_stockout_date.isoformat() if a.predicted_stockout_date else None,
            "stockout_date_earliest": a.stockout_date_earliest.isoformat() if a.stockout_date_earliest else None,
            "stockout_date_latest": a.stockout_date_latest.isoformat() if a.stockout_date_latest else None,
            "units_short_30d": a.units_short_30d,
            "risk_score": a.risk_score,
            "risk_level": a.risk_level,
            "transfer_recommended_over_procure": a.transfer_recommended_over_procure,
        },
        "related_proposals": related_proposals,
        "nearby_surplus_donors": surplus_donors,
        "risk_if_no_action": {
            "unmet_demand_30d_units": a.units_short_30d,
            "unmet_demand_30d_value": unmet_value,
            "stockout_gap_before_supplier_days": lead_gap_days,
            "expiring_units_wasted": expiring_units,
            "expiring_value_wasted": expiring_value,
        },
    }


def build_proposal_evidence_packet(
    db: Session,
    proposal_id: str,
) -> dict[str, Any]:
    """Assemble a complete grounded evidence packet for a transfer proposal."""
    prop = db.get(TransferProposal, proposal_id)
    if prop is None:
        raise KeyError(proposal_id)

    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date

    from_fac = db.get(Facility, prop.from_facility_id)
    to_fac = db.get(Facility, prop.to_facility_id)
    med = db.get(Medicine, prop.medicine_id)
    if from_fac is None or to_fac is None or med is None:
        raise KeyError(proposal_id)

    donor_intel = compute_pair_intelligence(db, prop.from_facility_id, prop.medicine_id)
    dest_intel = compute_pair_intelligence(db, prop.to_facility_id, prop.medicine_id)

    _, dest_trend_pct = _compute_trend_change_pct(
        db, prop.to_facility_id, prop.medicine_id, ref_date, dest_intel.assessment.avg_daily_forecast
    )
    donor_safety = compute_donor_safety_stock(
        avg_daily_demand=donor_intel.assessment.avg_daily_forecast,
        residual_std=donor_intel.forecast.residual_std,
        lead_time_days=med.supplier_lead_time_days,
        criticality_tier=med.criticality_tier,
    )

    dest_rate = max(0.05, dest_intel.assessment.avg_daily_forecast)
    donor_rate = max(0.05, donor_intel.assessment.avg_daily_forecast)
    raw_reason = json.loads(prop.reasoning_json)
    raw_batches = json.loads(prop.batches_json)

    # Calculate post-transfer cover (if still pending/modified, add prop.quantity; if approved, already in current_stock)
    if prop.status in ("Pending", "Modified"):
        dest_cover_after = round(
            dest_intel.assessment.days_of_cover_expected + prop.quantity / dest_rate, 1
        )
        donor_stock_after = max(0, donor_intel.assessment.current_stock - prop.quantity)
    else:
        dest_cover_after = dest_intel.assessment.days_of_cover_expected
        donor_stock_after = donor_intel.assessment.current_stock

    donor_cover_after = round(donor_stock_after / donor_rate, 1)

    dest_orders = [
        {
            "order_id": o.id,
            "quantity": o.quantity,
            "expected_arrival_date": o.expected_arrival_date.isoformat(),
            "days_until_arrival": (o.expected_arrival_date - ref_date).days,
        }
        for o in db.scalars(
            select(IncomingOrder)
            .where(IncomingOrder.facility_id == prop.to_facility_id)
            .where(IncomingOrder.medicine_id == prop.medicine_id)
        ).all()
    ]

    return {
        "packet_type": "proposal",
        "reference_date": ref_date.isoformat(),
        "proposal": {
            "id": prop.id,
            "status": prop.status,
            "from_facility_id": from_fac.id,
            "from_facility_name": from_fac.name,
            "to_facility_id": to_fac.id,
            "to_facility_name": to_fac.name,
            "medicine_id": med.id,
            "medicine_name": med.name,
            "category": med.category,
            "criticality_tier": med.criticality_tier,
            "cold_chain_required": med.cold_chain_required,
            "quantity": prop.quantity,
            "transit_time_hours": prop.transit_time_hours,
            "cost": prop.cost,
            "expected_stockout_avoided_days": prop.expected_stockout_avoided_days,
            "expected_stockout_avoided_units": prop.expected_stockout_avoided_units,
            "expiry_waste_avoided": prop.expiry_waste_avoided,
            "expiry_value_avoided": prop.expiry_value_avoided,
            "batches": raw_batches,
        },
        "donor_state": {
            "donor_current_stock": donor_intel.assessment.current_stock,
            "donor_avg_daily_forecast": donor_intel.assessment.avg_daily_forecast,
            "donor_safety_stock": donor_safety,
            "donor_horizon_days": REDISTRIBUTION_HORIZON_DAYS,
            "donor_stock_after_transfer": donor_stock_after,
            "donor_days_of_cover_after": donor_cover_after,
        },
        "receiver_state": {
            "receiver_current_stock": dest_intel.assessment.current_stock,
            "receiver_avg_daily_forecast": dest_intel.assessment.avg_daily_forecast,
            "receiver_trend_change_pct": dest_trend_pct,
            "receiver_days_of_cover_before": dest_intel.assessment.days_of_cover_expected,
            "receiver_days_of_cover_after": dest_cover_after,
            "receiver_predicted_stockout_date": (
                dest_intel.assessment.predicted_stockout_date.isoformat()
                if dest_intel.assessment.predicted_stockout_date
                else None
            ),
            "receiver_units_short_30d": dest_intel.assessment.units_short_30d,
            "supplier_lead_time_days": med.supplier_lead_time_days,
            "incoming_orders": dest_orders,
            "forecast_horizon_days": 30,
            "confidence_interval_pct": 80,
        },
        "constraints_checked": raw_reason.get("constraints_checked", []),
        "alternatives_considered": raw_reason.get("alternatives_considered", []),
        "risk_if_no_action": {
            "receiver_units_short_30d": dest_intel.assessment.units_short_30d,
            "donor_expiry_units_wasted": prop.expiry_waste_avoided,
            "donor_expiry_value_wasted": prop.expiry_value_avoided,
        },
    }


def _template_explanation_for_risk(packet: dict[str, Any]) -> StructuredExplanationSchema:
    """Generate a deterministic grounded explanation from a risk evidence packet."""
    fac = packet["facility"]
    med = packet["medicine"]
    stock = packet["stock"]
    fc = packet["forecast"]
    risk = packet["risk"]
    inaction = packet["risk_if_no_action"]
    proposals = packet["related_proposals"]
    donors = packet["nearby_surplus_donors"]

    headline = (
        f"{risk['risk_level']} Risk (Score {risk['risk_score']}): {med['name']} at "
        f"{fac['name']} ({risk['days_of_cover_expected']} days of cover)"
    )

    root_causes = [
        (
            f"Current usable stock is {stock['current_stock']} units against forecasted demand of "
            f"{fc['avg_daily_forecast']} units/day ({fc['forecast_30d_total']} units over 30 days; "
            f"{fc['trend_change_pct']}% change vs prior 30-day average of {fc['previous_30d_avg_daily']}/day)."
        ),
        (
            f"Supplier replenishment lead time is {med['supplier_lead_time_days']} days with "
            f"{stock['incoming_stock_30d']} incoming order units over the next 30 days."
        ),
    ]
    if inaction["expiring_units_wasted"] > 0:
        root_causes.append(
            f"Batch expiry exposure: {inaction['expiring_units_wasted']} units projected to expire unused "
            f"(INR {inaction['expiring_value_wasted']} value at risk)."
        )

    affected = [f"{fac['name']} ({fac['id']})"]
    for p in proposals:
        counterparty = p["from_facility_name"] if p["direction"] == "incoming" else p["to_facility_name"]
        cid = p["from_facility_id"] if p["direction"] == "incoming" else p["to_facility_id"]
        label = f"{counterparty} ({cid})"
        if label not in affected:
            affected.append(label)

    incoming_props = [p for p in proposals if p["direction"] == "incoming"]
    if incoming_props:
        p0 = incoming_props[0]
        recommended_action = (
            f"Approve {p0['proposal_id']} to transfer {p0['quantity']} units of {med['name']} from "
            f"{p0['from_facility_name']} in {p0['transit_time_hours']} hours (cost INR {p0['cost']}), "
            f"avoiding {p0['expiry_waste_avoided']} expiry wastage units."
        )
    elif donors and risk["transfer_recommended_over_procure"]:
        d0 = donors[0]
        recommended_action = (
            f"Initiate inter-facility transfer from {d0['facility_name']} ({d0['current_stock']} units, "
            f"{d0['days_of_cover']} days cover) since supplier lead time ({med['supplier_lead_time_days']} days) "
            f"exceeds days of cover ({risk['days_of_cover_expected']} days)."
        )
    elif risk["units_short_30d"] > 0:
        recommended_action = (
            f"Place replenishment order for {med['name']} (Tier {med['criticality_tier']}, lead time "
            f"{med['supplier_lead_time_days']} days) to cover {risk['units_short_30d']} projected short units."
        )
    elif inaction["expiring_units_wasted"] > 0:
        recommended_action = (
            f"Redistribute {inaction['expiring_units_wasted']} surplus near-expiry units of {med['name']} "
            f"from {fac['name']} under FEFO priority."
        )
    else:
        recommended_action = (
            f"Maintain standard FEFO rotation at {fac['name']}; {risk['days_of_cover_expected']} days of cover "
            f"is sufficient."
        )

    if risk["predicted_stockout_date"]:
        risk_if_ignored = (
            f"Without intervention, {fac['name']} is projected to stock out of {med['name']} on "
            f"{risk['predicted_stockout_date']} (range {risk['stockout_date_earliest']} to "
            f"{risk['stockout_date_latest']}), leaving {inaction['unmet_demand_30d_units']} units unmet over "
            f"30 days (INR {inaction['unmet_demand_30d_value']} impact)."
        )
    elif inaction["expiring_units_wasted"] > 0:
        risk_if_ignored = (
            f"Without redistribution, {inaction['expiring_units_wasted']} units (INR "
            f"{inaction['expiring_value_wasted']}) are projected to expire unused at {fac['name']}."
        )
    else:
        risk_if_ignored = (
            f"No stockout projected within 30 days ({risk['days_of_cover_expected']} days of cover; "
            f"{inaction['unmet_demand_30d_units']} unmet units)."
        )

    confidence_note = (
        f"Forecast generated via {fc['method']} with {fc['confidence_interval_pct']}% daily demand bounds "
        f"({fc['lower_80_daily']} to {fc['upper_80_daily']} units/day), yielding {risk['days_of_cover_pessimistic']} "
        f"to {risk['days_of_cover_optimistic']} days of cover."
    )

    return StructuredExplanationSchema(
        headline=headline,
        root_causes=root_causes,
        affected_facilities=affected,
        recommended_action=recommended_action,
        risk_if_ignored=risk_if_ignored,
        confidence_note=confidence_note,
    )


def _template_explanation_for_proposal(packet: dict[str, Any]) -> StructuredExplanationSchema:
    """Generate a deterministic grounded explanation from a proposal evidence packet."""
    prop = packet["proposal"]
    donor = packet["donor_state"]
    rec = packet["receiver_state"]
    alts = packet["alternatives_considered"]
    inaction = packet["risk_if_no_action"]

    headline = (
        f"Proposal {prop['id']} ({prop['status']}): Transfer {prop['quantity']} units of "
        f"{prop['medicine_name']} from {prop['from_facility_name']} to {prop['to_facility_name']}"
    )

    batch_desc = ", ".join(
        f"{b['batch_id']} ({b['quantity']} units, {b['days_to_expiry']}d to expiry)"
        for b in prop["batches"]
    )
    root_causes = [
        (
            f"{prop['to_facility_name']} holds {rec['receiver_current_stock']} units against "
            f"{rec['receiver_avg_daily_forecast']} units/day demand ({rec['receiver_days_of_cover_before']} "
            f"days of cover, {rec['receiver_trend_change_pct']}% demand trend), shorter than the "
            f"{rec['supplier_lead_time_days']}-day supplier lead time."
        ),
        (
            f"{prop['from_facility_name']} holds {donor['donor_current_stock']} units (demand "
            f"{donor['donor_avg_daily_forecast']}/day) and retains {donor['donor_stock_after_transfer']} units "
            f"({donor['donor_days_of_cover_after']} days cover) above its {donor['donor_safety_stock']}-unit safety buffer."
        ),
    ]
    if prop["expiry_waste_avoided"] > 0:
        root_causes.append(
            f"FEFO batch dispatch ({batch_desc}) prevents {prop['expiry_waste_avoided']} units "
            f"(INR {prop['expiry_value_avoided']}) from expiring unused."
        )

    affected = [
        f"{prop['from_facility_name']} ({prop['from_facility_id']}) [Donor]",
        f"{prop['to_facility_name']} ({prop['to_facility_id']}) [Receiver]",
    ]

    rejected_summary = "; ".join(
        f"{a['option']}: {a['reason']}" for a in alts if not a["selected"]
    )
    recommended_action = (
        f"Execute transfer {prop['id']} of {prop['quantity']} units via {prop['transit_time_hours']}h transit "
        f"(INR {prop['cost']} cost), extending receiver cover from {rec['receiver_days_of_cover_before']} to "
        f"{rec['receiver_days_of_cover_after']} days. Alternatives rejected: {rejected_summary}"
        if rejected_summary
        else f"Execute transfer {prop['id']} of {prop['quantity']} units in {prop['transit_time_hours']}h (INR {prop['cost']})."
    )

    stockout_date_note = (
        f" on {rec['receiver_predicted_stockout_date']}"
        if rec["receiver_predicted_stockout_date"]
        else ""
    )
    risk_if_ignored = (
        f"Ignoring {prop['id']} risks stockout at {prop['to_facility_name']}{stockout_date_note} "
        f"({inaction['receiver_units_short_30d']} unmet units over 30 days) and "
        f"{inaction['donor_expiry_units_wasted']} wasted units (INR {inaction['donor_expiry_value_wasted']}) "
        f"at {prop['from_facility_name']}."
    )

    confidence_note = (
        f"All metrics computed from {rec['confidence_interval_pct']}% interval demand forecasts and "
        f"verified against OR-Tools constraints (donor safety stock {donor['donor_safety_stock']} units, "
        f"FEFO consumability, vehicle & storage limits)."
    )

    return StructuredExplanationSchema(
        headline=headline,
        root_causes=root_causes,
        affected_facilities=affected,
        recommended_action=recommended_action,
        risk_if_ignored=risk_if_ignored,
        confidence_note=confidence_note,
    )


EXPLAIN_SYSTEM_PROMPT = (
    "You are a clinical supply-chain analyst for MediSync. "
    "You receive a structured JSON evidence packet computed by a deterministic forecasting and OR-Tools engine. "
    "Explain: (1) WHY the shortage or risk occurs, (2) WHICH facilities are affected, "
    "(3) WHAT action reduces risk (including why alternatives were rejected), and (4) the consequence of inaction. "
    "STRICT RULE: Use ONLY numbers and dates that appear in the evidence packet. "
    "NEVER invent, estimate, or alter any number, percentage, cost, date, or quantity. "
    "Return valid JSON matching the exact schema."
)


def _explain_from_packet(
    db: Session,
    cache_key: tuple[str, ...],
    packet: dict[str, Any],
    fallback_builder: Callable[[dict[str, Any]], StructuredExplanationSchema],
) -> dict[str, Any]:
    """Generate, guardrail-verify, cache, and return a grounded explanation."""
    if cache_key in _EXPLANATION_CACHE:
        cached = dict(_EXPLANATION_CACHE[cache_key])
        cached["cached"] = True
        return cached

    source = "deterministic_fallback"
    guardrail_triggered = False
    fallback_reason: str | None = None
    explanation: StructuredExplanationSchema | None = None

    has_key = bool(settings.gemini_api_key and settings.gemini_api_key.strip())
    using_custom_caller = _ACTIVE_LLM_CALLER is not _default_gemini_json_caller

    if has_key or using_custom_caller:
        try:
            prompt = (
                "Analyze the following MediSync evidence packet and return the structured explanation JSON.\n\n"
                f"EVIDENCE_PACKET:\n{json.dumps(packet, indent=2)}"
            )
            raw_json = call_llm_json(
                EXPLAIN_SYSTEM_PROMPT,
                prompt,
                StructuredExplanationSchema.model_json_schema(),
            )
            candidate = StructuredExplanationSchema.model_validate_json(raw_json)
            all_texts = [
                candidate.headline,
                *candidate.root_causes,
                *candidate.affected_facilities,
                candidate.recommended_action,
                candidate.risk_if_ignored,
                candidate.confidence_note,
            ]
            is_valid, bad_tokens = verify_numbers_against_packet(all_texts, packet)
            if is_valid:
                explanation = candidate
                source = "gemini"
            else:
                guardrail_triggered = True
                fallback_reason = (
                    f"Guardrail rejected unverified number(s) not present in evidence packet: {bad_tokens}"
                )
        except Exception as exc:
            fallback_reason = f"LLM call failed ({type(exc).__name__}: {exc}); used deterministic fallback."
    else:
        fallback_reason = "GEMINI_API_KEY not configured; used deterministic fallback."

    if explanation is None:
        explanation = fallback_builder(packet)
        source = "deterministic_fallback"

    result = {
        "headline": explanation.headline,
        "root_causes": explanation.root_causes,
        "affected_facilities": explanation.affected_facilities,
        "recommended_action": explanation.recommended_action,
        "risk_if_ignored": explanation.risk_if_ignored,
        "confidence_note": explanation.confidence_note,
        "source": source,
        "guardrail_triggered": guardrail_triggered,
        "fallback_reason": fallback_reason,
        "cached": False,
        "evidence_packet": packet,
    }

    if len(_EXPLANATION_CACHE) >= 256:
        _EXPLANATION_CACHE.clear()
    _EXPLANATION_CACHE[cache_key] = dict(result)
    return result


def explain_risk(
    db: Session,
    facility_id: str,
    medicine_id: str,
) -> dict[str, Any]:
    """Build evidence packet and return grounded explanation for a (facility, medicine) risk."""
    packet = build_risk_evidence_packet(db, facility_id, medicine_id)
    active = get_active_scenario_state(db)
    bind_url = str(db.get_bind().url) if db.get_bind() is not None else "default"
    scen_name = active.name if active else "unknown"
    loaded_iso = active.loaded_at.isoformat() if (active and active.loaded_at) else "none"
    prop_sig = "|".join(f"{p['proposal_id']}:{p['status']}:{p['quantity']}" for p in packet["related_proposals"])
    state_sig = f"{packet['stock']['current_stock']}:{len(packet['stock']['expiry_batches'])}:{prop_sig}"
    cache_key = (bind_url, scen_name, loaded_iso, "risk", f"{facility_id}:{medicine_id}", state_sig)
    return _explain_from_packet(db, cache_key, packet, _template_explanation_for_risk)


def explain_proposal(
    db: Session,
    proposal_id: str,
) -> dict[str, Any]:
    """Build evidence packet and return grounded explanation for a transfer proposal."""
    packet = build_proposal_evidence_packet(db, proposal_id)
    active = get_active_scenario_state(db)
    bind_url = str(db.get_bind().url) if db.get_bind() is not None else "default"
    scen_name = active.name if active else "unknown"
    loaded_iso = active.loaded_at.isoformat() if (active and active.loaded_at) else "none"
    p = packet["proposal"]
    state_sig = f"{p['status']}:{p['quantity']}:{packet['receiver_state']['receiver_current_stock']}"
    cache_key = (bind_url, scen_name, loaded_iso, "proposal", proposal_id, state_sig)
    return _explain_from_packet(db, cache_key, packet, _template_explanation_for_proposal)
