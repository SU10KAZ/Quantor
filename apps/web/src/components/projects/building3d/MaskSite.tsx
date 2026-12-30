'use client';

import type {
  CadDraftHeightsRead,
  CadMaskSiteRead,
  CadSiteDraftRead,
  CadSiteLevelRead,
  CadVolumeViewRead,
} from '@quantor/api-client';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/ui';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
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
import { ifcExportHref } from '@/lib/project-sections';
import { useModelIfcEnabled } from '@/lib/cad/model-ifc-queries';
import { floorState, sheetRefOfPage } from '@/lib/cad/sheet-places';
import type { MaskLayer } from '@/lib/cad/slab-preview';
import { siteReviewGroups, type LevelSelection } from '@/lib/cad/site-review-groups';
import { prefersReducedMotion } from '@/lib/motion';
import { useTheme } from '@/lib/theme';

import { DraftHeightEditor } from './DraftHeightEditor';
import { MaskPlan } from './MaskPlan';
import { planTones } from './ModelColors';
import { useBuildingChrome } from './shell/building-chrome';
import { BuildingShell } from './shell/BuildingShell';
import { WholeCard } from './shell/WholeCard';
import { SiteLayers, type ISiteToggle } from './SiteLayers';
import { SiteLevelDetails } from './SiteLevelDetails';
import { SiteRail } from './SiteRail';
import { SiteReviewQueue } from './SiteReviewQueue';
import { useSnapshotUpload } from './useSnapshotUpload';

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

const NO_LEVELS: ReadonlySet<string> = new Set();
const pageOf = (view: string): number => Number(view.split('.')[0]);

/** Сборка объекта по листам КР: общая площадка, черновик одного тома или связка нескольких томов. */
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
  const { places, masksUnverified } = useBuildingChrome();
  const ifcEnabled = useModelIfcEnabled();
  const [measuring, setMeasuring] = useState(false);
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
  const [heightsDirty, setHeightsDirty] = useState(false);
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
  const tones = useMemo(() => planTones(plan), [plan]);
  const slab =
    active && (zone === 'all' || zone === active.zone) ? probes?.[active.slab_view] : undefined;
  const vertical =
    active?.vertical_view && (zone === 'all' || zone === (active.vertical_zone ?? active.zone))
      ? probes?.[active.vertical_view]
      : undefined;
  const activeHeight = active && heights?.levels[siteKey(active)];
  const host = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    try {
      viewer.current = createBuildingViewer(el, {
        reducedMotion: prefersReducedMotion(),
        onHover: (k) => viewer.current?.setStyle(selected.current, k),
        onSelect: (k) => {
          setKey(k);
          if (!k) {
            setPaired(false);
            setSolo(false);
            setTop(null);
          }
        },
        onOpenDetail: (k) => {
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
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  useEffect(() => {
    selected.current = isolated ? null : key;
    viewer.current?.setStyle(selected.current, null);
    viewer.current?.setExploded(exploded && !isolated);
  }, [key, exploded, isolated, plan]);
  useEffect(() => {
    viewer.current?.setMeasuring(measuring);
  }, [measuring, plan]);
  // Снимок для главной - только с исходного вида сборки: ничего не выбрано и не скрыто.
  const untouched =
    !failed &&
    // Отдельный черновик открывается одним уровнем: это не здание.
    !draft?.isolated &&
    !heightsDirty &&
    zone === 'all' &&
    layer === 'both' &&
    key === null &&
    !solo &&
    !paired &&
    top === null &&
    trial === !!site.trial &&
    !unresolved &&
    markIntervals &&
    estimates;
  useSnapshotUpload(
    viewer,
    untouched
      ? {
          version: `site:${site.job_id}:${draft?.key}:${heights?.version}:${heights?.inputs_sha256}`,
        }
      : null,
  );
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
  const showWhole = () => {
    clear();
    viewer.current?.fit();
  };
  const stateOf = (row: CadSiteLevelRead) =>
    floorState(
      places,
      [...new Set([row.slab_view, row.vertical_view])].flatMap((view) => {
        if (view === null) return [];
        const origin = origins?.get(view);
        if (origins) return origin ? [sheetRefOfPage(origin.revision_id, pageOf(origin.view))] : [];
        return [sheetRefOfPage(site.revision_id, pageOf(view))];
      }),
    );
  const nameOf = (row: CadSiteLevelRead) =>
    siteLevelName(row, !!probes?.[row.slab_view]?.patches?.length);
  const checkable = layer !== 'slabs';
  const shownToggles: readonly ISiteToggle[] = [
    ...(probes && !draft && checkable
      ? [
          {
            key: 'unresolved',
            label: 'Спорные стены и колонны',
            checked: unresolved,
            onChange: setUnresolved,
          },
        ]
      : []),
    ...(draft && checkable && candidates.size > 0
      ? [
          {
            key: 'estimates',
            label: `Пробные высоты, ${candidates.size}`,
            checked: estimates,
            onChange: setEstimates,
          },
        ]
      : []),
    ...(draft && layer === 'both' && !!intervals?.size && !isolated
      ? [
          {
            key: 'intervals',
            label: `Без высоты стен, ${intervals.size}`,
            checked: markIntervals,
            onChange: setMarkIntervals,
          },
        ]
      : []),
  ];
  const viewToggles: readonly ISiteToggle[] = failed
    ? []
    : [
        {
          key: 'exploded',
          label: 'Разнести этажи',
          checked: exploded && !isolated,
          disabled: !!isolated || measuring,
          onChange: setExploded,
        },
        ...(exploded && plan?.explodedLabels?.length
          ? [
              {
                key: 'labels',
                label: 'Подписи этажей на модели',
                checked: showLabels,
                onChange: setShowLabels,
              },
            ]
          : []),
      ];
  return (
    <BuildingShell
      label="Модель объекта по листам КР"
      current={active ? nameOf(active) : 'Всё здание'}
      unverified={masksUnverified}
      whole={active === undefined}
      onWhole={showWhole}
      measuring={measuring}
      onMeasure={
        failed
          ? undefined
          : () => {
              setExploded(false);
              setMeasuring(!measuring);
            }
      }
      rail={
        <SiteRail
          rows={rows}
          zone={zone}
          onZone={draft || origins ? null : chooseZone}
          title={draft?.title ?? null}
          heights={heights}
          estimated={estimates ? candidates : NO_LEVELS}
          unconfirmed={intervals}
          nameOf={nameOf}
          stateOf={stateOf}
          selectedKey={active ? siteKey(active) : null}
          onWhole={showWhole}
          onSelect={(row) => selectLevel(row)}
          onHover={(next) => viewer.current?.setStyle(selected.current, next)}
        />
      }
      stage={
        !plan ? (
          <div className="grid h-full place-content-center justify-items-center gap-3 p-4 text-center text-sm text-muted">
            В выбранном слое нет контуров
            <Button onClick={() => setLayer('both')}>Показать все конструкции</Button>
          </div>
        ) : failed ? (
          <div className="absolute inset-0 flex flex-col pt-[60px]">
            <p className="px-[var(--s-4)] text-center text-xs text-muted">
              WebGL недоступен, показан план. Этаж выберите в списке
            </p>
            <div className="min-h-0 flex-1">
              <MaskPlan plan={plan} />
            </div>
          </div>
        ) : (
          <div
            ref={host}
            role="img"
            aria-label="Объект в 3D"
            className={`absolute inset-0 cursor-grab overflow-hidden active:cursor-grabbing ${
              showLabels ? '' : '[&>[data-level-label]]:hidden'
            }`}
          />
        )
      }
      layers={
        <SiteLayers
          trial={site.trial && !draft ? trial : null}
          onTrial={(value) => {
            if (paired || top !== null) setLayer('both');
            setPaired(false);
            setTrial(value);
            setUnresolved(false);
            setTop(null);
          }}
          layer={layer}
          onLayer={(value) => {
            setPaired(false);
            setLayer(value);
            setTop(null);
          }}
          shown={shownToggles}
          view={viewToggles}
          tones={tones}
          note={
            <>
              {draft?.isolated ? 'Без общей привязки.' : `Общие оси по виду ${site.reference}.`}{' '}
              Высоты условные по планам и разрезам.{' '}
              {!draft &&
                (probes
                  ? `Неразобранные зоны показаны поверхностью. Проба ${site.trial?.sha256.slice(0, 10)}.`
                  : 'Плиты с перепадами показаны поверхностью на одной отметке.')}
            </>
          }
        />
      }
      download={
        ifcEnabled &&
        projectId && (
          <Link className="block p-5 text-accent" href={ifcExportHref(projectId)}>
            Выгрузка IFC по томам КР →
          </Link>
        )
      }
      setupDirty={heightsDirty}
      setup={
        draft &&
        projectId &&
        heights &&
        (active && activeHeight ? (
          <DraftHeightEditor
            key={`${siteKey(active)}:${heights.inputs_sha256}:${heights.version}`}
            projectId={projectId}
            draft={draft}
            row={active}
            heights={heights}
            state={activeHeight}
            onRebuild={() => setLayer('both')}
            onDirtyChange={setHeightsDirty}
          />
        ) : (
          <p className="p-[var(--s-5)] text-muted">
            Чтобы задать высоту стен и толщину плиты, выберите этаж на модели или в списке
          </p>
        ))
      }
      card={
        <>
          {active ? (
            <SiteLevelDetails
              key={siteKey(active)}
              active={active}
              place={draft ? draft.title : siteZones[active.zone]}
              state={stateOf(active)}
              draft={!!draft}
              slab={slab}
              vertical={vertical}
              peer={peer}
              together={together}
              isolated={!!isolated}
              failed={failed || !!draft?.isolated}
              top={top}
              onTop={(value) => {
                setPaired(false);
                setTop(value);
                setLayer(value === null ? 'both' : 'slabs');
                setSolo(true);
              }}
              onIsolate={(value) => {
                if (value) setSolo(true);
                else clear();
              }}
              onPair={() => {
                setSolo(true);
                setTop(null);
                setLayer(together ? 'both' : 'slabs');
                setPaired(!together);
              }}
              onOpen={(page) => {
                if (!origins) return onOpen(page);
                const origin = origins.get(active.slab_view);
                if (origin && pageOf(origin.view) === page) onOpen(page, origin.revision_id);
              }}
            />
          ) : (
            <WholeCard>
              <p className="text-sm text-muted">
                {origins
                  ? 'Проба по нескольким томам, вне подсчёта'
                  : draft?.isolated
                    ? 'Виды показаны отдельно, вне подсчёта'
                    : 'Проба, вне подсчёта'}
              </p>
              {estimates && candidates.size > 0 && layer !== 'slabs' && (
                <p className="text-xs text-muted">
                  <span className="mr-1 inline-block size-2 rounded-sm bg-[var(--site-thickening)]" />
                  Оранжевые стены: гипотеза до следующей плиты. Проверьте промежуточные покрытия на
                  листе.
                </p>
              )}
              {!!intervals?.size && markIntervals && layer === 'both' && (
                <p className="text-xs text-muted">
                  <span className="mr-1 inline-block size-2 rounded-sm bg-[var(--site-disputed)]" />
                  Полупрозрачная область: этаж без подтверждённой высоты стен и колонн. Нажмите на
                  неё, чтобы сверить с листом.
                </p>
              )}
            </WholeCard>
          )}
          <SiteReviewQueue
            key={JSON.stringify([
              projectId,
              site.revision_id,
              site.job_id,
              site.masks_sha256,
              heights?.inputs_sha256,
              trial,
            ])}
            groups={groups}
            onSelect={selectLevel}
            onOpen={onOpen}
            origins={origins}
            source={{
              projectId,
              revision: site.revision_id,
              job: site.job_id,
              masks: site.masks_sha256,
              inputs: heights?.inputs_sha256,
              trial,
            }}
          />
        </>
      }
    />
  );
};
