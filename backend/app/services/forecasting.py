"""Statistical demand forecasting service using Holt-Winters exponential smoothing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import math
import warnings

import numpy as np
from statsmodels.tsa.holtwinters import ExponentialSmoothing

Z_80 = 1.2815515655446004  # 90th percentile of standard normal -> two-sided 80% PI
MIN_SEASONAL_HISTORY_DAYS = 14
SEASONAL_PERIOD_DAYS = 7
DEFAULT_HORIZON_DAYS = 30


@dataclass(frozen=True)
class ForecastPoint:
    """Single day demand forecast with lower and upper 80% prediction bounds."""

    forecast_date: date
    day_index: int
    mean: float
    lower_80: float
    upper_80: float


@dataclass(frozen=True)
class DemandForecast:
    """30-day demand forecast bundle for a single (facility, medicine) pair."""

    facility_id: str
    medicine_id: str
    method: str
    residual_std: float
    avg_daily_forecast: float
    forecast_30d_total: float
    points: list[ForecastPoint]


def _moving_average_forecast(
    facility_id: str,
    medicine_id: str,
    history: np.ndarray,
    reference_date: date,
    horizon_days: int,
    window: int = 14,
) -> DemandForecast:
    """Fallback moving-average demand forecast when history is short or model fails."""
    if len(history) == 0 or float(np.all(history <= 0.0)):
        points = [
            ForecastPoint(
                forecast_date=reference_date + timedelta(days=d),
                day_index=d,
                mean=0.0,
                lower_80=0.0,
                upper_80=0.0,
            )
            for d in range(1, horizon_days + 1)
        ]
        return DemandForecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            method="zero_baseline" if len(history) > 0 and float(np.all(history <= 0.0)) else "moving_average",
            residual_std=0.0,
            avg_daily_forecast=0.0,
            forecast_30d_total=0.0,
            points=points,
        )

    recent = history[-min(len(history), window):]
    mean_val = max(0.0, float(np.mean(recent)))

    if len(recent) >= 2:
        residual_std = float(np.std(recent, ddof=1))
    else:
        residual_std = round(0.15 * mean_val, 4)

    points: list[ForecastPoint] = []
    for d in range(1, horizon_days + 1):
        horizon_scale = math.sqrt(1.0 + 0.015 * (d - 1))
        margin = Z_80 * residual_std * horizon_scale
        m = round(mean_val, 3)
        lo = round(max(0.0, mean_val - margin), 3)
        hi = round(max(lo, mean_val + margin), 3)
        points.append(
            ForecastPoint(
                forecast_date=reference_date + timedelta(days=d),
                day_index=d,
                mean=m,
                lower_80=lo,
                upper_80=hi,
            )
        )

    total = round(sum(p.mean for p in points), 2)
    return DemandForecast(
        facility_id=facility_id,
        medicine_id=medicine_id,
        method="moving_average",
        residual_std=round(residual_std, 4),
        avg_daily_forecast=round(total / horizon_days, 3),
        forecast_30d_total=total,
        points=points,
    )


def forecast_demand_series(
    facility_id: str,
    medicine_id: str,
    historical_quantities: list[float],
    reference_date: date,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> DemandForecast:
    """Forecast daily medicine consumption for the next ``horizon_days`` days.

    Uses statsmodels Holt-Winters additive exponential smoothing with damped trend
    and weekly seasonality (``seasonal_periods=7``) when at least 14 days of
    history are available. Falls back safely to a moving average when history is
    short, constant, or the optimizer fails to converge cleanly.

    80% prediction intervals are computed from the in-sample residual standard
    deviation scaled gently over the forecast horizon.
    """
    arr = np.asarray(historical_quantities, dtype=float)
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    arr = np.maximum(0.0, arr)

    if len(arr) < MIN_SEASONAL_HISTORY_DAYS or float(np.sum(arr)) <= 0.0:
        return _moving_average_forecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            history=arr,
            reference_date=reference_date,
            horizon_days=horizon_days,
        )

    if float(np.std(arr)) < 1e-6:
        return _moving_average_forecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            history=arr,
            reference_date=reference_date,
            horizon_days=horizon_days,
        )

    # Use up to the trailing 90 days (~13 seasonal weeks) so recent demand regime
    # dominates cleanly while keeping Holt-Winters fitting fast on constrained CPUs.
    train_arr = arr[-90:] if len(arr) > 90 else arr

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = ExponentialSmoothing(
                train_arr,
                trend="add",
                damped_trend=True,
                seasonal="add",
                seasonal_periods=SEASONAL_PERIOD_DAYS,
                initialization_method="heuristic",
            )
            fit = model.fit(optimized=True, use_brute=False)
            raw_forecast = np.asarray(fit.forecast(horizon_days), dtype=float)
            fitted_vals = np.asarray(fit.fittedvalues, dtype=float)
    except Exception:
        return _moving_average_forecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            history=arr,
            reference_date=reference_date,
            horizon_days=horizon_days,
        )

    if not np.all(np.isfinite(raw_forecast)) or not np.all(np.isfinite(fitted_vals)):
        return _moving_average_forecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            history=arr,
            reference_date=reference_date,
            horizon_days=horizon_days,
        )

    residuals = train_arr - fitted_vals
    residual_std = float(np.std(residuals, ddof=1)) if len(residuals) > 1 else 0.0

    # Guard against runaway downward trend from post-monsoon seasonal decay:
    # if forecast mean drops below 35% of trailing 30-day average while trailing
    # demand is positive, blend/fallback safely.
    trailing_30_mean = float(np.mean(arr[-min(len(arr), 30):]))
    mean_vals = np.maximum(0.0, raw_forecast)
    if trailing_30_mean > 0.1 and float(np.mean(mean_vals)) < 0.35 * trailing_30_mean:
        return _moving_average_forecast(
            facility_id=facility_id,
            medicine_id=medicine_id,
            history=arr,
            reference_date=reference_date,
            horizon_days=horizon_days,
        )

    points: list[ForecastPoint] = []
    for idx, val in enumerate(mean_vals, start=1):
        horizon_scale = math.sqrt(1.0 + 0.015 * (idx - 1))
        margin = Z_80 * residual_std * horizon_scale
        m = round(float(val), 3)
        lo = round(max(0.0, float(val) - margin), 3)
        hi = round(max(lo, float(val) + margin), 3)
        points.append(
            ForecastPoint(
                forecast_date=reference_date + timedelta(days=idx),
                day_index=idx,
                mean=m,
                lower_80=lo,
                upper_80=hi,
            )
        )

    total = round(sum(p.mean for p in points), 2)
    return DemandForecast(
        facility_id=facility_id,
        medicine_id=medicine_id,
        method="holt_winters",
        residual_std=round(residual_std, 4),
        avg_daily_forecast=round(total / horizon_days, 3),
        forecast_30d_total=total,
        points=points,
    )
