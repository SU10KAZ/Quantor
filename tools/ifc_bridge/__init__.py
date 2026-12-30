"""Адаптеры ядра IFC к порталу и сверке КР.

Проверка файла - отдельный процесс `python -m tools.ifc_bridge.verify_worker`: здесь он
намеренно не импортируется (ADR-0035).
"""

from .acceptance import from_cad_engine_inventory, to_kr_acceptance_payload
from .contracts import InventorySnapshot, ReviewArgs, SectionContext, WorkerReport
from .model import to_model_building
from .monolith_context import MonolithPagesContextProvider
from .monolith_pilot import MonolithPilotReport, run_monolith_pilot
from .worker_report import render_verification_report

__all__ = [
    "InventorySnapshot",
    "MonolithPagesContextProvider",
    "MonolithPilotReport",
    "ReviewArgs",
    "SectionContext",
    "WorkerReport",
    "from_cad_engine_inventory",
    "render_verification_report",
    "run_monolith_pilot",
    "to_kr_acceptance_payload",
    "to_model_building",
]
