'use client';

import type {
  CadDraftHeightsRead,
  CadMaskSiteRead,
  CadSiteDraftRead,
  CadVolumeViewRead,
} from '@quantor/api-client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button, cx, SegmentedControl, StatusBadge } from '@/components/ui';
import { IconChevronRight, IconQueue, IconSettings } from '@/components/ui/icons';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { readSiteColors, siteTokens, type SiteTone } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import {
  hasHeightEstimate,
  inZone,
  sharedSlab,
  siteKey,
  siteLevelName,
  sitePlan,
  siteZones,
  unconfirmedIntervals,
  withDraftHeights,
  type SiteZone,
} from '@/lib/cad/mask-site';
import type { MaskLayer } from '@/lib/cad/slab-preview';
import { siteReviewGroups, type LevelSelection } from '@/lib/cad/site-review-groups';
import { useTheme } from '@/lib/theme';

import { modelSelect, ModelViewTools } from './ModelViewTools';
import { DraftHeightEditor } from './DraftHeightEditor';
import { SiteLevelDetails } from './SiteLevelDetails';
import { SiteReviewQueue } from './SiteReviewQueue';
import { MaskLayerSelect, MaskPlan } from './SlabPreview';

interface IMaskSiteProps {
  site: CadMaskSiteRead;
  draft?: CadSiteDraftRead;
  projectId?: string;
  heights?: CadDraftHeightsRead;
  zone: SiteZone;
  onZone: (zone: SiteZone) => void;
  origins?: ReadonlyMap<string, CadVolumeViewRead>;
  onOpen: (page: number, revision?: string) => void;
}

const legend: Record<SiteTone, string> = {
  slab: 'Плиты К1',
  towerAlt: 'Плиты К2',
  podium: 'Стилобат',
  underground: 'Подземные плиты',
  monolith: 'Стены и колонны',
  addition: 'Добавленные опоры',
  disputed: 'Спорные вертикали',
  estimate: 'Гипотеза до следующей плиты',
  edited: 'Высота задана вручную',
  thickening: 'Утолщения',
  assumed: 'Условная толщина или отметка',
  surface: 'Без толщины',
  opening: 'Уточнённые вырезы',
  lower: 'Нижняя зона / техподполье',
  step: 'Перепад',
  upper: 'Верхняя зона',
  parking: 'Повышенный участок',
  mezzanine: 'Основная отметка',
};

const zones = (Object.keys(siteZones) as SiteZone[]).map((value) => ({
  value,
  label: siteZones[value],
}));
type Panel = 'levels' | 'layers';

export const MaskSite = ({
  site: original,
  draft,
  projectId,
  heights,
  zone,
  onZone,
  origins,
  onOpen,
}: IMaskSiteProps) => {
  const site = useMemo(() => withDraftHeights(original, heights), [original, heights]);
  const [panel, setPanel] = useState<Panel | null>(null);
  const contents = useRef<HTMLDivElement>(null);
  const [layer, setLayer] = useState<MaskLayer>('both');
  const [key, setKey] = useState<string | null>(null);
  const [solo, setSolo] = useState(false);
  const [paired, setPaired] = useState(false);
  const [trial, setTrial] = useState(!!site.trial);
  const [unresolved, setUnresolved] = useState(false);
  const [markIntervals, setMarkIntervals] = useState(true);
  const [estimates, setEstimates] = useState(true);
  const { intervals, candidates } = useMemo(() => {
    const gaps = draft && !draft.isolated ? unconfirmedIntervals(site) : undefined;
    const candidates = new Set<string>();
    for (const row of site.levels) {
      const k = siteKey(row);
      const state = heights?.levels[k];
      if (!state || !row.vertical_view) continue;
      const count = Object.keys(state.parts_mm).length;
      const total = site.views[row.vertical_view]?.verticals_m.length ?? 0;
      if (count === total) gaps?.delete(k);
      if (hasHeightEstimate(state) && count < total) {
        candidates.add(k);
        if (estimates) gaps?.delete(k);
      }
    }
    return { intervals: gaps, candidates };
  }, [draft, site, heights, estimates]);
  const [top, setTop] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [showLabels, setShowLabels] = useState(true);
  const theme = useTheme();
  const viewer = useRef<IBuildingViewer | null>(null);
  const selected = useRef<string | null>(null);
  const rows = useMemo(() => site.levels.filter((r) => inZone(r, zone)), [site, zone]);
  const groups = useMemo(
    () => siteReviewGroups({ ...site, levels: rows }, heights, trial),
    [site, rows, heights, trial],
  );
  const selectLevel: LevelSelection = (r, supportId) => {
    if (supportId) setUnresolved(true);
    setPaired(false);
    setKey(siteKey(r));
    setTop(null);
    setLayer('both');
    setSolo(!!r.separate || !!supportId);
  };
  const active =
    rows.find((r) => siteKey(r) === key) ?? (failed || draft?.isolated ? rows[0] : undefined);
  const peer =
    trial && active && !failed && zone !== 'podium' ? sharedSlab(site, active) : undefined;
  const together = !!peer && paired;
  const isolated =
    active && (draft?.isolated || solo || failed || active.separate)
      ? `${active.slab_view}:${active.top_mm}`
      : null;
  const peerKey = together ? `${peer.slab_view}:${peer.top_mm}` : null;
  const plan = useMemo(
    () =>
      sitePlan(
        site,
        zone,
        layer,
        peerKey && isolated ? [isolated, peerKey] : isolated,
        trial,
        unresolved,
        top,
        markIntervals ? intervals : undefined,
        heights,
        estimates,
      ),
    [
      site,
      zone,
      layer,
      isolated,
      trial,
      unresolved,
      top,
      peerKey,
      markIntervals,
      intervals,
      heights,
      estimates,
    ],
  );
  const probes = trial ? site.trial?.views : undefined;
  const tones = useMemo(() => {
    const visible = new Set<SiteTone>();
    for (const floor of plan?.floors ?? []) {
      for (const level of floor.levels) visible.add(level.tone ?? 'slab');
      for (const wall of floor.maskVerticals ?? []) visible.add(wall.probe ?? 'monolith');
    }
    return [...visible];
  }, [plan]);
  const slab =
    active && (zone === 'all' || zone === active.zone) ? probes?.[active.slab_view] : undefined;
  const vertical =
    active?.vertical_view && (zone === 'all' || zone === (active.vertical_zone ?? active.zone))
      ? probes?.[active.vertical_view]
      : undefined;
  const activeHeight = active && heights?.levels[siteKey(active)];
  useEffect(() => {
    if (contents.current) contents.current.scrollTop = 0;
  }, [panel, key]);
  const host = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    try {
      viewer.current = createBuildingViewer(el, {
        reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
        onHover: (k) => viewer.current?.setStyle(selected.current, k),
        onSelect: (k) => {
          setKey(k);
          if (k) setPanel('levels');
          if (!k) {
            setPaired(false);
            setSolo(false);
            setTop(null);
          }
        },
        onOpenDetail: (k) => {
          setPanel('levels');
          setPaired(false);
          setKey(k);
          setSolo(true);
        },
      });
    } catch {
      setFailed(true);
    }
    return () => {
      viewer.current?.dispose();
      viewer.current = null;
    };
  }, []);
  useEffect(() => {
    viewer.current?.setPlan(plan, readSiteColors());
  }, [plan]);
  useEffect(() => {
    viewer.current?.setColors(readSiteColors());
  }, [theme]);
  useEffect(() => {
    selected.current = isolated ? null : key;
    viewer.current?.setStyle(selected.current, null);
    viewer.current?.setExploded(exploded && !isolated);
  }, [key, exploded, isolated, plan]);
  const clear = () => {
    if (paired || top !== null) setLayer('both');
    setPaired(false);
    setSolo(false);
    setTop(null);
    setKey(null);
  };
  const chooseZone = (value: SiteZone) => {
    clear();
    setLayer('both');
    onZone(value);
  };
  const panels = [
    { value: 'levels', label: `Уровни · ${rows.length}`, icon: <IconQueue /> },
    { value: 'layers', label: 'Слои и цвета', icon: <IconSettings /> },
  ] as const;
  return (
    <section
      aria-label="Общая модель по маскам КР"
      className="flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden"
    >
      <div className="relative isolate flex min-h-64 min-w-0 flex-1 flex-col lg:min-h-0">
        <div className="pointer-events-none relative z-10 flex flex-wrap items-center justify-between gap-1 p-2 md:p-3">
          {draft &&
          layer !== 'slabs' &&
          (candidates.size || (intervals?.size && !isolated && layer === 'both')) ? (
            <div className="pointer-events-auto flex flex-wrap gap-1">
              {candidates.size > 0 && (
                <label className="flex cursor-pointer items-center gap-2 rounded bg-surface/90 px-2 py-1 text-xs">
                  <input
                    type="checkbox"
                    className="accent-[var(--site-thickening)]"
                    checked={estimates}
                    onChange={(e) => setEstimates(e.target.checked)}
                  />
                  Пробные высоты · {candidates.size}
                </label>
              )}
              {!!intervals?.size && !isolated && layer === 'both' && (
                <label className="pointer-events-auto flex cursor-pointer items-center gap-2 rounded bg-surface/90 px-2 py-1 text-xs">
                  <input
                    type="checkbox"
                    className="accent-[var(--site-disputed)]"
                    checked={markIntervals}
                    onChange={(e) => setMarkIntervals(e.target.checked)}
                  />
                  Без высоты стен · {intervals.size}
                </label>
              )}
            </div>
          ) : origins ? (
            <span className="text-xs text-muted">
              Межтомовая проба · выберите уровень для сверки с исходным PDF
            </span>
          ) : draft ? (
            <span className="text-xs text-muted">
              {draft.isolated ? 'Виды показаны отдельно' : 'Выберите уровень для сверки с PDF'}
            </span>
          ) : (
            <>
              <SegmentedControl
                label="Часть здания"
                className="pointer-events-auto bg-surface shadow-[var(--shadow-1)] max-md:hidden"
                value={zone}
                options={zones}
                onChange={chooseZone}
              />
              <select
                aria-label="Часть здания"
                className={`${modelSelect} pointer-events-auto flex-1 md:hidden`}
                value={zone}
                onChange={(e) => {
                  const next = zones.find((z) => z.value === e.target.value);
                  if (next) chooseZone(next.value);
                }}
              >
                {zones.map(({ value, label }) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </>
          )}
          <StatusBadge tone="warning" dot={false}>
            {draft || probes ? 'Проба' : 'Обзор'} · вне подсчёта
          </StatusBadge>
        </div>
        <div
          className={
            failed || !plan
              ? 'relative min-h-0 flex-1'
              : 'absolute inset-x-0 inset-y-8 z-0 md:inset-y-3'
          }
        >
          {!plan ? (
            <div className="grid h-full place-content-center justify-items-center gap-3 p-4 text-sm text-muted">
              В выбранном слое нет контуров.
              <Button onClick={() => setPanel('layers')}>Выбрать слой</Button>
              {isolated && !failed && !draft?.isolated && (
                <Button variant="ghost" onClick={clear}>
                  Назад к сборке
                </Button>
              )}
            </div>
          ) : failed ? (
            <MaskPlan plan={plan} />
          ) : (
            <div
              ref={host}
              role="img"
              aria-label="Объект в 3D"
              className={`absolute inset-0 cursor-grab overflow-hidden active:cursor-grabbing ${
                showLabels ? '' : '[&>[data-level-label]]:hidden'
              }`}
            />
          )}
        </div>
        {failed && (
          <p className="p-3 text-center text-xs text-muted">
            WebGL недоступен. Выберите план в списке уровней.
          </p>
        )}
        {!failed && plan && (
          <ModelViewTools
            exploded={exploded && !isolated}
            onExplode={isolated ? undefined : () => setExploded(!exploded)}
            onBack={isolated && !draft?.isolated ? clear : undefined}
            onFit={() => viewer.current?.fit()}
            labels={showLabels}
            onLabels={
              exploded && plan.explodedLabels?.length ? () => setShowLabels(!showLabels) : undefined
            }
          />
        )}
      </div>
      <aside
        aria-label="Параметры модели"
        className="flex min-h-0 shrink-0 flex-col border-t border-border bg-surface text-sm max-lg:max-h-[max(9rem,calc(100%-16rem))] lg:w-80 lg:border-t-0 lg:border-l"
      >
        <div className="hidden border-b border-border p-3 lg:block">
          <SegmentedControl<Panel>
            label="Панель модели"
            className="[&>button]:flex-1"
            options={panels}
            value={panel ?? 'levels'}
            onChange={setPanel}
          />
        </div>
        <div className="grid shrink-0 grid-cols-2 gap-1 p-1 lg:hidden">
          {panels.map(({ value, label, icon }) => (
            <Button
              key={value}
              variant="ghost"
              icon={icon}
              aria-expanded={panel === value}
              className="aria-expanded:bg-accent-soft aria-expanded:text-accent"
              onClick={() => setPanel(panel === value ? null : value)}
            >
              {label}
              <IconChevronRight
                className={cx('size-4', panel === value ? 'rotate-90' : '-rotate-90')}
              />
            </Button>
          ))}
        </div>
        <div
          ref={contents}
          className={cx(
            'overflow-y-auto overscroll-contain max-lg:h-[34dvh] lg:flex-1',
            !panel && 'max-lg:hidden',
          )}
        >
          {panel === 'layers' ? (
            <div className="space-y-4 p-4">
              {site.trial && !draft && (
                <div>
                  <h3 className="mb-2 font-medium">Версия модели</h3>
                  <SegmentedControl
                    label="Версия модели"
                    className="bg-bg [&>button]:flex-1"
                    options={[
                      { value: 'trial', label: 'Пробная' },
                      { value: 'source', label: 'Исходная' },
                    ]}
                    value={trial ? 'trial' : 'source'}
                    onChange={(value) => {
                      if (paired || top !== null) setLayer('both');
                      setPaired(false);
                      setTrial(value === 'trial');
                      setUnresolved(false);
                      setTop(null);
                    }}
                  />
                </div>
              )}
              <div className="grid gap-2">
                <h3 className="font-medium">Конструкции</h3>
                <MaskLayerSelect
                  layer={layer}
                  onChange={(value) => {
                    setPaired(false);
                    setLayer(value);
                    setTop(null);
                  }}
                />
                {probes && !draft && layer !== 'slabs' && (
                  <label className="flex min-h-8 cursor-pointer items-center gap-2 max-md:min-h-11">
                    <input
                      type="checkbox"
                      className="size-4 accent-accent"
                      checked={unresolved}
                      onChange={(e) => setUnresolved(e.target.checked)}
                    />
                    Спорные вертикали
                  </label>
                )}
              </div>
              {!!tones.length && (
                <div className="grid gap-2 border-t border-border pt-3">
                  <h3 className="font-medium">Цвета на модели</h3>
                  {tones.map((tone) => (
                    <span className="inline-flex items-center gap-2" key={tone}>
                      <span
                        className="size-3 rounded-sm"
                        style={{ backgroundColor: `var(${siteTokens[tone]})` }}
                      />
                      {legend[tone]}
                    </span>
                  ))}
                </div>
              )}
              <p className="border-t border-border pt-3 text-xs text-muted">
                {draft?.isolated ? 'Без общей привязки.' : `Общие оси по виду ${site.reference}.`}{' '}
                Высоты условные по планам и разрезам.{' '}
                {draft
                  ? 'Для замечания выберите уровень и откройте лист плиты или вертикалей.'
                  : probes
                    ? `Неразобранные зоны показаны поверхностью. Проба ${site.trial?.sha256.slice(0, 10)}.`
                    : 'Плиты с перепадами показаны поверхностью на одной отметке.'}
              </p>
            </div>
          ) : (
            <>
              {active && (
                <SiteLevelDetails
                  key={siteKey(active)}
                  active={active}
                  draft={!!draft}
                  slab={slab}
                  vertical={vertical}
                  peer={peer}
                  together={together}
                  isolated={!!isolated}
                  failed={failed}
                  top={top}
                  onTop={(value) => {
                    setPaired(false);
                    setTop(value);
                    setLayer(value === null ? 'both' : 'slabs');
                    setSolo(true);
                  }}
                  onIsolate={() => setSolo(true)}
                  onPair={() => {
                    setSolo(true);
                    setTop(null);
                    setLayer(together ? 'both' : 'slabs');
                    setPaired(!together);
                  }}
                  onClear={clear}
                  onOpen={(page) => {
                    if (!origins) return onOpen(page);
                    const origin = origins.get(active.slab_view);
                    if (origin && Number(origin.view.split('.')[0]) === page)
                      onOpen(page, origin.revision_id);
                  }}
                />
              )}
              {active && draft && projectId && heights && activeHeight && (
                <DraftHeightEditor
                  key={`${siteKey(active)}:${heights.inputs_sha256}:${heights.version}`}
                  projectId={projectId}
                  draft={draft}
                  row={active}
                  heights={heights}
                  state={activeHeight}
                  onRebuild={() => setLayer('both')}
                />
              )}
              {estimates && candidates.size > 0 && layer !== 'slabs' && !active && (
                <p className="px-4 pt-3 text-xs text-muted">
                  <span className="mr-1 inline-block size-2 rounded-sm bg-[var(--site-thickening)]" />
                  Оранжевые стены — гипотеза до следующей плиты. Проверьте промежуточные покрытия на
                  PDF.
                </p>
              )}
              {!failed && !active && (
                <p className="hidden px-4 pt-3 text-xs text-muted lg:block">
                  Выберите уровень здесь или на модели. Двойной щелчок откроет его отдельно.
                </p>
              )}
              {!!intervals?.size && markIntervals && !isolated && layer === 'both' && (
                <p className="px-4 pt-3 text-xs text-muted">
                  <span className="mr-1 inline-block size-2 rounded-sm bg-[var(--site-disputed)]" />
                  Полупрозрачная область обозначает этаж без подтверждённой высоты стен и колонн.
                  Нажмите на неё для сверки с PDF.
                </p>
              )}
              <SiteReviewQueue groups={groups} onSelect={selectLevel} />
              {(['underground', 'podium', 'tower'] as const).map((group) => {
                const list = rows.filter((r) => (zone === 'all' ? r.zone : zone) === group);
                if (!list.length) return null;
                return (
                  <div key={group} className="py-2">
                    <h3 className="px-4 py-1.5 font-semibold">
                      {draft ? draft.title : siteZones[group]}
                    </h3>
                    {list.map((r) => {
                      const status = heights?.levels[siteKey(r)];
                      const changed = status && Object.keys(status.parts_mm).length;
                      return (
                        <button
                          type="button"
                          key={siteKey(r)}
                          aria-pressed={active === r}
                          className="flex min-h-[var(--h-row)] w-full cursor-pointer items-center justify-between gap-2 px-4 py-1 text-left hover:bg-surface-muted aria-pressed:bg-accent-soft aria-pressed:text-accent"
                          onClick={() => selectLevel(r)}
                        >
                          <span>
                            {siteLevelName(r, !!probes?.[r.slab_view]?.patches?.length)}
                            {status?.can_undo && (
                              <span className="block text-xs text-success">
                                {changed ? `Задано по контурам: ${changed}` : 'Есть правка'}
                              </span>
                            )}
                            {candidates.has(siteKey(r)) && estimates ? (
                              <span className="block text-xs text-warning">
                                Пробная высота · {status?.suggested_mm} мм
                              </span>
                            ) : (
                              intervals?.has(siteKey(r)) && (
                                <span className="block text-xs text-warning">
                                  Высота на проверке
                                </span>
                              )
                            )}
                          </span>
                          <span className="shrink-0 text-xs text-muted tabular-nums">
                            {formatElevation(r.top_mm)} м
                          </span>
                        </button>
                      );
                    })}
                  </div>
                );
              })}
            </>
          )}
        </div>
      </aside>
    </section>
  );
};
