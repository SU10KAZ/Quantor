'use client';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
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
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { needsSheetBuilding, sheetSources } from '@/lib/cad/sheet-building';
import { sheetBuildingKey } from '@/lib/cad/sheet-building-queries';
import { sheetPlaces } from '@/lib/cad/sheet-places';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { volumeAssembly } from '@/lib/cad/volume-assembly';
import { projectFloorsKey, useProjectFloors } from '@/lib/overview/queries';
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

/**
 * «Здание»: этажи, модель и карточка этажа. Модель - по контурам КР, а без них по листам АР. Закрыта флагом `cad.export`
 * (как и вкладка CAD): при выключенном флаге страницы нет, пока мета не пришла — заглушка.
 * Здание (`group`, `all` - весь объект), выбранный этаж и детальный вид живут в адресе
 * (`?group=…&floor=<ключ этажа>&detail=1`), ссылку можно переслать; лист этажа в рабочей области открывает отдельная кнопка.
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
  const access = cadAccess(meta.isSuccess, useFeatures());
  const project = useProject(projectId);
  const source = searchParams.get('source');
  const quantities = source === 'monolith';
  const comparing = source === 'compare';
  // Разделы со своим запросом: ни маски, ни стены здания им не нужны.
  const standalone = quantities || comparing;
  const canShowMep = useTenderExchangeEnabled();
  const mep = source === 'mep' && canShowMep;
  // «Модель по листам АР» и «ВИС» - один просмотрщик по листам: маски КР ему не нужны.
  const bySheets = source === 'sheets' || mep;
  const masks = useBuildingMasks(projectId, access === 'open' && !standalone);
  const sheetLink = ['group', 'floor', 'detail', 'view_key'].some((key) => searchParams.has(key));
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
  const showSite = Boolean(site && !(preview && searchParams.has('grid')));
  const hasSources = Boolean(masks.data?.sources.length);
  const showMasks = source === 'masks' || (!standalone && !bySheets && !sheetLink && hasSources);
  // Прежней сборки нет - черновик по листам: тома на общей сетке, каждый своим запросом.
  const volumes = useMemo(
    () => (masks.data && needsSheetBuilding(masks.data) ? sheetSources(masks.data.sources) : []),
    [masks.data],
  );
  const hasModel = Boolean(preview || site || volumes.length);
  const showList = searchParams.get('list') === '1' || !hasModel;
  const choosing = masks.isPending && !bySheets && !sheetLink;
  const walls = useCadBuilding3dWalls(
    projectId,
    access === 'open' && !standalone && !showMasks && !choosing,
  );
  const viewKey = searchParams.get('view_key');
  const floors = walls.data?.floors;
  const search = searchParams.toString();
  useEffect(() => {
    if (viewKey === null || floors === undefined) return;
    const query = viewKeyParams(search, floors, viewKey).toString();
    router.replace(query === '' ? pathname : `${pathname}?${query}`, { scroll: false });
  }, [viewKey, floors, search, pathname, router]);

  const states = useProjectFloors(projectId, access === 'open');
  const places = useMemo(() => sheetPlaces(states.data), [states.data]);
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
    side?: 'review',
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
        side,
        guide: side === 'review',
      }),
    );
  };

  const shown = { id: projectId, name: project.data?.name };
  const bar = <TopBar project={shown} section="building" />;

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

  // Снимок для главной - с того, что «Здание» показывает само: в адресе ничего не выбрано. Модель по листам АР
  // из меню - запасная: тома КР бывают, а модель по ним не построилась.
  const spare = searchParams.size === 1 && source === 'sheets';
  const ownView = spare || (searchParams.size === 0 && !masks.isError);
  const open = (query: string): void => router.replace(`${pathname}?${query}`, { scroll: false });
  const grid = site && preview ? (preview.floors[0]?.grid ?? '') : undefined;
  const models: readonly IBuildingModel[] = [
    ...(hasModel
      ? [
          {
            key: 'masks',
            label: 'Модель по листам КР',
            query: `source=masks${combined && assemblyGrid ? `&assembly=${encodeURIComponent(assemblyGrid)}` : ''}`,
          } as const,
        ]
      : []),
    ...(grid !== undefined
      ? [
          {
            key: 'floors',
            label: 'Поэтажный расчёт',
            query: `source=masks&grid=${encodeURIComponent(grid)}`,
          } as const,
        ]
      : []),
    { key: 'sheets', label: 'Модель по листам АР', query: 'source=sheets' },
    ...(canShowMep ? [{ key: 'mep', label: 'ВИС (ЭОМ СС)', query: 'source=mep' } as const] : []),
  ];
  const listed = showMasks && showList;
  const missing = (draftKey && !draft) || (assemblyGrid && !combined);
  const inShell = !standalone && !choosing && !listed && !(showMasks && (masks.isError || missing));
  let shownModel: IBuildingModel['key'] | null = null;
  if (inShell) {
    const byMasks = site && !showSite ? 'floors' : 'masks';
    shownModel = showMasks ? byMasks : mep ? 'mep' : 'sheets';
  }
  // «Модель по листам АР» и «ВИС» - одно здание: корпус и этаж при переходе остаются.
  const openModel = (query: string): void => {
    const params = new URLSearchParams(query);
    if (standalone || showMasks || !['sheets', 'mep'].includes(params.get('source') ?? '')) {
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
  // Без модели список листов КР и есть экран по умолчанию: назад вело бы на него же.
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
      masks.data?.sources.some(({ sheets }) =>
        sheets.some((sheet) => sheet.has_masks && sheet.mask_status !== 'approved'),
      ) ?? true,
    volumesHref: `/projects/${projectId}/vor`,
    picker:
      showMasks && masks.data && (masks.data.assemblies?.length || drafts.length) ? (
        <BuildingPicker
          masks={masks.data}
          assembly={searchParams.has('grid') ? null : assemblyGrid}
          onAssembly={(value) =>
            open(`source=masks${value ? `&assembly=${encodeURIComponent(value)}` : ''}`)
          }
          hasSite={showSite}
          draft={draft?.key ?? null}
          onDraft={(value) =>
            open(`source=masks${value ? `&draft=${encodeURIComponent(value)}` : ''}`)
          }
        />
      ) : null,
    menu,
    // На «ВИС» и по ссылке с листа-источника (`view_key`) модель не в исходном виде.
    snapshotOf: access === 'open' && ownView && !mep && viewKey === null ? projectId : null,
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
          ) : choosing || (showMasks && masks.isPending) ? (
            <SkeletonRows rows={6} />
          ) : showMasks ? (
            masks.isError ? null : (draftKey && !draft) || (assemblyGrid && !combined) ? (
              <EmptyState title="Сборка недоступна для текущих контуров. Вернитесь к «Зданию»." />
            ) : showList && masks.data && hasSources ? (
              <MaskSheets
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
                onOpen={(revision, page, mode) =>
                  void openMaskPage(page, revision, mode, mode === 'plan' ? 'review' : undefined)
                }
              />
            ) : showSite && site ? (
              <MaskSite
                key={`${site.job_id}:${draft?.key ?? assemblyGrid ?? 'site'}:${zone ?? 'all'}`}
                site={site}
                draft={draft}
                projectId={projectId}
                heights={draft ? masks.data?.draft_heights?.[draft.key] : undefined}
                zone={
                  zone === 'underground' || zone === 'podium' || zone === 'tower' ? zone : 'all'
                }
                onZone={(value) =>
                  router.replace(`${pathname}?source=masks&zone=${value}`, { scroll: false })
                }
                origins={combined?.origins}
                onOpen={(page, revision) => void openMaskPage(page, revision ?? site.revision_id)}
              />
            ) : preview ? (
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
                solo={searchParams.get('volume')}
                onSolo={(revision) =>
                  router.replace(
                    `${pathname}?source=masks${revision ? `&volume=${revision}` : ''}`,
                    { scroll: false },
                  )
                }
                onOpen={(page, revision) => void openMaskPage(page, revision)}
              />
            ) : (
              <EmptyState title="В проекте нет проверенных контуров КР" />
            )
          ) : (
            <BuildingViewerLazy
              key={mep ? 'mep' : 'sheets'}
              mep={mep}
              projectId={projectId}
              selection={selection}
              onSelectionChange={changeSelection}
              onOpenSheet={(floor) => void openFloor(floor)}
            />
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
