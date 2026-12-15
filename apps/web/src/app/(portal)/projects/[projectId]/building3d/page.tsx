'use client';

import type { CadBuilding3dFloorRead } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import dynamic from 'next/dynamic';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, use } from 'react';

import { ProjectNextStep } from '@/components/projects/ProjectSteps';
import { TopBar } from '@/components/shell/TopBar';
import { Button, EmptyState, SkeletonRows } from '@/components/ui';
import type { IBuildingViewerSelection } from '@/components/projects/building3d/BuildingViewer';
import { BuildingViewerLazy } from '@/components/projects/building3d/BuildingViewerLazy';
import { MaskSheets } from '@/components/projects/building3d/MaskSheets';
import { MonolithVolumes } from '@/components/projects/building3d/MonolithVolumes';
import { cadAccess } from '@/lib/cad/access';
import { resolveSheetPosition, useCadBuilding3dWalls } from '@/lib/cad/building3d-queries';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { useFeatures, useMeta, useProject } from '@/lib/queries';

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
  const masks = useBuildingMasks(projectId, access === 'open' && !quantities);
  const sheetLink = ['group', 'floor', 'detail'].some((key) => searchParams.has(key));
  const preview = masks.data?.preview;
  const site = masks.data?.site;
  const zone = searchParams.get('zone');
  const showSite = Boolean(site && !(preview && searchParams.has('grid')));
  const hasSources = Boolean(masks.data?.sources.length);
  const showMasks =
    source === 'masks' || (!quantities && source !== 'sheets' && !sheetLink && hasSources);
  const showList = searchParams.get('list') === '1' || !(preview || site);
  const choosing = masks.isPending && source !== 'sheets' && !sheetLink;
  useCadBuilding3dWalls(projectId, access === 'open' && !quantities && !showMasks && !choosing);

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
    router.push(workspaceCadHref(projectId, { revision, position, job: null, view: null, mode }));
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
          <nav
            aria-label="Источник здания"
            className="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-4 py-2"
          >
            <Button
              compact
              variant={quantities ? 'primary' : 'default'}
              aria-pressed={quantities}
              onClick={() => router.replace(`${pathname}?source=monolith`, { scroll: false })}
            >
              Объёмы монолита
            </Button>
            <Button
              compact
              variant={showMasks && !showList && (!site || showSite) ? 'primary' : 'default'}
              aria-pressed={showMasks && !showList && (!site || showSite)}
              disabled={!preview && !site && !quantities}
              onClick={() => router.replace(`${pathname}?source=masks`, { scroll: false })}
            >
              3D по маскам
            </Button>
            {site && preview && (
              <Button
                compact
                aria-pressed={showMasks && !showList && !showSite}
                variant={showMasks && !showList && !showSite ? 'primary' : 'default'}
                onClick={() =>
                  router.replace(
                    `${pathname}?source=masks&grid=${encodeURIComponent(preview.floors[0]?.grid ?? '')}`,
                    { scroll: false },
                  )
                }
              >
                Поэтажный расчёт
              </Button>
            )}
            <Button
              compact
              variant={showMasks && showList ? 'primary' : 'default'}
              aria-pressed={showMasks && showList}
              onClick={() => router.replace(`${pathname}?source=masks&list=1`, { scroll: false })}
            >
              Маски КР · листы
            </Button>
            <Button
              compact
              variant={!showMasks && !quantities ? 'primary' : 'default'}
              aria-pressed={!showMasks && !quantities}
              onClick={() => router.replace(`${pathname}?source=sheets`, { scroll: false })}
            >
              Конструкции по листам
            </Button>
            {!quantities && (
              <Button
                compact
                className="ml-auto"
                disabled={masks.isFetching}
                onClick={() => void masks.refetch()}
              >
                {masks.isFetching
                  ? 'Обновление…'
                  : preview
                    ? 'Пересчитать по маскам'
                    : 'Обновить маски'}
              </Button>
            )}
          </nav>
          {!quantities && masks.isError && (
            <p role="alert" className="p-3 text-sm text-danger">
              Не удалось проверить срез масок КР. Проверьте ревизию PDF или повторите расчёт.
            </p>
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
            masks.isError ? null : showList && masks.data && hasSources ? (
              <MaskSheets
                sources={masks.data.sources}
                revision={searchParams.get('revision')}
                preview={preview ?? null}
                onOpen={(revision, page, mode) => void openMaskPage(page, revision, mode)}
              />
            ) : showSite && site ? (
              <MaskSite
                key={`${site.job_id}:${zone ?? 'all'}`}
                site={site}
                zone={
                  zone === 'underground' || zone === 'podium' || zone === 'tower' ? zone : 'all'
                }
                onZone={(value) =>
                  router.replace(`${pathname}?source=masks&zone=${value}`, { scroll: false })
                }
                onOpen={(page) => void openMaskPage(page, site.revision_id)}
              />
            ) : preview ? (
              <SlabPreview
                key={preview.inputs_sha256}
                data={preview}
                grid={searchParams.get('grid')}
                floor={searchParams.get('level')}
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
