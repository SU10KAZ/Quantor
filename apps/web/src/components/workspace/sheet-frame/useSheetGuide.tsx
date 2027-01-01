'use client';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { GuideExit } from './GuideExit';
import { guideReturn } from '@/lib/cad/workspace-url';
import { IfcWalkthrough, type GuideView } from './IfcWalkthrough';
import type { useSheetScreen } from './useSheetScreen';
type Screen = ReturnType<typeof useSheetScreen>;
export function useSheetGuide(screen: Screen, projectId: string) {
  const router = useRouter();
  const [navigation, setNavigation] = useState<HTMLDivElement | null>(null);
  const [footer, setFooter] = useState<HTMLDivElement | null>(null);
  const [guideTools, setTools] = useState<HTMLDivElement | null>(null);
  const [view, setView] = useState<GuideView>('split');
  const {
    guided,
    shown,
    measuring,
    editControls,
    searchParams,
    mask,
    decision,
    setQuery,
    cadMode,
  } = screen;
  const onAction: typeof decision.onAction = (kind, button) => {
    if (kind === 'check' && mask?.review && !mask.review.draft && !mask.review.drawing) {
      cadMode.draftGuard.guard(() =>
        setQuery({
          guide: 'ifc',
          screen: 'cad',
          from: location.pathname + location.search + location.hash,
        }),
      );
    } else decision.onAction(kind, button);
  };
  const enabled = guided && shown && !measuring.on && !editControls.editing;
  const returnTo = guided
    ? (guideReturn(projectId, searchParams.get('from')) ??
      (screen.revisionId ? null : '/projects/' + encodeURIComponent(projectId)))
    : null;
  const onExit = (back: boolean) => {
    if (mask?.updating || mask?.review?.drawing || mask?.review?.draft) return;
    const target = back && returnTo;
    cadMode.draftGuard.guard(() => {
      mask?.review?.show(null);
      setView('split');
      if (target) router.replace(target);
      else setQuery({ guide: null, from: null, frameIndex: null, frameVersion: null });
    });
  };
  // Адрес задаёт экран уже на сервере. Данные листа нужны лишь для вопросов.
  const exit = guided && (
    <GuideExit
      projectId={projectId}
      returnTo={returnTo}
      params={searchParams}
      onExit={() => onExit(true)}
      busy={!!(mask?.updating || mask?.review?.drawing || mask?.review?.draft)}
    />
  );
  const walkthrough =
    enabled && navigation && mask?.review && mask.sheet.has_masks && !mask.masksLoading ? (
      <IfcWalkthrough
        projectId={projectId}
        key={mask.sheet.revision_id + ':' + mask.sheet.id + ':' + mask.review.snapshotId}
        screen={screen}
        mask={mask}
        review={mask.review}
        footer={footer}
        onTools={setTools}
        view={view}
        onView={setView}
        navigation={navigation}
        onExit={onExit}
      />
    ) : null;
  return {
    guided,
    header: guided && (
      <header className="relative z-30 min-w-0 flex-none border-b border-border bg-surface text-text">
        <nav
          aria-label="Управление проверкой"
          className="flex min-w-0 items-center gap-1 px-2 py-1 text-xs max-sm:gap-0 max-sm:px-1"
        >
          {exit}
          {!walkthrough && (
            <span role="status" className="px-1">
              <strong>Проверка IFC</strong> · {guideStatus(screen)}
            </span>
          )}
          <div ref={setNavigation} className="contents" />
        </nav>
        {walkthrough}
      </header>
    ),
    footer: <div ref={setFooter} />,
    guideTools,
    view: screen.cad.mask3d ? view : 'split',
    onAction,
  };
}

function guideStatus(screen: Screen) {
  if (!screen.revisionId) return 'Лист не выбран';
  if (screen.content.isError || screen.errorCode || screen.renderError)
    return 'Документ недоступен';
  if (screen.cad.monolithStatus === 'error') return 'Не удалось загрузить контуры листа';
  if (screen.cad.monolithJobActive) return 'Обновляем контуры листа…';
  if (screen.mask?.masksLoading) return 'Загружаем контуры…';
  if (screen.cad.monolithStatus === 'success' && screen.sheet)
    return 'Нет готовых контуров для проверки';
  if (!screen.cadOn && screen.featuresLoaded) return 'Проверка CAD недоступна';
  return 'Открываем лист…';
}
