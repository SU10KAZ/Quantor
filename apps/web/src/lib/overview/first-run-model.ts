import type { CadMonolithVolumeRead } from '@quantor/api-client';

import { isMonolithJobActive } from '@/lib/cad/monolith-queries';
import { plural } from '@/lib/format';

/**
 * Модель по томам КР на «Обзоре»: что готово, что идёт и что можно запустить одной кнопкой.
 * Каждый том попадает ровно в один счётчик, поэтому ошибка не прячется за прежним результатом.
 */
export interface IModelView {
  /** Новые тома КР без единого запуска: только их берёт «Запустить работу». */
  readonly fresh: readonly CadMonolithVolumeRead[];
  readonly ready: number;
  readonly running: number;
  readonly failed: number;
  /** Есть полистовой разбор или прежний запуск, но общего результата нет. */
  readonly rest: number;
  readonly total: number;
  /** Есть что открыть в «Здании», в том числе прежний результат при неудачном повторе. */
  readonly hasModel: boolean;
  /** Сколько всего PDF: ноль - файлов ещё нет. */
  readonly files: number;
}

export const modelView = (volumes: readonly CadMonolithVolumeRead[]): IModelView => {
  // Тот же файл уже обработан или обрабатывается под другим документом - второй раз не запускаем.
  const seen = new Set(
    volumes
      .filter((volume) => !volume.can_start || volume.status !== null)
      .map((volume) => volume.source_sha256),
  );
  const fresh: CadMonolithVolumeRead[] = [];
  let ready = 0;
  let running = 0;
  let failed = 0;
  let rest = 0;
  for (const volume of volumes) {
    if (isMonolithJobActive(volume.status)) running += 1;
    else if (volume.status === 'failed') failed += 1;
    else if (volume.published_job_id !== null) ready += 1;
    else if (!volume.can_start || volume.status !== null) rest += 1;
    else if (volume.suggested && !seen.has(volume.source_sha256)) {
      seen.add(volume.source_sha256);
      fresh.push(volume);
    }
  }
  return {
    fresh,
    ready,
    running,
    failed,
    rest,
    total: fresh.length + ready + running + failed + rest,
    hasModel: volumes.some((volume) => volume.published_job_id !== null),
    files: volumes.length,
  };
};

const VOLUMES_FORMS = ['том', 'тома', 'томов'] as const;

export const volumesCount = (count: number): string => `${count} ${plural(count, VOLUMES_FORMS)}`;

export interface IModelHeading {
  readonly title: string;
  readonly note: string;
}

export const MODEL_EMPTY_HEADING: IModelHeading = {
  title: 'Как начать',
  note: 'Загрузите PDF раздела КР, и здесь появится запуск модели. АР можно добавить сразу или позже',
};

/** Заголовок называет самое важное: сначала то, что ждёт человека, потом ход и итог. */
export const modelHeading = (view: IModelView, canStart: boolean): IModelHeading => {
  if (view.files === 0) return MODEL_EMPTY_HEADING;
  if (view.fresh.length > 0) {
    const started = view.total > view.fresh.length;
    return {
      title: started ? 'Есть новые тома КР' : 'Можно строить модель',
      note: canStart
        ? `Разберём ${volumesCount(view.fresh.length)}. ${started ? 'Готовые тома и ваши решения не изменятся' : 'Потом останется ответить на вопросы по листам'}`
        : 'Запуск доступен участникам с правом загрузки файлов',
    };
  }
  if (view.running > 0) {
    return {
      title: 'Модель строится',
      note: view.hasModel
        ? 'Готовые тома уже можно открыть, остальные появятся сами'
        : 'Страницу можно закрыть, работа продолжится',
    };
  }
  if (view.failed > 0) {
    return {
      title: view.hasModel ? 'Модель неполная' : 'Тома КР не разобраны',
      note: 'Сами ошибки не повторяем. Причина и повтор — в строке документа ниже',
    };
  }
  if (view.hasModel) {
    return view.rest > 0
      ? { title: 'Модель неполная', note: 'Часть томов разобрана только по листам' }
      : {
          title: 'Тома КР разобраны',
          note: 'Откройте модель, ответьте на вопросы по листам, затем переходите к объёмам',
        };
  }
  if (view.rest > 0) {
    return {
      title: 'Общей модели пока нет',
      note: 'Тома уже обрабатывали. Продолжите в строке документа ниже',
    };
  }
  return {
    title: 'Тома КР не найдены',
    note: 'Модель строится по КР. Добавьте PDF этого раздела. Если файл уже загружен, нажмите «Выбрать тома вручную» и включите «Все PDF»',
  };
};

/** Занимает ли модель единственную главную кнопку экрана. */
export const modelLeads = (view: IModelView | null, canStart: boolean): boolean =>
  view !== null && (view.hasModel || (canStart && view.fresh.length > 0));
