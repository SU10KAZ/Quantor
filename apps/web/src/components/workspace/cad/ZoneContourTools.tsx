'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';
import {
  contoursAt,
  joinContour,
  validContour,
  zoneContours,
  zoneContext,
} from '@/lib/cad/zone-contours';
import { buildSnapIndex, snapPoint, SNAP_RADIUS_MM } from '@/lib/cad/zone-snap';
import { wallSnapShapes } from '@/lib/cad/zone-snap-walls';
import {
  canSplitZoneKind,
  locateOnRing,
  ringArea,
  splitRing,
  type ISplitPoint,
  type ZoneRing,
} from '@/lib/cad/zone-split';
import { ZONE_KIND_LABELS } from '@/lib/cad/zones';

import type { IWorkspaceCadZones } from './types';
import type { IWorkspaceCadZonesState, IZoneTools } from './useWorkspaceCadZones';

export const ZoneContourTools = ({ zones }: { zones: IWorkspaceCadZonesState['zones'] }) => {
  const [open, setOpen] = useState<string | null>(null);
  const tools = zones.tools;
  const ref = tools?.sourceSnap?.selected;
  const key = tools && JSON.stringify([tools.scope, tools.preview?.dxf_sha256, ref]);
  if (open !== null && open !== key) setOpen(null);
  if (!tools || !key || zones.shapeEdit?.mode === 'split') return null;
  if (zones.drawing || zones.shapeEdit) {
    return (
      <div className="text-xs text-muted">
        Привязка {tools.frame && `до ${SNAP_RADIUS_MM} мм`} · Alt — без привязки.
        <div className="flex items-center gap-2">
          <Button compact onClick={() => tools.step(-1)}>
            [ Назад
          </Button>
          <Button compact onClick={() => tools.step(1)}>
            Далее ]
          </Button>
          <Button compact onClick={() => tools.step(0)}>
            Сброс
          </Button>
        </div>
        Сдвиг кандидата: {tools.candidate}. Для просмотра переместите указатель.
      </div>
    );
  }
  if (!zones.zones.length && !(tools.preview && tools.frame) && !ref) return null;
  return (
    <>
      <Button
        compact
        disabled={zones.saving || zones.loading || !!zones.loadError}
        onClick={() => setOpen(key)}
      >
        Выбрать контур
      </Button>
      {open === key && (
        <ZoneContourDialog tools={tools} zones={zones} close={() => setOpen(null)} />
      )}
    </>
  );
};

type Pair = [number, number];
type Action = 'add' | 'exclude' | 'bridge' | 'split' | 'join';
const pairs = (ring: ZoneRing): Pair[] => ring.map(([x, y]) => [x, y]);

const ZoneContourDialog = ({
  tools,
  zones,
  close,
}: {
  tools: IZoneTools;
  zones: IWorkspaceCadZones;
  close: () => void;
}) => {
  const { preview, frame, page, sourceSnap } = tools;
  const canvas = useRef<HTMLCanvasElement>(null);
  const items = useMemo(() => {
    const shapes = preview && frame ? wallSnapShapes(preview, frame, page) : [];
    if (sourceSnap) shapes.unshift(sourceSnap);
    return zoneContours(shapes, zones.zones);
  }, [preview, frame, page, zones.zones, sourceSnap]);
  const [pick, setPick] = useState<{ point: Pair; scale: { x: number; y: number } } | null>(null);
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState<Action | null>(null);
  const [cuts, setCuts] = useState<ISplitPoint[]>([]);
  const [reverse, setReverse] = useState(false);
  const [warning, setWarning] = useState('');
  const [zoom, setZoom] = useState(1);
  const [center, setCenter] = useState<Pair>([0.5, 0.5]);
  const matches = useMemo(
    () => (pick ? contoursAt(items, pick.point, pick.scale) : []),
    [items, pick],
  );
  const selected = matches[offset];
  const zone = selected?.zone;
  const target = items.find((item) => item.zone?.id === zones.activeId)?.zone;
  const joined = useMemo(
    () =>
      selected?.closed && !zone && target ? joinContour(target.points, selected.points) : null,
    [selected, zone, target],
  );
  const cutting = action === 'split' || action === 'exclude';
  const [previous, setPrevious] = useState(zones.zones);
  if (previous !== zones.zones) {
    setPrevious(zones.zones);
    setPick(null);
    setAction(null);
    setCuts([]);
  }
  const valid = useMemo(() => selected && validContour(selected.points), [selected]);
  const boundary = useMemo(() => (selected ? buildSnapIndex([selected]) : null), [selected]);
  const split = useMemo(
    () => (selected && cuts[0] && cuts[1] ? splitRing(selected.points, cuts[0], cuts[1]) : null),
    [selected, cuts],
  );
  const context = useMemo(() => {
    if (!selected || !action || !tools.masks || (cutting && !split?.ok)) return null;
    const area =
      action === 'exclude' && split?.ok ? pairs(split.rings[reverse ? 0 : 1]) : selected.points;
    return zoneContext(area, tools.masks);
  }, [selected, action, tools.masks, cutting, split, reverse]);
  const reset = (next: Action | null = null) => {
    setAction(next);
    setReverse(false);
    setWarning('');
    setCuts([]);
  };
  const left = center[0] - 0.5 / zoom;
  const top = center[1] - 0.5 / zoom;
  useEffect(() => {
    const element = canvas.current;
    const ctx = element?.getContext('2d');
    if (!element || !ctx) return;
    const draw = () => {
      const ratio = window.devicePixelRatio || 1;
      const { width, height } = element.getBoundingClientRect();
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      ctx.scale(ratio, ratio);
      const path = (
        points: ZoneRing,
        closed: boolean,
        color: string,
        line: number,
        fill = false,
      ) => {
        ctx.beginPath();
        for (const [x, y] of points)
          ctx.lineTo((x - left) * zoom * width, (y - top) * zoom * height);
        if (closed) ctx.closePath();
        ctx.strokeStyle = color;
        ctx.lineWidth = line;
        ctx.stroke();
        if (fill) {
          ctx.fillStyle = `${color}33`;
          ctx.fill();
        }
      };
      for (const item of items)
        path(
          item.points,
          item.closed,
          item.zone ? '#2563eb' : item.label === sourceSnap?.source ? '#c2410c' : '#888888',
          1,
        );
      if (!selected) return;
      path(selected.points, selected.closed, '#059669', 2, selected.closed || action === 'bridge');
      const first = selected.points[0];
      const last = selected.points.at(-1);
      if (first && last && action === 'bridge') {
        ctx.setLineDash([6, 3]);
        path([last, first], false, '#dc2626', 3);
        ctx.setLineDash([]);
      }
      if (action === 'join' && joined) path(joined, true, '#9333ea', 2, true);
      if (split?.ok)
        path(
          split.rings[reverse ? 0 : 1],
          true,
          action === 'exclude' ? '#dc2626' : '#9333ea',
          2,
          true,
        );
      if (cuts[0]) {
        const { x, y } = cuts[0].point;
        ctx.fillStyle = '#9333ea';
        ctx.fillRect((x - left) * zoom * width - 4, (y - top) * zoom * height - 4, 8, 8);
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    return () => observer.disconnect();
  }, [items, selected, action, split, cuts, left, top, zoom, joined, reverse, sourceSnap]);

  const apply = () => {
    if (!selected || zones.saving) return;
    if (action === 'exclude' && zone && split?.ok)
      tools.reshape(zone.id, pairs(split.rings[reverse ? 1 : 0]));
    else if (action === 'join' && target && joined) tools.reshape(target.id, joined);
    else if (action === 'split' && zone && split?.ok) {
      const [a, b] = split.rings;
      const larger = ringArea(a) >= ringArea(b);
      tools.split(zone, pairs(larger ? a : b), pairs(larger ? b : a));
    } else if (
      (action === 'bridge' || action === 'add') &&
      valid &&
      !zone &&
      !zones.drawDisabledReason &&
      zones.kind !== 'door'
    ) {
      tools.add(selected.points);
    } else return;
    close();
  };
  const blocked =
    zones.drawDisabledReason ??
    (zones.kind === 'door' ? 'Выберите вид зоны, отличный от двери.' : null);
  return (
    <Dialog
      open
      size="xl"
      title="Контуры зон"
      onClose={close}
      description="Синим — зоны, серым — контуры стен. Щёлкните внутри контура или на его грани. Для разрыва выберите незамкнутый путь по ребру."
      footer={
        <DialogActions>
          <Button onClick={close}>Отмена</Button>
          {action && <Button onClick={() => reset()}>Сбросить правку</Button>}
          <Button
            variant={action === 'exclude' ? 'danger' : 'primary'}
            disabled={
              !selected ||
              !action ||
              zones.saving ||
              (cutting && !split?.ok) ||
              (action === 'join' && !joined)
            }
            onClick={apply}
          >
            {action === 'exclude' ? 'Исключить часть' : 'Применить'}
          </Button>
        </DialogActions>
      }
    >
      <div className="flex flex-col gap-2 text-xs">
        {preview?.truncated && <p>Показаны не все контуры стен.</p>}
        {sourceSnap && (
          <p>
            Оранжевым — выбранный контур {sourceSnap.source}. Ссылка на него сохранится в журнале
            правки зоны.
          </p>
        )}
        <canvas
          ref={canvas}
          aria-label="Контуры стен и зон"
          className="mx-auto block cursor-crosshair bg-white"
          style={{
            width: `min(100%, ${(52 * page.width) / page.height}vh)`,
            aspectRatio: `${page.width}/${page.height}`,
          }}
          onClick={(event) => {
            const rect = event.currentTarget.getBoundingClientRect();
            const scale = { x: rect.width * zoom, y: rect.height * zoom };
            const x = left + (event.clientX - rect.left) / scale.x;
            const y = top + (event.clientY - rect.top) / scale.y;
            if (cutting && selected && boundary) {
              const mm = frame
                ? { x: page.width * frame.mmPerPt, y: page.height * frame.mmPerPt }
                : undefined;
              const hit = snapPoint(
                { x, y },
                { index: { ...boundary, mm }, scale, placed: [], alt: false, shift: false },
              );
              const cut = hit.kind !== 'none' && locateOnRing(selected.points, hit.point);
              if (!cut) {
                setWarning('Укажите точку на границе. При необходимости приблизьте контур.');
                return;
              }
              setWarning('');
              setCuts(cuts.length === 1 ? [...cuts, cut] : [cut]);
              return;
            }
            reset();
            setPick({ point: [x, y], scale });
            setOffset(0);
          }}
        />
        <div className="flex flex-wrap gap-2">
          <Button
            compact
            disabled={!pick || zoom >= 32}
            onClick={() => {
              if (pick) setCenter(pick.point);
              setZoom(zoom * 2);
            }}
          >
            Приблизить к клику
          </Button>
          <Button
            compact
            onClick={() => {
              setZoom(1);
              setCenter([0.5, 0.5]);
            }}
          >
            Весь лист
          </Button>
          {matches.length > 1 && (
            <Button
              compact
              onClick={() => {
                reset();
                setOffset((offset + 1) % matches.length);
              }}
            >
              Следующий контур ({offset + 1}/{matches.length})
            </Button>
          )}
        </div>
        {pick && !selected && <p>Контур не найден.</p>}
        {selected && (
          <p>
            {selected.label} · {selected.points.length} вершин
          </p>
        )}
        {selected &&
          !action &&
          (zone ? (
            <div className="flex gap-2">
              <Button compact disabled={!valid} onClick={() => reset('exclude')}>
                Исключить
              </Button>
              {canSplitZoneKind(zone.kind) && (
                <Button compact disabled={!valid} onClick={() => reset('split')}>
                  Разделить
                </Button>
              )}
            </div>
          ) : (
            <>
              {joined && (
                <Button compact onClick={() => reset('join')}>
                  Добавить часть к активной зоне
                </Button>
              )}
              {!target && selected.closed && (
                <p>
                  Для добавления части сначала выберите зону в списке. Нужно общее ребро целиком.
                </p>
              )}
              <Button
                compact
                disabled={!valid || !!blocked}
                onClick={() => reset(selected.closed ? 'add' : 'bridge')}
              >
                {selected.closed ? 'Добавить зону' : 'Замкнуть разрыв'}
              </Button>
              {!valid ? 'Контур вырожден, пересекает себя или выходит за границы листа.' : blocked}
            </>
          ))}
        {action === 'exclude' && split?.ok && (
          <>
            <p>Красная часть будет исключена. Зона сохранится.</p>
            <Button compact onClick={() => setReverse(!reverse)}>
              Сменить сторону
            </Button>
          </>
        )}
        {action === 'join' && target && (
          <p>
            Фиолетовый контур заменит границу зоны {target.name ?? target.id}. Контуры стен не
            изменятся.
          </p>
        )}
        {(action === 'add' || action === 'bridge') && (
          <p>
            {action === 'bridge' && 'Пунктир соединит концы пути. '}Новая зона:{' '}
            {ZONE_KIND_LABELS[zones.kind]} {zones.kind === 'room_apartment' && zones.apartmentNo}.
            Контуры стен не изменятся.
          </p>
        )}
        {cutting && !(action === 'exclude' && split?.ok) && (
          <p>
            {split?.ok
              ? 'Большая часть сохранит исходную зону. Сохранение выполняется двумя отдельными запросами.'
              : (split?.reason ?? 'Укажите две точки на границе зоны.')}
          </p>
        )}
        {warning && <p role="alert">{warning}</p>}
        {context && (
          <details className="[overflow-wrap:anywhere]">
            <summary className="cursor-pointer">
              Сверить на плане: контуры ({context.neighbors.length}), вырезы и кольца (
              {context.openings.length}), отметки ({context.levels.length})
            </summary>
            <p>Меняются только зоны. Пересечение на плане не подтверждает связь по высоте.</p>
            {context.neighbors.length > 0 && <p>Контуры: {context.neighbors.join(', ')}</p>}
            {context.openings.length > 0 && <p>Вырезы и кольца: {context.openings.join(', ')}</p>}
            {context.levels.length > 0 && <p>Отметки: {context.levels.join(', ')}</p>}
          </details>
        )}
      </div>
    </Dialog>
  );
};
