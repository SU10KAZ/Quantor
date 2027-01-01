'use client';

import type { CadFirstRunRead, CadProjectFloorsRead, ProjectSummary } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import Link from 'next/link';
import { useFeatures } from '@/lib/queries';
import { useState, type FC } from 'react';

import { Button, Skeleton } from '@/components/ui';
import { IconChevronRight } from '@/components/ui/icons';
import { useStartPassportExtract } from '@/lib/consistency/sheet-passport-queries';
import { errorMessage, extractCode } from '@/lib/errors';
import { firstRunAction, firstRunHeading, firstRunSteps } from '@/lib/overview/first-run';
import { modelLeads } from '@/lib/overview/first-run-model';
import type { IProjectModel } from '@/lib/overview/first-run-model-queries';
import { firstRunKey } from '@/lib/overview/queries';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { overviewReview, reviewSheets } from '@/lib/cad/ifc-review-queue';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useOverviewDocuments } from '@/lib/overview/use-overview-documents';
import {
  ifcCheckHref,
  ifcExportHref,
  isIfcEnabled,
  PROJECT_SECTION_LABELS,
} from '@/lib/project-sections';
import { useHasPermission } from '@/lib/session';

import { DocumentPipelinePanel } from '../DocumentPipelinePanel';
import { FirstRunDocument } from './FirstRunDocument';
import { FirstRunSteps } from './FirstRunSteps';
import { ModelCard } from './ModelCard';

const PAGE =
  'touch-scope mx-auto flex w-full max-w-[1168px] min-w-0 flex-1 flex-col gap-[var(--s-8)] px-[var(--s-5)] py-[var(--s-7)] md:px-[var(--s-6)] md:py-[48px]';
const LINK =
  'inline-flex min-h-[44px] cursor-pointer items-center self-start text-sm text-muted underline-offset-4 hover:text-accent hover:underline';

interface IFirstRunScreenProps {
  readonly projectId: string;
  readonly project: ProjectSummary | undefined;
  readonly run: CadFirstRunRead;
  readonly floors: CadProjectFloorsRead;
  readonly model: IProjectModel;
  readonly onUpload: () => void;
  /** Обычная сводка проекта: база для TENDER, очередь и все документы - там. */
  readonly onOverview: () => void;
}

/** Первый запуск проекта: что происходит с файлами и что нужно от человека. */
export const FirstRunScreen: FC<IFirstRunScreenProps> = ({
  projectId,
  project,
  run,
  floors,
  model,
  onUpload,
  onOverview,
}) => {
  const client = useQueryClient();
  const ifcEnabled = isIfcEnabled(useFeatures());
  const [openId, setOpenId] = useState<string | null>(null);
  const canUpload = useHasPermission('document.upload');
  const documents = useOverviewDocuments(projectId, true, floors);
  const findPlans = useStartPassportExtract(projectId);
  const sheet = useOpenSheet(projectId);

  const refresh = (): void => {
    void client.invalidateQueries({ queryKey: firstRunKey(projectId) });
  };
  const sources = useBuildingMasks(projectId, !!floors.next_review);
  const { sheet: next, guide } = overviewReview(
    floors,
    ifcEnabled ? reviewSheets(sources.data?.sources ?? []) : [],
  );
  const heading = firstRunHeading(run);
  const action = firstRunAction(run, { canReview: next !== null, canUpload });
  const selected = documents.items.find((document) => document.id === openId) ?? null;
  const modelFirst = model.pending || modelLeads(model.view, canUpload);

  return (
    <>
      <main className={`q-first ${PAGE}`}>
        <ModelCard
          projectId={projectId}
          model={model}
          canUpload={canUpload}
          quiet={selected !== null}
          sources={sources.data?.sources}
          onUpload={canUpload ? onUpload : undefined}
        />

        <header className="flex flex-wrap items-center justify-between gap-[var(--s-5)]">
          <div className="min-w-0" role="status">
            <h2 className="m-0 text-[24px] leading-tight font-semibold md:text-[32px]">
              {heading.title}
            </h2>
            <p className="m-0 mt-[var(--s-2)] text-md text-muted">{heading.note}</p>
          </div>
          {action && (
            <Button
              // Главная кнопка одна: у обработки документа или у модели своя, эта тогда обычная.
              variant={selected || modelFirst ? 'default' : 'primary'}
              disabled={findPlans.isPending || sheet.pending !== null}
              onClick={() => {
                if (action.kind === 'review' && next) sheet.open(next, guide);
                if (action.kind === 'find-plans')
                  findPlans.mutate(undefined, { onSuccess: refresh });
                if (action.kind === 'compute') setOpenId(action.documentId);
              }}
              className="min-h-[48px] flex-none px-[var(--s-6)] text-md max-md:w-full max-md:justify-center"
            >
              {action.kind === 'review' && (
                <>
                  Проверить готовые листы
                  <IconChevronRight width={16} height={16} />
                </>
              )}
              {action.kind === 'find-plans' && 'Найти планы'}
              {action.kind === 'compute' && 'Посчитать листы'}
            </Button>
          )}
          {ifcEnabled && (
            <div className="q-ifc-links">
              <Link prefetch={false} className="q-ifc-go" href={ifcCheckHref(projectId)}>
                {PROJECT_SECTION_LABELS.ifc}
              </Link>
              <Link prefetch={false} className="q-ifc-go q-ifc-get" href={ifcExportHref(projectId)}>
                Получить IFC
              </Link>
            </div>
          )}
        </header>

        {findPlans.isError && (
          <p role="alert" className="m-0 text-md text-danger">
            Не удалось начать поиск планов: {errorMessage(extractCode(findPlans.error))}
          </p>
        )}
        {!canUpload && run.plans_running === 0 && (
          <p className="m-0 text-md text-muted">
            Запустить расчёт может участник с правом загружать файлы
          </p>
        )}
        {run.plans_over_limit > 0 && (
          <p className="m-0 text-md text-muted">
            Листов много: сами считаются не все. Остальные запустите в строке документа
          </p>
        )}

        <FirstRunSteps steps={firstRunSteps(run)} />

        <section
          aria-label="Документы"
          className="overflow-hidden rounded-[var(--radius-lg)] border border-border bg-surface"
        >
          <ul className="m-0 list-none p-0">
            {run.documents.map((item) => {
              const open = item.document_id === openId;
              return (
                <FirstRunDocument
                  key={item.document_id}
                  projectId={projectId}
                  document={item}
                  canUpload={canUpload}
                  open={open}
                  onToggle={() => setOpenId(open ? null : item.document_id)}
                >
                  {open && !selected && <Skeleton className="h-[120px] w-full" />}
                  {open && selected && (
                    <DocumentPipelinePanel
                      projectId={projectId}
                      document={selected}
                      revisions={documents.revisions.get(selected.id)?.items ?? null}
                      cadEnabled
                      importJob={project?.last_job ?? null}
                      onToggleCalc={documents.onToggleCalc}
                      toggling={documents.togglingId === selected.id}
                    />
                  )}
                </FirstRunDocument>
              );
            })}
          </ul>
          {canUpload && (
            <div className="border-t border-border p-[var(--s-5)]">
              <Button
                onClick={onUpload}
                className="min-h-[48px] max-md:w-full max-md:justify-center"
              >
                Добавить файлы или папку
              </Button>
            </div>
          )}
        </section>

        <button type="button" onClick={onOverview} className={LINK}>
          Обычный обзор проекта
        </button>
      </main>
    </>
  );
};
