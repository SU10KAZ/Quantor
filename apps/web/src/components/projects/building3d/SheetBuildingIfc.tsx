import type {
  CadMaskIfcReport,
  CadModelIfcSkippedRead,
  CadModelIfcVerificationRead,
} from '@quantor/api-client';
import { useState, type FC } from 'react';

import { IfcPreview } from '@/components/projects/IfcPreview';
import { Button } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import {
  isMaskIfcActive,
  useCreateMaskIfc,
  useDownloadMaskIfc,
  useDownloadMaskIfcReport,
  useMaskIfc,
} from '@/lib/cad/mask-ifc-queries';
import type { ISheetSource, SheetFrame } from '@/lib/cad/sheet-building';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';
import { formatWhen } from '@/lib/format';

import { modelSelect } from './model-select';

const FRAME_NAMES: Readonly<Record<SheetFrame, string>> = {
  building: 'Сетка здания',
  volume: 'Свои оси тома',
};
const FRAMES: readonly SheetFrame[] = ['building', 'volume'];

const viewDefinition = (report: CadMaskIfcReport): string =>
  report.view_definition || 'CoordinationView';

const groupSkipped = (skipped: readonly CadModelIfcSkippedRead[]) => {
  // Берём первое совпадение. Причина пропуска стены по высоте может упоминать толщину плиты.
  const groups = [
    { label: 'Проёмы', pattern: /про[ёе]м/i, count: 0 },
    { label: 'Высоты стен/колонн', pattern: /высот|стена или колонна/i, count: 0 },
    { label: 'Толщины плит', pattern: /толщин|плита без подтвержд/i, count: 0 },
    { label: 'Сетка осей', pattern: /сетк[ае]|осей|место неоднозначно/i, count: 0 },
    { label: 'Отметки', pattern: /отметк/i, count: 0 },
    { label: 'На проверке у человека', pattern: /на проверке у человека/i, count: 0 },
    {
      label: 'Пустые виды / нет плана',
      pattern: /нет тел|без контуров|не удалось выделить план/i,
      count: 0,
    },
  ];
  const other = { label: 'Прочее', count: 0 };
  for (const item of skipped) {
    const group = groups.find(({ pattern }) => pattern.test(item.reason)) ?? other;
    group.count += item.count ?? 1;
  }
  return [...groups, other].filter(({ count }) => count > 0);
};

const Report: FC<{ readonly report: CadMaskIfcReport }> = ({ report }) => {
  const elements = Object.values(report.elements).reduce((sum, count) => sum + count, 0);
  const coverage =
    Number.isFinite(report.views_exported) && Number.isFinite(report.views_total)
      ? `Видов в файле: ${report.views_exported} из ${report.views_total}, элементов: ${elements}`
      : `Элементов: ${elements}`;
  const skipped = report.skipped ?? [];
  const groups = groupSkipped(skipped);
  const profile = viewDefinition(report);
  return (
    <>
      <p className="font-medium text-warning">Предварительно, не принято</p>
      <p>
        {coverage}
        {Number.isFinite(report.storeys) && <span>, этажей: {report.storeys}</span>}
      </p>
      <p className="[overflow-wrap:anywhere]">
        Профиль IFC: {profile}
        {profile === 'ReferenceView_V1.2' ? ' (Москва)' : ''}
      </p>
      {(report.notes ?? []).map((note, index) => (
        <p key={index} className="[overflow-wrap:anywhere]">
          {note}
        </p>
      ))}
      {groups.length > 0 && (
        <>
          <p className="font-medium text-text">Пропуски по причинам</p>
          <ul aria-label="Сводка не вошедших" className="flex flex-wrap gap-[var(--s-2)]">
            {groups.map(({ label, count }) => (
              <li key={label}>
                {label}: <span className="font-medium text-text">{count}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {skipped.length > 0 && (
        <details>
          <summary className="cursor-pointer py-3.5 text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">
            Не вошло: {skipped.length}
          </summary>
          <ul aria-label="Не вошло в IFC" className="grid gap-[var(--s-2)]">
            {skipped.map((item, index) => (
              <li key={index} className="[overflow-wrap:anywhere]">
                {item.floor}: {item.reason}
                {(item.count ?? 1) > 1 ? ` (${item.count})` : ''}
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
};

const Verification: FC<{
  readonly verification: CadModelIfcVerificationRead;
  readonly report: CadMaskIfcReport;
}> = ({ verification, report }) => {
  if (verification.status === 'queued') return <p role="status">Проверка IFC в очереди…</p>;
  if (verification.status === 'running') return <p role="status">Проверка IFC выполняется…</p>;
  if (verification.status === 'failed') {
    return (
      <p role="status" className="text-warning [overflow-wrap:anywhere]">
        Проверка IFC не выполнена: {verification.error_message ?? 'ошибка проверки'}
      </p>
    );
  }
  if (verification.status === 'cancelled') return <p role="status">Проверка IFC отменена</p>;
  if (verification.moscow_content_verified === true) {
    return <p role="status">Проверка RV 1.2 пройдена</p>;
  }

  const totalIssues =
    (verification.issues?.length ?? 0) +
    (verification.disallowed_entities?.length ?? 0) +
    (verification.schema_issues?.length ?? 0);
  if (
    viewDefinition(report) === 'CoordinationView' ||
    verification.moscow_reference_view_ok === false
  ) {
    return (
      <p role="status">
        Проверка завершена: профиль не ReferenceView_V1.2
        {totalIssues > 0 ? ` · замечаний: ${totalIssues}` : ''}
      </p>
    );
  }
  return <p role="status">Проверка выявила замечания ({totalIssues})</p>;
};

interface IVolumeExportProps {
  readonly projectId: string;
  readonly source: ISheetSource;
  readonly frame: SheetFrame;
  /** Выпуск сетки здания, на котором том стоит сейчас. */
  readonly gridReleaseId: string | null;
}

/** Выгрузка тома в одной системе координат: состояние задания, кнопки и отчёт о готовом файле. */
const VolumeExport: FC<IVolumeExportProps> = ({ projectId, source, frame, gridReleaseId }) => {
  const query = useMaskIfc(projectId, source.revisionId, frame);
  const create = useCreateMaskIfc(projectId, source.revisionId, frame);
  const download = useDownloadMaskIfc(projectId);
  const downloadReport = useDownloadMaskIfcReport(projectId);
  const data = query.data ?? null;
  const active = create.isPending || isMaskIfcActive(data);
  // Последний готовый файл: отказ повторной выгрузки его не прячет.
  const file = data?.file ?? null;
  // И для своих осей: в них остаётся то, что не село на сетку, а null значит, что сетки не было.
  const gridChanged = file !== null && (file.report.grid_release_id ?? null) !== gridReleaseId;
  const wrongSource =
    file !== null && (file.report.revision_id !== source.revisionId || file.report.frame !== frame);
  const current =
    file !== null &&
    !wrongSource &&
    !gridChanged &&
    file.report.masks_job_id === source.jobId &&
    file.report.beams_m3 != null;
  const jobId = data?.job_id ?? null;
  const reportJobId = file?.verification?.report_ready === true ? file.job_id : null;
  const [before, setBefore] = useState<string | null>(null);
  // Ответ мог потеряться, а задание на сервере появиться: тогда ошибка постановки уже неверна.
  const createError = jobId === before ? create.error : null;
  const reportError = downloadReport.variables === reportJobId ? downloadReport.error : null;
  const error = createError ?? download.error ?? reportError ?? query.error;

  const resetErrors = () => {
    if (create.isError) create.reset();
    if (download.isError) download.reset();
    if (downloadReport.isError) downloadReport.reset();
  };

  let failure: string | null = null;
  if (error !== null) failure = cadErrorText(error);
  else if (data?.status === 'failed') failure = data.error_message ?? 'Выгрузка не удалась';
  else if (data?.status === 'cancelled') failure = 'Выгрузка отменена';

  return (
    <>
      <div className="flex flex-wrap gap-[var(--s-2)]">
        <Button
          className="min-h-[44px]"
          disabled={active || query.isPending}
          onClick={() => {
            resetErrors();
            setBefore(jobId);
            create.mutate();
          }}
        >
          {active ? 'Готовим файл…' : file === null ? 'Подготовить IFC' : 'Подготовить заново'}
        </Button>
        {current && <IfcPreview model={{ projectId, jobId: file.job_id, preliminary: true }} />}
        {current && (
          <Button
            variant="primary"
            className="min-h-[44px]"
            disabled={download.isPending}
            onClick={() => {
              resetErrors();
              download.mutate(file);
            }}
          >
            {download.isPending ? 'Скачиваем…' : 'Скачать IFC'}
          </Button>
        )}
        {reportJobId !== null && (
          <Button
            className="min-h-[44px]"
            disabled={downloadReport.isPending}
            onClick={() => {
              resetErrors();
              downloadReport.mutate(reportJobId);
            }}
          >
            {downloadReport.isPending ? 'Скачиваем отчёт…' : 'Скачать отчёт проверки'}
          </Button>
        )}
      </div>
      <p role="status" className="sr-only">
        {active && 'Готовим файл'}
        {!active && current && data?.status === 'succeeded' && 'Файл готов'}
      </p>
      {failure !== null && (
        <p role="alert" className="text-danger [overflow-wrap:anywhere]">
          {failure}
        </p>
      )}
      {file !== null && (
        <>
          <p className="[overflow-wrap:anywhere]">
            Файл от {formatWhen(file.created_at)}, том {file.report.filename}
          </p>
          {wrongSource && (
            <p className="text-warning">
              Файл относится к другому тому или системе координат. Подготовьте IFC заново.
            </p>
          )}
          {file.report.masks_job_id !== source.jobId && (
            <p className="text-warning">
              Контуры обновились после выгрузки, подготовьте файл заново
            </p>
          )}
          {file.report.beams_m3 == null && (
            <p className="text-warning">
              Этот файл подготовлен до добавления балок. Подготовьте IFC заново, чтобы включить их.
            </p>
          )}
          {gridChanged && (
            <p className="text-warning">
              Сетка здания у файла и у модели на экране разная: обновите модель и подготовьте файл
              заново
            </p>
          )}
          {current && <Report report={file.report} />}
          {file.verification != null && (
            <>
              <Verification verification={file.verification} report={file.report} />
              <p>Внешние проверки не пройдены. Файл не готов к сдаче.</p>
            </>
          )}
        </>
      )}
    </>
  );
};

interface IVolumeFramesProps {
  readonly projectId: string;
  readonly state: ISheetVolumeState;
  /** Том открыт отдельно: на экране его виды в своих осях. */
  readonly alone: boolean;
  readonly picked: SheetFrame | null;
  readonly onPick: (frame: SheetFrame | null) => void;
}

/** Системы координат, в которых у тома есть тела. Пока модели нет, они неизвестны и ставить нечего. */
const VolumeFrames: FC<IVolumeFramesProps> = ({ projectId, state, alone, picked, onPick }) => {
  const { source, volume, loading } = state;
  const frames = FRAMES.filter((item) => volume?.storeys.some((storey) => storey.frame === item));
  const wanted = picked ?? (alone ? 'volume' : 'building');
  const frame = frames.find((item) => item === wanted) ?? frames[0];

  if (volume === null || frame === undefined) {
    let reason = 'Модель тома не построена. Причина — в панели «Конструкции», раздел «Тома».';
    if (volume !== null) reason = 'В модели тома нет конструкций для выгрузки.';
    else if (loading) reason = 'Собираем модель тома, выгрузка станет доступна после неё.';
    return (
      <>
        <div>
          <Button className="min-h-[44px]" disabled>
            Подготовить IFC
          </Button>
        </div>
        <p role="status">{reason}</p>
      </>
    );
  }
  return (
    <>
      {frames.length > 1 ? (
        <label className="grid gap-[var(--s-2)] text-sm text-text">
          <span className="font-medium">Система координат</span>
          <select
            className={`${modelSelect} w-full max-lg:min-h-[44px]`}
            value={frame}
            onChange={(event) => onPick(FRAMES.find((item) => item === event.target.value) ?? null)}
          >
            {frames.map((item) => (
              <option key={item} value={item}>
                {FRAME_NAMES[item]}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>Система координат: {FRAME_NAMES[frame]}</p>
      )}
      <VolumeExport
        key={frame}
        projectId={projectId}
        source={source}
        frame={frame}
        gridReleaseId={volume.gridReleaseId}
      />
    </>
  );
};

/** Выбор человека: null — как открыто на экране. */
export interface IIfcChoice {
  readonly volume: string | null;
  readonly frame: SheetFrame | null;
}

export const NO_IFC_CHOICE: IIfcChoice = { volume: null, frame: null };

interface ISheetBuildingIfcProps {
  readonly projectId: string;
  readonly volumes: readonly ISheetVolumeState[];
  /** Том, открытый отдельно: он выбран по умолчанию. */
  readonly solo: string | null;
  /** Хранит экран: вкладка размонтируется, а выбор должен дождаться возвращения. */
  readonly choice: IIfcChoice;
  readonly onChoice: (choice: IIfcChoice) => void;
}

/** Черновик по контурам КР в IFC: по файлу на том и систему координат. Рисуется, когда выгрузка включена. */
export const SheetBuildingIfc: FC<ISheetBuildingIfcProps> = ({
  projectId,
  volumes,
  solo,
  choice,
  onChoice,
}) => {
  const state =
    volumes.find(({ source }) => source.revisionId === choice.volume) ??
    volumes.find(({ source }) => source.revisionId === solo) ??
    volumes[0];
  const revisionId = state?.source.revisionId;
  return (
    <section
      aria-label="Черновик в IFC"
      className="grid gap-[var(--s-2)] p-[var(--s-4)] text-xs text-muted"
    >
      <h3 className="text-sm font-medium text-text">Черновик по листам КР в IFC</h3>
      <p>Построен по контурам, человеком не принят. Файл — на один том.</p>
      {volumes.length > 1 && (
        <label className="grid gap-[var(--s-2)] text-sm text-text">
          <span className="font-medium">Том</span>
          <select
            className={`${modelSelect} w-full max-lg:min-h-[44px]`}
            value={revisionId}
            onChange={(event) => onChoice({ volume: event.target.value, frame: null })}
          >
            {volumes.map(({ source }) => (
              <option key={source.revisionId} value={source.revisionId}>
                {source.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {state && (
        <VolumeFrames
          key={revisionId}
          projectId={projectId}
          state={state}
          alone={revisionId === solo}
          picked={choice.frame}
          onPick={(frame) => onChoice({ volume: state.source.revisionId, frame })}
        />
      )}
    </section>
  );
};
