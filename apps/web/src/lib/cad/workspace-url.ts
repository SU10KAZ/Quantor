import type { CadJobSummaryRead, ReadCadFloorCheckData, SheetRead } from '@quantor/api-client';

import { asIndex, asUuid, type ICadSelection } from './selection';

/**
 * Адрес вкладки CAD в рабочей области: `?revision=&page=<позиция листа с 1>&tab=cad&job=&view=`.
 * `page` рабочей области - позиция листа в ревизии, а не индекс страницы PDF (`page_index`);
 * здесь живёт перевод одного в другое.
 */

/** Позиция листа в рабочей области (с 1) по индексу страницы PDF; `null` - листа нет. */
export const sheetPosition = (
  sheets: readonly Pick<SheetRead, 'page_index'>[],
  pageIndex: number,
): number | null => {
  const at = sheets.findIndex((sheet) => sheet.page_index === pageIndex);
  return at < 0 ? null : at + 1;
};

export interface IWorkspaceCadTarget {
  readonly revision: string | null;
  /** Позиция листа с 1; `null` - лист не указан. */
  readonly position: number | null;
  readonly job: string | null;
  readonly view: number | null;
  /**
   * Раздел правой панели CAD, который открыть сразу (`zones`, `mep`…): кнопка «Одобрить вид»
   * лежит в «Трассах», ручная разметка - в «Зонах». Нет - панель выберет сама.
   */
  readonly side?: string | null;
  /** Ключ замечания: лист сделает его активным и подведёт план к участку. */
  readonly remark?: string | null;
  /** Ключ группы ВОР (`group_key` сервера): лист выберет её конструкции и впишет их в план. */
  readonly group?: string | null;
  readonly mode?: 'plan' | '3d';
  readonly guide?: boolean;
  readonly guideFrom?: string;
  readonly guideFrame?: { index: number; version: string };
  readonly control?: Omit<ReadCadFloorCheckData['query'], 'revision_id'> & { view: string };
}

/** Ссылка в рабочую область на вкладку CAD. Без ревизии - только вкладка. */
export const workspaceCadHref = (projectId: string, target: IWorkspaceCadTarget): string => {
  const params = new URLSearchParams();
  if (target.revision) {
    params.set('revision', target.revision);
    if (target.position !== null) params.set('page', String(target.position));
  }
  params.set('tab', 'cad');
  if (target.revision && target.job) {
    params.set('job', target.job);
    if (target.view !== null) params.set('view', String(target.view));
  } else if (target.revision && target.remark && target.view !== null) {
    // Замечание без задания (закрытое): вид всё равно назван, иначе открылся бы первый.
    params.set('view', String(target.view));
  }
  if (target.side) params.set('side', target.side);
  if (target.remark) params.set('remark', target.remark);
  if (target.group) params.set('group', target.group);
  if (target.guide) {
    params.set('guide', 'ifc');
    if (target.guideFrame) {
      params.set('frameIndex', String(target.guideFrame.index));
      params.set('frameVersion', target.guideFrame.version);
    }
    if (target.guideFrom) params.set('from', target.guideFrom);
    params.set('screen', 'cad');
  } else if (target.mode) params.set('mode', target.mode);
  if (target.control && target.revision) {
    const { grid, floor, view, inputs_sha256, direction } = target.control;
    params.set('control', inputs_sha256);
    params.set('publication', target.control.publication_id);
    params.set('grid', grid);
    params.set('level', String(floor));
    params.set('plan', view);
    params.set('compare', direction);
  }
  return `/projects/${projectId}/workspace?${params.toString()}`;
};

export const parseFloorCheck = (
  params: Pick<URLSearchParams, 'get'>,
  revision: string | null,
  pageIndex: number | undefined,
): ReadCadFloorCheckData['query'] | null => {
  const hash = params.get('control');
  const publication = asUuid(params.get('publication'));
  const grid = params.get('grid');
  const level = params.get('level');
  const view = params.get('plan');
  if (
    !revision ||
    !publication ||
    pageIndex === undefined ||
    !hash ||
    !/^[a-f0-9]{64}$/.test(hash) ||
    !grid ||
    !level ||
    !/^-?\d+$/.test(level) ||
    !Number.isSafeInteger(Number(level)) ||
    !view ||
    Number(params.get('sectionPage') ?? view.split('.')[0]) !== pageIndex + 1
  )
    return null;
  return {
    revision_id: revision,
    publication_id: publication,
    inputs_sha256: hash,
    grid,
    floor: Number(level),
    direction: params.get('compare') === 'below' ? 'below' : 'above',
    trial: params.get('trial') === '1',
  };
};

/**
 * Старый адрес страницы CAD (`?revision&job&page=<индекс>&view`) -> адрес рабочей области.
 * Лист вне списка (список не получен) адресуется по индексу: позиция обычно ему равна.
 */
export const cadRedirectHref = (
  projectId: string,
  selection: ICadSelection,
  sheets: readonly Pick<SheetRead, 'page_index'>[] | null,
): string => {
  const position =
    selection.page === null
      ? null
      : ((sheets ? sheetPosition(sheets, selection.page) : null) ?? selection.page + 1);
  return workspaceCadHref(projectId, {
    revision: selection.revision,
    position,
    job: selection.job,
    view: selection.view,
  });
};

/**
 * Задание и вид из адреса рабочей области; невалидное отбрасывается. Вид читается и без задания
 * (ссылка со страницы «Расчёты»): тогда он выбирается у самого нового готового задания листа.
 */
export const parseWorkspaceJob = (params: {
  get: (name: string) => string | null;
}): { readonly job: string | null; readonly view: number | null } => ({
  job: asUuid(params.get('job')),
  view: asIndex(params.get('view')),
});

/** Задание закрывает лист: страницы не названы («все плановые») либо среди них есть этот лист. */
export const jobCoversPage = (
  job: Pick<CadJobSummaryRead, 'requested_pages'>,
  pageIndex: number,
): boolean => {
  const pages = job.requested_pages ?? [];
  return pages.length === 0 || pages.includes(pageIndex);
};

/**
 * Лист, на который перейти при выборе задания: текущий, если задание его покрывает, иначе первая
 * из заказанных страниц. Так выбор задания не оставляет рабочую область на постороннем листе.
 */
export const pageForJob = (
  job: Pick<CadJobSummaryRead, 'requested_pages'>,
  currentPage: number | null,
): number | null => {
  if (currentPage !== null && jobCoversPage(job, currentPage)) return currentPage;
  const pages = job.requested_pages ?? [];
  return pages.length > 0 ? Math.min(...pages) : currentPage;
};

/** Разрешены только известные экраны этого проекта. Никогда не используем history.back(). */
export const guideReturn = (projectId: string, raw: string | null): string | null => {
  if (!raw || raw.length > 6000 || /[\\\u0000-\u001f]/.test(raw)) return null;
  const base = '/projects/' + encodeURIComponent(projectId);
  const path = raw.split(/[?#]/)[0];
  if (
    !path ||
    ![
      base,
      base + '/workspace',
      base + '/ifc',
      base + '/building3d',
      base + '/remarks',
      base + '/vor',
    ].includes(path)
  )
    return null;
  const url = new URL(raw, 'https://portal.invalid');
  if (url.pathname !== path || url.searchParams.has('guide') || url.searchParams.has('from'))
    return null;
  return url.pathname + url.search + url.hash;
};
