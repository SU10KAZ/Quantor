'use client';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import Link from 'next/link';
import { useQueryClient } from '@tanstack/react-query';
import dynamic from 'next/dynamic';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, use, useEffect, useMemo } from 'react';

import { TopBar } from '@/components/shell/TopBar';
import { Button, EmptyState, SkeletonRows } from '@/components/ui';
import { BuildingBar } from '@/components/projects/building3d/BuildingBar';
import { BuildingMenu, type IBuildingModel } from '@/components/projects/building3d/BuildingMenu';
import { BuildingPicker } from '@/components/projects/building3d/BuildingPicker';
import type { IBuildingViewerSelection } from '@/components/projects/building3d/BuildingViewer';
import { BuildingViewerLazy } from '@/components/projects/building3d/BuildingViewerLazy';
import { MaskSheets } from '@/components/projects/building3d/MaskSheets';
import { MonolithSourceReport } from '@/components/projects/building3d/MonolithSourceReport';
import { MonolithVolumes } from '@/components/projects/building3d/MonolithVolumes';
import {
  BuildingChromeContext,
  type IBuildingChrome,
} from '@/components/projects/building3d/shell/building-chrome';
import { cadAccess } from '@/lib/cad/access';
import {
  building3dKeys,
  resolveSheetPosition,
  useCadBuilding3dWalls,
} from '@/lib/cad/building3d-queries';
import { viewKeyParams } from '@/lib/cad/building3d-view-key';
import { BuildingTabs } from '@/components/projects/building3d/BuildingTabs';
import { isIfcEnabled } from '@/lib/project-sections';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { useMonolithVolumes } from '@/lib/cad/monolith-volumes';
import { sheetSources } from '@/lib/cad/sheet-building';
import { sheetBuildingKey } from '@/lib/cad/sheet-building-queries';
import { sheetPlaces } from '@/lib/cad/sheet-places';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { volumeAssembly } from '@/lib/cad/volume-assembly';
import { projectFloorsKey, useProjectFloors } from '@/lib/overview/queries';
import { useHasPermission } from '@/lib/session';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useFeatures, useMeta, useProject } from '@/lib/queries';
import { useTenderExchangeEnabled } from '@/lib/tender/layers';

const SlabPreview = dynamic(
  () => import('@/components/projects/building3d/SlabPreview').then((m) => m.SlabPreview),
  { ssr: false, loading: () => <SkeletonRows rows={6} /> },
);
const MaskSite = dynamic(
  () => import('@/components/projects/building3d/MaskSite').then((m) => m.MaskSite),
  { ssr: false, loading: () => <SkeletonRows rows={6} /> },
);
const SheetBuilding = dynamic(
  () => import('@/components/projects/building3d/SheetBuilding').then((m) => m.SheetBuilding),
  { ssr: false, loading: () => <SkeletonRows rows={6} /> },
);

const ProjectIfc = dynamic(
  () => import('@/components/projects/ProjectIfc').then((m) => m.ProjectIfc),
  { ssr: false, loading: () => <SkeletonRows rows={6} /> },
);

/**
 * Общая модель по КР. АР доступен как источник для сверки и работы с листом.
 * С обменом расчётами (`tender.exchange`) есть ещё «ВИС (ЭОМ СС)» и модель по листам АР, на которой стоят сети:
 * корпус (`group`, `all` - весь объект), этаж и детальный вид живут в адресе (`?source=mep&group=…&floor=…&detail=1`).
 * Ссылка с листа-источника несёт `view_key` вида: после загрузки этажей она меняется на адрес этажа.
 */
interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const SHELL = 'min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-7)]';

const Building3dPage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const meta = useMeta();
  const features = useFeatures();
  const access = cadAccess(meta.isSuccess, features);
  const checking = searchParams.get('check') === '1';
  const exporting = searchParams.get('download') === 'ifc';
  const ifc = checking || exporting;
  const volume = searchParams.get('volume');
  const frame =
    searchParams.get('frame') === 'building' || (ifc && searchParams.get('frame') !== 'volume')
      ? 'building'
      : 'volume';
  const project = useProject(projectId);
  const source = searchParams.get('source');
  const quantities = source === 'monolith';
  const comparing = source === 'compare';
  // Разделы со своим запросом: ни маски, ни стены здания им не нужны.
  const standalone = quantities || comparing || ifc;
  useMonolithVolumes(projectId, access === 'open' && !standalone);
  const masks = useBuildingMasks(projectId, access === 'open' && !standalone);
  const preview = masks.data?.preview;
  const assemblyHolds = Object.entries(masks.data?.assembly_holds ?? {});
  const drafts = masks.data?.drafts ?? [];
  const assemblyGrid = searchParams.get('assembly');
  const combined = useMemo(() => {
    const entry = masks.data?.assemblies?.find((a) => a.grid === assemblyGrid);
    return entry && masks.data ? volumeAssembly(entry, masks.data.sources) : undefined;
  }, [masks.data, assemblyGrid]);
  const draftKey = searchParams.get('draft');
  const draft = combined
    ? undefined
    : draftKey
      ? drafts.find((item) => item.key === draftKey)
      : masks.data?.site
        ? undefined
        : drafts[0];
  const site = combined?.site ?? draft?.site ?? masks.data?.site;
  const zone = draft || combined ? 'all' : searchParams.get('zone');
  const selectedSource = volume && masks.data?.sources.some((s) => s.revision_id === volume);
  const hasSources = Boolean(masks.data?.sources.length);
  // Сети стоят на модели по листам АР. Без выбора она открывается по ссылке на этаж и когда томов КР в проекте нет.
  const canShowMep = useTenderExchangeEnabled();
  const mep = !standalone && source === 'mep' && canShowMep;
  const viewKey = searchParams.get('view_key');
  const sheetLink = ['group', 'floor', 'detail', 'view_key'].some((key) => searchParams.has(key));
  // Список томов КР не прочитался ни разу - тоже АР: сообщение об ошибке стоит над моделью.
  const withoutKr = masks.data ? !hasSources && !preview && !site : masks.isError;
  const bySheets =
    !standalone &&
    canShowMep &&
    (mep || source === 'sheets' || (source === null && (sheetLink || withoutKr)));
  const showMasks = !standalone && !bySheets;
  // Общая сцена по умолчанию. Явные ссылки на площадку и поэтажную проверку сохраняют свой вид.
  const floorView = Boolean(
    preview && ['grid', 'level', 'stairs'].some((k) => searchParams.has(k)),
  );
  const showSite = Boolean(
    !selectedSource &&
    site &&
    !floorView &&
    (!hasSources || combined || draftKey || searchParams.has('zone')),
  );
  const showPreview = Boolean(
    !selectedSource && preview && !showSite && (floorView || !hasSources),
  );
  const volumes = useMemo(() => (masks.data ? sheetSources(masks.data.sources) : []), [masks.data]);
  const hasModel = Boolean(preview || site || volumes.length);
  const showList = searchParams.get('list') === '1' || !hasModel;
  const choosing = masks.isPending && showMasks;
  const walls = useCadBuilding3dWalls(projectId, access === 'open' && bySheets);
  const floors = walls.data?.floors;
  const search = searchParams.toString();
  useEffect(() => {
    if (viewKey === null || floors === undefined) return;
    const query = viewKeyParams(search, floors, viewKey).toString();
    router.replace(query === '' ? pathname : `${pathname}?${query}`, { scroll: false });
  }, [viewKey, floors, search, pathname, router]);
  const states = useProjectFloors(projectId, access === 'open' && !ifc);
  const places = useMemo(() => sheetPlaces(states.data), [states.data]);
  const canWrite = useHasPermission('document.upload');
  const openSheet = useOpenSheet(projectId);

  const selection: IBuildingViewerSelection = {
    group: searchParams.get('group'),
    floor: searchParams.get('floor'),
    detail: searchParams.get('detail') === '1',
  };

  const changeSelection = (next: IBuildingViewerSelection): void => {
    const params = new URLSearchParams(searchParams.toString());
    if (next.group === null) params.delete('group');
    else params.set('group', next.group);
    if (next.floor === null) params.delete('floor');
    else params.set('floor', next.floor);
    if (next.floor !== null && next.detail) params.set('detail', '1');
    else params.delete('detail');
    // Выбора конструкций на общем виде больше нет: старая ссылка с `construction` его не тянет.
    params.delete('construction');
    const query = params.toString();
    router.replace(query === '' ? pathname : `${pathname}?${query}`, { scroll: false });
  };

  const openFloor = async (floor: CadBuilding3dFloorRead): Promise<void> => {
    const position = await resolveSheetPosition(queryClient, floor.revision_id, floor.page_index);
    router.push(
      workspaceCadHref(projectId, {
        revision: floor.revision_id,
        position,
        job: floor.job_id,
        view: floor.view,
      }),
    );
  };

  const openMaskPage = async (
    page: number,
    revision = preview?.revision_id,
    mode: 'plan' | '3d' = 'plan',
  ) => {
    if (!revision) return;
    const position = await resolveSheetPosition(queryClient, revision, page - 1);
    router.push(
      workspaceCadHref(projectId, {
        revision,
        position,
        job: null,
        view: null,
        mode,
      }),
    );
  };

  const shown = { id: projectId, name: project.data?.name };
  const bar = (
    <>
      <TopBar project={shown} section="building" />
      {access === 'open' && isIfcEnabled(features) && (
        <BuildingTabs
          projectId={projectId}
          volume={volume}
          frame={frame}
          checking={checking}
          exporting={exporting}
        />
      )}
    </>
  );

  if (access === 'hidden') {
    return (
      <>
        <TopBar project={shown} ownHeading />
        <main className={SHELL}>
          <EmptyState title="Страница не найдена" />
        </main>
      </>
    );
  }

  if (ifc)
    return (
      <>
        {bar}
        <main
          key={checking ? 'check' : 'export'}
          className="q-ifc-page touch-scope min-h-0 flex-1 overflow-y-auto"
        >
          {access === 'pending' ? (
            <SkeletonRows rows={6} />
          ) : isIfcEnabled(features) ? (
            <ProjectIfc
              key={JSON.stringify([projectId, checking, volume])}
              checking={checking}
              projectId={projectId}
            />
          ) : (
            <p role="status">Выгрузка IFC недоступна</p>
          )}
        </main>
      </>
    );
  // Снимок модели по листам АР - запасной: тома КР бывают, а модель по ним не построилась.
  const spare = bySheets && source === 'sheets' && searchParams.size === 1;
  const ownView =
    !masks.isError &&
    !standalone &&
    !mep &&
    source !== 'sheets' &&
    !sheetLink &&
    !['volume', 'grid', 'assembly', 'draft', 'zone', 'list', 'level', 'stairs'].some((k) =>
      searchParams.has(k),
    );
  const open = (query: string): void => router.replace(`${pathname}?${query}`, { scroll: false });
  const models: IBuildingModel[] = [];
  if (hasSources) models.push({ key: 'masks', label: 'Всё здание', query: 'source=masks' });
  if (site || masks.data?.assemblies?.length) {
    const grid = assemblyGrid ?? masks.data?.assemblies?.[0]?.grid;
    models.push({
      key: 'site',
      label: 'Схема площадки',
      query:
        grid && (combined || !site)
          ? `source=masks&assembly=${encodeURIComponent(grid)}`
          : 'source=masks&zone=all',
    });
  }
  if (preview)
    models.push({
      key: 'floors',
      label: 'Поэтажный расчёт',
      query: `source=masks&grid=${encodeURIComponent(preview.floors[0]?.grid ?? '')}`,
    });
  if (canShowMep)
    models.push(
      { key: 'sheets', label: 'Модель по листам АР', query: 'source=sheets' },
      { key: 'mep', label: 'ВИС (ЭОМ СС)', query: 'source=mep' },
    );
  const listed = showMasks && showList;
  const missing =
    (draftKey && !draft) ||
    (assemblyGrid && !combined) ||
    (volume && !showList && !masks.data?.sources.some((item) => item.revision_id === volume));
  const inShell = bySheets || (showMasks && !choosing && !listed && !masks.isError && !missing);
  let shownModel: IBuildingModel['key'] | null = null;
  if (bySheets) shownModel = mep ? 'mep' : 'sheets';
  else if (inShell) shownModel = showSite ? 'site' : showPreview ? 'floors' : 'masks';
  // «Модель по листам АР» и «ВИС» - одно здание: корпус и этаж при переходе остаются.
  const openModel = (query: string): void => {
    const params = new URLSearchParams(query);
    if (!bySheets || !['sheets', 'mep'].includes(params.get('source') ?? '')) {
      open(query);
      return;
    }
    for (const key of ['group', 'floor']) {
      const value = searchParams.get(key);
      if (value !== null) params.set(key, value);
    }
    open(params.toString());
  };
  const menu = (
    <BuildingMenu
      models={models}
      active={shownModel}
      hasSheets={hasSources}
      refreshing={masks.isFetching}
      onOpen={openModel}
      onRefresh={() => {
        void masks.refetch();
        void queryClient.invalidateQueries({ queryKey: building3dKeys.projectWalls(projectId) });
        void queryClient.invalidateQueries({ queryKey: sheetBuildingKey(projectId) });
        void queryClient.invalidateQueries({ queryKey: projectFloorsKey(projectId) });
      }}
    />
  );
  let barTitle = listed ? 'Листы КР' : 'Модель здания';
  if (quantities) barTitle = 'Таблицы монолита';
  if (comparing) barTitle = 'АР и КР';
  const backHref = standalone || hasModel || missing ? pathname : null;
  const chrome: IBuildingChrome = {
    places,
    progress: states.data
      ? {
          done: states.data.sheets_done,
          total: states.data.sheets_total,
          review: states.data.sheets_review,
          next: states.data.next_review,
        }
      : null,
    onOpenSheet: openSheet.open,
    masksUnverified:
      masks.data?.sources.some(
        ({ sheets }) =>
          !sheets || sheets.some((sheet) => sheet.has_masks && sheet.mask_status !== 'approved'),
      ) ?? true,
    volumesHref: `/projects/${projectId}/vor`,
    picker:
      showMasks && masks.data && (masks.data.assemblies?.length || drafts.length) ? (
        <BuildingPicker
          masks={masks.data}
          assembly={searchParams.has('grid') ? null : assemblyGrid}
          onAssembly={(value) =>
            open(
              value
                ? `source=masks&assembly=${encodeURIComponent(value)}`
                : 'source=masks&zone=all',
            )
          }
          hasSite={showSite}
          draft={draft?.key ?? null}
          onDraft={(value) =>
            open(
              value ? `source=masks&draft=${encodeURIComponent(value)}` : 'source=masks&zone=all',
            )
          }
        />
      ) : null,
    menu,
    snapshotOf: access === 'open' && (ownView || spare) ? projectId : null,
    snapshotSpare: spare,
  };

  return (
    <BuildingChromeContext value={chrome}>
      {bar}
      {access === 'pending' ? (
        <main className={SHELL}>
          <SkeletonRows rows={6} />
        </main>
      ) : (
        <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-bg">
          {openSheet.error && (
            <p className="p-3 text-danger" role="alert">
              {openSheet.error}
            </p>
          )}
          {!inShell && <BuildingBar title={barTitle} backHref={backHref} menu={menu} />}
          {!standalone && states.isError && !states.data && (
            <div
              role="alert"
              className="flex flex-none flex-wrap items-center gap-[var(--s-3)] border-b border-border px-[var(--s-4)] py-[var(--s-2)] text-sm text-danger"
            >
              <span>Не удалось прочитать, какие листы приняты</span>
              <Button className="min-h-[44px]" onClick={() => void states.refetch()}>
                Повторить
              </Button>
            </div>
          )}
          {!standalone && masks.isError && (
            <p role="alert" className="p-3 text-sm text-danger">
              Не удалось проверить контуры КР. Проверьте версию файла PDF или повторите расчёт.
            </p>
          )}
          {showMasks &&
            showList &&
            masks.data &&
            masks.data.sources.length > 1 &&
            (assemblyHolds.length ? (
              <details className="max-h-40 shrink-0 overflow-auto border-b border-border px-3 py-2 text-sm">
                <summary className="cursor-pointer">
                  Почему тома не связаны · корпусов: {assemblyHolds.length}
                </summary>
                {assemblyHolds.map(([grid, reason]) => (
                  <p key={grid} className="py-1 text-muted">
                    Корпус {grid}: {reason}
                  </p>
                ))}
              </details>
            ) : !masks.data.assemblies?.length ? (
              <p className="px-3 py-2 text-sm text-muted">
                Межтомовой сборки нет. Проверьте, что во всех томах есть авторазбор и найдены этажи
                одного корпуса.
              </p>
            ) : null)}
          {comparing ? (
            <MonolithSourceReport
              key={projectId}
              projectId={projectId}
              onOpen={(revision, page) => void openMaskPage(page, revision)}
            />
          ) : quantities ? (
            <MonolithVolumes
              key={projectId}
              projectId={projectId}
              onOpen={(revision, page) => void openMaskPage(page, revision)}
            />
          ) : bySheets ? (
            <BuildingViewerLazy
              key={mep ? 'mep' : 'sheets'}
              mep={mep}
              projectId={projectId}
              selection={selection}
              onSelectionChange={changeSelection}
              onOpenSheet={(floor) => void openFloor(floor)}
            />
          ) : choosing ? (
            <SkeletonRows rows={6} />
          ) : masks.isError ? null : missing ? (
            <EmptyState title="Сборка недоступна для текущих контуров. Вернитесь к «Зданию»." />
          ) : showList && masks.data && hasSources ? (
            <MaskSheets
              canWrite={canWrite}
              initialFilter={searchParams.get('filter') ?? 'focus'}
              sources={masks.data.sources}
              revision={searchParams.get('revision')}
              preview={preview ?? null}
              onStairs={(grid, floor) => {
                const params = new URLSearchParams({
                  source: 'masks',
                  grid,
                  level: String(floor),
                  stairs: '1',
                });
                router.push(`${pathname}?${params}`);
              }}
              onOpen={(revision, page, mode, frame) =>
                mode === '3d'
                  ? void openMaskPage(page, revision, mode)
                  : openSheet.open(
                      { revision_id: revision, page_index: page - 1 },
                      mode === 'plan',
                      frame,
                    )
              }
            />
          ) : showSite && site ? (
            <MaskSite
              key={`${site.job_id}:${draft?.key ?? assemblyGrid ?? 'site'}:${zone ?? 'all'}`}
              site={site}
              draft={draft}
              projectId={projectId}
              heights={draft ? masks.data?.draft_heights?.[draft.key] : undefined}
              zone={zone === 'underground' || zone === 'podium' || zone === 'tower' ? zone : 'all'}
              onZone={(value) =>
                router.replace(`${pathname}?source=masks&zone=${value}`, { scroll: false })
              }
              origins={combined?.origins}
              onOpen={(page, revision) => void openMaskPage(page, revision ?? site.revision_id)}
            />
          ) : showPreview && preview ? (
            <SlabPreview
              projectId={projectId}
              key={preview.inputs_sha256}
              data={preview}
              grid={searchParams.get('grid')}
              floor={searchParams.get('level')}
              startWithStairs={searchParams.get('stairs') === '1'}
              onChange={(grid, floor) => {
                const params = new URLSearchParams({ source: 'masks', grid });
                if (floor !== null) params.set('level', floor);
                router.replace(`${pathname}?${params.toString()}`, { scroll: false });
              }}
              onOpen={(page) => void openMaskPage(page)}
              onCheck={async (row) => {
                const publication = masks.data?.sources.find(
                  (s) => s.revision_id === preview.revision_id,
                );
                if (!publication) return;
                const position = await resolveSheetPosition(
                  queryClient,
                  preview.revision_id,
                  Number(row.view.split('.')[0]) - 1,
                );
                const sameGrid = preview.floors.filter((r) => r.grid === row.grid);
                const above = sameGrid.find((r) => r.floor === row.floor + 1);
                const below = sameGrid.find((r) => r.floor === row.floor - 1);
                const useBelow =
                  below && (!above || (above.view === row.view && below.view !== row.view));
                router.push(
                  workspaceCadHref(projectId, {
                    revision: preview.revision_id,
                    position,
                    job: null,
                    view: null,
                    mode: 'plan',
                    control: {
                      publication_id: publication.job_id,
                      inputs_sha256: preview.inputs_sha256,
                      grid: row.grid,
                      floor: row.floor,
                      view: row.view,
                      direction: useBelow ? 'below' : 'above',
                    },
                  }),
                );
              }}
            />
          ) : volumes.length > 0 ? (
            <SheetBuilding
              projectId={projectId}
              sources={volumes}
              solo={volume}
              soloFrame={frame}
              key={JSON.stringify([projectId, volume, frame])}
              onSolo={(revision, preferred) =>
                router.replace(
                  `${pathname}?source=masks${revision ? `&volume=${encodeURIComponent(revision)}${preferred ? '&frame=' + preferred : ''}` : ''}`,
                  {
                    scroll: false,
                  },
                )
              }
              onOpen={(page, revision) => void openMaskPage(page, revision)}
            />
          ) : (
            <div className="flex flex-col items-center p-5 text-center">
              <EmptyState title="Модель КР ещё не построена" />
              <p className="text-sm text-muted">Для 3D и IFC нужны обработанные листы КР.</p>
              <Link href={'/projects/' + projectId} className="mt-3 text-accent">
                К документам проекта
              </Link>
            </div>
          )}
        </main>
      )}
    </BuildingChromeContext>
  );
};

// `useSearchParams` требует границы Suspense: иначе страницу нельзя отдать статической оболочкой.
const Building3dRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <Building3dPage params={params} />
  </Suspense>
);

export default Building3dRoute;
