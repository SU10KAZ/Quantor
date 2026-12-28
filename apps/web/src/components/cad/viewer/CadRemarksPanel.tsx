'use client';

import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, type FC } from 'react';

import { Button, InspectorSection, cx } from '@/components/ui';
import { CAD_EDIT_PERMISSION } from '@/components/workspace/cad/useCadEditMode';
import { cadErrorText } from '@/lib/cad/errors';
import {
  cameraForBbox,
  remarksCounter,
  type BboxPt,
  type IPageSizePt,
  type IRemarkBinding,
} from '@/lib/cad/remarks';
import { cadProjectRemarksKey } from '@/lib/cad/remark-cache';
import { CAD_REMARK_PERMISSION, useCadProjectRemarks } from '@/lib/cad/remark-thread-queries';
import { useHasPermission } from '@/lib/session';
import type { CameraState, Viewport } from '@/lib/viewer/camera';

import { CadRemarkEditor } from './CadRemarkEditor';
import { CadRemarkItem } from './CadRemarkItem';
import { CadRemarksIo } from './CadRemarksIo';
import type { ICadRemarks, IRemarkDraft } from './useCadRemarks';

interface ICadRemarksPanelProps {
  binding: IRemarkBinding;
  store: ICadRemarks;
  page: IPageSizePt | null;
  /** Режим «Отметить участок» включён. */
  marking: boolean;
  onMarkingChange: (value: boolean) => void;
  /** Почему отметка недоступна; `null` - доступна. */
  markDisabledReason: string | null;
  /** Участок, нарисованный и ещё не сохранённый. */
  draft: BboxPt | null;
  onDraftSave: (draft: IRemarkDraft) => void;
  onDraftCancel: () => void;
  activeId: string | null;
  onActivate: (id: string | null) => void;
  /** Состояние камеры по прямоугольнику; `null` - «К участку» недоступно (листа или области нет). */
  onFocusCamera: ((state: CameraState) => void) | null;
  viewport: () => Viewport;
  /** Рамки замечаний рисуются на листе. */
  marksVisible?: boolean;
  onMarksVisibleChange?: (visible: boolean) => void;
}

/** Раздел «Замечания» панели вида: отметка участка, список, обмен JSON. */
export const CadRemarksPanel: FC<ICadRemarksPanelProps> = ({
  binding,
  store,
  page,
  marking,
  onMarkingChange,
  markDisabledReason,
  draft,
  onDraftSave,
  onDraftCancel,
  activeId,
  onActivate,
  onFocusCamera,
  viewport,
  marksVisible = true,
  onMarksVisibleChange,
}) => {
  const { remarks } = store;
  // Права разные: замечания пишут по `cad.remark`, импорт файла - по праву загрузки документов.
  const canRemark = useHasPermission(CAD_REMARK_PERMISSION);
  const canImport = useHasPermission(CAD_EDIT_PERMISSION);
  // Нити замечаний - из общего списка проекта: один запрос на панель, а не на замечание.
  const project = useCadProjectRemarks(binding.projectId);
  // Лист пересчитан, пока панель открыта: замечания перенесены на новое задание, а список помнит
  // прежнее - без перечитывания переписка пропала бы.
  const client = useQueryClient();
  const place = `${binding.revisionId}:${binding.pageIndex}:${binding.view}`;
  const run = `${binding.jobId}:${binding.attempt}`;
  const seen = useRef({ place, run });
  useEffect(() => {
    const before = seen.current;
    seen.current = { place, run };
    // Другой лист или вид - не пересчёт: список проекта у них общий.
    if (before.place !== place || before.run === run) return;
    void client.invalidateQueries({ queryKey: cadProjectRemarksKey(binding.projectId) });
  }, [place, run, client, binding.projectId]);
  // Только строка показанного прогона: действие по нити не должно менять замечание другого.
  const threads = new Map(
    (project.data?.items ?? [])
      .filter(
        (item) =>
          item.revision_id === binding.revisionId &&
          item.job_id === binding.jobId &&
          item.attempt === binding.attempt &&
          item.page_index === binding.pageIndex &&
          item.view === binding.view,
      )
      .map((item) => [item.remark_key, item]),
  );

  return (
    <InspectorSection
      title="Замечания"
      aside={
        <span className="tabular text-xs font-normal tracking-normal text-muted normal-case">
          {store.loading ? '…' : remarksCounter(remarks)}
        </span>
      }
    >
      <div className="flex min-w-0 flex-col gap-[var(--s-5)]" data-testid="cad-remarks">
        <p className="rounded-[var(--radius-sm)] border border-warning-soft bg-warning-soft px-[var(--s-4)] py-[var(--s-3)] text-xs">
          Замечания хранятся на сервере и видны всем, у кого есть доступ к этой версии файла; для
          передачи вне портала — экспорт JSON. Это не инженерная приёмка.
        </p>
        {store.loadError && (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-[var(--s-3)] text-xs text-danger"
          >
            <span>Не удалось загрузить замечания. {store.loadError}</span>
            <Button compact onClick={store.reload} className="max-md:h-[44px]">
              Повторить
            </Button>
          </div>
        )}
        {store.error && (
          <p role="alert" className="text-xs text-danger">
            {store.error}
          </p>
        )}

        {(canRemark || onMarksVisibleChange) && (
          <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
            {canRemark && (
              <>
                <Button
                  variant={marking ? 'primary' : 'default'}
                  aria-pressed={marking}
                  disabled={markDisabledReason !== null}
                  onClick={() => onMarkingChange(!marking)}
                  className="self-start max-md:w-full"
                >
                  {marking ? 'Отмечаю: протяните прямоугольник' : 'Отметить участок'}
                </Button>
                {markDisabledReason && (
                  <p className="text-xs text-muted" role="note">
                    {markDisabledReason}
                  </p>
                )}
              </>
            )}
            {onMarksVisibleChange && (
              <label className="flex min-h-[32px] items-center gap-[var(--s-3)] text-xs max-md:min-h-[44px]">
                <input
                  type="checkbox"
                  checked={marksVisible}
                  onChange={(event) => onMarksVisibleChange(event.target.checked)}
                  className="size-4 shrink-0"
                />
                Рамки замечаний на листе
              </label>
            )}
          </div>
        )}

        {project.isError && (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-[var(--s-3)] text-xs text-danger"
          >
            <span>Не удалось загрузить переписку. {cadErrorText(project.error)}</span>
            <Button compact onClick={() => void project.refetch()} className="max-md:h-[44px]">
              Повторить
            </Button>
          </div>
        )}

        {draft && (
          <CadRemarkEditor
            number={remarks.length + 1}
            saving={store.saving}
            onSave={onDraftSave}
            onCancel={onDraftCancel}
          />
        )}

        {store.loading ? (
          <p role="status" className="text-xs text-muted">
            Загрузка замечаний…
          </p>
        ) : remarks.length === 0 ? (
          <p className="text-xs text-muted">Замечаний к этому виду нет.</p>
        ) : (
          <ul
            aria-label="Замечания к виду"
            className={cx(
              'scroll-area flex max-h-[320px] flex-col overflow-auto overscroll-contain rounded-[var(--radius-md)] border border-border',
            )}
          >
            {remarks.map((remark, index) => (
              <CadRemarkItem
                key={remark.id}
                number={index + 1}
                remark={remark}
                projectId={binding.projectId}
                thread={threads.get(remark.id) ?? null}
                active={remark.id === activeId}
                canRemark={canRemark}
                onActivate={() => onActivate(remark.id === activeId ? null : remark.id)}
                onStatusChange={(status) => store.update(remark.id, { status })}
                onFocus={
                  onFocusCamera
                    ? () => {
                        onActivate(remark.id);
                        const state = cameraForBbox(remark.bbox_pt, viewport());
                        if (state) onFocusCamera(state);
                      }
                    : null
                }
                onDelete={() => {
                  if (remark.id === activeId) onActivate(null);
                  store.remove(remark.id);
                }}
              />
            ))}
          </ul>
        )}

        <CadRemarksIo
          binding={binding}
          page={page}
          remarks={remarks}
          reviewer={store.reviewer}
          onReviewerChange={store.setReviewer}
          onImport={store.importFile}
          canImport={canImport}
        />
      </div>
    </InspectorSection>
  );
};
