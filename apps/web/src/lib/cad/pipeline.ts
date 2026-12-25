import type {
  CadPipelineRead,
  CadPipelineSheetRead,
  CadPipelineStageRead,
  CadPipelineStaleRead,
  CadPipelineViewRead,
} from '@quantor/api-client';

import { cadStageCodeText } from './errors';

/**
 * Состояние конвейера листа CAD для показа (без UI): шаги, их состояния и одна строка итога.
 *
 * Конвейер листа: Калибровка (человек) -> CAD (`cad_pdf_convert`) -> автоматически Конструкции
 * и Зоны -> Одобрение (человек) -> Трассы -> 3D DXF (по требованию). Задания и итоги приходят с
 * сервера как есть; здесь только их свёртка в понятные состояния.
 */

export type PipelineStepKey =
  'calibration' | 'convert' | 'walls' | 'zones' | 'approval' | 'routes' | 'floor3d';

/**
 * `blocked` - предыдущий шаг не выполнен; `skipped` - шаг не нужен (преобразование не выпустило
 * DXF, видов для проверки нет); `review` - ждёт человека (одобрение вида, принятие трасс);
 * `queued` - задание поставлено, но исполнитель CAD ещё занят другим.
 */
export type PipelineStepState =
  'todo' | 'queued' | 'running' | 'done' | 'review' | 'failed' | 'skipped' | 'blocked';

export interface IPipelineStep {
  readonly key: PipelineStepKey;
  readonly label: string;
  readonly state: PipelineStepState;
  readonly detail: string | null;
  /** Последнее задание шага (у шага из нескольких видов - худшего вида); `null` - задания нет. */
  readonly jobId: string | null;
  /**
   * Замечания порога качества у готового шага конструкций: результат есть и доступен. Держат ли
   * они лист, решает сервер (`state`), слово - `qualityWord`. Замечаний нет - поля нет.
   */
  readonly review?: readonly string[];
}

export type PipelineTone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger';

export interface IPipelineSummary {
  readonly tone: PipelineTone;
  readonly label: string;
}

export const PIPELINE_STEP_LABELS: Readonly<Record<PipelineStepKey, string>> = {
  calibration: 'Масштаб / Оси',
  convert: 'Вектор CAD',
  walls: 'Конструкции',
  zones: 'Зоны',
  approval: 'Приёмка',
  routes: 'Трассы',
  floor3d: '3D DXF',
};

export const VIEW_KEYS = ['walls', 'zones', 'approval', 'routes', 'floor3d'] as const;
export type ViewStepKey = (typeof VIEW_KEYS)[number];

const RESULT_NO_CAD = 'no_cad_review_required';
const RESULT_ZONES_SKIPPED = 'zones_skipped_existing';

const isActive = (stage: CadPipelineStageRead | null): boolean =>
  stage !== null && (stage.status === 'queued' || stage.status === 'running');

/** Чем «хуже» состояние, тем раньше оно в списке: при нескольких видах побеждает худшее. */
const SEVERITY: readonly PipelineStepState[] = [
  'failed',
  'running',
  'queued',
  'review',
  'todo',
  'blocked',
  'done',
  'skipped',
];

const severityOf = (state: PipelineStepState): number => SEVERITY.indexOf(state);

const make = (
  key: PipelineStepKey,
  state: PipelineStepState,
  detail: string | null = null,
  jobId: string | null = null,
): IPipelineStep => ({ key, label: PIPELINE_STEP_LABELS[key], state, detail, jobId });

const percentText = (stage: CadPipelineStageRead): string | null =>
  stage.progress === null
    ? null
    : `${Math.round(Math.min(Math.max(stage.progress, 0), 1) * 100)} %`;

/** Состояние этапа по последнему заданию: нет задания - `todo`. */
const stageState = (stage: CadPipelineStageRead | null): PipelineStepState => {
  if (stage === null) return 'todo';
  if (stage.status === 'queued') return 'queued';
  if (stage.status === 'running') return 'running';
  if (stage.status !== 'succeeded' || stage.result_status === 'failed') return 'failed';
  return 'done';
};

const failureText = (stage: CadPipelineStageRead): string => {
  if (stage.error_code) return cadStageCodeText(stage.job_type, stage.error_code);
  return stage.status === 'cancelled' ? 'Отменено' : 'Итог: отказ';
};

/** Подпись хода или причины отказа; у завершённого этапа - `null`. */
const stageDetail = (stage: CadPipelineStageRead | null): string | null => {
  if (stage === null) return null;
  const state = stageState(stage);
  if (state === 'running') return percentText(stage);
  if (state === 'failed') return failureText(stage);
  return null;
};

const stageStep = (key: PipelineStepKey, stage: CadPipelineStageRead | null): IPipelineStep =>
  make(key, stageState(stage), stageDetail(stage), stage?.job_id ?? null);

const REVIEW_FALLBACK = 'результат требует проверки';

/** Причины порога качества итога конструкций; итог не оценивался или замечаний нет - пусто. */
const qualityReasons = (stage: CadPipelineStageRead | null): readonly string[] => {
  if (stage === null || stage.quality_status !== 'review') return [];
  const reasons = stage.quality_reasons ?? [];
  return reasons.length > 0 ? reasons : [REVIEW_FALLBACK];
};

/** Конструкции вида: готовый результат с замечаниями порога качества несёт их причины. */
const wallsStep = (view: CadPipelineViewRead): IPipelineStep => {
  const step = stageStep('walls', view.walls);
  const review = step.state === 'done' ? qualityReasons(view.walls) : [];
  return review.length > 0 ? { ...step, review } : step;
};

const zonesWord = (count: number): string => {
  const tail = count % 100;
  const last = count % 10;
  if (tail >= 11 && tail <= 14) return 'зон';
  if (last === 1) return 'зона';
  if (last >= 2 && last <= 4) return 'зоны';
  return 'зон';
};

const zonesStep = (view: CadPipelineViewRead): IPipelineStep => {
  const stage = view.zones;
  const state = stageState(stage);
  if (stage === null) {
    // Зоны могли разметить вручную, без автоматического задания.
    return view.zones_count > 0
      ? make('zones', 'done', `${view.zones_count} ${zonesWord(view.zones_count)}`)
      : make('zones', 'todo');
  }
  if (state !== 'done') return make('zones', state, stageDetail(stage), stage.job_id);
  if (stage.result_status === RESULT_ZONES_SKIPPED) {
    return make('zones', 'done', 'на листе уже были зоны');
  }
  return make('zones', 'done', `${view.zones_count} ${zonesWord(view.zones_count)}`);
};

/**
 * Авторазметка зон не нашла решения на этом листе: квартир нет (нет марок помещений) или CAD не
 * совместился с PDF. Повтор с теми же входами даст то же; зоны размечает человек, а одобрению вида
 * и трассам они не нужны (сервер одобряет вид без зон, трассы зон не читают).
 */
const ZONES_NOT_FOUND_CODES: ReadonlySet<string> = new Set([
  'CAD_MEP_NOT_BUILT',
  'CAD_INPUT_INVALID',
]);

export const isZonesNotFound = (stage: CadPipelineStageRead | null): boolean =>
  stage !== null &&
  stage.job_type === 'cad_zones' &&
  stageState(stage) === 'failed' &&
  ZONES_NOT_FOUND_CODES.has(stage.error_code ?? '');

const approvalStep = (view: CadPipelineViewRead, walls: IPipelineStep, zones: IPipelineStep) => {
  if (view.approved) return make('approval', 'done');
  // Зоны, которые авторазметка не нашла, одобрение не держат: иначе лист застревает без выхода.
  const zonesReady = zones.state === 'done' || isZonesNotFound(view.zones);
  const ready = walls.state === 'done' && zonesReady;
  return make('approval', ready ? 'review' : 'blocked', ready ? 'нужно решение человека' : null);
};

const routesStep = (view: CadPipelineViewRead): IPipelineStep => {
  const stage = view.routes;
  if (stage === null) return make('routes', view.approved ? 'todo' : 'blocked');
  const state = stageState(stage);
  if (state !== 'done') return make('routes', state, stageDetail(stage), stage.job_id);
  return view.routes_accepted
    ? make('routes', 'done', 'приняты')
    : make('routes', 'review', 'ждут принятия');
};

const floor3dStep = (view: CadPipelineViewRead): IPipelineStep => {
  if (view.floor3d !== null) return stageStep('floor3d', view.floor3d);
  // Необязательный этап: без задания это не проблема, а «можно построить».
  return make('floor3d', view.routes_accepted ? 'todo' : 'blocked');
};

/** Шаги одного вида (для управления конвейером по видам). */
export const viewSteps = (view: CadPipelineViewRead): Record<ViewStepKey, IPipelineStep> => {
  const walls = wallsStep(view);
  const zones = zonesStep(view);
  return {
    walls,
    zones,
    approval: approvalStep(view, walls, zones),
    routes: routesStep(view),
    floor3d: floor3dStep(view),
  };
};

/** Код отказа преобразования: масштаб не подтверждён размерами чертежа (ADR-0045). */
export const AUTO_SCALE_UNCONFIRMED = 'CAD_AUTO_SCALE_UNCONFIRMED';

/**
 * Автоматический масштаб не подтвердился, а ручной калибровки нет: повтор тех же параметров даст
 * тот же отказ, листу нужна калибровка человека.
 */
export const isAutoScaleUnconfirmed = (sheet: CadPipelineSheetRead): boolean =>
  !sheet.calibrated &&
  sheet.convert !== null &&
  stageState(sheet.convert) === 'failed' &&
  sheet.convert.error_code === AUTO_SCALE_UNCONFIRMED;

const CALIBRATION_AUTO = 'Масштаб: авто';
const CALIBRATION_MANUAL_NEEDED = 'нужна ручная калибровка';

/**
 * Калибровка не блокирует преобразование: без неё масштаб определяется по размерам чертежа.
 * Решения человека она требует только после отказа `CAD_AUTO_SCALE_UNCONFIRMED`.
 */
const calibrationStep = (sheet: CadPipelineSheetRead): IPipelineStep => {
  if (sheet.calibrated) return make('calibration', 'done');
  if (isAutoScaleUnconfirmed(sheet)) return make('calibration', 'todo', CALIBRATION_MANUAL_NEEDED);
  if (sheet.convert !== null && sheet.scale_source === 'auto') {
    return make('calibration', 'done', CALIBRATION_AUTO);
  }
  return make('calibration', 'todo');
};

export const convertStep = (sheet: CadPipelineSheetRead): IPipelineStep => {
  const stage = sheet.convert;
  if (stage === null) return make('convert', 'todo');
  const step = stageStep('convert', stage);
  if (step.state === 'done' && stage.result_status === RESULT_NO_CAD) {
    return make('convert', 'done', 'DXF не выпущен');
  }
  return step;
};

const worst = (steps: readonly IPipelineStep[]): IPipelineStep => {
  const first = steps[0] as IPipelineStep;
  return steps.reduce(
    (best, step) => (severityOf(step.state) < severityOf(best.state) ? step : best),
    first,
  );
};

/**
 * Шаги листа в порядке конвейера. Виды с DXF сворачиваются по каждому шагу: побеждает худшее
 * состояние (ошибка, идёт, ждёт человека, не начато, заблокировано, готово). Пока преобразование
 * не выполнено, шаги после него заблокированы; если DXF не выпущен - пропущены.
 */
export const sheetSteps = (sheet: CadPipelineSheetRead): IPipelineStep[] => {
  const calibration = calibrationStep(sheet);
  const convert = convertStep(sheet);

  if (convert.state !== 'done') {
    return [calibration, convert, ...VIEW_KEYS.map((key) => make(key, 'blocked'))];
  }

  const views = sheet.views.filter((view) => view.has_dxf);
  if (views.length === 0) {
    return [calibration, convert, ...VIEW_KEYS.map((key) => make(key, 'skipped'))];
  }

  const perView = views.map(viewSteps);
  const merged = VIEW_KEYS.map((key) => {
    const step = worst(perView.map((steps) => steps[key]));
    // Замечания порога качества собираются со всех видов: готовый шаг листа несёт их все.
    const review = [...new Set(perView.flatMap((steps) => steps[key].review ?? []))];
    return step.state === 'done' && review.length > 0 ? { ...step, review } : step;
  });
  return [calibration, convert, ...merged];
};

/** Основные шаги листа: дорожка конвейера без необязательного 3D DXF. */
export const MAIN_STEP_KEYS = [
  'calibration',
  'convert',
  'walls',
  'zones',
  'approval',
  'routes',
] as const;

export const MAIN_STEP_TOTAL = MAIN_STEP_KEYS.length;

const mainSteps = (sheet: CadPipelineSheetRead): IPipelineStep[] =>
  sheetSteps(sheet).filter((step) =>
    (MAIN_STEP_KEYS as readonly PipelineStepKey[]).includes(step.key),
  );

/** Сколько из шести основных шагов закончено (готово или не требуется). */
export const sheetProgress = (sheet: CadPipelineSheetRead): { done: number; total: 6 } => ({
  // Готовому листу необязательные шаги (незапущенные трассы) не недостача.
  done:
    sheet.state === 'done'
      ? MAIN_STEP_TOTAL
      : mainSteps(sheet).filter((step) => step.state === 'done' || step.state === 'skipped').length,
  total: MAIN_STEP_TOTAL,
});

const STATE_TONES: Readonly<Record<CadPipelineSheetRead['state'], PipelineTone>> = {
  done: 'success',
  failed: 'danger',
  running: 'accent',
  review: 'warning',
  idle: 'neutral',
};

const runningLabel = (sheet: CadPipelineSheetRead, steps: readonly IPipelineStep[]): string => {
  // Новый прогон CAD поверх готового результата: шаги показывают прежний прогон.
  if (isUpdateActive(sheet)) return 'CAD обновляется';
  const running = steps.find((step) => step.state === 'running');
  if (!running) return 'В очереди';
  const percent = running.detail?.endsWith('%') ? ` · ${running.detail}` : '';
  return `Идёт: ${running.label}${percent}`;
};

const failedLabel = (steps: readonly IPipelineStep[]): string => {
  const failed = steps.find((step) => step.state === 'failed');
  if (failed) return `Ошибка: ${failed.label}`;
  // DXF не выпущен: все шаги после CAD пропущены, считать нечего.
  return steps.some((step) => step.state === 'skipped') ? 'CAD: DXF не выпущен' : 'Ошибка';
};

const reviewLabel = (steps: readonly IPipelineStep[]): string => {
  const waiting = steps.find((step) => step.state === 'review');
  if (waiting?.key === 'approval') return 'Нужно: одобрить вид';
  if (waiting?.key === 'routes') return 'Нужно: принять трассы';
  const quality = steps.find((step) => (step.review ?? []).length > 0);
  return quality ? `На проверку: ${quality.label}` : 'На проверку';
};

const idleLabel = (sheet: CadPipelineSheetRead, steps: readonly IPipelineStep[]): string => {
  // Нетронутый лист: ни калибровки, ни задания.
  if (sheet.convert === null && !sheet.calibrated) return 'Не запущено';
  // Калибровка - необязательный шаг: масштаб определяется автоматически.
  const todo = steps.find((step) => step.state === 'todo' && step.key !== 'calibration');
  return todo ? `Не запущено: ${todo.label}` : 'Не запущено';
};

const summaryLabel = (sheet: CadPipelineSheetRead, steps: readonly IPipelineStep[]): string => {
  switch (sheet.state) {
    case 'running':
      return runningLabel(sheet, steps);
    case 'failed':
      return failedLabel(steps);
    case 'review':
      return reviewLabel(steps);
    case 'idle':
      return idleLabel(sheet, steps);
    case 'done':
      return 'Готово';
  }
};

/**
 * Одна строка о состоянии листа. Само состояние определяет сервер (`sheet.state`), здесь только тон
 * и подробность подписи по шагам. Необязательный 3D DXF в подпись не входит.
 */
export const sheetSummary = (sheet: CadPipelineSheetRead): IPipelineSummary => ({
  tone: STATE_TONES[sheet.state],
  label: summaryLabel(sheet, mainSteps(sheet)),
});

/** Состояние листа одним словом для узкой шапки: «Нужно: одобрить вид» - «Одобрить». */
export const shortStateLabel = (label: string): string => {
  const [state = label, detail = ''] = label.split(': ');
  if (state === 'CAD') return 'Нет DXF';
  const [action = ''] = detail.split(' ');
  return state === 'Нужно' && action !== ''
    ? `${action.charAt(0).toUpperCase()}${action.slice(1)}`
    : state;
};

/** Слово о замечаниях порога качества: на готовом листе (человек его одобрил) проверки они не ждут. */
export const qualityWord = (state: CadPipelineSheetRead['state'] | undefined): string =>
  state === 'done' ? 'с замечаниями' : 'на проверку';

/**
 * Метка замечаний листа: причины порога качества конструкций. Показывается на любой стадии
 * конвейера, в том числе рядом с «Готово»: результаты доступны, причины не прячутся.
 */
export const sheetQualityBadge = (
  sheet: CadPipelineSheetRead,
): { label: string; reasons: readonly string[] } | null => {
  const reasons = sheetSteps(sheet).find((step) => step.key === 'walls')?.review ?? [];
  return reasons.length > 0 ? { label: qualityWord(sheet.state), reasons } : null;
};

const STALE_STAGE_LABELS: Readonly<Record<CadPipelineStaleRead['stage'], string>> = {
  convert: PIPELINE_STEP_LABELS.convert,
  walls: PIPELINE_STEP_LABELS.walls,
  zones: PIPELINE_STEP_LABELS.zones,
};

/** «Конструкции: было cad_walls.v1.14, стало cad_walls.v1.15»; версии нет - «версия неизвестна». */
export const staleText = (item: CadPipelineStaleRead): string =>
  `${STALE_STAGE_LABELS[item.stage]}: было ${item.was ?? 'версия неизвестна'}, стало ${item.now}`;

/** Устаревшие этапы листа; одинаковые строки разных видов схлопываются. */
export const sheetStaleTexts = (sheet: CadPipelineSheetRead): readonly string[] => [
  ...new Set((sheet.stale ?? []).map(staleText)),
];

/**
 * Подсказка метки «устарел»: какие шаги посчитаны старой версией движка и что нажать. Версии
 * движка («было …, стало …») - строками ниже, см. `sheetStaleTexts`.
 */
export const sheetStaleHint = (sheet: CadPipelineSheetRead): string | null => {
  const stages = [...new Set((sheet.stale ?? []).map((item) => STALE_STAGE_LABELS[item.stage]))];
  return stages.length === 0
    ? null
    : `Посчитан старой версией движка (${stages.join(', ')}) — «Пересчитать устаревшие»`;
};

export const isSheetStale = (sheet: CadPipelineSheetRead): boolean =>
  (sheet.stale ?? []).length > 0;

/** Идёт или стоит в очереди обновление CAD листа (более новый прогон после показанного). */
export const isUpdateActive = (sheet: CadPipelineSheetRead): boolean =>
  isActive(sheet.update ?? null);

/**
 * Метка обновления CAD листа: новый прогон идёт или упал, а показан прежний результат. Нет
 * обновления - `null`. Идущее обновление сервер считает работой по листу (`running`), упавшее
 * состояние листа не меняет.
 */
export const sheetUpdateBadge = (
  sheet: CadPipelineSheetRead,
): { tone: 'accent' | 'danger'; label: string; hint: string } | null => {
  const update = sheet.update ?? null;
  if (update === null) return null;
  if (isActive(update)) {
    return {
      tone: 'accent',
      label: 'обновляется',
      hint: 'Идёт новый прогон CAD листа; показан прежний готовый результат.',
    };
  }
  return {
    tone: 'danger',
    label: 'обновление не удалось',
    hint: `${failureText(update)}. Показан прежний готовый результат.`,
  };
};

/** Хоть один этап хоть одного листа в очереди или идёт: ответ нужно опрашивать. */
export const pipelineHasActive = (data: CadPipelineRead | null | undefined): boolean =>
  (data?.sheets ?? []).some(
    (sheet) =>
      isActive(sheet.convert) ||
      isActive(sheet.update ?? null) ||
      sheet.views.some(
        (view) =>
          isActive(view.walls) ||
          isActive(view.zones) ||
          isActive(view.routes) ||
          isActive(view.floor3d),
      ),
  );
