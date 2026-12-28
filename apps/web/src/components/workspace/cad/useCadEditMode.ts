'use client';

import { useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { JOBS_READ_PERMISSION } from '@/lib/jobs/permissions';
import { useHasPermission } from '@/lib/session';
import { useCompact } from '@/lib/use-compact';
import { useHydrated } from '@/lib/use-hydrated';
import { useWorkspaceStore } from '@/store/workspace';

import { runUnguarded, useCadDraftGuard, type ICadDraftGuard } from './cad-drafts';
import {
  canEditSheet,
  closeMaskReview,
  dropLinked,
  enterBlock,
  enterEdit,
  initialMode,
  leaveBlock,
  leaveEdit,
  openTab,
  resetForms,
  tabOwner,
  type ICadModeState,
} from './cad-edit-mode';
import type { IEditModeToggleProps } from './EditModeToggle';
import type { IWorkspaceCadSideProps } from './types';
import type { IWorkspaceCadSideEdit } from './WorkspaceCadSide';

/** Право, которого сервер требует от всех операций правки: зоны, параметры, пересчёт, трассы, одобрение. */
export const CAD_EDIT_PERMISSION = 'document.upload';

/** Проверки обводки: читать их можно по `jobs.read`, запускать - по праву правки. */
export const useCadReviewAccess = (): {
  readonly canRead: boolean;
  readonly canStart: boolean;
} => ({
  canRead: useHasPermission(JOBS_READ_PERMISSION),
  canStart: useHasPermission(CAD_EDIT_PERMISSION),
});

/** Раздел действующего режима; без права на правку ссылка `?side=zones` открывает зоны в проверке. */
const openedTab = (state: ICadModeState, editing: boolean, allowed: boolean): string | null =>
  state.tabs[editing ? 'edit' : 'review'] ?? (allowed ? null : state.tabs.edit);

export interface ICadSideMode {
  readonly state: ICadModeState;
  readonly setState: (update: (state: ICadModeState) => ICadModeState) => void;
  readonly allowed: boolean;
  /** Править можно здесь и сейчас: есть право, а на узком экране - только начатую на широком правку. */
  readonly canEdit: boolean;
  /** Идёт правка: режим включён и роль может править. */
  readonly editing: boolean;
  /** Раздел, открытый в действующем режиме; `null` - по умолчанию. */
  readonly sideTab: string | null;
  /** Страж несохранённого: через него идёт всё, что губит черновики листа. */
  readonly draftGuard: ICadDraftGuard;
}

/**
 * Режим листа CAD и открытый раздел правой панели - одно состояние страницы. Живёт до ухода со
 * страницы и переход между листами переживает; новый заход - всегда проверка, `?side=zones|mep` -
 * сразу правка, а вместе с `?group=` - тот же раздел в проверке, пока не ушли с него или с листа.
 */
export const useCadSideMode = (sideParam: string | null): ICadSideMode => {
  const params = useSearchParams();
  const toGroup = params.get('group') !== null;
  const [state, setState] = useState(() => initialMode(sideParam, toGroup));
  const sheet = `${params.get('revision') ?? ''}:${params.get('page') ?? '1'}`;
  const [seenSheet, setSeenSheet] = useState(sheet);
  if (seenSheet !== sheet) {
    setSeenSheet(sheet);
    setState(dropLinked);
  }
  // Ссылка с другим `side` на уже открытом листе действует как новый заход.
  const [seenParam, setSeenParam] = useState(sideParam);
  if (seenParam !== sideParam) {
    setSeenParam(sideParam);
    if (sideParam !== null) setState((current) => initialMode(sideParam, toGroup, current.session));
  }
  const allowed = useHasPermission(CAD_EDIT_PERMISSION);
  // Правка - работа для широкого экрана (ADR-0069): на узком в неё не входят ни кнопкой, ни ссылкой
  // `?side=`, а начатую до поворота можно закончить.
  const compact = useCompact();
  const wide = useHydrated() && !compact;
  const [startedWide, setStartedWide] = useState(false);
  if (startedWide !== (state.editing && (wide || startedWide))) setStartedWide(!startedWide);
  const canEdit = allowed && (wide || startedWide);
  const editing = state.editing && canEdit;
  const draftGuard = useCadDraftGuard(() => setState(resetForms));
  return {
    state,
    setState,
    allowed,
    canEdit,
    editing,
    sideTab: openedTab(state, editing, canEdit),
    // Роли без права сохранять нечего, а переключателя с окном вопроса у неё нет: страж не держит.
    draftGuard: allowed ? draftGuard : { ...draftGuard, guard: runUnguarded },
  };
};

interface IControlsInput {
  readonly mode: ICadSideMode;
  readonly side: IWorkspaceCadSideProps;
  /** Лист CAD на экране: открыт режим CAD и нет сверки этажа, которая занимает панель. */
  readonly shown: boolean;
  /** Одобрение листа отправлено: после ответа страница сама откроет следующий лист. */
  readonly approvalPending: boolean;
  /**
   * Правка закончена: страница убирает `side` из адреса, иначе обновление вернуло бы правку. `tab` -
   * раздел проверки, ради которого из неё вышли; `null` - вышли по «Готово» или крестику.
   */
  readonly onLeave?: (tab: string | null) => void;
}

export interface ICadEditControls {
  /** Правка на экране: режим включён и на листе есть что править. */
  readonly editing: boolean;
  /** Переключатель «Исправить» / «Готово»; `null` - править нечего или нельзя. */
  readonly toggle: IEditModeToggleProps | null;
  /** Режим для правой панели. */
  readonly side: IWorkspaceCadSideEdit;
  readonly sideTab: string | null;
  /** Раздел выбран в самой панели: режим не меняется. */
  readonly onSideTabChange: (id: string) => void;
  /** Раздел открыт извне (окно «Обработка листа», замечания): режим меняется вслед за ним. */
  readonly openPanel: (id: string) => void;
  /** Войти в правку сразу на разделе; `formFor` - конструкция, чья форма открыта. */
  readonly openEdit: (tab?: string | null, formFor?: string | null) => void;
}

/** Все смены режима идут отсюда: занятый холст их не пускает, несохранённое спрашивает. */
export const useCadEditControls = ({
  mode,
  side,
  shown,
  approvalPending,
  onLeave,
}: IControlsInput): ICadEditControls => {
  const { state, setState, allowed, canEdit, draftGuard } = mode;

  const available = canEdit && shown && canEditSheet(side);
  const editing = available && state.editing;
  const block = editing ? leaveBlock(side) : enterBlock(side, approvalPending);

  const enter = (tab: string | null = null, formFor: string | null = null) => {
    if (!canEdit || enterBlock(side, approvalPending) !== null) return;
    closeMaskReview(side.monolith);
    setState((current) => enterEdit(current, tab, formFor));
    // Инструменты правки - в правой панели: свёрнутой их не видно.
    useWorkspaceStore.getState().openRight();
  };
  const requestLeave = (tab: string | null = null) => {
    if (leaveBlock(side) !== null) return;
    draftGuard.guard(() => {
      setState((current) => leaveEdit(current, tab));
      onLeave?.(tab);
    });
  };

  const onSideTabChange = (id: string) =>
    setState((current) =>
      canEdit
        ? openTab(current, id, editing ? 'edit' : 'review')
        : { ...dropLinked(current), tabs: { ...current.tabs, review: id } },
    );

  return {
    editing,
    toggle: available
      ? {
          editing,
          block,
          asking: draftGuard.asking,
          unsaved: draftGuard.unsaved,
          onToggle: () => (editing ? requestLeave() : enter()),
          onStay: draftGuard.stay,
          onDiscard: draftGuard.discard,
        }
      : null,
    side: {
      editing,
      available,
      reader: !allowed,
      viewing: !canEdit,
      formFor: state.formFor,
      linked: state.linked,
      session: state.session,
      drafts: draftGuard.drafts,
    },
    sideTab: openedTab(state, editing, canEdit),
    onSideTabChange,
    openEdit: enter,
    openPanel: (id) => {
      const owner = canEdit ? tabOwner(id) : null;
      if (owner === 'edit' && !state.editing) enter(id);
      else if (owner === 'review' && state.editing) requestLeave(id);
      else onSideTabChange(id);
    },
  };
};
