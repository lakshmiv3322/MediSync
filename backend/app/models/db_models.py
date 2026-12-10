"""SQLAlchemy ORM models for MediSync supply-chain and inventory persistence."""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ScenarioState(Base):
    """Tracks registered simulation scenarios and which scenario is currently active."""

    __tablename__ = "scenarios"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False, default=42)
    reference_date: Mapped[date] = mapped_column(Date, nullable=False)
    vehicle_default_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_facilities: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_medicines: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Facility(Base):
    """Healthcare facility node (District Hospital, CHC, PHC, or Medical Store)."""

    __tablename__ = "facilities"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    facility_type: Mapped[str] = mapped_column(String(32), nullable=False)
    region: Mapped[str] = mapped_column(String(128), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    storage_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    cold_chain_capable: Mapped[bool] = mapped_column(Boolean, nullable=False)

    batches: Mapped[list["InventoryBatch"]] = relationship(
        back_populates="facility", cascade="all, delete-orphan"
    )
    consumption_records: Mapped[list["DailyConsumption"]] = relationship(
        back_populates="facility", cascade="all, delete-orphan"
    )
    incoming_orders: Mapped[list["IncomingOrder"]] = relationship(
        back_populates="facility", cascade="all, delete-orphan"
    )


class Medicine(Base):
    """Essential medicine catalog item with criticality tier and supply parameters."""

    __tablename__ = "medicines"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    criticality_tier: Mapped[int] = mapped_column(Integer, nullable=False)
    criticality_weight: Mapped[float] = mapped_column(Float, nullable=False)
    unit_cost: Mapped[float] = mapped_column(Float, nullable=False)
    unit_volume: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    cold_chain_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    shelf_life_days: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)

    batches: Mapped[list["InventoryBatch"]] = relationship(
        back_populates="medicine", cascade="all, delete-orphan"
    )
    consumption_records: Mapped[list["DailyConsumption"]] = relationship(
        back_populates="medicine", cascade="all, delete-orphan"
    )
    incoming_orders: Mapped[list["IncomingOrder"]] = relationship(
        back_populates="medicine", cascade="all, delete-orphan"
    )


class InventoryBatch(Base):
    """Batch-level current stock record enabling FEFO and expiry intelligence."""

    __tablename__ = "inventory_batches"

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="CASCADE"), index=True, nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    received_date: Mapped[date] = mapped_column(Date, nullable=False)

    facility: Mapped["Facility"] = relationship(back_populates="batches")
    medicine: Mapped["Medicine"] = relationship(back_populates="batches")


class DailyConsumption(Base):
    """Historical daily consumption record per facility and medicine."""

    __tablename__ = "daily_consumption"
    __table_args__ = (
        UniqueConstraint("facility_id", "medicine_id", "consumption_date", name="uq_daily_consumption"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="CASCADE"), index=True, nullable=False
    )
    consumption_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)

    facility: Mapped["Facility"] = relationship(back_populates="consumption_records")
    medicine: Mapped["Medicine"] = relationship(back_populates="consumption_records")


class IncomingOrder(Base):
    """Pending supplier replenishment order already placed for a facility."""

    __tablename__ = "incoming_orders"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="CASCADE"), index=True, nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_arrival_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    facility: Mapped["Facility"] = relationship(back_populates="incoming_orders")
    medicine: Mapped["Medicine"] = relationship(back_populates="incoming_orders")


class TransportRoute(Base):
    """Directed facility-to-facility transport lane with distance, transit, and capacity."""

    __tablename__ = "transport_routes"
    __table_args__ = (
        UniqueConstraint("from_facility_id", "to_facility_id", name="uq_route_pair"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    from_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    to_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    transit_time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    vehicle_capacity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    cold_chain_vehicle: Mapped[bool] = mapped_column(Boolean, nullable=False)
    transport_cost_per_unit: Mapped[float] = mapped_column(Float, nullable=False)


class TransferProposal(Base):
    """Recommended or acted-upon inter-facility stock transfer proposal."""

    __tablename__ = "transfer_proposals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    from_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    to_facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="CASCADE"), index=True, nullable=False
    )
    batches_json: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    transit_time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    cost: Mapped[float] = mapped_column(Float, nullable=False)
    expected_stockout_avoided_days: Mapped[float] = mapped_column(Float, nullable=False)
    expected_stockout_avoided_units: Mapped[float] = mapped_column(Float, nullable=False)
    expiry_waste_avoided: Mapped[float] = mapped_column(Float, nullable=False)
    expiry_value_avoided: Mapped[float] = mapped_column(Float, nullable=False)
    hop_group_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    hop_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="Pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    reasoning_json: Mapped[str] = mapped_column(Text, nullable=False)


class ProcurementRecommendation(Base):
    """Reorder-point procurement recommendation net of incoming orders and transfers."""

    __tablename__ = "procurement_recommendations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    facility_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("facilities.id", ondelete="CASCADE"), index=True, nullable=False
    )
    medicine_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("medicines.id", ondelete="CASCADE"), index=True, nullable=False
    )
    current_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    incoming_orders_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_transfer_in_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_transfer_out_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_inventory: Mapped[int] = mapped_column(Integer, nullable=False)
    reorder_point: Mapped[float] = mapped_column(Float, nullable=False)
    safety_stock: Mapped[float] = mapped_column(Float, nullable=False)
    service_level: Mapped[float] = mapped_column(Float, nullable=False)
    recommended_order_date: Mapped[date] = mapped_column(Date, nullable=False)
    recommended_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    estimated_cost: Mapped[float] = mapped_column(Float, nullable=False)
    urgency: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class OptimizationRun(Base):
    """Stores metadata and infeasible shortage diagnostics for the latest optimizer run."""

    __tablename__ = "optimization_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scenario_name: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    infeasible_cases_json: Mapped[str] = mapped_column(Text, nullable=False)


class AuditLog(Base):
    """Immutable audit log tracking scenario loads, proposal generation, and human actions."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
