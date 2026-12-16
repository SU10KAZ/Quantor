"""Цепочка заданий одного листа: от корневого convert через ссылки между заданиями.

Корень — cad_pdf_convert без payload.ai_loop; если таких в выгрузке нет (исходный convert — общий
корень нескольких листов и в выгрузку листа не попал) — convert без ai_loop.carry_from, то есть
первый convert петли. Цепочка — связная компонента по рёбрам
metrics341: parent_job_id, cad_job_id, walls_job_id, review_job_id, ai_review.{cad_job_id,
walls_job_id}, ai_style.cad_job_id, ai_loop.{style_job_id, review_job_id, rebuild_of,
carry_from.job_id}, плюс ai_coordination.target.{cad_job_id, walls_job_id}. Ссылка
ai_loop.best_walls_job_id — НЕ ребро (она может указывать в чужой прогон и склеила бы их).
Задания другой страницы отбрасываются (страницы — payload.page_index, ai_*.page_index,
params.pages). Ссылки на задания, которых нет в выгрузке, игнорируются.

$ — сумма usage.cost_usd по всем заданиям цепочки (ключи ai_review, ai_style, ai_vor_map,
ai_coordination), с разбивкой по роли. Минуты — от created_at корня до максимального
updated_at среди convert, walls и ИИ-заданий style/corrector/verifier (координация и зоны —
фоновые, во время не входят). Круги петли — число успешных заданий corrector в цепочке (поле
iteration в разных прогонах путается, не используется); stop_reason и progress_status —
из ai_loop последнего по времени задания, где они заданы.

Итоговый walls.json: последний (по created_at, затем id) успешный cad_walls цепочки, для
которого есть артефакт walls.json; без артефакта берётся предыдущий.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from .jsonx import Json, JsonObject, arr, num, obj, text
from .models import ChainResult, ScaleInfo

_USAGE_KEYS = ("ai_review", "ai_style", "ai_vor_map", "ai_coordination")
_TIMED_ROLES = ("style", "corrector", "verifier")
CONVERT = "cad_pdf_convert"
WALLS = "cad_walls"
AI_REVIEW = "cad_ai_review"


@dataclass(frozen=True)
class Job:
    id: str
    job_type: str
    status: str
    created_at: datetime
    updated_at: datetime
    payload: JsonObject

    @property
    def role(self) -> str | None:
        explicit = text(self.payload.get("role"))
        if explicit:
            return explicit
        return "style" if "ai_style" in self.payload else None


def _when(row: JsonObject, *keys: str) -> datetime | None:
    for key in keys:
        value = text(row.get(key))
        if value:
            return datetime.fromisoformat(value)
    return None


def parse_jobs(rows: Json) -> list[Job]:
    jobs: list[Job] = []
    for raw in arr(rows):
        row = obj(raw)
        job_id = text(row.get("id"))
        created = _when(row, "created_at")
        if job_id is None or created is None:
            continue
        updated = _when(row, "updated_at", "finished_at", "created_at") or created
        jobs.append(
            Job(
                id=job_id,
                job_type=text(row.get("job_type")) or "",
                status=text(row.get("status")) or "",
                created_at=created,
                updated_at=updated,
                payload=obj(row.get("payload")),
            )
        )
    return sorted(jobs, key=lambda j: (j.created_at, j.id))


def pages_of(job: Job) -> set[int]:
    pages: set[int] = set()
    sources = [job.payload, *(obj(job.payload.get(k)) for k in ("ai_review", "ai_style"))]
    for source in sources:
        value = num(source.get("page_index"))
        if value is not None:
            pages.add(int(value))
    for page in arr(obj(job.payload.get("params")).get("pages")):
        value = num(page)
        if value is not None:
            pages.add(int(value))
    return pages


def links(job: Job) -> set[str]:
    p = job.payload
    out: set[str] = set()

    def add(value: Json) -> None:
        if isinstance(value, str) and value:
            out.add(value)

    for key in ("parent_job_id", "cad_job_id", "walls_job_id", "review_job_id"):
        add(p.get(key))
    for key in ("ai_review", "ai_style"):
        for sub in ("cad_job_id", "walls_job_id"):
            add(obj(p.get(key)).get(sub))
    loop = obj(p.get("ai_loop"))
    for key in ("style_job_id", "review_job_id", "rebuild_of"):
        add(loop.get(key))
    add(obj(loop.get("carry_from")).get("job_id"))
    target = obj(obj(p.get("ai_coordination")).get("target"))
    add(target.get("cad_job_id"))
    add(target.get("walls_job_id"))
    return out


def find_roots(jobs: list[Job]) -> list[Job]:
    """Корни: convert без ai_loop. Если таких в выгрузке нет (исходный convert — общий корень
    нескольких листов и в выгрузку листа не попал), корень — convert без ai_loop.carry_from, то
    есть первый convert петли (он ссылается только на задание style)."""
    converts = [j for j in jobs if j.job_type == CONVERT]
    roots = [j for j in converts if not obj(j.payload.get("ai_loop"))]
    if roots:
        return roots
    return [j for j in converts if not obj(obj(j.payload.get("ai_loop")).get("carry_from"))]


def select_root(jobs: list[Job], root_job_id: str | None = None) -> Job:
    """Корень по id или однозначному префиксу; без id — последний корень по времени."""
    roots = find_roots(jobs)
    if not roots:
        raise ValueError("в выгрузке нет корневых convert")
    if root_job_id is None:
        return roots[-1]
    hits = [r for r in roots if r.id == root_job_id] or [
        r for r in roots if r.id.startswith(root_job_id)
    ]
    if len(hits) != 1:
        raise ValueError(f"корень {root_job_id!r}: найдено {len(hits)}, нужен ровно один")
    return hits[0]


def build_chain(jobs: list[Job], root: Job) -> list[Job]:
    by_id = {j.id: j for j in jobs}
    edges: dict[str, set[str]] = {j.id: set() for j in jobs}
    for job in jobs:
        for target in links(job):
            if target in by_id and target != job.id:
                edges[job.id].add(target)
                edges[target].add(job.id)
    root_pages = pages_of(root)
    seen = {root.id}
    todo = [root.id]
    while todo:
        for nxt in sorted(edges[todo.pop()]):
            if nxt in seen:
                continue
            pages = pages_of(by_id[nxt])
            if root_pages and pages and root_pages.isdisjoint(pages):
                continue
            seen.add(nxt)
            todo.append(nxt)
    return sorted((by_id[i] for i in seen), key=lambda j: (j.created_at, j.id))


def job_cost(job: Job) -> float:
    total = 0.0
    for key in _USAGE_KEYS:
        total += num(obj(obj(job.payload.get(key)).get("usage")).get("cost_usd")) or 0.0
    return total


def walls_candidates(chain: list[Job]) -> list[Job]:
    """Успешные cad_walls цепочки, от последнего к первому."""
    walls = [j for j in chain if j.job_type == WALLS and j.status == "succeeded"]
    return sorted(walls, key=lambda j: (j.created_at, j.id), reverse=True)


def pick_final_walls(chain: list[Job], has_artifact: Callable[[str], bool]) -> Job | None:
    candidates = walls_candidates(chain)
    # Ссылка — только выбор внутри уже собранной цепочки, никогда не ребро графа.
    by_id = {j.id: j for j in candidates}
    for job in reversed(chain):
        if job.job_type != AI_REVIEW or job.status != "succeeded":
            continue
        if job.role == "verifier":
            chosen = text(job.payload.get("walls_job_id"))
        elif job.role == "corrector":
            chosen = text(obj(job.payload.get("ai_loop")).get("best_walls_job_id"))
        else:
            continue
        if chosen in by_id:
            return by_id[chosen] if has_artifact(chosen) else None
    return next((j for j in candidates if has_artifact(j.id)), None)


def _model_of(root: Job, chain: list[Job]) -> str | None:
    explicit = text(root.payload.get("ai_model"))
    if explicit:
        return explicit
    for job in chain:
        for key in ("model", "ai_model"):
            value = text(job.payload.get(key)) or text(obj(job.payload.get("ai_review")).get(key))
            if value:
                return value
    return None


def _timed(job: Job) -> bool:
    if job.job_type in (CONVERT, WALLS):
        return True
    return job.job_type == AI_REVIEW and job.role in _TIMED_ROLES


def summarize_chain(
    root: Job, chain: list[Job], final_walls: Job | None, scale: ScaleInfo | None
) -> ChainResult:
    cost_by_role: dict[str, float] = {}
    for job in chain:
        cost = job_cost(job)
        if cost:
            role = job.role or job.job_type
            cost_by_role[role] = cost_by_role.get(role, 0.0) + cost
    end = max((j.updated_at for j in chain if _timed(j)), default=root.created_at)
    types = Counter(
        f"{j.job_type}/{j.role}" if j.job_type == AI_REVIEW else j.job_type for j in chain
    )
    stop_reason = progress = None
    for job in chain:  # по возрастанию времени: побеждает последнее заданное значение
        loop = obj(job.payload.get("ai_loop"))
        stop_reason = text(loop.get("stop_reason")) or stop_reason
        progress = text(loop.get("progress_status")) or progress
    return ChainResult(
        root_job_id=root.id,
        model=_model_of(root, chain),
        jobs_by_type=dict(sorted(types.items())),
        cost_usd=round(sum(cost_by_role.values()), 4),
        cost_by_role={k: round(v, 4) for k, v in sorted(cost_by_role.items())},
        minutes=round((end - root.created_at).total_seconds() / 60, 3),
        corrector_rounds=sum(1 for j in chain if j.role == "corrector" and j.status == "succeeded"),
        verifier_runs=sum(1 for j in chain if j.role == "verifier" and j.status == "succeeded"),
        stop_reason=stop_reason,
        progress_status=progress,
        final_walls_job_id=final_walls.id if final_walls else None,
        scale=scale,
    )
