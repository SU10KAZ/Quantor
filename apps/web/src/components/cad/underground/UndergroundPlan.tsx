'use client';

import { useEffect, useMemo, useRef, useState, type FC, type ReactNode } from 'react';

import { Button, cx } from '@/components/ui';
import { IconHand, IconZoomIn, IconZoomOut } from '@/components/ui/icons';
import { DrawingViewport } from '@/components/viewer/DrawingViewport';
import { useDocumentBackend } from '@/components/viewer/useDocumentBackend';
import { usePageGeometry } from '@/components/viewer/usePageGeometry';
import { SCALE_CALIBRATE_PERMISSION, takeoffAccess } from '@/components/workspace/takeoff-access';
import { useSheetCalibrationId } from '@/lib/cad/underground-queries';
import { errorMessage } from '@/lib/errors';
import { useContentUrl, useFeatures, useSheets } from '@/lib/queries';
import { useHasPermission } from '@/lib/session';
import { useTheme } from '@/lib/theme';
import { Camera, type Viewport } from '@/lib/viewer/camera';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';

import type { IPlanRequest, Point, SheetRef } from './types';
import { boundsOf, planPainter, readPlanColors, type IPlanLabel } from './underground-shapes';
import { UndergroundPlanLabels } from './UndergroundPlanLabels';
import { ScaleLink } from './UndergroundSheet';
import { usePlanTools } from './usePlanTools';

interface IPlanProps {
  readonly projectId: string;
  readonly sheet: SheetRef | null;
  /** Участки, черновик и стыки этого листа. */
  readonly shapes: readonly OverlayMeasurement[];
  /** Места, где по проекту ничего нет: есть и в `shapes`, там их выбирают. */
  readonly dashed: readonly OverlayMeasurement[];
  readonly labels: readonly IPlanLabel[];
  readonly activeId: string | null;
  /** Подвести план к фигуре: выбрали в списке. Новый объект - новая просьба. */
  readonly focus: { readonly id: string } | null;
  readonly request: IPlanRequest | null;
  readonly editing: boolean;
  readonly compact: boolean;
  readonly onSelect: (id: string | null) => void;
  readonly onVertices: (points: Point[]) => void;
  readonly onCancel: () => void;
  /** Выбор листа и возврат к списку. */
  readonly head: ReactNode;
}

const NO_REGIONS: readonly never[] = [];
const NO_TYPES: ReadonlySet<string> = new Set();
const NO_SHAPES: readonly OverlayMeasurement[] = [];
const noRegion = () => undefined;
/** Ближе подводить незачем: пропадает место вокруг участка. */
const FOCUS_SCALE = 3;

const MIN_POINTS: Readonly<Record<IPlanRequest['mode'], number>> = {
  polygon: 3,
  polyline: 2,
  line: 2,
  count: 1,
};

const LEGEND: readonly (readonly [string, string])[] = [
  ['bg-[var(--cad-zone-mop)]', 'принято'],
  ['bg-[var(--cad-zone-wet)]', 'не проверено'],
  ['bg-[var(--cad-construction-check)]', 'не определено'],
  ['bg-[var(--cad-zone-other)]', 'не считаем'],
];

/** Лист с участками: просмотр, выбор и обводка инструментами рабочей области. */
export const UndergroundPlan: FC<IPlanProps> = ({
  projectId,
  sheet,
  shapes,
  dashed,
  labels,
  activeId,
  focus,
  request,
  editing,
  compact,
  onSelect,
  onVertices,
  onCancel,
  head,
}) => {
  const content = useContentUrl(sheet?.revision_id ?? null);
  const { backend, errorCode } = useDocumentBackend(content.data?.url ?? null);
  const pageIndex = sheet?.page_index ?? null;
  const geometry = usePageGeometry(backend, pageIndex);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [panning, setPanning] = useState(false);
  const area = useRef<HTMLDivElement>(null);

  const [camera] = useState(() => new Camera());
  useEffect(() => () => camera.dispose(), [camera]);
  const viewportSize = (): Viewport => ({
    width: area.current?.clientWidth ?? 1200,
    height: area.current?.clientHeight ?? 800,
  });

  const page = useMemo(
    () =>
      geometry !== null && pageIndex !== null
        ? { pageIndex, width: geometry.width, height: geometry.height }
        : null,
    [geometry, pageIndex],
  );
  const { tools, placed } = usePlanTools({
    camera,
    page,
    sheet,
    request,
    activeId,
    editing,
    onSelect,
    onVertices,
    onCancel,
  });

  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readPlanColors();
  }, [theme]);
  const drawing = request !== null;
  const overlay = useMemo(
    () =>
      drawing || dashed.length > 0
        ? planPainter({
            backdrop: drawing ? shapes : NO_SHAPES,
            dashed,
            activeId: drawing ? null : activeId,
            colors,
          })
        : null,
    [drawing, shapes, dashed, activeId, colors],
  );

  // Подвести к выбранному в списке, когда лист уже открыт: вписывание листа к этому времени сделано.
  const focused = useRef<object | null>(null);
  useEffect(() => {
    if (focus === null || focused.current === focus || page === null) return;
    const shape = shapes.find((item) => item.id === focus.id);
    const box = shape ? boundsOf(shape.points) : null;
    const host = area.current;
    if (box === null || !host || host.clientWidth === 0) return;
    focused.current = focus;
    const width = (box.maxX - box.minX) * page.width;
    const height = (box.maxY - box.minY) * page.height;
    const margin = Math.max(width, height, 60) * 0.35;
    camera.fitRect(
      {
        x: box.minX * page.width - margin,
        y: box.minY * page.height - margin,
        width: width + margin * 2,
        height: height + margin * 2,
      },
      { width: host.clientWidth, height: host.clientHeight },
      FOCUS_SCALE,
    );
  }, [focus, page, shapes, camera]);

  const takeoff = takeoffAccess(useFeatures()).enabled;
  const canCalibrate = useHasPermission(SCALE_CALIBRATE_PERMISSION);
  const sheets = useSheets(sheet?.revision_id ?? null);
  const sheetId = sheets.data?.items.find((item) => item.page_index === pageIndex)?.id ?? null;
  const calibration = useSheetCalibrationId(sheetId, takeoff);

  const code = errorCode ?? renderError;
  const minimum = request === null ? 0 : MIN_POINTS[request.mode];
  const manual = request?.mode === 'polygon' || request?.mode === 'polyline';

  return (
    <section aria-label="Лист" className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex flex-none flex-wrap items-end gap-[var(--s-3)] border-b border-border-strong bg-surface px-[var(--s-4)] py-[var(--s-3)]">
        {head}
      </div>
      {sheet !== null && calibration === null && (
        <div
          role="status"
          className="flex flex-none flex-wrap items-center gap-x-[var(--s-4)] border-b border-border bg-warning-soft px-[var(--s-4)] py-[var(--s-2)] text-xs text-warning"
        >
          <span>Задайте масштаб листа: без него площадь не посчитать.</span>
          {canCalibrate && <ScaleLink projectId={projectId} sheet={sheet} />}
        </div>
      )}
      {request !== null && (
        <div className="flex flex-none flex-wrap items-center gap-[var(--s-3)] border-b border-border bg-accent-soft px-[var(--s-4)] py-[var(--s-2)] text-xs text-text">
          <span className="min-w-0 flex-1 basis-[240px]">{request.hint}</span>
          {manual && (
            <>
              <Button
                compact
                variant="primary"
                disabled={placed < minimum}
                onClick={() => tools.send({ type: 'finish' })}
              >
                Готово
              </Button>
              <Button
                compact
                disabled={placed === 0}
                onClick={() => tools.send({ type: 'backspace' })}
              >
                Убрать точку
              </Button>
            </>
          )}
          <Button compact variant="ghost" onClick={onCancel}>
            Отмена
          </Button>
        </div>
      )}
      <div
        ref={area}
        // На телефоне лист во весь экран: высота от видимой области, без адресной строки браузера.
        className="relative min-h-[320px] min-w-0 flex-1 overflow-hidden bg-canvas-well"
      >
        <DrawingViewport
          backend={backend}
          documentKey={sheet?.revision_id ?? null}
          sheet={page}
          regions={NO_REGIONS}
          hiddenTypes={NO_TYPES}
          overlayVisible={false}
          selectedId={null}
          onSelect={noRegion}
          camera={camera}
          tool={panning && !compact ? 'pan' : 'pointer'}
          measurements={drawing ? NO_SHAPES : shapes}
          measurementColors={colors}
          tools={tools}
          extraPainter={overlay}
          compact={compact}
          onError={setRenderError}
          onRendered={() => setRenderError(null)}
        />
        {page !== null && labels.length > 0 && (
          <UndergroundPlanLabels camera={camera} page={page} labels={labels} />
        )}
        {page === null && (
          <p
            role="status"
            className="absolute inset-0 grid place-items-center px-[var(--s-5)] text-center text-sm text-text"
          >
            {sheet === null
              ? 'Выберите документ и лист.'
              : code !== null || content.isError
                ? 'Лист не открылся.'
                : 'Открываем лист…'}
          </p>
        )}
        {code !== null && page !== null && (
          <p
            role="alert"
            className="absolute top-[var(--s-3)] left-[var(--s-3)] rounded-[var(--radius-sm)] bg-surface px-[var(--s-3)] py-[var(--s-2)] text-xs text-danger"
          >
            {errorMessage(code, 'Лист не нарисовался.')}
          </p>
        )}
      </div>
      <div className="flex flex-none flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)] border-t border-border-strong bg-surface px-[var(--s-4)] py-[var(--s-2)]">
        <div role="group" aria-label="Вид листа" className="flex items-center gap-[var(--s-2)]">
          <Button
            compact
            iconOnly
            variant="ghost"
            aria-label="Уменьшить"
            disabled={page === null}
            onClick={() => camera.zoomOut(viewportSize())}
          >
            <IconZoomOut width={16} height={16} />
          </Button>
          <Button
            compact
            iconOnly
            variant="ghost"
            aria-label="Увеличить"
            disabled={page === null}
            onClick={() => camera.zoomIn(viewportSize())}
          >
            <IconZoomIn width={16} height={16} />
          </Button>
          <Button
            compact
            variant="ghost"
            disabled={page === null}
            onClick={() => page && camera.fitPage(page, viewportSize())}
          >
            Лист целиком
          </Button>
          {!compact && (
            <Button
              compact
              iconOnly
              variant="ghost"
              aria-label="Двигать лист"
              title="Двигать лист: ещё пробел или средняя кнопка мыши"
              aria-pressed={panning}
              className={cx(panning && 'bg-accent-soft text-accent')}
              onClick={() => setPanning(!panning)}
            >
              <IconHand width={16} height={16} />
            </Button>
          )}
        </div>
        <ul
          aria-label="Цвета участков"
          className="m-0 flex list-none flex-wrap gap-x-[var(--s-4)] p-0 text-micro text-muted"
        >
          {LEGEND.map(([color, text]) => (
            <li key={text} className="flex items-center gap-[var(--s-2)]">
              <span aria-hidden="true" className={cx('h-[3px] w-[14px] rounded-full', color)} />
              {text}
            </li>
          ))}
          <li className="flex items-center gap-[var(--s-2)]">
            <span
              aria-hidden="true"
              className="w-[18px] border-t-[3px] border-dashed border-current"
            />
            по проекту нет
          </li>
        </ul>
      </div>
    </section>
  );
};
