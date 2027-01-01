'use client';

import type { CadProjectFloorsRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button, ButtonLink, Skeleton } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { sheetKey, sheetTitle } from '@/lib/overview/floor-groups';
import type { NextStep } from '@/lib/overview/next-step';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { progressSegments, progressTitle } from '@/lib/project-progress';

import { SheetStatesBar } from '../SheetStatesBar';
import { SheetsDialog } from './SheetsDialog';

interface IOverviewProgressProps {
  readonly projectId: string;
  /** `null` - листов расчёта нет или они закрыты флагом. */
  readonly counts: CadProjectFloorsRead | null;
  readonly step: NextStep;
  /** Открыта обработка со своими кнопками: главной кнопки у страницы тогда нет. */
  readonly quiet: boolean;
  readonly guide?: boolean;
  readonly onUpload?: (() => void) | undefined;
  readonly onCompute: (documentId: string) => void;
}

const MAIN =
  'min-h-[48px] flex-none px-[var(--s-6)] text-md max-md:w-full max-md:justify-center md:min-w-[240px] md:justify-center';

const TITLES: Partial<Readonly<Record<NextStep['kind'], string>>> = {
  upload: 'Файлов пока нет',
  open: 'Листы готовы к просмотру',
  blocked: 'Листов пока нет',
};

/** Сколько листов принято, полоса состояний и одно главное действие. */
export const OverviewProgress: FC<IOverviewProgressProps> = ({
  projectId,
  counts,
  step,
  quiet,
  guide = false,
  onUpload,
  onCompute,
}) => {
  const { open, pending, error } = useOpenSheet(projectId, guide);
  const [errors, setErrors] = useState(false);
  const variant = quiet ? 'default' : 'primary';

  if (step.kind === 'wait') return <OverviewProgressSkeleton />;

  return (
    <section aria-label="Проверка листов" className="flex flex-col gap-[var(--s-6)]">
      <h2 className="m-0 text-[24px] leading-tight font-semibold md:text-[32px]">
        {counts ? progressTitle(counts) : TITLES[step.kind]}
      </h2>
      {counts && (
        <SheetStatesBar
          segments={progressSegments(counts)}
          className="h-[8px] rounded-[3px]"
          live
        />
      )}
      {/* Высота строки постоянна: кнопка меняется, а блоки под ней стоят. */}
      <div className="flex min-h-[48px] flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-3)]">
        {step.kind === 'review' && (
          <>
            <Button
              variant={variant}
              disabled={pending !== null}
              onClick={() => open(step.sheet)}
              className={MAIN}
            >
              {pending === sheetKey(step.sheet)
                ? 'Открываем…'
                : onUpload
                  ? 'Проверить следующий лист'
                  : 'Открыть следующий лист'}
              <IconChevronRight width={16} height={16} />
            </Button>
            <span className="min-w-0 text-md text-muted [overflow-wrap:anywhere] max-md:w-full max-md:text-center md:max-w-[240px] md:flex-1">
              {sheetTitle(step.sheet)}
            </span>
          </>
        )}
        {step.kind === 'errors' && (
          <Button variant={variant} onClick={() => setErrors(true)} className={MAIN}>
            Посмотреть ошибки
          </Button>
        )}
        {step.kind === 'compute' && !onUpload && (
          <span>Запустить расчёт может участник с правом загрузки.</span>
        )}
        {step.kind === 'compute' && onUpload && (
          <Button variant={variant} onClick={() => onCompute(step.documentId)} className={MAIN}>
            Посчитать листы
          </Button>
        )}
        {step.kind === 'running' && (
          <span className="text-md text-muted">Листы считаются, проверять пока нечего</span>
        )}
        {step.kind === 'volumes' && (
          <ButtonLink href={`/projects/${projectId}/vor`} variant={variant} className={MAIN}>
            Открыть объёмы
          </ButtonLink>
        )}
        {step.kind === 'open' && (
          <ButtonLink
            href={step.href}
            variant={variant}
            className={MAIN}
            transitionTypes={['nav-forward']}
          >
            Открыть листы
          </ButtonLink>
        )}
        {step.kind === 'upload' && !onUpload && (
          <span>Файлы могут добавить участники с правом загрузки.</span>
        )}
        {step.kind === 'upload' && onUpload && (
          <Button variant={variant} onClick={onUpload} className={MAIN}>
            Загрузить файлы
          </Button>
        )}
        {step.kind === 'blocked' && <span className="text-md text-muted">{step.reason}</span>}
      </div>
      {error && <p role="alert">{error}</p>}
      <SheetsDialog
        projectId={projectId}
        title="Листы с ошибкой"
        sheets={errors && step.kind === 'errors' ? step.sheets : null}
        onClose={() => setErrors(false)}
      />
    </section>
  );
};

/** Место блока до ответа: та же высота, чтобы объёмы и документы не прыгали. */
export const OverviewProgressSkeleton: FC = () => (
  <section
    role="status"
    aria-label="Загружается ход проверки листов"
    className="flex flex-col gap-[var(--s-6)]"
  >
    <Skeleton className="h-[30px] w-[280px] max-w-full md:h-[40px] md:w-[380px]" />
    <Skeleton className="h-[8px] w-full" />
    <Skeleton className="h-[48px] w-[260px] max-md:w-full" />
    <Skeleton className="h-[20px] w-[140px] self-center md:hidden" />
  </section>
);
