'use client';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import dynamic from 'next/dynamic';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, use, useEffect, useMemo } from 'react';

import { ProjectNextStep } from '@/components/projects/ProjectSteps';
import { TopBar } from '@/components/shell/TopBar';
import { EmptyState, SkeletonRows } from '@/components/ui';
import { BuildingSections } from '@/components/projects/building3d/BuildingSections';
import type { IBuildingViewerSelection } from '@/components/projects/building3d/BuildingViewer';
import { BuildingViewerLazy } from '@/components/projects/building3d/BuildingViewerLazy';
import { MaskSheets } from '@/components/projects/building3d/MaskSheets';
import { MonolithVolumes } from '@/components/projects/building3d/MonolithVolumes';
import { cadAccess } from '@/lib/cad/access';
import { resolveSheetPosition, useCadBuilding3dWalls } from '@/lib/cad/building3d-queries';
import { viewKeyParams } from '@/lib/cad/building3d-view-key';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { volumeAssembly } from '@/lib/cad/volume-assembly';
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

/**
 * «3D: общий вид объекта» — просмотрщик здания из стен всех этажей. Закрыта флагом `cad.export`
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
  const canShowMep = useTenderExchangeEnabled();
  const mep = source === 'mep' && canShowMep;
  // Обе вкладки - один просмотрщик по листам: маски КР ему не нужны.
  const bySheets = source === 'sheets' || mep;
  const masks = useBuildingMasks(projectId, access === 'open' && !quantities);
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
  const showMasks = source === 'masks' || (!quantities && !bySheets && !sheetLink && hasSources);
  const showList = searchParams.get('list') === '1' || !(preview || site);
  const choosing = masks.isPending && !bySheets && !sheetLink;
  const walls = useCadBuilding3dWalls(
    projectId,
    access === 'open' && !quantities && !showMasks && !choosing,
  );
  const viewKey = searchParams.get('view_key');
  const floors = walls.data?.floors;
  const search = searchParams.toString();
  useEffect(() => {
    if (viewKey === null || floors === undefined) return;
    const query = viewKeyParams(search, floors, viewKey).toString();
    router.replace(query === '' ? pathname : `${pathname}?${query}`, { scroll: false });
  }, [viewKey, floors, search, pathname, router]);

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
      workspaceCadHref(projectId, { revision, position, job: null, view: null, mode, side }),
    );
  };

  if (access === 'hidden') {
    return (
      <main className={SHELL}>
        <EmptyState title="Страница не найдена" />
      </main>
    );
  }

  return (
    <>
      <TopBar
        crumbs={[
          { label: 'Проекты', href: '/projects' },
          { label: project.data?.name ?? '…', href: `/projects/${projectId}` },
          { label: 'Здание' },
        ]}
        actions={<ProjectNextStep projectId={projectId} current="building" />}
      />
      {access === 'pending' ? (
        <main className={SHELL}>
          <SkeletonRows rows={6} />
        </main>
      ) : (
        <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-bg">
          <BuildingSections
            active={
              quantities
                ? 'monolith'
                : mep
                  ? 'mep'
                  : !showMasks
                    ? 'sheets'
                    : showList
                      ? 'list'
                      : site && !showSite
                        ? 'floors'
                        : 'model'
            }
            canShowMep={canShowMep}
            canShowModel={!!preview || !!site || quantities}
            grid={site && preview ? (preview.floors[0]?.grid ?? '') : undefined}
            fetching={masks.isFetching}
            onChange={(query) => {
              const params = new URLSearchParams(query);
              if (
                combined &&
                assemblyGrid &&
                params.get('source') === 'masks' &&
                !params.has('grid')
              ) {
                params.set('assembly', assemblyGrid);
              }
              // «Конструкции по листам» и «ВИС» - одно здание: корпус и этаж при переходе остаются.
              if (bySheets && ['sheets', 'mep'].includes(params.get('source') ?? '')) {
                for (const key of ['group', 'floor']) {
                  const value = searchParams.get(key);
                  if (value !== null) params.set(key, value);
                }
              }
              router.replace(`${pathname}?${params}`, { scroll: false });
            }}
            onRefresh={() => void masks.refetch()}
          />
          {!quantities && masks.isError && (
            <p role="alert" className="p-3 text-sm text-danger">
              Не удалось проверить срез масок КР. Проверьте ревизию PDF или повторите расчёт.
            </p>
          )}
          {showMasks &&
            !showList &&
            !searchParams.has('grid') &&
            !!masks.data?.assemblies?.length && (
              <label className="flex items-center gap-2 border-b border-border bg-surface px-3 py-1 text-sm">
                Источники
                <select
                  className="h-10 min-w-0 flex-1 bg-surface font-medium text-text md:max-w-md"
                  value={assemblyGrid ?? ''}
                  onChange={(e) => {
                    const params = new URLSearchParams({ source: 'masks' });
                    if (e.target.value) params.set('assembly', e.target.value);
                    router.replace(`${pathname}?${params}`, { scroll: false });
                  }}
                >
                  <option value="">Один том</option>
                  {masks.data.assemblies.map((a) => (
                    <option key={a.grid} value={a.grid}>
                      Несколько томов · корпус {a.grid} · {a.levels.length} ур.
                    </option>
                  ))}
                </select>
              </label>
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
          {showMasks && !showList && showSite && !combined && drafts.length > 0 && (
            <label className="flex items-center gap-2 border-b border-border bg-surface px-3 py-1 text-sm">
              Сборка
              <select
                className="h-10 min-w-0 flex-1 bg-surface font-medium text-text md:max-w-md"
                value={draft?.key ?? ''}
                onChange={(e) =>
                  router.replace(
                    `${pathname}?source=masks${e.target.value ? `&draft=${e.target.value}` : ''}`,
                    { scroll: false },
                  )
                }
              >
                {masks.data?.site && <option value="">Общая модель</option>}
                {drafts.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          {quantities ? (
            <MonolithVolumes
              key={projectId}
              projectId={projectId}
              onOpen={(revision, page) => void openMaskPage(page, revision)}
            />
          ) : choosing || (showMasks && masks.isPending) ? (
            <SkeletonRows rows={6} />
          ) : showMasks ? (
            masks.isError ? null : (draftKey && !draft) || (assemblyGrid && !combined) ? (
              <EmptyState title="Сборка недоступна для текущих масок. Откройте «3D-модель»." />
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
            ) : (
              <EmptyState title="Для проекта нет проверенного среза масок КР" />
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
    </>
  );
};

// `useSearchParams` требует границы Suspense: иначе страницу нельзя отдать статической оболочкой.
const Building3dRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <Building3dPage params={params} />
  </Suspense>
);

export default Building3dRoute;
