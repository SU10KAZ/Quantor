import type { IWorkspaceCadWet } from '@/components/cad/wet/types';

import type { IWorkspaceCadMonolith, IWorkspaceCadSideProps } from './types';

/** Чем занят лист CAD: проверкой (по умолчанию) или правкой контуров, зон и трасс. */
export type CadSideMode = 'review' | 'edit';

/**
 * Состав и порядок разделов правой панели CAD по режимам - единственное место, где он задан.
 * «Слои» и «Конструкции» есть в обоих; `style` и `jobs` - инструменты всего документа из окна
 * «Обработка листа»; `job` - «Лист», у листа КР - «Просмотр».
 */
export const CAD_SIDE_TABS: Readonly<Record<CadSideMode, readonly string[]>> = {
  review: [
    'style',
    'jobs',
    'sections',
    'review',
    'summary',
    'layers',
    'constructions',
    'roof',
    'wet',
    'facades',
    'remarks',
    'job',
  ],
  edit: ['zones', 'mep', 'constructions', 'layers'],
};

/** Инструменты документа: открываются только явным запросом и сами собой не возвращаются. */
const DOCUMENT_TABS: ReadonlySet<string> = new Set(['style', 'jobs']);

/** Режим, которому принадлежит раздел; `null` - раздел есть в обоих или неизвестен. */
export const tabOwner = (id: string): CadSideMode | null => {
  const review = CAD_SIDE_TABS.review.includes(id);
  const edit = CAD_SIDE_TABS.edit.includes(id);
  if (review === edit) return null;
  return edit ? 'edit' : 'review';
};

/** Роли без права на правку режима не видят: зоны и трассы они смотрят в проверке. */
const READER_TABS: readonly string[] = CAD_SIDE_TABS.review.flatMap((id) =>
  id === 'layers' ? [id, 'zones'] : id === 'wet' ? [id, 'mep'] : [id],
);

/**
 * Порядок разделов режима. У листа КР «Просмотр» стоит рядом с «Проверкой». `linked` - раздел правки,
 * открытый в проверке ссылкой на группу: стоит там же, где его видит роль без права.
 */
export const sideTabOrder = (
  mode: CadSideMode,
  maskSheet: boolean,
  reader = false,
  linked: string | null = null,
): readonly string[] => {
  const order =
    mode === 'review'
      ? READER_TABS.filter((id) => reader || id === linked || tabOwner(id) !== 'edit')
      : CAD_SIDE_TABS[mode];
  if (!maskSheet || !order.includes('job')) return order;
  return order.flatMap((id) => (id === 'job' ? [] : id === 'review' ? ['review', 'job'] : [id]));
};

/** Единственное состояние режима и открытых разделов: у каждого режима свой раздел. */
export interface ICadModeState {
  readonly editing: boolean;
  /** Открытый раздел режима; `null` - раздел по умолчанию. */
  readonly tabs: Readonly<Record<CadSideMode, string | null>>;
  /** Конструкция, у которой нажали «Править»: её форма открыта сразу. */
  readonly formFor: string | null;
  /** Раздел правки, открытый в проверке для чтения ссылкой на группу; тогда он же в `tabs.review`. */
  readonly linked: string | null;
  /** Номер правки: растёт при отказе от несохранённого, формы начинаются заново. */
  readonly session: number;
}

/**
 * Начальное состояние по `?side=`: разделы правки открывают лист сразу в «Правке», а со ссылкой на
 * группу (`?group=`) - в проверке: человек пришёл посмотреть, откуда число.
 */
export const initialMode = (side: string | null, toGroup: boolean, session = 0): ICadModeState => {
  const editTab = side !== null && tabOwner(side) === 'edit' ? side : null;
  const editing = editTab !== null && !toGroup;
  return {
    editing,
    tabs: { review: editing ? null : side, edit: editTab },
    formFor: null,
    linked: editing ? null : editTab,
    session,
  };
};

/** Убрать из проверки раздел, открытый ссылкой на группу: дальше состав разделов обычный. */
export const dropLinked = (state: ICadModeState): ICadModeState =>
  state.linked === null ? state : { ...state, linked: null, tabs: { ...state.tabs, review: null } };

/** Открыть раздел, не меняя режима: чужой раздел запоминается за своим режимом. */
export const openTab = (state: ICadModeState, id: string, shown: CadSideMode): ICadModeState => {
  if (id === state.linked) return state;
  const base = dropLinked(state);
  return { ...base, tabs: { ...base.tabs, [tabOwner(id) ?? shown]: id } };
};

export const enterEdit = (
  state: ICadModeState,
  tab: string | null = null,
  formFor: string | null = null,
): ICadModeState => {
  const base = dropLinked(state);
  const { review, edit } = base.tabs;
  return {
    ...base,
    editing: true,
    tabs: {
      review: review !== null && DOCUMENT_TABS.has(review) ? null : review,
      edit: tab ?? edit,
    },
    formFor,
  };
};

export const leaveEdit = (state: ICadModeState, tab: string | null = null): ICadModeState => ({
  ...state,
  editing: false,
  tabs: { ...state.tabs, review: tab ?? state.tabs.review },
  formFor: null,
});

/** Отказ от несохранённого: формы начинаются заново. */
export const resetForms = (state: ICadModeState): ICadModeState => ({
  ...state,
  session: state.session + 1,
});

/** Уводит ли смена адреса с открытого листа: другая страница или другая ревизия. */
export const leavesSheet = (
  params: Pick<URLSearchParams, 'get'>,
  changes: Readonly<Record<string, string | null>>,
): boolean =>
  (changes.page !== undefined && (changes.page ?? '1') !== (params.get('page') ?? '1')) ||
  (changes.revision !== undefined && changes.revision !== params.get('revision'));

/**
 * Есть ли на листе что править: зоны, конструкции или трассы. Страница-разрез без построенного вида
 * плана не содержит: контуров и зон на ней нет, там решают только по уровням.
 */
export const canEditSheet = ({
  state,
  view,
  zones,
  constructions,
  sections,
}: Pick<
  IWorkspaceCadSideProps,
  'state' | 'view' | 'zones' | 'constructions' | 'sections'
>): boolean => {
  if (state !== 'none' && state !== 'ready') return false;
  if (state === 'ready' && view) return !!zones || !!constructions || !!view.mep;
  return !!zones && !sections?.isSectionPage;
};

type SideWork = Pick<
  IWorkspaceCadSideProps,
  'zones' | 'constructions' | 'constructionCard' | 'view' | 'monolith'
>;

/** Почему сейчас нельзя закончить правку; `null` - можно. Формы проверяются отдельно, по черновикам. */
export const leaveBlock = ({ zones, constructions, constructionCard }: SideWork): string | null => {
  if (zones?.drawing) return 'Сначала закончите рисование зоны: „Закончить рисование“ или Esc.';
  if (zones?.shapeEdit)
    return zones.shapeEdit.mode === 'split'
      ? 'Сначала примените или отмените разрез зоны.'
      : 'Сначала сохраните или отмените правку контура.';
  if (zones?.saving || constructions?.levelsSaving || constructionCard?.saving)
    return 'Дождитесь сохранения.';
  return null;
};

/** Почему сейчас нельзя перейти к правке; `null` - можно. */
export const enterBlock = (
  { view, monolith, wet }: SideWork & { readonly wet?: IWorkspaceCadWet | null },
  approvalPending: boolean,
): string | null => {
  if (approvalPending) return 'Дождитесь ответа по приёмке листа.';
  if (view?.remarks?.marking) return 'Сначала закончите отметку участка в «Замечаниях».';
  if (wet?.manual.seed) return 'Сначала сохраните или отмените обводку помещения.';
  if (monolith?.review?.draft) return 'Сначала сохраните или отмените рамку на листе.';
  return null;
};

/** Уход из проверки масок КР: начатая рамка отменяется, скрытая ради сверки маска возвращается. */
export const closeMaskReview = (monolith: IWorkspaceCadMonolith | null | undefined): void => {
  const review = monolith?.review;
  if (!review) return;
  if (review.drawing) review.cancelFrame();
  if (review.step != null && !monolith.visible) monolith.onVisibleChange(true);
};
