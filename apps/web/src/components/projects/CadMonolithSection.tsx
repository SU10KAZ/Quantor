'use client';

import type {
  CadMonolithJobRead,
  CadMonolithSheetMasksRead,
  CadMonolithSheetRead,
} from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState, type FC } from 'react';

import { Button, cx, Skeleton, StatusBadge, type BadgeTone } from '@/components/ui';
import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { MONOLITH_LAYERS, OPENING_REVIEW_LAYER } from '@/lib/cad/monolith-painter';
import {
  drawStairCaption,
  STAIR_HOLE_CAPTION,
  STAIR_ZONE_CAPTION,
  stairHoleIds,
} from '@/lib/cad/stair-captions';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import {
  isMonolithJobActive,
  useCadMonolithSheetMasks,
  useCadMonolithSheets,
  useCreateCadMonolithJob,
  useUpdateCadMonolithSheet,
} from '@/lib/cad/monolith-queries';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

import { CadMonolithStagesBar } from './CadMonolithStagesBar';

export interface ICadMonolithSectionProps {
  readonly projectId: string;
  readonly revisionId: string;
}

type MaskLayerKey =
  'slab' | 'slab_hole' | 'shaft_review' | 'wall' | 'column' | 'stair_review' | 'other';

interface IMaskLayerStyle {
  readonly key: MaskLayerKey;
  readonly label: string;
  readonly fill: string;
  readonly stroke: string;
  readonly swatch: string;
}

const MASK_LAYERS: readonly IMaskLayerStyle[] = [
  {
    key: 'slab',
    label: 'Плиты / фундамент',
    fill: 'rgba(37, 99, 235, 0.30)',
    stroke: '#2563eb',
    swatch: '#2563eb',
  },
  {
    key: 'slab_hole',
    label: 'Проёмы в плите',
    fill: 'rgba(234, 88, 12, 0.45)',
    stroke: '#ea580c',
    swatch: '#ea580c',
  },
  OPENING_REVIEW_LAYER,
  {
    key: 'wall',
    label: 'Стены / ядра',
    fill: 'rgba(124, 58, 237, 0.42)',
    stroke: '#7c3aed',
    swatch: '#7c3aed',
  },
  {
    key: 'column',
    label: 'Колонны / пилоны',
    fill: 'rgba(220, 38, 38, 0.55)',
    stroke: '#dc2626',
    swatch: '#dc2626',
  },
  ...MONOLITH_LAYERS.flatMap((layer) =>
    layer.key === 'stair_review' ? [{ ...layer, key: 'stair_review' as const }] : [],
  ),
  {
    key: 'other',
    label: 'Прочие элементы',
    fill: 'rgba(16, 185, 129, 0.40)',
    stroke: '#059669',
    swatch: '#059669',
  },
];

const CANVAS_WIDTH = 640;
const CANVAS_HEIGHT = 420;
const CANVAS_PADDING = 16;

export const classifyMaskLayer = (elementClass: string): MaskLayerKey => {
  const normalized = elementClass.trim().toLowerCase();
  if (normalized === 'shaft_review' || normalized === 'stair_review') return normalized;
  if (normalized === 'slab_hole' || normalized.includes('hole') || normalized.includes('opening')) {
    return 'slab_hole';
  }
  if (normalized === 'slab' || normalized === 'foundation' || normalized.includes('slab')) {
    return 'slab';
  }
  if (normalized === 'column' || normalized === 'pillar' || normalized.includes('column')) {
    return 'column';
  }
  if (normalized === 'wall' || normalized === 'core' || normalized.includes('wall')) {
    return 'wall';
  }
  return 'other';
};

/**
 * Поворот координат точки страницы `(x, y)` в пунктах PDF с учётом `rotation` (`0/90/180/270`).
 */
export const rotateMaskPoint = (
  x: number,
  y: number,
  pageWidth: number,
  pageHeight: number,
  rotation: number,
): readonly [number, number] => {
  const normalized = ((rotation % 360) + 360) % 360;
  if (normalized === 90) return [pageHeight - y, x];
  if (normalized === 180) return [pageWidth - x, pageHeight - y];
  if (normalized === 270) return [y, pageWidth - x];
  return [x, y];
};

export const monolithKindLabel = (kind: string): string => {
  switch (kind) {
    case 'vertical':
      return 'Вертикал';
    case 'horizontal':
      return 'Перекрытия';
    case 'foundation':
      return 'Фундамент';
    case 'combined':
      return 'Смешанный';
    case 'unknown':
      return 'Не определён';
    default:
      return kind;
  }
};

export const monolithModeLabel = (mode: string): string => {
  if (mode === 'revit_raster_tiles') return 'растр-тайлы';
  if (mode === 'single_raster') return 'единый растр';
  if (mode === 'mixed') return 'растр и вектор';
  return 'вектор';
};

export const monolithStatusBadge = (
  status: string,
): { readonly label: string; readonly tone: BadgeTone } => {
  switch (status) {
    case 'ready':
      return { label: 'Маска готова', tone: 'accent' };
    case 'needs_review':
      return { label: 'На проверке', tone: 'warning' };
    case 'approved':
      return { label: 'Принято', tone: 'success' };
    case 'failed':
      return { label: 'Ошибка', tone: 'danger' };
    case 'pending':
      return { label: 'В очереди', tone: 'neutral' };
    default:
      return { label: status, tone: 'neutral' };
  }
};

const coreWord = (count: number): string => {
  const tail = count % 100;
  const last = count % 10;
  if (tail >= 11 && tail <= 14) return 'ядер';
  if (last === 1) return 'ядро';
  if (last >= 2 && last <= 4) return 'ядра';
  return 'ядер';
};

const formatCompactArea = (area: number): string => {
  if (area >= 100) return Math.round(area).toString();
  if (area >= 10) return area.toFixed(1);
  return area.toFixed(2);
};

/**
 * Компактная сводка элементов монолита для одной строки листа:
 * например, `плита 1862 м² · 22 кол · 2 ядра`.
 */
export const monolithCompactSummary = (sheet: CadMonolithSheetRead): string => {
  const keys = Array.from(new Set([...Object.keys(sheet.areas_m2), ...Object.keys(sheet.counts)]));
  const parts: string[] = [];

  for (const key of keys) {
    const count = sheet.counts[key];
    const area = sheet.areas_m2[key];
    const hasCount = count !== undefined && count > 0;
    const hasArea = area !== undefined && area > 0;
    if (!hasCount && !hasArea) continue;

    switch (key) {
      case 'slab':
        if (hasArea) parts.push(`плита ${formatCompactArea(area)} м²`);
        else if (hasCount) parts.push(`${count} плит`);
        break;
      case 'foundation':
        if (hasArea) parts.push(`фундамент ${formatCompactArea(area)} м²`);
        else if (hasCount) parts.push(`${count} фунд.`);
        break;
      case 'slab_hole':
        if (hasCount) parts.push(`${count} проём.`);
        else if (hasArea) parts.push(`проёмы ${formatCompactArea(area)} м²`);
        break;
      case 'column':
        if (hasCount) parts.push(`${count} кол`);
        else if (hasArea) parts.push(`колонны ${formatCompactArea(area)} м²`);
        break;
      case 'pillar':
        if (hasCount) parts.push(`${count} пил`);
        else if (hasArea) parts.push(`пилоны ${formatCompactArea(area)} м²`);
        break;
      case 'wall':
        if (hasCount) parts.push(`${count} стен`);
        else if (hasArea) parts.push(`стены ${formatCompactArea(area)} м²`);
        break;
      case 'core':
        if (hasCount) parts.push(`${count} ${coreWord(count)}`);
        else if (hasArea) parts.push(`ядра ${formatCompactArea(area)} м²`);
        break;
      default: {
        const label = ELEMENT_CLASS_LABELS[key] ?? key;
        if (hasCount && hasArea) {
          parts.push(`${label}: ${count} (${formatCompactArea(area)} м²)`);
        } else if (hasCount) {
          parts.push(`${label}: ${count}`);
        } else if (hasArea) {
          parts.push(`${label} ${formatCompactArea(area)} м²`);
        }
        break;
      }
    }
  }

  return parts.join(' · ');
};

const ELEMENT_CLASS_LABELS: Readonly<Record<string, string>> = {
  slab: 'Плиты',
  foundation: 'Фундамент',
  slab_hole: 'Проёмы',
  side_slab: 'Соседние части плит',
  shaft_review: 'Возможные проёмы',
  stair_review: 'Лестницы на проверку',
  column: 'Колонны',
  pillar: 'Пилоны',
  wall: 'Стены',
  core: 'Ядра',
};

const formatArea = (area: number): string => (area >= 100 ? area.toFixed(1) : area.toFixed(2));

const formatElevation = (elevation: number): string => {
  const sign = elevation > 0 ? '+' : '';
  return `отм. ${sign}${elevation.toFixed(3)}`;
};

const formatElementsSummary = (sheet: CadMonolithSheetRead): string => {
  const keys = Array.from(new Set([...Object.keys(sheet.counts), ...Object.keys(sheet.areas_m2)]));
  const parts: string[] = [];
  for (const key of keys) {
    const count = sheet.counts[key];
    const area = sheet.areas_m2[key];
    if ((count === undefined || count === 0) && (area === undefined || area <= 0)) {
      continue;
    }
    const label = ELEMENT_CLASS_LABELS[key] ?? key;
    if (count !== undefined && count > 0 && area !== undefined && area > 0) {
      parts.push(`${label}: ${count} (${formatArea(area)} м²)`);
    } else if (count !== undefined && count > 0) {
      parts.push(`${label}: ${count}`);
    } else if (area !== undefined && area > 0) {
      parts.push(`${label}: ${formatArea(area)} м²`);
    }
  }
  return parts.length > 0 ? parts.join(' · ') : '—';
};

const drawMasksToCanvas = (
  canvas: HTMLCanvasElement,
  masks: CadMonolithSheetMasksRead,
  visibleLayers: Readonly<Record<MaskLayerKey, boolean>>,
): void => {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const pageWidth =
    masks.page_size_pt.length >= 2 && (masks.page_size_pt[0] ?? 0) > 0
      ? (masks.page_size_pt[0] ?? 842)
      : 842;
  const pageHeight =
    masks.page_size_pt.length >= 2 && (masks.page_size_pt[1] ?? 0) > 0
      ? (masks.page_size_pt[1] ?? 595)
      : 595;

  const normalizedRot = ((masks.rotation % 360) + 360) % 360;
  const rotWidth = normalizedRot === 90 || normalizedRot === 270 ? pageHeight : pageWidth;
  const rotHeight = normalizedRot === 90 || normalizedRot === 270 ? pageWidth : pageHeight;

  let minX = 0;
  let minY = 0;
  let maxX = rotWidth;
  let maxY = rotHeight;

  if (masks.window_pt && masks.window_pt.length === 4) {
    const [wx0, wy0, wx1, wy1] = masks.window_pt;
    if (
      wx0 !== undefined &&
      wy0 !== undefined &&
      wx1 !== undefined &&
      wy1 !== undefined &&
      wx1 > wx0 &&
      wy1 > wy0
    ) {
      const corners = [
        rotateMaskPoint(wx0, wy0, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx1, wy0, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx1, wy1, pageWidth, pageHeight, masks.rotation),
        rotateMaskPoint(wx0, wy1, pageWidth, pageHeight, masks.rotation),
      ];
      const xs = corners.map((pt) => pt[0]);
      const ys = corners.map((pt) => pt[1]);
      const cMinX = Math.min(...xs);
      const cMaxX = Math.max(...xs);
      const cMinY = Math.min(...ys);
      const cMaxY = Math.max(...ys);
      if (cMaxX > cMinX && cMaxY > cMinY) {
        minX = cMinX;
        minY = cMinY;
        maxX = cMaxX;
        maxY = cMaxY;
      }
    }
  }

  const boxW = Math.max(maxX - minX, 1);
  const boxH = Math.max(maxY - minY, 1);
  const availW = Math.max(canvas.width - CANVAS_PADDING * 2, 1);
  const availH = Math.max(canvas.height - CANVAS_PADDING * 2, 1);
  const scale = Math.min(availW / boxW, availH / boxH);
  const offsetX = CANVAS_PADDING + (availW - boxW * scale) / 2;
  const offsetY = CANVAS_PADDING + (availH - boxH * scale) / 2;

  const toCanvas = (x: number, y: number): readonly [number, number] => {
    const [rx, ry] = rotateMaskPoint(x, y, pageWidth, pageHeight, masks.rotation);
    return [offsetX + (rx - minX) * scale, offsetY + (ry - minY) * scale];
  };

  // Фон и рамка области листа.
  ctx.fillStyle = '#ffffff';
  ctx.strokeStyle = '#cbd5e1';
  ctx.lineWidth = 1;
  ctx.fillRect(offsetX, offsetY, boxW * scale, boxH * scale);
  ctx.strokeRect(offsetX, offsetY, boxW * scale, boxH * scale);

  // Отрисовываем по порядку слоёв: плиты снизу, затем проёмы, стены и колонны поверх.
  for (const layer of MASK_LAYERS) {
    if (!visibleLayers[layer.key]) continue;
    ctx.fillStyle = layer.fill;
    ctx.strokeStyle = layer.stroke;
    ctx.lineWidth = 1.25;
    // Зона поиска, а не бетон: пунктир, как на листе.
    ctx.setLineDash(layer.key === 'stair_review' ? [6, 3] : []);

    for (const element of masks.elements) {
      if (classifyMaskLayer(element.element_class) !== layer.key) continue;
      for (const polygon of element.polygons_pt) {
        ctx.beginPath();
        let hasGeometry = false;
        for (const ring of polygon) {
          if (ring.length < 2) continue;
          const first = ring[0];
          if (!first || first.length < 2) continue;
          const [startX, startY] = toCanvas(first[0] ?? 0, first[1] ?? 0);
          ctx.moveTo(startX, startY);
          for (let idx = 1; idx < ring.length; idx += 1) {
            const pt = ring[idx];
            if (!pt || pt.length < 2) continue;
            const [cxPt, cyPt] = toCanvas(pt[0] ?? 0, pt[1] ?? 0);
            ctx.lineTo(cxPt, cyPt);
          }
          ctx.closePath();
          hasGeometry = true;
        }
        if (hasGeometry) {
          ctx.fill('evenodd');
          ctx.stroke();
        }
      }
    }
  }
  ctx.setLineDash([]);

  const holes = stairHoleIds(
    masks.elements,
    (el) => classifyMaskLayer(el.element_class) === 'slab_hole',
  );
  for (const element of masks.elements) {
    const key = classifyMaskLayer(element.element_class);
    const zone = key === 'stair_review';
    if (!visibleLayers[key] || (!zone && !holes.has(element.id))) continue;
    const points = element.polygons_pt.flatMap((polygon) =>
      (polygon[0] ?? []).map(([x = 0, y = 0]) => toCanvas(x, y)),
    );
    if (points.length === 0) continue;
    const xs = points.map(([x]) => x);
    const ys = points.map(([, y]) => y);
    ctx.textBaseline = zone ? 'bottom' : 'middle';
    drawStairCaption(
      ctx,
      zone ? STAIR_ZONE_CAPTION : STAIR_HOLE_CAPTION,
      (Math.min(...xs) + Math.max(...xs)) / 2,
      zone ? Math.min(...ys) - 3 : (Math.min(...ys) + Math.max(...ys)) / 2,
    );
  }
};

export interface ICadMonolithMaskPreviewProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly sheet: CadMonolithSheetRead;
  readonly onClose: () => void;
}

export const CadMonolithMaskPreview: FC<ICadMonolithMaskPreviewProps> = ({
  projectId,
  revisionId,
  sheet,
  onClose,
}) => {
  const masksQuery = useCadMonolithSheetMasks(projectId, revisionId, sheet.page_index, true);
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

  const status = monolithStatusBadge(sheet.mask_status);

  return (
    <div
      className="mt-[var(--s-4)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/25 p-[var(--s-4)]"
      aria-label={`Предпросмотр масок листа ${sheet.page_index}`}
    >
      <div className="mb-[var(--s-3)] flex flex-wrap items-center justify-between gap-[var(--s-3)]">
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          <p className="m-0 text-xs font-semibold text-text">
            Маски листа {sheet.page_index}
            {sheet.title ? ` — ${sheet.title}` : ''}
          </p>
          <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
          {masksQuery.data && masksQuery.data.rotation !== 0 && (
            <span className="text-micro text-muted">Поворот {masksQuery.data.rotation}°</span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          <Button
            type="button"
            variant="primary"
            compact
            disabled={updateMutation.isPending || sheet.mask_status === 'approved'}
            onClick={() =>
              updateMutation.mutate({
                pageIndex: sheet.page_index,
                body: { mask_status: 'approved', expected_updated_at: sheet.updated_at },
              })
            }
          >
            Принять маску
          </Button>
          <Button
            type="button"
            variant="default"
            compact
            disabled={updateMutation.isPending || sheet.mask_status === 'needs_review'}
            onClick={() =>
              updateMutation.mutate({
                pageIndex: sheet.page_index,
                body: { mask_status: 'needs_review', expected_updated_at: sheet.updated_at },
              })
            }
          >
            На проверку
          </Button>
          <Button type="button" variant="ghost" compact onClick={onClose}>
            Закрыть
          </Button>
        </div>
      </div>

      {sheet.qa_notes.length > 0 && (
        <p className="mb-[var(--s-3)] text-xs text-warning">
          Замечания QA: {sheet.qa_notes.join('; ')}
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
          Не удалось загрузить маски листа:{' '}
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
            aria-label={`Холст масок листа ${sheet.page_index}`}
            className="block h-auto w-full max-w-full rounded-[var(--radius-sm)] border border-border bg-white"
          />
        </>
      )}
    </div>
  );
};

const monolithJobStatusBadge = (
  status: string,
): { readonly label: string; readonly tone: BadgeTone } | null => {
  switch (status) {
    case 'queued':
      return { label: 'В очереди', tone: 'neutral' };
    case 'running':
      return { label: 'Выполняется', tone: 'accent' };
    case 'failed':
      return { label: 'Ошибка', tone: 'danger' };
    default:
      return null;
  }
};

export interface ICadMonolithJobControlsProps {
  readonly projectId: string;
  readonly revisionId: string;
  readonly hasSheets: boolean;
  readonly latestJob: CadMonolithJobRead | null | undefined;
  readonly label?: string;
  readonly className?: string;
}

/**
 * Кнопка запуска/перезапуска распознавания монолита КР и компактный статус `latest_job`.
 */
export const CadMonolithJobControls: FC<ICadMonolithJobControlsProps> = ({
  projectId,
  revisionId,
  hasSheets,
  latestJob,
  label,
  className,
}) => {
  const createJobMutation = useCreateCadMonolithJob(projectId, revisionId);
  const active = isMonolithJobActive(latestJob?.status);
  if (
    latestJob?.stage_mode === 'mask_snapshot' ||
    (latestJob?.stage_mode === 'auto_masks' && (hasSheets || latestJob.status === 'succeeded'))
  )
    return null;
  const statusBadge = latestJob ? monolithJobStatusBadge(latestJob.status) : null;
  const failedMessage =
    latestJob?.status === 'failed' && latestJob.error_message ? latestJob.error_message : null;

  return (
    <div className={cx('flex flex-col gap-[var(--s-2)]', className)}>
      <div className="flex flex-wrap items-center justify-between gap-[var(--s-2)]">
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          {label && <span className="text-xs font-medium text-text">{label}</span>}
          {statusBadge && <StatusBadge tone={statusBadge.tone}>{statusBadge.label}</StatusBadge>}
        </div>
        <Button
          type="button"
          variant={hasSheets ? 'default' : 'primary'}
          compact
          disabled={active || createJobMutation.isPending}
          onClick={() =>
            createJobMutation.mutate(hasSheets ? { force: true } : { stage_mode: 'auto_masks' })
          }
        >
          {hasSheets ? 'Перезапустить монолит КР' : 'Распознать планы КР и построить 3D'}
        </Button>
      </div>
      {!hasSheets && (
        <p className="text-xs text-muted">
          По исходному PDF: поиск планов, масштаба и осей, настройка шаблона, маски и 3D листов.
          Высоты на схеме условные. Проверьте результат перед расчётом.
        </p>
      )}
      {failedMessage && (
        <p role="alert" className="m-0 text-xs text-danger [overflow-wrap:anywhere]">
          {failedMessage}
        </p>
      )}
      {createJobMutation.isError && (
        <p role="alert" className="m-0 text-xs text-danger [overflow-wrap:anywhere]">
          Не удалось запустить монолит КР:{' '}
          {errorMessage(
            extractCode(createJobMutation.error),
            extractMessage(createJobMutation.error),
          )}
        </p>
      )}
    </div>
  );
};

/**
 * Секция полистовых статусов конструктива КР (монолит) и Canvas2D-предпросмотра масок.
 * Если по ревизии нет данных монолита и нет задания `latest_job` (или запрос вернул ошибку),
 * рендерит `null`.
 */
export const CadMonolithSection: FC<ICadMonolithSectionProps> = ({ projectId, revisionId }) => {
  const sheetsQuery = useCadMonolithSheets(projectId, revisionId, true);
  const [selectedPageIndex, setSelectedPageIndex] = useState<number | null>(null);
  const queryClient = useQueryClient();

  const sheets = useMemo(
    () => [...(sheetsQuery.data?.sheets ?? [])].sort((a, b) => a.page_index - b.page_index),
    [sheetsQuery.data],
  );

  const selectedSheet = useMemo(
    () =>
      selectedPageIndex === null
        ? null
        : (sheets.find((sheet) => sheet.page_index === selectedPageIndex) ?? null),
    [sheets, selectedPageIndex],
  );

  const latestJob = sheetsQuery.data?.latest_job ?? null;
  const openOnPdf =
    latestJob?.stage_mode === 'mask_snapshot' || latestJob?.stage_mode === 'auto_masks';

  if (
    sheetsQuery.isPending ||
    sheetsQuery.isError ||
    !sheetsQuery.data ||
    (sheetsQuery.data.total_sheets === 0 && latestJob === null)
  ) {
    return null;
  }

  const summary = sheetsQuery.data;

  return (
    <div
      className="mt-[var(--s-5)] border-t border-border pt-[var(--s-5)]"
      aria-label="Конструктив КР (монолит)"
    >
      <div className="mb-[var(--s-3)] flex flex-wrap items-center justify-between gap-[var(--s-2)]">
        <h4 className="m-0 text-micro font-semibold tracking-[0.06em] text-muted uppercase">
          Конструктив КР (монолит)
        </h4>
        <div className="flex flex-wrap items-center gap-[var(--s-2)]">
          {summary.total_sheets > 0 && (
            <StatusBadge tone="neutral" dot={false}>
              Листов: {summary.total_sheets}
            </StatusBadge>
          )}
          {summary.approved_count > 0 && (
            <StatusBadge tone="success" dot={false}>
              Принято: {summary.approved_count}
            </StatusBadge>
          )}
          {summary.ready_count > 0 && (
            <StatusBadge tone="accent" dot={false}>
              Готово: {summary.ready_count}
            </StatusBadge>
          )}
          {summary.review_count > 0 && (
            <StatusBadge tone="warning" dot={false}>
              На проверке: {summary.review_count}
            </StatusBadge>
          )}
          {summary.failed_count > 0 && (
            <StatusBadge tone="danger" dot={false}>
              Ошибок: {summary.failed_count}
            </StatusBadge>
          )}
        </div>
      </div>

      <CadMonolithJobControls
        projectId={projectId}
        revisionId={revisionId}
        hasSheets={summary.total_sheets > 0}
        latestJob={latestJob}
        className="mb-[var(--s-3)]"
      />

      <CadMonolithStagesBar
        projectId={projectId}
        revisionId={revisionId}
        data={summary}
        className={sheets.length > 0 ? 'mb-[var(--s-3)]' : undefined}
      />

      {sheets.length > 0 && (
        <div className="overflow-x-auto rounded-[var(--radius-sm)] border border-border">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-border bg-surface-muted/40 text-micro font-semibold text-muted uppercase">
                <th className="px-[var(--s-3)] py-[var(--s-2)]">Лист</th>
                <th className="px-[var(--s-3)] py-[var(--s-2)]">Конструктив</th>
                <th className="px-[var(--s-3)] py-[var(--s-2)]">Режим</th>
                <th className="px-[var(--s-3)] py-[var(--s-2)]">Маскирование</th>
                <th className="px-[var(--s-3)] py-[var(--s-2)]">Элементы</th>
                <th className="px-[var(--s-3)] py-[var(--s-2)] text-right">Маска</th>
              </tr>
            </thead>
            <tbody>
              {sheets.map((sheet) => {
                const badge = monolithStatusBadge(sheet.mask_status);
                const isSelected = selectedPageIndex === sheet.page_index;
                return (
                  <tr
                    key={sheet.id}
                    className={cx(
                      'border-b border-border last:border-b-0',
                      isSelected && 'bg-accent-soft/20',
                    )}
                  >
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top">
                      <div className="flex flex-wrap items-center gap-[var(--s-1)]">
                        <span className="font-medium text-text">Лист {sheet.page_index}</span>
                        {sheet.has_axes && (
                          <StatusBadge tone="accent" dot={false}>
                            Оси
                          </StatusBadge>
                        )}
                        {sheet.has_plan_region && (
                          <StatusBadge tone="neutral" dot={false}>
                            ROI
                          </StatusBadge>
                        )}
                      </div>
                      {sheet.title && (
                        <div className="text-micro text-muted [overflow-wrap:anywhere]">
                          {sheet.title}
                        </div>
                      )}
                      {(sheet.elevation_m !== null || sheet.building_keys.length > 0) && (
                        <div className="mt-0.5 flex flex-wrap gap-x-[var(--s-2)] text-micro text-muted">
                          {sheet.elevation_m !== null && (
                            <span>{formatElevation(sheet.elevation_m)}</span>
                          )}
                          {sheet.building_keys.length > 0 && (
                            <span>{sheet.building_keys.join(', ')}</span>
                          )}
                        </div>
                      )}
                    </td>
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top whitespace-nowrap text-text">
                      {monolithKindLabel(sheet.sheet_kind)}
                    </td>
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top whitespace-nowrap text-muted">
                      {monolithModeLabel(sheet.extraction_mode)}
                    </td>
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top">
                      <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>
                      {sheet.qa_notes.length > 0 && (
                        <div className="mt-1 text-micro text-warning">
                          {sheet.qa_notes.join('; ')}
                        </div>
                      )}
                    </td>
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top text-muted">
                      {formatElementsSummary(sheet)}
                    </td>
                    <td className="px-[var(--s-3)] py-[var(--s-2)] align-top text-right whitespace-nowrap">
                      <Button
                        type="button"
                        variant={isSelected ? 'default' : 'ghost'}
                        compact
                        disabled={!sheet.has_masks && !openOnPdf}
                        onClick={async () => {
                          if (openOnPdf) {
                            const position = await resolveSheetPosition(
                              queryClient,
                              revisionId,
                              sheet.page_index - 1,
                            );
                            window.location.assign(
                              workspaceCadHref(projectId, {
                                revision: revisionId,
                                position,
                                job: null,
                                view: null,
                              }),
                            );
                          } else setSelectedPageIndex(isSelected ? null : sheet.page_index);
                        }}
                      >
                        {openOnPdf ? 'Проверить на PDF' : isSelected ? 'Скрыть' : 'Предпросмотр'}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {selectedSheet && selectedSheet.has_masks && (
        <CadMonolithMaskPreview
          key={`${revisionId}-${selectedSheet.page_index}`}
          projectId={projectId}
          revisionId={revisionId}
          sheet={selectedSheet}
          onClose={() => setSelectedPageIndex(null)}
        />
      )}
    </div>
  );
};
