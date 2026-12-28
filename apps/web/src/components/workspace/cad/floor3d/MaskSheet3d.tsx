'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { createPortal } from 'react-dom';
import { MaskPlan } from '@/components/projects/building3d/SlabPreview';
import { Button, cx } from '@/components/ui';
import { MASK_BEAM_COLOR, readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import {
  maskView,
  schematicPlan,
  sheetViews,
  SHEET_WITH_BEAMS,
  UNASSIGNED_BEAMS,
} from '@/lib/cad/mask-sheet-plan';
import { classifyMonolithLayer } from '@/lib/cad/monolith-painter';
import { slabPlan } from '@/lib/cad/slab-preview';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { prefersReducedMotion } from '@/lib/motion';
import { useTheme } from '@/lib/theme';
import { useCompact } from '@/lib/use-compact';

import type { IWorkspaceCadMask3d } from '../types';
import { SCENE_3D_ROOT, Scene3dControls } from './Scene3dControls';

type Display = 'masks' | 'beams' | 'assembly';

const SELECT = 'rounded border border-border bg-surface p-2 text-text max-lg:min-h-[44px]';

export function MaskSheet3d({
  projectId,
  state,
}: {
  projectId: string;
  state: IWorkspaceCadMask3d;
}) {
  const { masks, layers, sheet, focusId } = state;
  const building = useBuildingMasks(projectId, true);
  const preview = building.data?.preview;
  const matching =
    preview?.revision_id === sheet.revision_id &&
    building.data?.sources.some(
      (s) => s.revision_id === sheet.revision_id && s.job_id === state.latestJob?.job_id,
    );
  const views = useMemo(() => (masks ? sheetViews(masks) : []), [masks]);
  const target = useMemo(
    () => (focusId ? masks?.elements.find((el) => el.id === focusId) : undefined),
    [focusId, masks],
  );
  const targetView = masks && target ? maskView(masks, target) : undefined;
  const focusView =
    targetView && views.includes(targetView)
      ? views.includes(SHEET_WITH_BEAMS)
        ? SHEET_WITH_BEAMS
        : targetView
      : undefined;
  const focusBeam = !!target && classifyMonolithLayer(target.element_class) === 'beam';
  const [display, setDisplay] = useState<Display>('masks');
  const [chosen, setChosen] = useState(focusView ?? '');
  const [level, setLevel] = useState('');
  const view = views.includes(chosen) ? chosen : views[0];
  // Маски могут прийти позже выбора. После перехода вид можно менять вручную.
  const [seen, setSeen] = useState({ focusId, focusView });
  if (seen.focusId !== focusId || seen.focusView !== focusView) {
    setSeen({ focusId, focusView });
    if (focusView && focusView !== view) {
      setChosen(focusView);
      setLevel('');
      setDisplay('masks');
    } else if (
      target &&
      ((focusBeam && display === 'assembly') || (!focusBeam && display === 'beams'))
    ) {
      setDisplay('masks');
    }
  }
  const floors = useMemo(
    () => (matching ? preview?.floors.filter((f) => f.view === view) : undefined),
    [matching, preview, view],
  );
  const row = useMemo(
    () => floors?.find((f) => String(f.floor) === level) ?? floors?.[0],
    [floors, level],
  );
  // В preview есть контуры в метрах от осей, но нет преобразования PDF → сборка.
  // Весь вид с балками строим по маскам, сборку этажа можно открыть отдельно.
  const hasRow = !!row;
  const scheme = useMemo(() => {
    if (!masks || !view) return null;
    if (
      hasRow &&
      (!layers.beam ||
        !masks.elements.some(
          (el) =>
            classifyMonolithLayer(el.element_class) === 'beam' && maskView(masks, el) === view,
        ))
    )
      return null;
    return schematicPlan(masks, view, layers);
  }, [masks, view, layers, hasRow]);
  const beamCount = useMemo(
    () => new Set(scheme?.floors[0]?.maskBeams?.map((beam) => beam.id)).size,
    [scheme],
  );
  const assembly = hasRow && (!beamCount || display === 'assembly');
  const context = scheme?.floors[0];
  const canIsolate = !!(context?.levels.length || context?.maskVerticals?.length);
  const onlyBeams = !!beamCount && canIsolate && display === 'beams';
  const plan = useMemo(() => {
    if (!masks || !view) return null;
    if (onlyBeams) return schematicPlan(masks, view, layers, true);
    if (!assembly || !row || !preview) return scheme;
    const elements =
      preview.verticals_m[view]?.filter((el) => layers[classifyMonolithLayer(el.kind)]) ?? [];
    if (!(layers.slab && preview.shapes_m[view]?.length) && !elements.length) return null;
    const assembled = slabPlan(
      { ...preview, verticals_m: { [view]: elements } },
      [row],
      layers.slab ? 'both' : 'verticals',
      true,
    );
    // У разных видов на листе может совпадать номер этажа.
    return { ...assembled, cameraKey: `${view}:${row.floor}` };
  }, [masks, view, row, preview, layers, scheme, onlyBeams, assembly]);
  const viewer = useRef<IBuildingViewer | null>(null);
  const [failed, setFailed] = useState(false);
  const narrow = useCompact();
  const [controlsOpen, setControlsOpen] = useState(false);
  const theme = useTheme();
  // Сцена живёт дольше рендера: выбор отдаётся в свежее состояние.
  const pick = useRef(state.onPickElement);
  useEffect(() => {
    pick.current = state.onPickElement;
  });
  const host = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    try {
      const scene = createBuildingViewer(element, {
        reducedMotion: prefersReducedMotion(),
        onSelect: () => {},
        onHover: () => {},
        onOpenDetail: () => {},
        onSelectElement: (id) => pick.current(id),
      });
      viewer.current = scene;
      return () => {
        scene.dispose();
        viewer.current = null;
      };
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  const floor = plan?.floors[0];
  // В сборке плита может быть общей, без id отдельных масок.
  const selectedId =
    focusId &&
    (floor?.maskBeams?.some((part) => part.id === focusId) ||
      (!failed &&
        (floor?.maskVerticals?.some((part) => part.id === focusId) ||
          (!floor?.hideSlab && floor?.levels.some((part) => part.id === focusId)))))
      ? focusId
      : null;
  useEffect(() => {
    viewer.current?.setElement(selectedId);
  }, [selectedId, plan]);
  const noTop = assembly && row?.vertical_top_mm === null;
  const note = (
    <p className={narrow ? undefined : 'border-b border-border bg-surface px-3 py-1 text-xs'}>
      {failed && 'WebGL недоступен. Показан план. '}
      {view === SHEET_WITH_BEAMS && 'Совмещение по PDF, без привязки балок к этажу. '}
      {view === UNASSIGNED_BEAMS && 'У этих балок нет привязки к виду. '}
      {beamCount > 0 && !assembly
        ? 'Высота балок и положение под плитой условные. Сечение сверяйте по PDF. Схема не меняет IFC и объёмы.'
        : !assembly
          ? 'Схема одного вида · высота и толщина условные, без расчёта объёмов.'
          : noTop
            ? 'Нет соседней плиты в сборке. Стены и колонны показаны контурами.'
            : 'Стены и колонны показаны до низа следующей плиты. Высота условная.'}
      {assembly && beamCount > 0 && ' Балки доступны на схеме по маскам.'}
    </p>
  );
  const controls = (
    <Scene3dControls
      compact={narrow}
      open={controlsOpen}
      onOpenChange={setControlsOpen}
      attention={[failed, noTop].filter(Boolean).length}
      wideClassName={
        state.guideTools
          ? 'flex min-h-11 items-center gap-3 overflow-x-auto whitespace-nowrap text-xs [&>*]:shrink-0'
          : 'flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-2 text-xs'
      }
      lead={
        state.guideTools ? null : (
          <strong className={narrow ? 'min-w-0 truncate text-xs' : undefined}>
            {beamCount && !assembly
              ? 'Условная схема по маскам'
              : `Лист ${sheet.page_index} · Контуры КР`}
          </strong>
        )
      }
    >
      <div
        className={
          narrow
            ? 'flex flex-none flex-wrap items-center gap-2 [&>select]:max-w-full [&>select]:text-base'
            : 'contents'
        }
      >
        {views.length > 1 && (
          <select
            aria-label="Вид плана"
            className={SELECT}
            value={view}
            onChange={(e) => {
              setChosen(e.target.value);
              setLevel('');
              setDisplay('masks');
            }}
          >
            {views.map((v) => (
              <option key={v} value={v}>
                {v === UNASSIGNED_BEAMS || v === SHEET_WITH_BEAMS ? v : `Вид ${v}`}
              </option>
            ))}
          </select>
        )}
        {beamCount > 0 && (hasRow || canIsolate) && (
          <select
            aria-label="Отображение конструкций"
            className={SELECT}
            value={assembly ? 'assembly' : onlyBeams ? 'beams' : 'masks'}
            onChange={(e) => {
              setDisplay(e.target.value as Display);
              setControlsOpen(false);
            }}
          >
            <option value="masks">Схема по маскам</option>
            {canIsolate && <option value="beams">Только балки</option>}
            {hasRow && <option value="assembly">Сборка этажа</option>}
          </select>
        )}
        {assembly && row && (
          <select
            aria-label="Этаж на листе"
            className={SELECT}
            value={row.floor}
            onChange={(e) => setLevel(e.target.value)}
          >
            {floors?.map((f) => (
              <option key={f.floor} value={f.floor}>
                Этаж {f.floor}
              </option>
            ))}
          </select>
        )}
        {beamCount > 0 && !assembly && (
          <span className="inline-flex items-center gap-1">
            <span
              aria-hidden="true"
              className="size-3 rounded-sm"
              style={{ backgroundColor: MASK_BEAM_COLOR }}
            />
            Балки · {beamCount}
          </span>
        )}
        {!!floor?.maskVerticals?.length && (
          <span>Стены и колонны · {floor.maskVerticals.length}</span>
        )}
        {!failed && plan && (
          <Button
            compact
            onClick={() => {
              viewer.current?.fit();
              setControlsOpen(false);
            }}
          >
            Вписать
          </Button>
        )}
      </div>
      {narrow && note}
    </Scene3dControls>
  );
  return (
    <section
      aria-label="3D листа по контурам КР"
      className={cx('absolute inset-0 z-20 flex min-h-0 flex-col bg-bg', narrow && SCENE_3D_ROOT)}
    >
      {state.guideTools ? createPortal(controls, state.guideTools) : controls}
      {!narrow
        ? note
        : beamCount > 0 &&
          !assembly && (
            <p className="bg-surface px-2 py-1 text-xs">Балки · высота и положение условные</p>
          )}
      {focusId && !selectedId && !state.masksLoading && !state.masksError && (
        <p role="status" className="bg-surface px-3 py-2 text-xs [overflow-wrap:anywhere]">
          Контур {focusId}
          {focusView && focusView !== view
            ? ` относится к виду ${focusView}`
            : focusBeam && !layers.beam
              ? ' скрыт в 3D. Включите слой «Балки».'
              : focusBeam && assembly && beamCount
                ? ' доступен в режиме «Схема по маскам».'
                : ' выделен только на плане'}
        </p>
      )}
      <div className="relative min-h-0 flex-1">
        {!plan ? (
          <p role="status" className="p-4 text-sm">
            {state.masksError ??
              (state.masksLoading
                ? 'Загрузка контуров…'
                : 'Нет видимых конструкций. Включите слои контуров КР.')}
          </p>
        ) : failed ? (
          <>
            <MaskPlan plan={plan} />
            {!!floor?.maskBeams?.length && (
              <MaskSheet3dBeamOverlay
                plan={plan}
                focusId={selectedId}
                onPick={state.onPickElement}
              />
            )}
          </>
        ) : (
          <div
            ref={host}
            role="img"
            aria-label="Модель листа"
            className="absolute inset-0 cursor-grab active:cursor-grabbing"
          />
        )}
      </div>
    </section>
  );
}

/** При отказе WebGL добавляем к MaskPlan выбираемые контуры балок в том же кадре. */
function MaskSheet3dBeamOverlay({
  plan,
  focusId,
  onPick,
}: {
  plan: ScenePlan;
  focusId: string | null;
  onPick: IWorkspaceCadMask3d['onPickElement'];
}) {
  const { width, depth } = plan.size;
  const pad = Math.max(width, depth) * 0.05;
  return (
    <svg
      className="absolute inset-0 h-full w-full"
      viewBox={`${-width / 2 - pad} ${-depth / 2 - pad} ${width + 2 * pad} ${depth + 2 * pad}`}
      aria-label="Балки по маскам КР"
    >
      {plan.floors[0]?.maskBeams?.map(({ id, shell, holes }, index) => (
        <path
          key={index}
          role="button"
          aria-label={`Балка ${id}`}
          aria-pressed={id === focusId}
          tabIndex={0}
          className="cursor-pointer"
          fill={id === focusId ? 'var(--cad-pick)' : MASK_BEAM_COLOR}
          fillRule="evenodd"
          stroke="var(--text)"
          vectorEffect="non-scaling-stroke"
          d={[shell, ...holes]
            .map((ring) => `M${ring.map(([x, y]) => `${x} ${-y}`).join('L')}Z`)
            .join(' ')}
          onClick={() => onPick(id)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              onPick(id);
            }
          }}
        />
      ))}
    </svg>
  );
}
