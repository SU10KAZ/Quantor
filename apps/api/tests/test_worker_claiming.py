"""Захват заданий и аренда.

Ни одного `sleep`. Истечение аренды имитируется сдвигом отметки времени прямо в базе:
тест, который ждёт секунды, либо медленный, либо ненадёжный, а чаще и то и другое.

Все времена ставит база. У API и воркера свои часы, и мерить аренду часами процесса
значит получить два разных ответа на вопрос «жив ли исполнитель».
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain import AUTO_START_KEY, JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Job
from app.services import jobs as jobs_service
from app.services import projects as projects_service
from app.services import workers as workers_service
from app.worker import runner

LEASE = 60
TYPES = [JobType.LEGACY_IMPORT.value]
# Порог молчания исполнителя — как `worker_stale_after_seconds` по умолчанию.
STALE = 180


async def _queued(session: AsyncSession, workspace_id: uuid.UUID, name: str = "Проект") -> Job:
    project = await projects_service.create_project(session, workspace_id=workspace_id, name=name)
    job = await jobs_service.enqueue(
        session,
        job_type=JobType.LEGACY_IMPORT,
        workspace_id=workspace_id,
        project_id=project.id,
    )
    await session.commit()
    return job


async def _expire_lease(session: AsyncSession, job_id: uuid.UUID) -> None:
    """Сдвигает срок аренды в прошлое. Так проверяется истечение без ожидания."""
    await session.execute(
        text("update jobs set lease_expires_at = now() - interval '1 minute' where id = :id"),
        {"id": job_id},
    )
    await session.commit()


# ------------------------------------------------------------------------ захват


async def test_claim_takes_a_queued_job(db_session: AsyncSession, workspace_id: uuid.UUID) -> None:
    job = await _queued(db_session, workspace_id)

    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()

    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status is JobStatus.RUNNING
    assert claimed.worker_id == "w-1"
    assert claimed.attempt == 1
    assert claimed.lease_expires_at is not None
    assert claimed.started_at is not None


async def test_empty_queue_returns_nothing(db_session: AsyncSession) -> None:
    """Пустая очередь — обычное состояние, а не ошибка."""
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    assert claimed is None


async def test_two_workers_never_take_the_same_job(
    db_engine: AsyncEngine, db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Главное свойство захвата: одно задание достаётся ровно одному исполнителю.

    Два соединения, а не две сессии на одном: `for update skip locked` работает между
    транзакциями, и на общем соединении второй запрос просто ждал бы первого.

    Гонки в тесте нет: первый забирает и держит блокировку до фиксации, второй эту
    строку пропускает. Оба порядка выполнения дают один и тот же ответ.
    """
    job = await _queued(db_session, workspace_id)

    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    async with factory() as first, factory() as second:
        taken_first = await jobs_service.claim(
            first, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
        )
        taken_second = await jobs_service.claim(
            second, worker_id="w-2", job_types=TYPES, lease_seconds=LEASE
        )
        await first.commit()
        await second.commit()

    winners = [item for item in (taken_first, taken_second) if item is not None]
    assert len(winners) == 1, "задание не должно достаться двоим"
    assert winners[0].id == job.id


async def test_claim_respects_the_backoff(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Отложенное задание не берут раньше срока.

    Иначе отсрочка повтора не работает: упавшее из-за недоступного хранилища задание
    брали бы снова немедленно и клали бы на него ту же нагрузку.
    """
    job = await _queued(db_session, workspace_id)
    await db_session.execute(
        text("update jobs set available_at = now() + interval '1 hour' where id = :id"),
        {"id": job.id},
    )
    await db_session.commit()

    assert (
        await jobs_service.claim(db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE)
        is None
    )


async def _queued_of_type(
    session: AsyncSession, workspace_id: uuid.UUID, job_type: JobType, *, age_minutes: int
) -> Job:
    """Задание заданного типа, поставленное `age_minutes` минут назад (`created_at` в базе)."""
    project = await projects_service.create_project(
        session, workspace_id=workspace_id, name=f"П-{job_type.value}-{age_minutes}"
    )
    job = await jobs_service.enqueue(
        session, job_type=job_type, workspace_id=workspace_id, project_id=project.id
    )
    await session.execute(
        text(
            "update jobs set created_at = now() - make_interval(mins => :age),"
            " available_at = now() - make_interval(mins => :age) where id = :id"
        ),
        {"age": age_minutes, "id": job.id},
    )
    await session.commit()
    return job


async def _claim_all_types(session: AsyncSession) -> Job | None:
    return await jobs_service.claim(
        session,
        worker_id="w-1",
        job_types=[JobType.CAD_PDF_CONVERT.value, JobType.CAD_WALLS.value],
        lease_seconds=LEASE,
    )


async def test_urgent_job_goes_before_older_heavy_one(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Короткое cad_walls обгоняет более раннюю cad_pdf_convert; потом берётся convert."""
    heavy = await _queued_of_type(db_session, workspace_id, JobType.CAD_PDF_CONVERT, age_minutes=30)
    urgent = await _queued_of_type(db_session, workspace_id, JobType.CAD_WALLS, age_minutes=1)

    first = await _claim_all_types(db_session)
    second = await _claim_all_types(db_session)
    await db_session.commit()

    assert first is not None and first.id == urgent.id
    assert second is not None and second.id == heavy.id


async def test_same_rank_keeps_fifo(db_session: AsyncSession, workspace_id: uuid.UUID) -> None:
    older = await _queued_of_type(db_session, workspace_id, JobType.CAD_WALLS, age_minutes=10)
    newer = await _queued_of_type(db_session, workspace_id, JobType.CAD_WALLS, age_minutes=2)

    first = await _claim_all_types(db_session)
    second = await _claim_all_types(db_session)
    await db_session.commit()

    assert first is not None and first.id == older.id
    assert second is not None and second.id == newer.id


async def test_auto_started_convert_waits_behind_manual_ones(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Автозапуск поставлен раньше, но ручной запуск листа человек не ждёт."""
    auto = await _queued_of_type(db_session, workspace_id, JobType.CAD_PDF_CONVERT, age_minutes=30)
    auto.payload = {**auto.payload, AUTO_START_KEY: True}
    manual = await _queued_of_type(db_session, workspace_id, JobType.CAD_PDF_CONVERT, age_minutes=1)

    first = await _claim_all_types(db_session)
    second = await _claim_all_types(db_session)
    await db_session.commit()

    assert first is not None and first.id == manual.id
    assert second is not None and second.id == auto.id


async def test_urgent_job_in_backoff_is_not_taken_early(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Срочное с отсрочкой в будущем не берут раньше срока: берётся доступное тяжёлое."""
    heavy = await _queued_of_type(db_session, workspace_id, JobType.CAD_PDF_CONVERT, age_minutes=5)
    urgent = await _queued_of_type(db_session, workspace_id, JobType.CAD_WALLS, age_minutes=1)
    await db_session.execute(
        text("update jobs set available_at = now() + interval '1 hour' where id = :id"),
        {"id": urgent.id},
    )
    await db_session.commit()

    claimed = await _claim_all_types(db_session)
    await db_session.commit()

    assert claimed is not None and claimed.id == heavy.id


async def test_claim_ignores_foreign_job_types(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Исполнитель берёт только то, что умеет: чужой тип он повесил бы навсегда."""
    await _queued(db_session, workspace_id)

    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=["something_else"], lease_seconds=LEASE
    )
    assert claimed is None


# ------------------------------------------------------------------------ аренда


async def test_heartbeat_extends_the_lease(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()
    assert claimed is not None

    await _expire_lease(db_session, claimed.id)
    held = await jobs_service.heartbeat(
        db_session, job_id=claimed.id, worker_id="w-1", lease_seconds=LEASE
    )
    await db_session.commit()
    await db_session.refresh(claimed)

    assert held is True
    assert claimed.lease_expires_at is not None
    # Аренда снова в будущем: пульс её продлил.
    row = await db_session.execute(
        text("select lease_expires_at > now() as ok from jobs where id = :id"), {"id": claimed.id}
    )
    assert row.scalar_one() is True


async def test_heartbeat_from_a_stranger_changes_nothing(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Чужой пульс не продлевает аренду.

    Ответ «нет» — это сигнал исполнителю остановиться: задание уже отдали другому,
    и продолжать работу значит делать её дважды.
    """
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()
    assert claimed is not None

    held = await jobs_service.heartbeat(
        db_session, job_id=claimed.id, worker_id="w-2", lease_seconds=LEASE
    )
    assert held is False


async def test_abandoned_job_returns_to_the_queue(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Задание с истёкшей арендой возвращается в очередь с отсрочкой."""
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()
    assert claimed is not None

    # Попыток больше одной: иначе задание сразу станет отказом.
    await db_session.execute(
        text("update jobs set max_attempts = 3 where id = :id"), {"id": claimed.id}
    )
    await db_session.commit()
    await _expire_lease(db_session, claimed.id)

    released = await jobs_service.release_expired(db_session, base_seconds=15, max_seconds=900)
    await db_session.commit()
    await db_session.refresh(claimed)

    assert released == 1
    assert claimed.status is JobStatus.QUEUED
    assert claimed.worker_id is None
    assert claimed.lease_expires_at is None
    # Отсрочка выставлена в будущее: немедленный повтор не починит недоступную зависимость.
    row = await db_session.execute(
        text("select available_at > now() as ok from jobs where id = :id"), {"id": claimed.id}
    )
    assert row.scalar_one() is True


async def test_exhausted_attempts_become_a_failure(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Исчерпав попытки, брошенное задание становится отказом, а не висит «выполняется».

    По этому состоянию судят о работоспособности установки: вечное «выполняется»
    выглядит как работа, которой на самом деле нет.
    """
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()
    assert claimed is not None
    await _expire_lease(db_session, claimed.id)

    released = await jobs_service.release_expired(db_session, base_seconds=15, max_seconds=900)
    await db_session.commit()
    await db_session.refresh(claimed)

    assert released == 1
    assert claimed.status is JobStatus.FAILED
    assert claimed.error_code == ErrorCode.JOB_LEASE_LOST.value
    assert claimed.finished_at is not None


async def test_live_lease_is_left_alone(db_session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Сборщик не трогает задание с действующей арендой."""
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    await db_session.commit()
    assert claimed is not None

    released = await jobs_service.release_expired(db_session, base_seconds=15, max_seconds=900)
    assert released == 0


# ------------------------------------------------------------------------ повтор


async def test_retry_returns_the_same_job_to_the_queue(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Повтор не создаёт второе задание: ключ идемпотентности уникален."""
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    assert claimed is not None
    await jobs_service.fail(db_session, job=claimed, error_code=ErrorCode.STORAGE_UNAVAILABLE.value)
    await db_session.commit()

    retried = await jobs_service.retry(db_session, job=claimed)
    await db_session.commit()

    assert retried.id == claimed.id
    assert retried.status is JobStatus.QUEUED
    assert retried.error_code is None
    assert retried.max_attempts > retried.attempt


async def test_broken_input_is_not_retryable(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Битый архив останется битым: предлагать повтор — обещать невозможное."""
    await _queued(db_session, workspace_id)
    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )
    assert claimed is not None
    await jobs_service.fail(db_session, job=claimed, error_code=ErrorCode.ARCHIVE_UNSAFE_PATH.value)
    await db_session.commit()

    assert jobs_service.is_retryable(claimed) is False
    with pytest.raises(DomainError) as error:
        await jobs_service.retry(db_session, job=claimed)
    assert error.value.code is ErrorCode.JOB_NOT_RETRYABLE


# ------------------------------------------------------------------- исполнители


async def test_worker_health_tells_absent_from_dead(db_session: AsyncSession) -> None:
    """«Не запускали» и «умер» — разные состояния установки."""
    empty = await workers_service.health(db_session, stale_after_seconds=180)
    assert empty.is_present is False
    assert empty.is_healthy is False

    await workers_service.register(
        db_session, worker_id="w-1", host="host", pid=1, version="v1", job_types=TYPES
    )
    await db_session.commit()

    alive = await workers_service.health(db_session, stale_after_seconds=180)
    assert alive.is_present is True
    assert alive.is_healthy is True
    assert alive.alive == 1

    # Пульс в прошлом — исполнитель молчит.
    await db_session.execute(
        text("update workers set heartbeat_at = now() - interval '1 hour' where id = 'w-1'")
    )
    await db_session.commit()

    silent = await workers_service.health(db_session, stale_after_seconds=180)
    assert silent.is_present is True
    assert silent.is_healthy is False
    assert silent.stale == 1


async def test_stopped_worker_is_not_counted_as_dead(db_session: AsyncSession) -> None:
    """Корректно остановленный исполнитель убирает себя сам.

    Иначе плановое выключение выглядело бы в диагностике как поломка.
    """
    await workers_service.register(
        db_session, worker_id="w-1", host="host", pid=1, version="v1", job_types=TYPES
    )
    await db_session.commit()

    await workers_service.unregister(db_session, worker_id="w-1")
    await db_session.commit()

    assert (await workers_service.health(db_session, stale_after_seconds=180)).is_present is False


async def _silence(session: AsyncSession, worker_id: str) -> None:
    """Сдвигает отметку на час назад: дольше и порога молчания, и порога сборщика."""
    await session.execute(
        text("update workers set heartbeat_at = now() - interval '1 hour' where id = :id"),
        {"id": worker_id},
    )
    await session.commit()


async def test_idle_worker_stays_alive_past_the_threshold(db_session: AsyncSession) -> None:
    """Простаивающий исполнитель не становится молчащим и не попадает под сборщик.

    Регрессия боевого стенда: отметка ставилась только при захвате задания, и живой
    исполнитель без заданий через три минуты числился молчащим, а через полчаса сборщик
    удалял его запись. Теперь цикл отмечается по таймеру (`Worker.beat`); тишина дольше
    обоих порогов имитируется сдвигом отметки, без ожидания.
    """
    worker = runner.Worker(handlers={})
    await workers_service.register(
        db_session, worker_id=worker.worker_id, host="host", pid=1, version="v1", job_types=[]
    )
    await workers_service.register(
        db_session, worker_id="w-dead", host="host", pid=2, version="v1", job_types=TYPES
    )
    await db_session.commit()
    await _silence(db_session, worker.worker_id)
    await _silence(db_session, "w-dead")

    await worker.beat(db_session)
    await db_session.commit()

    health = await workers_service.health(db_session, stale_after_seconds=STALE)
    assert health.alive == 1
    assert health.stale == 1

    # Порог сборщика — как в цикле исполнителя: десять порогов молчания.
    pruned = await workers_service.prune_stale(db_session, older_than_seconds=STALE * 10)
    await db_session.commit()
    assert pruned == 1, "уходит только умерший"

    left = await workers_service.list_workers(db_session)
    assert [item.id for item in left] == [worker.worker_id]


async def test_beat_keeps_the_current_job(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Отметка по таймеру не затирает задание, которое исполнитель сейчас делает.

    Она идёт своей сессией параллельно захвату: пиши она `current_job_id`, в админке
    выполняющееся задание пропадало бы у исполнителя.
    """
    job = await _queued(db_session, workspace_id)
    worker = runner.Worker(handlers={})
    await workers_service.register(
        db_session, worker_id=worker.worker_id, host="host", pid=1, version="v1", job_types=TYPES
    )
    await workers_service.heartbeat(db_session, worker_id=worker.worker_id, current_job_id=job.id)
    await db_session.commit()

    await worker.beat(db_session)
    await db_session.commit()

    current = await db_session.scalar(
        text("select current_job_id from workers where id = :id"), {"id": worker.worker_id}
    )
    assert current == job.id


async def test_pruned_worker_registers_again_on_beat(db_session: AsyncSession) -> None:
    """Запись убрал сборщик — живой исполнитель возвращается следующей отметкой.

    Так бывает, если процесс долго не мог достучаться до базы. Без повторной регистрации
    работающий исполнитель оставался бы невидимым для готовности до перезапуска.
    """
    worker = runner.Worker(handlers={})
    await workers_service.register(
        db_session, worker_id=worker.worker_id, host="host", pid=1, version="v1", job_types=[]
    )
    await db_session.commit()
    await _silence(db_session, worker.worker_id)
    assert await workers_service.prune_stale(db_session, older_than_seconds=STALE * 10) == 1
    await db_session.commit()
    assert (await workers_service.health(db_session, stale_after_seconds=STALE)).is_present is False

    await worker.beat(db_session)
    await db_session.commit()

    health = await workers_service.health(db_session, stale_after_seconds=STALE)
    assert health.alive == 1


async def test_claim_takes_jobs_of_every_scope(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Очередь одна на установку: воркер намеренно слеп к арендаторам.

    Область видимости — это граница чтения через API, а не признак исполнимости.
    Если бы захват фильтровал по пространству, общесистемное задание никто бы не взял.
    """
    project = await projects_service.create_project(
        db_session, workspace_id=workspace_id, name="Проект для областей"
    )
    system = await jobs_service.enqueue_system(db_session, job_type=JobType.LEGACY_IMPORT)
    workspace_job = await jobs_service.enqueue(
        db_session, job_type=JobType.LEGACY_IMPORT, workspace_id=workspace_id
    )
    project_job = await jobs_service.enqueue(
        db_session,
        job_type=JobType.LEGACY_IMPORT,
        workspace_id=workspace_id,
        project_id=project.id,
    )
    await db_session.commit()

    claimed = set()
    for _ in range(3):
        job = await jobs_service.claim(
            db_session, worker_id="w-scope", job_types=TYPES, lease_seconds=LEASE
        )
        assert job is not None
        claimed.add(job.id)
        await db_session.commit()

    assert claimed == {system.id, workspace_job.id, project_job.id}


async def test_claim_keeps_the_workspace_of_the_job(
    db_session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Захват меняет состояние и владельца, но не границу арендатора."""
    job = await _queued(db_session, workspace_id)

    claimed = await jobs_service.claim(
        db_session, worker_id="w-1", job_types=TYPES, lease_seconds=LEASE
    )

    assert claimed is not None
    assert claimed.workspace_id == job.workspace_id
