'use client';

import type { CadFloorSheetRead } from '@quantor/api-client';
import { createContext, use, type ReactNode } from 'react';

import { NO_PLACES, type SheetPlaces } from '@/lib/cad/sheet-places';

/** Листы проекта: сколько принято и какой открыть на проверку первым. */
export interface IBuildingProgress {
  readonly done: number;
  readonly total: number;
  readonly review: number;
  readonly next: CadFloorSheetRead | null;
}

/**
 * Общее у всех видов «Здания», что приходит со страницы: состояния листов, выбор модели и пункты «Ещё».
 * Без страницы вокруг (модель в другом экране, тест) вид работает без них.
 */
export interface IBuildingChrome {
  readonly places: SheetPlaces;
  /** `null` - состояния листов не пришли. */
  readonly progress: IBuildingProgress | null;
  readonly onOpenSheet: ((sheet: CadFloorSheetRead) => void) | null;
  /** Есть листы КР с контурами, которые человек ещё не принял. */
  readonly masksUnverified: boolean;
  readonly volumesHref: string | null;
  /** Выбор сборки или томов над списком этажей. */
  readonly picker: ReactNode;
  /** Пункты меню «Ещё» с ролями `menuitem` и `menuitemradio`. */
  readonly menu: ReactNode;
  /** Проект, чей снимок модели для главной можно обновить; `null` - экран не в исходном виде. */
  readonly snapshotOf: string | null;
  /** Модель открыта из меню вместо основной: её снимок нужен, только пока нет никакого. */
  readonly snapshotSpare?: boolean;
}

const NO_CHROME: IBuildingChrome = {
  places: NO_PLACES,
  progress: null,
  onOpenSheet: null,
  // Без страницы вокруг о приёмке ничего не известно: молчать о ней нельзя.
  masksUnverified: true,
  volumesHref: null,
  picker: null,
  menu: null,
  snapshotOf: null,
};

export const BuildingChromeContext = createContext<IBuildingChrome>(NO_CHROME);

export const useBuildingChrome = (): IBuildingChrome => use(BuildingChromeContext);
