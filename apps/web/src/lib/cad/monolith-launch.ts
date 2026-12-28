import type { CadMonolithJobCreate, CadMonolithRevisionRead } from '@quantor/api-client';

/** Состояние кнопки построения масок КР. Чистая функция: правила одни для всех экранов. */

export type MonolithLaunchStatus = 'none' | 'queued' | 'running' | 'done' | 'failed';

export interface IMonolithLaunch {
  readonly label: string;
  /** Том уже обработан: перед запуском нужно подтверждение. */
  readonly rebuild: boolean;
  readonly body: CadMonolithJobCreate;
  readonly status: MonolithLaunchStatus;
  readonly statusText: string | null;
  /** Почему запустить нельзя; `null` — можно. */
  readonly blocked: string | null;
  /** Что произойдёт с прежними масками и правками. */
  readonly warnings: readonly string[];
}

const KEEP_UNTIL_DONE =
  'Прежние контуры видны, пока новые не построены целиком. При ошибке остаются прежние.';
const DONT_TOUCH =
  'Не меняйте листы во время построения: если лист изменится, новый результат не будет принят, а ваша правка останется.';
const ALL_SHEETS =
  'Новый результат примется, только если контуры построятся на каждом листе, где они есть сейчас.';

const HEIGHTS =
  'Высоты и толщины, заданные вручную в «Здании», и решения по контролю этажей относятся к прежним контурам и не переносятся: задайте их заново.';

/** Что будет с листами, которые уже проверяли люди. */
const editedText = (count: number): string =>
  `Листов с вашими замечаниями или отметками проверки: ${count}. Замечания и рамки сохранятся, но контуры под ними будут новыми. Сверьте их заново: лист станет «Не проверен».`;

const warningsOf = (report: CadMonolithRevisionRead): readonly string[] => {
  const mode = report.published_stage_mode;
  if (mode !== 'mask_snapshot' && mode !== 'auto_masks')
    return [
      'Прежние контуры заменятся после успешного построения. При ошибке остаются прежние.',
      'Замечания к листам и статусы проверки могут обновиться.',
    ];
  const edited = report.edited_sheets ?? 0;
  return [
    KEEP_UNTIL_DONE,
    ...(mode === 'mask_snapshot'
      ? [
          'Сейчас показан снимок, который загрузила команда Quantor. Контуры, исправленные в нём вручную, не переносятся: контуры всего тома строятся заново по PDF.',
          'Поэтажный расчёт плит из снимка относится к прежним контурам и перестанет показываться в «Здании». Если новый не соберётся, предварительных объёмов по тому не будет.',
        ]
      : [
          'Все контуры тома заменятся новыми. «Здание» и предварительные объёмы пересчитаются по ним и могут измениться.',
        ]),
    HEIGHTS,
    ...(edited > 0 ? [editedText(edited)] : []),
    ALL_SHEETS,
    DONT_TOUCH,
  ];
};

const statusOf = (
  report: CadMonolithRevisionRead,
): Pick<IMonolithLaunch, 'status' | 'statusText'> => {
  const job = report.latest_job;
  switch (job?.status) {
    case 'queued':
      return { status: 'queued', statusText: 'В очереди' };
    case 'running':
      return { status: 'running', statusText: 'Идёт построение' };
    case 'failed':
    case 'cancelled': {
      const reason = job.error_message ?? job.error_code;
      const head = job.status === 'failed' ? 'Ошибка' : 'Отменено';
      return {
        status: 'failed',
        statusText: `${head}${reason ? `: ${reason}` : ''}${
          report.total_sheets > 0 ? '. Показаны прежние контуры' : ''
        }`,
      };
    }
    case 'succeeded':
      // Успешное построение - норма: о нём говорят сами контуры и состояния листов.
      return { status: 'done', statusText: null };
    default:
      return { status: 'none', statusText: null };
  }
};

export const monolithLaunch = (
  report: CadMonolithRevisionRead,
  canLaunch: boolean,
): IMonolithLaunch => {
  const rebuild = report.total_sheets > 0;
  const state = statusOf(report);
  let blocked: string | null = null;
  if (!canLaunch) blocked = 'Нет права запускать обработку документов';
  else if (state.status === 'queued' || state.status === 'running')
    blocked = 'Дождитесь окончания текущей обработки';
  else if (report.approved_count > 0)
    blocked = `Принято листов: ${report.approved_count}. Принятые листы не перестраиваются: верните их на проверку`;
  else if (!report.current_generator_version)
    blocked = 'Построение контуров по схемам КР на сервере не настроено';
  const previous = report.published_job_id;
  return {
    label: rebuild ? 'Построить контуры заново' : 'Построить контуры',
    rebuild,
    body: previous
      ? { stage_mode: 'auto_masks', previous_job_id: previous }
      : rebuild
        ? { force: true }
        : { stage_mode: 'auto_masks' },
    ...state,
    blocked,
    warnings: rebuild ? warningsOf(report) : [],
  };
};
