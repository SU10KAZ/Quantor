'use client';

import type { CadBuilding3dFloorRead, SheetRead } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef } from 'react';

import type { GuardDrafts } from '@/components/workspace/cad/cad-drafts';
import { leavesSheet } from '@/components/workspace/cad/cad-edit-mode';
import { NEW_PARAM } from '@/components/workspace/useNewRemarkLink';
import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { sheetPosition } from '@/lib/cad/workspace-url';
import {
  addSheetTab,
  closeSheetTab,
  openSheetTabs,
  parseSheetTabs,
  replaceSheetTab,
  serializeSheetTabs,
} from '@/lib/viewer/sheet-tabs';
import { useWorkspaceStore, type WorkspaceMode } from '@/store/workspace';

type QueryChanges = Record<string, string | null>;

interface ISheetAddressInput {
  readonly projectId: string;
  readonly pages: readonly SheetRead[];
  /** Действующий режим: в CAD смена листа сбрасывает задание и вид. */
  readonly mode: WorkspaceMode;
  readonly guardDrafts: GuardDrafts;
}

/**
 * Адрес рабочей области: какой лист открыт, вкладки листов и переходы. Уход с листа при
 * несохранённом сначала спрашивает.
 */
export const useSheetAddress = ({ projectId, pages, mode, guardDrafts }: ISheetAddressInput) => {
  const router = useRouter();
  const searchParams = useSearchParams();
  const storedMode = useWorkspaceStore((state) => state.mode);
  const setMode = useWorkspaceStore((state) => state.setMode);
  const setLeftTab = useWorkspaceStore((state) => state.setLeftTab);

  const revisionId = searchParams.get('revision');
  const pageParam = Number(searchParams.get('page') ?? '1');
  const pageIndex = Math.min(Math.max(pageParam - 1, 0), Math.max(pages.length - 1, 0));
  const sheet = pages[pageIndex] ?? null;

  // Открытые вкладки листов - в адресе рядом с активным листом: ссылка открывает тот же набор.
  const activePosition = pages.length > 0 ? pageIndex + 1 : null;
  const tabsParam = searchParams.get('tabs');
  const openTabs = useMemo(
    () => openSheetTabs(parseSheetTabs(tabsParam, pages.length), activePosition),
    [tabsParam, pages.length, activePosition],
  );

  const applyQuery = useCallback(
    (changes: QueryChanges) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      const href = `/projects/${projectId}/workspace?${next.toString()}`;
      // Соседний вопрос и лист той же ревизии используют уже открытый просмотрщик.
      // Синхронно меняем адрес, чтобы готовая приёмка не ждала повторного ответа страницы.
      if (searchParams.get('guide') === 'ifc' && next.get('revision') === revisionId) {
        window.history.replaceState(null, '', href);
      } else router.replace(href, { scroll: false });
    },
    [searchParams, router, projectId, revisionId],
  );

  // Уход с листа (другая страница или ревизия) при несохранённом сначала спрашивает.
  const setQuery = useCallback(
    (changes: QueryChanges) => {
      if (!leavesSheet(searchParams, changes)) {
        applyQuery(changes);
        return;
      }
      // Признак «Новое на листе», группа ВОР и раздел, открытый ради неё, относятся к своему листу:
      // на другом обновление страницы открыло бы их снова.
      const ownToSheet = {
        [NEW_PARAM]: null,
        ...(searchParams.get('group') !== null ? { group: null, side: null } : {}),
      };
      guardDrafts(() => applyQuery({ ...ownToSheet, ...changes }));
    },
    [searchParams, applyQuery, guardDrafts],
  );

  // Режим - в адресе: обновление страницы и ссылка открывают тот же экран. `mode` в адресе занят
  // видом CAD (план или 3D), поэтому параметр - `screen`. Хранилище читается напрямую: значение из
  // рендера устарело бы сразу после восстановления режима.
  const guided = searchParams.get('guide') === 'ifc';
  const screenParam = searchParams.get('screen');
  const screenRestored = useRef(false);
  useEffect(() => {
    // Проверка сама задаёт режим. Не переписываем её адрес из настроек обычного листа.
    if (guided) return;
    if (!screenRestored.current) {
      screenRestored.current = true;
      if (screenParam === 'cad' || screenParam === 'sheets') setMode(screenParam);
      // `screen=sheets` - обмер: вместе с ним открываются его строки.
      if (screenParam === 'sheets') setLeftTab('takeoff');
    }
    const wanted = useWorkspaceStore.getState().mode;
    // Ссылки в CAD несут `tab=cad`: после ухода в обмер он вернул бы CAD при обновлении.
    if (screenParam !== wanted) {
      setQuery(wanted === 'sheets' ? { screen: wanted, tab: null } : { screen: wanted });
    }
  }, [guided, storedMode, screenParam, setMode, setLeftTab, setQuery]);

  // Обычный переход заменяет активную вкладку, `newTab` (Ctrl + щелчок, средняя кнопка) - открывает
  // лист рядом с ней. Уже открытый лист только становится активным.
  const goToPage = (index: number, extra: QueryChanges = {}, newTab = false) => {
    const clamped = Math.min(Math.max(index, 0), pages.length - 1);
    const next = clamped + 1;
    const tabs =
      activePosition === null
        ? [next]
        : newTab
          ? addSheetTab(openTabs, activePosition, next)
          : replaceSheetTab(openTabs, activePosition, next);
    setQuery({ page: String(next), tabs: serializeSheetTabs(tabs), region: null, ...extra });
  };

  // В CAD смена листа сбрасывает выбранное задание и вид: задание принадлежит листу.
  const reset = (): QueryChanges => (mode === 'cad' ? { job: null, view: null } : {});

  const queryClient = useQueryClient();

  return {
    searchParams,
    revisionId,
    pageIndex,
    sheet,
    activePosition,
    openTabs,
    setQuery,
    goToPage,
    /** Открыть лист по номеру строки списка: задание и вид прежнего листа к нему не относятся. */
    openSheet: (index: number, newTab = false) => goToPage(index, reset(), newTab),
    activateTab: (position: number) => {
      if (position === activePosition) return;
      setQuery({
        page: String(position),
        tabs: serializeSheetTabs(openTabs),
        region: null,
        ...reset(),
      });
    },
    closeTab: (position: number) => {
      if (activePosition === null) return;
      const next = closeSheetTab(openTabs, activePosition, position);
      const changed = next.active !== activePosition;
      setQuery({
        page: String(next.active),
        tabs: serializeSheetTabs(next.tabs),
        ...(changed ? { region: null, ...reset() } : {}),
      });
    },
    // Этаж из колонки «Здание»: открывается лист этажа (ревизия, позиция листа, задание, вид).
    // Страница в адресе - позиция листа в ревизии; у чужой ревизии она берётся из её списка листов.
    openBuildingFloor: async (floor: CadBuilding3dFloorRead) => {
      const position =
        floor.revision_id === revisionId
          ? (sheetPosition(pages, floor.page_index) ?? floor.page_index + 1)
          : await resolveSheetPosition(queryClient, floor.revision_id, floor.page_index);
      setQuery({
        revision: floor.revision_id,
        // Вкладки - позиции листов своей ревизии: на чужой ревизии они значили бы другие листы.
        ...(floor.revision_id === revisionId ? {} : { tabs: null }),
        page: String(position),
        job: floor.job_id,
        view: String(floor.view),
        region: null,
      });
    },
  };
};

export type SheetAddress = ReturnType<typeof useSheetAddress>;
