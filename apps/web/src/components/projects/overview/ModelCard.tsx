'use client';

import type { CadMaskSourceRead } from '@quantor/api-client';
import { reviewFocus, reviewSheets } from '@/lib/cad/ifc-review-queue';
import Link from 'next/link';
import type { FC } from 'react';

import { Button, ButtonLink, Skeleton, StatusBadge } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { MODEL_EMPTY_HEADING, modelHeading, volumesCount } from '@/lib/overview/first-run-model';
import type { IProjectModel } from '@/lib/overview/first-run-model-queries';

interface IModelCardProps {
  readonly projectId: string;
  readonly model: IProjectModel;
  readonly canUpload: boolean;
  /** Открыта обработка со своей кнопкой запуска: второй главной не нужно. */
  readonly quiet: boolean;
  /** Файлов в проекте нет: только подсказка, загрузка рядом. */
  readonly empty?: boolean;
  readonly sources?: readonly CadMaskSourceRead[] | undefined;
  readonly onUpload?: (() => void) | undefined;
}

const MAIN =
  'min-h-[48px] flex-none px-[var(--s-6)] text-md max-md:w-full max-md:justify-center md:min-w-[200px] md:justify-center';
const LINK =
  'inline-flex min-h-[44px] items-center text-sm text-muted underline-offset-4 hover:text-accent hover:underline';

/** Модель по КР: одно главное действие, честный счёт томов и выход в ручной выбор. */
export const ModelCard: FC<IModelCardProps> = ({
  projectId,
  model,
  canUpload,
  quiet,
  empty = false,
  sources,
  onUpload,
}) => {
  const { view } = model;
  const variant = quiet ? 'default' : 'primary';
  const base = `/projects/${projectId}/building3d`;

  if (!empty && view === null) {
    if (model.pending) return <Skeleton className="h-[132px] w-full rounded-[var(--radius-lg)]" />;
    return (
      <section
        aria-label="Модель по КР"
        className="flex flex-wrap items-center justify-between gap-[var(--s-4)] rounded-[var(--radius-lg)] border border-border bg-surface p-[var(--s-5)]"
      >
        <p role="alert" className="m-0 text-md text-muted">
          Не удалось узнать состояние томов КР
        </p>
        <Button loading={model.refreshing} onClick={model.refresh} className="max-lg:min-h-[44px]">
          Обновить состояние
        </Button>
      </section>
    );
  }

  const shown = empty ? null : view;
  const heading = shown ? modelHeading(shown, canUpload) : MODEL_EMPTY_HEADING;
  const fresh = shown?.fresh ?? [];
  const canStart = canUpload && fresh.length > 0;
  const noKr = shown !== null && shown.files > 0 && shown.total === 0;
  const focus = !empty && sources?.length ? reviewFocus(reviewSheets(sources)) : null;
  const canPick = canUpload && shown !== null && shown.files > 0;

  return (
    <section
      aria-label="Модель по КР"
      className="flex min-w-0 flex-col gap-[var(--s-4)] rounded-[var(--radius-lg)] border border-border bg-surface p-[var(--s-5)] md:p-[var(--s-6)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-5)]">
        <div className="min-w-0 md:flex-1 md:basis-[260px]">
          <h2 className="m-0 font-semibold">{heading.title}</h2>
          <p className="m-0 mt-[var(--s-2)] text-md text-muted">{heading.note}</p>
        </div>
        <div className="flex flex-wrap items-center gap-[var(--s-4)] max-md:w-full">
          {canStart && (
            <Button
              variant={variant}
              loading={model.starting}
              loadingLabel="Запускаем…"
              onClick={model.start}
              className={MAIN}
            >
              Запустить работу
            </Button>
          )}
          {shown?.hasModel && (
            <ButtonLink href={base} variant={canStart ? 'default' : variant} className={MAIN}>
              Открыть модель
              <IconChevronRight width={16} height={16} />
            </ButtonLink>
          )}
          {noKr && onUpload && (
            <Button variant="default" onClick={onUpload} className={MAIN}>
              Добавить тома КР
            </Button>
          )}
        </div>
      </div>

      {shown !== null && shown.total > 0 && (
        <div role="status" className="flex flex-wrap gap-[var(--s-3)]">
          <StatusBadge tone={shown.ready > 0 ? 'success' : 'neutral'}>
            Готово: {shown.ready} из {shown.total}
          </StatusBadge>
          {shown.running > 0 && (
            <StatusBadge tone="accent" busy>
              Идёт: {shown.running}
            </StatusBadge>
          )}
          {shown.failed > 0 && <StatusBadge tone="danger">Ошибка: {shown.failed}</StatusBadge>}
          {fresh.length > 0 && <StatusBadge>Новые: {fresh.length}</StatusBadge>}
          {shown.rest > 0 && <StatusBadge>Без общей модели: {shown.rest}</StatusBadge>}
        </div>
      )}

      {model.problem !== null && !empty && (
        <p role="alert" className="m-0 text-md text-danger [overflow-wrap:anywhere]">
          {model.problem}
        </p>
      )}
      {shown !== null && model.failed && (
        <div className="flex flex-wrap items-center gap-[var(--s-4)]">
          <p role="alert" className="m-0 text-sm text-muted">
            Связь прервалась, состояние могло измениться
          </p>
          <Button
            loading={model.refreshing}
            onClick={model.refresh}
            className="max-lg:min-h-[44px]"
          >
            Обновить состояние
          </Button>
        </div>
      )}

      {focus && focus.rows.length > 0 && (
        <Link href={base + '?source=masks&list=1&filter=focus'} prefetch={false} className={LINK}>
          В первую очередь · {focus.rows.length}
          {focus.groups.size > 0 && ' · Группы и отдельные листы'}
          <IconChevronRight width={16} height={16} />
        </Link>
      )}
      {canStart && (
        <details className="text-sm text-muted">
          <summary className="cursor-pointer py-[var(--s-3)] max-lg:py-[13px]">
            Что запустим: {volumesCount(fresh.length)}
          </summary>
          <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0 pt-[var(--s-2)]">
            {fresh.map((volume) => (
              <li key={volume.revision_id} className="[overflow-wrap:anywhere]">
                {volume.filename}
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="flex flex-wrap gap-x-[var(--s-6)] border-t border-border pt-[var(--s-2)]">
        {canPick && (
          <Link href={`${base}?source=monolith`} prefetch={false} className={LINK}>
            Выбрать тома вручную
          </Link>
        )}
        <Link href={`/projects/${projectId}/agents`} prefetch={false} className={LINK}>
          Агенты и настройки
        </Link>
      </div>
    </section>
  );
};
