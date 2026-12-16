'use client';

import type { CadSlabFloorRead, CadSlabPreviewRead } from '@quantor/api-client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button, SegmentedControl, StatusBadge } from '@/components/ui';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { readBuildingViewerColors, siteTokens } from '@/lib/cad/building-viewer-colors';
import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { slabCsv, slabPlan, type MaskLayer } from '@/lib/cad/slab-preview';
import { useTheme } from '@/lib/theme';

import { modelSelect, ModelViewTools } from './ModelViewTools';

const fmt = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const download = (data: CadSlabPreviewRead) => {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([slabCsv(data)], { type: 'text/csv;charset=utf-8' }));
  link.download = `slabs-preview-${data.inputs_sha256.slice(0, 12)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

interface ISlabPreviewProps {
  data: CadSlabPreviewRead;
  grid: string | null;
  floor: string | null;
  startWithStairs?: boolean;
  onChange: (grid: string, floor: string | null) => void;
  onOpen: (page: number) => void;
  onCheck: (row: CadSlabFloorRead) => void;
}

export const MaskLayerSelect = ({
  layer,
  onChange,
}: {
  layer: MaskLayer;
  onChange: (value: MaskLayer) => void;
}) => (
  <select
    aria-label="Конструкции по маскам"
    className={modelSelect}
    value={layer}
    onChange={(e) => {
      const value = e.target.value;
      if (value === 'both' || value === 'verticals' || value === 'slabs') onChange(value);
    }}
  >
    <option value="both">Плиты и вертикали</option>
    <option value="verticals">Только вертикали</option>
    <option value="slabs">Только плиты</option>
  </select>
);

export const MaskPlan = ({ plan }: { plan: ScenePlan }) => {
  const { width, depth } = plan.size;
  const pad = Math.max(width, depth) * 0.05;
  const floor = plan.floors[0];
  const levels = floor?.hideSlab ? [] : (floor?.levels ?? []);
  return (
    <svg
      className="h-full w-full text-accent"
      role="img"
      aria-label="План конструкций по маскам"
      viewBox={`${-width / 2 - pad} ${-depth / 2 - pad} ${width + 2 * pad} ${depth + 2 * pad}`}
    >
      {[...levels, ...(floor?.maskVerticals ?? [])].map((level, i) => (
        <path
          key={i}
          style={
            plan.siteModel
              ? { color: `var(${siteTokens[level.tone ?? level.probe ?? 'monolith']})` }
              : undefined
          }
          className={
            level.probe === 'disputed'
              ? 'text-danger'
              : level.probe === 'addition'
                ? 'text-success'
                : level.probe === 'thickening'
                  ? 'text-warning'
                  : i < levels.length
                    ? 'text-accent'
                    : 'text-text'
          }
          fillRule="evenodd"
          fill="currentColor"
          fillOpacity={i < levels.length ? 0.28 : 0.85}
          stroke="currentColor"
          strokeWidth={1}
          vectorEffect="non-scaling-stroke"
          d={[level.shell, ...level.holes]
            .map((ring) => `M${ring.map(([x, y]) => `${x} ${-y}`).join('L')}Z`)
            .join(' ')}
        />
      ))}
      {floor?.stairs?.map((step, i) => (
        <polygon
          key={`step-${i}`}
          points={step.shell.map(([x, y]) => `${x},${-y}`).join(' ')}
          fill={step.inferred ? 'var(--site-thickening)' : 'var(--site-step)'}
          stroke="currentColor"
          strokeWidth={1}
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </svg>
  );
};

export const SlabPreview = ({
  data,
  grid,
  floor,
  startWithStairs = false,
  onChange,
  onOpen,
  onCheck,
}: ISlabPreviewProps) => {
  const groups = Object.keys(data.by_grid_m3);
  const current = grid && groups.includes(grid) ? grid : (groups[0] ?? '');
  const rows = useMemo(() => data.floors.filter((row) => row.grid === current), [data, current]);
  const selected = rows.find((row) => String(row.floor) === floor);
  const [mode, setMode] = useState<'all' | 'solo' | 'plan'>(startWithStairs ? 'solo' : 'all');
  const [failed, setFailed] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [layer, setLayer] = useState<MaskLayer>('both');
  const [isolateStairs, setIsolateStairs] = useState(startWithStairs);
  const viewer = useRef<IBuildingViewer | null>(null);
  const selectedKey = useRef<string | null>(null);
  const theme = useTheme();
  const focus = selected ?? rows.at(-1);
  const single = mode !== 'all' || failed;
  const flat = mode === 'plan' || failed;
  const isolated = single ? focus : undefined;
  const stairs = (data.stairs ?? []).filter((s) => s.grid === current);
  const flights = stairs.filter((s) => s.floor === focus?.floor);
  const target = flights[0] ?? stairs[0];
  const stairMode = isolateStairs && single && flights.length > 0;
  const plan = useMemo(
    () => slabPlan(data, isolated ? [isolated] : rows, stairMode ? 'stairs' : layer),
    [data, rows, isolated, layer, stairMode],
  );
  const change = useRef(onChange);
  useEffect(() => {
    change.current = onChange;
  }, [onChange]);
  const host = useCallback(
    (element: HTMLDivElement | null) => {
      if (!element) return;
      try {
        viewer.current = createBuildingViewer(element, {
          reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
          onHover: (key) => viewer.current?.setStyle(selectedKey.current, key),
          onSelect: (key) => {
            if (key === null) setMode('all');
            change.current(current, key);
          },
          onOpenDetail: (key) => {
            change.current(current, key);
            setMode('solo');
          },
        });
      } catch {
        setFailed(true);
      }
      return () => {
        viewer.current?.dispose();
        viewer.current = null;
      };
    },
    [current],
  );
  useEffect(() => {
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan, flat, current]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  useEffect(() => {
    selectedKey.current = selected && !single ? String(selected.floor) : null;
    viewer.current?.setStyle(selectedKey.current, null);
    viewer.current?.setExploded(exploded && !single);
  }, [selected, exploded, single, plan, flat]);

  const chooseMode = (next: typeof mode) => {
    if (next === 'all') setIsolateStairs(false);
    if (next !== 'all' && focus) onChange(current, String(focus.floor));
    setMode(next);
  };
  const active = single ? focus : selected;
  const excluded = Object.entries(data.excluded);
  return (
    <section
      aria-label="Базовые плиты по маскам КР"
      className="flex min-h-0 flex-1 flex-col overflow-y-auto lg:overflow-hidden"
    >
      <header className="flex flex-wrap items-center gap-3 border-b border-border bg-surface px-4 py-2 text-sm">
        <StatusBadge tone="warning">Сценарий · маски не приняты</StatusBadge>
        <strong>Базовые плиты · {fmt.format(data.total_m3)} м³</strong>
        <span className="text-xs text-muted">В объёме нет вертикалей, утолщений и балок</span>
        <Button variant="ghost" className="ml-auto" onClick={() => download(data)}>
          Скачать CSV · все корпуса
        </Button>
      </header>
      <div className="flex flex-1 flex-col lg:min-h-0 lg:flex-row">
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex flex-wrap items-center gap-2 p-3">
            <select
              aria-label="Корпус"
              className={`${modelSelect} max-sm:flex-1`}
              value={current}
              onChange={(e) => {
                setMode('all');
                onChange(e.target.value, null);
              }}
            >
              {groups.map((g) => (
                <option key={g} value={g}>
                  Корпус {g}
                </option>
              ))}
            </select>
            <select
              aria-label="Этаж"
              className={`${modelSelect} max-sm:flex-1`}
              value={active?.floor ?? ''}
              onChange={(e) => {
                const value = e.target.value;
                if (!value) setMode('all');
                onChange(current, value || null);
              }}
            >
              {!failed && <option value="">Все этажи</option>}
              {rows.map((r) => (
                <option key={r.floor} value={r.floor}>
                  Этаж {r.floor}
                </option>
              ))}
            </select>
            {!failed && (
              <SegmentedControl
                label="Вид корпуса"
                className="bg-surface shadow-[var(--shadow-1)] max-sm:w-full max-sm:[&>button]:flex-1"
                value={mode}
                onChange={chooseMode}
                options={[
                  { value: 'all', label: 'Корпус в 3D' },
                  { value: 'solo', label: 'Один этаж' },
                  { value: 'plan', label: 'План' },
                ]}
              />
            )}
          </div>
          <div className="relative h-[52dvh] min-h-64 lg:h-auto lg:min-h-0 lg:flex-1">
            {flat ? (
              <MaskPlan plan={plan} />
            ) : (
              <>
                <div
                  ref={host}
                  role="img"
                  aria-label="Конструкции корпуса в 3D"
                  className="absolute inset-0 bottom-20 cursor-grab active:cursor-grabbing md:bottom-16"
                />
                <ModelViewTools
                  exploded={exploded && !single}
                  onExplode={single ? undefined : () => setExploded(!exploded)}
                  onFit={() => viewer.current?.fit()}
                />
              </>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3 border-t border-border bg-surface px-4 py-3 text-xs">
            {failed && <span>WebGL недоступен. Показан план.</span>}
            {active ? (
              <>
                <strong>
                  Этаж {active.floor} · {formatElevation(active.top_mm)} м
                </strong>
                <span>
                  {active.thickness_mm} мм · {active.holes} внутр. колец ·{' '}
                  {fmt.format(active.volume_m3)} м³
                </span>
                <span>
                  Вертикали: {data.verticals_m[active.view]?.length ?? 0}
                  {active.vertical_top_mm === null && ' · только контуры'}
                </span>
                {active.contact_hold && <span>Высота снята. {active.contact_hold}</span>}
                <Button variant="ghost" onClick={() => onOpen(Number(active.view.split('.')[0]))}>
                  Сверить с PDF · {active.view}
                </Button>
                {active.section_page ? (
                  <Button variant="ghost" onClick={() => onOpen(active.section_page!)}>
                    Разрез · стр. {active.section_page}
                  </Button>
                ) : active.level_source === 'table' ? (
                  <span>Отметка по таблице этажей</span>
                ) : active.level_source === 'plan' ? (
                  <span>Отметка по марке плана</span>
                ) : null}
                {!single && (
                  <Button variant="ghost" onClick={() => onChange(current, null)}>
                    Снять выбор
                  </Button>
                )}
              </>
            ) : (
              <span>
                Вращение — перетаскиванием, масштаб — колесом. Выберите плиту на модели или в
                таблице.
              </span>
            )}
          </div>
        </div>
        <aside className="shrink-0 border-l border-border bg-surface p-4 text-sm lg:w-[360px] lg:overflow-y-auto">
          <label className="mb-3 flex items-center justify-between gap-2">
            Конструкции
            {stairMode ? (
              <span>Только лестницы</span>
            ) : (
              <MaskLayerSelect layer={layer} onChange={setLayer} />
            )}
          </label>
          {target && (
            <div className="mb-3 rounded border border-border p-3 text-xs">
              <strong>Лестницы · {stairs.length} между этажами</strong>
              <p className="my-2">
                Пробная форма. Подъёмы равные, жёлтым восстановлен разрыв на плане. Вырез в плите не
                подтверждён. В объём не входят.
              </p>
              {stairMode && (
                <p className="mb-2">
                  Этажи {target.floor} → {target.floor + 1} · восстановлено линий:{' '}
                  {flights.reduce((n, s) => n + s.inferred.length, 0)}
                </p>
              )}
              <Button
                variant="ghost"
                onClick={() => {
                  if (stairMode) {
                    setIsolateStairs(false);
                    setLayer('both');
                    return;
                  }
                  onChange(current, String(target.floor));
                  setMode(failed ? 'plan' : 'solo');
                  setIsolateStairs(true);
                }}
              >
                {stairMode ? 'Показать этаж' : `Лестница ${target.floor} → ${target.floor + 1}`}
              </Button>
            </div>
          )}
          <h2 className="font-semibold">
            Корпус {current} · {fmt.format(data.by_grid_m3[current] ?? 0)} м³
          </h2>
          <p className="my-2 text-xs text-muted">
            {data.filename} · {rows.length} эт. · Вертикали:{' '}
            {rows.reduce((n, r) => n + (data.verticals_m[r.view]?.length ?? 0), 0)}
          </p>
          <p className="mb-3 text-xs text-muted">
            Вертикали показаны условно до низа следующей плиты. Без неё видны только контуры.
          </p>
          <h3 className="mb-1 font-semibold">Контроль сборки</h3>
          <p className="mb-3 text-xs text-muted">
            Откройте PDF этажа, чтобы проверить наложение плит и вертикалей и сравнить соседние
            планы.
          </p>
          <table className="w-full text-right text-xs tabular-nums">
            <thead className="text-muted">
              <tr>
                <th className="text-left">Этаж</th>
                <th>мм</th>
                <th>Нетто, м²</th>
                <th>Объём, м³</th>
                <th>Контроль</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr
                  key={r.floor}
                  className={r === active ? 'bg-accent-soft text-accent' : 'border-t border-border'}
                >
                  <td className="text-left">
                    <button
                      className="w-full cursor-pointer py-2 text-left underline"
                      aria-pressed={r === active}
                      onClick={() => onChange(current, String(r.floor))}
                    >
                      {r.floor}
                    </button>
                  </td>
                  <td>{r.thickness_mm}</td>
                  <td>{fmt.format(r.area_m2)}</td>
                  <td>{fmt.format(r.volume_m3)}</td>
                  <td>
                    <Button
                      variant="ghost"
                      className="text-accent"
                      aria-label={`Контроль сборки · этаж ${r.floor}`}
                      onClick={() => onCheck(r)}
                    >
                      На PDF
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <details className="mt-4 border-t border-border pt-3 text-xs">
            <summary className="cursor-pointer font-medium">
              Исключённые виды по документу ({excluded.length})
            </summary>
            {excluded.map(([key, reasons]) => (
              <p key={key} className="my-2">
                <button
                  className="cursor-pointer text-accent underline"
                  onClick={() => onOpen(Number(key.split('.')[0]))}
                >
                  {key}
                </button>{' '}
                · {reasons.join(', ')}
              </p>
            ))}
          </details>
          <p className="mt-4 text-xs text-muted">
            Включены совмещённые планы с одной сеткой, проверенным масштабом, одной толщиной и
            подтверждёнными отметками. Вырезы учтены в площади нетто.
          </p>
          <p className="mt-2 text-xs text-muted" title={data.inputs_sha256}>
            Срез масок {data.snapshot_sha256.slice(0, 12)} · PDF {data.source_sha256.slice(0, 12)}
          </p>
        </aside>
      </div>
    </section>
  );
};
