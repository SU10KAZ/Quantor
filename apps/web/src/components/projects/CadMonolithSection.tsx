'use client';

import type { CadMonolithSheetRead } from '@quantor/api-client';
import { useEffect, useMemo, useRef, useState, type FC } from 'react';

import { SheetStatusBadge } from '@/components/cad/SheetStatusBadge';
import { Button, Skeleton } from '@/components/ui';
import {
  CANVAS_HEIGHT,
  CANVAS_WIDTH,
  classifyMaskLayer,
  drawMasksToCanvas,
  MASK_LAYERS,
  type MaskLayerKey,
} from '@/lib/cad/monolith-mask-canvas';
import { useCadMonolithSheetMasks, useUpdateCadMonolithSheet } from '@/lib/cad/monolith-queries';
import { mergedSheetState } from '@/lib/cad/sheet-state';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { useHasPermission } from '@/lib/session';
import { sheetStatusOf } from '@/lib/sheet-status';

export interface ICadMonolithMaskPreviewProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly sheet: CadMonolithSheetRead;
  readonly onClose: () => void;
}

/** Предпросмотр контуров листа в списке документа. Принимают лист только в рабочей области. */
export const CadMonolithMaskPreview: FC<ICadMonolithMaskPreviewProps> = ({
  projectId,
  revisionId,
  sheet,
  onClose,
}) => {
  const masksQuery = useCadMonolithSheetMasks(projectId, revisionId, sheet.page_index, true);
  const canEdit = useHasPermission('document.upload');
  const updateMutation = useUpdateCadMonolithSheet(projectId, revisionId);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [visibleLayers, setVisibleLayers] = useState<Readonly<Record<MaskLayerKey, boolean>>>({
    slab: true,
    slab_hole: true,
    shaft_review: true,
    wall: true,
    column: true,
    stair_review: true,
    other: true,
  });

  const layerCounts = useMemo(() => {
    const counts: Record<MaskLayerKey, number> = {
      slab: 0,
      slab_hole: 0,
      shaft_review: 0,
      wall: 0,
      column: 0,
      stair_review: 0,
      other: 0,
    };
    for (const el of masksQuery.data?.elements ?? []) {
      counts[classifyMaskLayer(el.element_class)] += 1;
    }
    return counts;
  }, [masksQuery.data]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !masksQuery.data) return;
    drawMasksToCanvas(canvas, masksQuery.data, visibleLayers);
  }, [masksQuery.data, visibleLayers]);

  const toggleLayer = (key: MaskLayerKey) => {
    setVisibleLayers((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const status = sheetStatusOf(mergedSheetState(null, sheet, false));

  return (
    <div
      className="mt-[var(--s-4)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/25 p-[var(--s-4)]"
      aria-label={`Предпросмотр контуров листа ${sheet.page_index}`}
    >
      <div className="mb-[var(--s-3)] flex flex-wrap items-center justify-between gap-[var(--s-3)]">
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          <p className="m-0 text-xs font-semibold text-text">
            Контуры листа {sheet.page_index}
            {sheet.title ? ` — ${sheet.title}` : ''}
          </p>
          <SheetStatusBadge status={status} />
          {masksQuery.data && masksQuery.data.rotation !== 0 && (
            <span className="text-micro text-muted">Поворот {masksQuery.data.rotation}°</span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          {canEdit && sheet.mask_status === 'approved' && (
            <Button
              type="button"
              variant="default"
              compact
              disabled={updateMutation.isPending}
              onClick={() =>
                updateMutation.mutate({
                  pageIndex: sheet.page_index,
                  body: { mask_status: 'needs_review', expected_updated_at: sheet.updated_at },
                })
              }
            >
              Вернуть на проверку
            </Button>
          )}
          <Button type="button" variant="ghost" compact onClick={onClose}>
            Закрыть
          </Button>
        </div>
      </div>

      {sheet.qa_notes.length > 0 && (
        <p className="mb-[var(--s-3)] text-xs text-warning">
          Замечания проверки: {sheet.qa_notes.join('; ')}
        </p>
      )}

      {updateMutation.isError && (
        <p role="alert" className="mb-[var(--s-3)] text-xs text-danger">
          Не удалось обновить статус листа:{' '}
          {errorMessage(extractCode(updateMutation.error), extractMessage(updateMutation.error))}
        </p>
      )}

      {masksQuery.isPending && <Skeleton className="h-[240px] w-full" />}

      {masksQuery.isError && (
        <p role="alert" className="text-xs text-danger">
          Не удалось загрузить контуры листа:{' '}
          {errorMessage(extractCode(masksQuery.error), extractMessage(masksQuery.error))}
        </p>
      )}

      {masksQuery.data && (
        <>
          <div className="mb-[var(--s-3)] flex flex-wrap items-center gap-[var(--s-3)]">
            {MASK_LAYERS.filter(({ key }) =>
              key === 'other' || key === 'shaft_review' || key === 'stair_review'
                ? layerCounts[key] > 0
                : true,
            ).map((layer) => (
              <label
                key={layer.key}
                className="inline-flex cursor-pointer items-center gap-[var(--s-2)] text-xs text-text select-none"
              >
                <input
                  type="checkbox"
                  checked={visibleLayers[layer.key]}
                  onChange={() => toggleLayer(layer.key)}
                  className="accent-accent"
                />
                <span
                  aria-hidden="true"
                  className="inline-block h-[10px] w-[10px] rounded-[2px]"
                  style={{ backgroundColor: layer.swatch }}
                />
                <span>
                  {layer.label} ({layerCounts[layer.key]})
                </span>
              </label>
            ))}
          </div>

          <canvas
            ref={canvasRef}
            width={CANVAS_WIDTH}
            height={CANVAS_HEIGHT}
            aria-label={`Холст контуров листа ${sheet.page_index}`}
            className="block h-auto w-full max-w-full rounded-[var(--radius-sm)] border border-border bg-white"
          />
        </>
      )}
    </div>
  );
};
