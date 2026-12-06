"""Typed records produced by tools. The benchmark reads these, never model text."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from . import CLAIM_LABEL

Mode = Literal["reference_case", "candidate", "exploration"]
Architecture = Literal["single_junction", "tandem_2T", "tandem_4T"]
Fidelity = Literal["detailed_balance", "tmm"]


class Metrics(BaseModel):
    """Device-level figures. Voltage, current and fill factor are undefined for four-terminal devices."""

    pce_percent: float
    voc_V: float | None
    jsc_mA_cm2: float | None
    ff_percent: float | None
    vmpp_V: float | None
    jmpp_mA_cm2: float | None
    pmpp_mW_cm2: float


class JunctionResult(BaseModel):
    name: str
    bandgap_eV: float | None = None
    photocurrent_mA_cm2: float
    j01_mA_cm2: float
    j02_mA_cm2: float = 0.0
    nonradiative_ideality: float = 1.0
    ere: float = 1.0
    voc_radiative_V: float
    voc_standalone_V: float


class Guard(BaseModel):
    name: str
    passed: bool
    detail: str


class SimulationRecord(BaseModel):
    record_id: str
    engine: str = "solcore"
    engine_version: str
    mode: Mode
    architecture: Architecture
    fidelity: Fidelity
    reference_case_id: str | None = None
    screening_model_id: str | None = None
    spec: dict[str, Any]
    spec_sha256: str
    candidate: dict[str, Any] | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    metrics: Metrics
    junctions: list[JunctionResult]
    optics: dict[str, Any] | None = None
    guards: list[Guard] = Field(default_factory=list)
    plausible: bool
    warnings: list[str] = Field(default_factory=list)
    artifacts: dict[str, str] = Field(default_factory=dict)
    claim_label: str = CLAIM_LABEL


class EvidenceItem(BaseModel):
    """One paper, database entry or web hit."""

    source: str
    item_id: str | None = None
    title: str | None = None
    doi: str | None = None
    url: str | None = None
    year: int | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class EvidenceRecord(BaseModel):
    """One completed lookup. A lookup with zero hits is still evidence."""

    evidence_id: str
    kind: Literal["literature", "materials_database", "web"]
    query: dict[str, Any]
    sources_ok: list[str] = Field(default_factory=list)
    sources_failed: dict[str, str] = Field(default_factory=dict)
    items: list[EvidenceItem] = Field(default_factory=list)


class CrossValidationRecord(BaseModel):
    xval_id: str
    simulation_record_id: str
    tool: str = "SCAPS-1D"
    status: Literal["prepared", "agrees", "disagrees", "invalid"]
    package_dir: str | None = None
    scaps_metrics: Metrics | None = None
    deltas: dict[str, float] = Field(default_factory=dict)
    within_tolerance: dict[str, bool] = Field(default_factory=dict)
    meets_threshold: bool | None = None
    notes: list[str] = Field(default_factory=list)
    claim_label: str = CLAIM_LABEL
