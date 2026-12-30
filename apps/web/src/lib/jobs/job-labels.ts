import type { JobStatus, JobType } from '@quantor/api-client';

import type { BadgeTone } from '@/components/ui';

/** Подписи заданий и состояний для эксплуатационных экранов: очередь по всем проектам. */

export const JOB_TYPE_LABELS: Readonly<Record<JobType, string>> = {
  legacy_import: 'Импорт пакета',
  pdf_geometry_extract: 'Геометрия PDF',
  cad_pdf_convert: 'Лист: контуры чертежа',
  cad_mep_route: 'Инженерные сети: трассы',
  cad_walls: 'Лист: конструкции',
  cad_outline_review: 'Проверка контуров',
  cad_ai_review: 'Проверка ИИ',
  cad_ai_vor_map: 'ВОР: сопоставление Claude',
  cad_floor3d_dxf: 'Лист: 3D DXF',
  cad_zones: 'Лист: зоны',
  cad_sections: 'Лист: разрезы',
  cad_facades: 'Лист: фасады',
  cad_monolith: 'Конструкции КР',
  cad_eom_route: 'Электрика и слабые токи',
  cad_style_preview: 'Профиль оформления',
  model_ifc_import: 'Модель из IFC',
  sheet_passport_extract: 'Разбор паспортов листов',
  doc_questions_search: 'Вопросы к документации',
  sheet_register_extract: 'Ведомости листов',
  plan_align: 'Совмещение планов',
  tender_base_release: 'Выпуск базы для TENDER',
  project_volumes: 'Объёмы проекта',
  cad_model_ifc: 'Выгрузка модели в IFC',
  cad_ifc_verify: 'Проверка IFC',
  cad_monolith_source: 'Сравнение АР и КР',
  cad_mask_ifc: 'Черновик модели КР в IFC',
};

export const jobTypeLabel = (jobType: JobType): string => JOB_TYPE_LABELS[jobType] ?? jobType;

export interface IJobStatusView {
  readonly label: string;
  readonly tone: BadgeTone;
}

const JOB_STATUS_VIEWS: Readonly<Record<JobStatus, IJobStatusView>> = {
  queued: { label: 'В очереди', tone: 'neutral' },
  running: { label: 'Выполняется', tone: 'accent' },
  succeeded: { label: 'Готово', tone: 'success' },
  failed: { label: 'Ошибка', tone: 'danger' },
  cancelled: { label: 'Отменено', tone: 'neutral' },
};

export const jobStatusView = (status: JobStatus): IJobStatusView => JOB_STATUS_VIEWS[status];

/** Доля 0..1 в целые проценты; доли нет — `null` (выдуманных процентов не показываем). */
export const progressPercent = (progress: number | null): number | null =>
  progress === null ? null : Math.round(Math.min(Math.max(progress, 0), 1) * 100);
