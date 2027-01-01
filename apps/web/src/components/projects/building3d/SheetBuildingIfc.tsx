import type { CadMaskIfcReport, CadModelIfcVerificationRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { IfcPreview } from '@/components/projects/IfcPreview';
import { Button, StatusBadge, type BadgeTone } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import {
  isMaskIfcActive,
  useCreateMaskIfc,
  useDownloadMaskIfc,
  useDownloadMaskIfcReport,
  useMaskIfc,
} from '@/lib/cad/mask-ifc-queries';
import type { ISheetNotBuilt, ISheetSource, SheetFrame } from '@/lib/cad/sheet-building';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';
import { formatWhen } from '@/lib/format';
import { useFeatures } from '@/lib/queries';

import {
  countIssues,
  IfcMetrics,
  SkippedSummaryList,
  VerificationIssuesDetails,
} from './ifc-report-summary';
import { modelSelect } from './model-select';
import { RebarAuditPanel } from './RebarAuditPanel';

const FRAME_NAMES: Readonly<Record<SheetFrame, string>> = {
  building: 'Сетка здания',
  volume: 'Свои оси тома',
};
const FRAMES: readonly SheetFrame[] = ['building', 'volume'];

const viewDefinition = (report: CadMaskIfcReport): string =>
  report.view_definition || 'CoordinationView';

const Report: FC<{ readonly report: CadMaskIfcReport }> = ({ report }) => {
  const elements = Object.values(report.elements).reduce((sum, count) => sum + count, 0);
  const hasViews = Number.isFinite(report.views_exported) && Number.isFinite(report.views_total);
  const coverage = hasViews
    ? `Видов в файле: ${report.views_exported} из ${report.views_total}, элементов: ${elements}`
    : `Элементов: ${elements}`;
  const skipped = report.skipped ?? [];
  const profile = viewDefinition(report);
  const metrics = [
    ...(hasViews
      ? [{ label: 'Виды', value: `${report.views_exported} из ${report.views_total}` }]
      : []),
    ...(Number.isFinite(report.storeys) ? [{ label: 'Этажи', value: report.storeys }] : []),
    { label: 'Элементы', value: elements },
    { label: 'Профиль IFC', value: profile },
  ];
  return (
    <>
      <p className="font-medium text-warning">Предварительно, не принято</p>
      <IfcMetrics items={metrics} />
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
      <SkippedSummaryList skipped={skipped} />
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
  const busy = verification.status === 'queued' || verification.status === 'running';
  const totalIssues = countIssues(verification);
  let tone: BadgeTone = 'warning';
  let text = `Проверка выявила замечания (${totalIssues})`;
  if (busy) {
    tone = 'neutral';
    text =
      verification.status === 'queued' ? 'Проверка IFC в очереди…' : 'Проверка IFC выполняется…';
  } else if (verification.status === 'failed') {
    tone = 'danger';
    text = `Проверка IFC не выполнена: ${verification.error_message ?? 'ошибка проверки'}`;
  } else if (verification.status === 'cancelled') {
    tone = 'neutral';
    text = 'Проверка IFC отменена';
  } else if (verification.moscow_content_verified === true) {
    tone = 'success';
    text = 'Проверка RV 1.2 пройдена';
  } else if (
    viewDefinition(report) === 'CoordinationView' ||
    verification.moscow_reference_view_ok === false
  ) {
    text = 'Проверка завершена: профиль не ReferenceView_V1.2';
    if (totalIssues > 0) text += ` · замечаний: ${totalIssues}`;
  }

  return (
    <>
      <p role="status" className="[overflow-wrap:anywhere]">
        <StatusBadge tone={tone} busy={busy} wrap>
          {text}
        </StatusBadge>
      </p>
      {verification.status === 'succeeded' && (
        <VerificationIssuesDetails verification={verification} />
      )}
    </>
  );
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
  const staleReasons: string[] = [];
  if (wrongSource) {
    staleReasons.push(
      'Файл относится к другому тому или системе координат. Подготовьте IFC заново.',
    );
  }
  if (file !== null && file.report.masks_job_id !== source.jobId) {
    staleReasons.push('Контуры обновились после выгрузки, подготовьте файл заново');
  }
  if (file !== null && file.report.beams_m3 == null) {
    staleReasons.push(
      'Этот файл подготовлен до добавления балок. Подготовьте IFC заново, чтобы включить их.',
    );
  }
  if (gridChanged) {
    staleReasons.push(
      'Сетка здания у файла и у модели на экране разная: обновите модель и подготовьте файл заново',
    );
  }
  // Отчёт устаревшего файла не предлагаем: он описывает не то, что на экране.
  const reportJobId = current && file?.verification?.report_ready === true ? file.job_id : null;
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

  let createLabel = 'Подготовить IFC';
  if (active) createLabel = 'Готовим файл…';
  else if (file !== null) createLabel = current ? 'Подготовить заново' : 'Обновить IFC';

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
          {createLabel}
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
          {staleReasons.length > 0 && (
            <div className="grid gap-1 rounded-md border border-warning/40 bg-warning/5 p-2.5 text-warning">
              <strong className="font-medium">Файл устарел</strong>
              <ul aria-label="Почему файл устарел" className="grid gap-1">
                {staleReasons.map((reason) => (
                  <li key={reason} className="[overflow-wrap:anywhere]">
                    {reason}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {current && <Report report={file.report} />}
          {current && file.verification != null && (
            <>
              <Verification verification={file.verification} report={file.report} />
              <div className="rounded-md border border-warning/40 bg-warning/5 p-2.5 font-medium text-warning">
                Внешние проверки не пройдены. Файл не готов к сдаче.
              </div>
            </>
          )}
        </>
      )}
    </>
  );
};

/** Длиннее список здесь не читают: целиком он есть в списке непостроенного. */
const NOT_BUILT_SHOWN = 15;

/** Почему в томе нечего выгружать: сводка причин и листы, которые не построены. */
const EmptyVolumeReasons: FC<{ readonly notBuilt: readonly ISheetNotBuilt[] }> = ({ notBuilt }) => {
  const excludedReasons = notBuilt.flatMap((item) => item.reasons.map((reason) => ({ reason })));
  if (excludedReasons.length === 0) return null;
  return (
    <>
      <SkippedSummaryList skipped={excludedReasons} />
      <details>
        <summary className="cursor-pointer py-3.5 text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">
          Причины исключения: {notBuilt.length}
        </summary>
        <ul aria-label="Почему том не построен" className="grid gap-[var(--s-2)]">
          {notBuilt.slice(0, NOT_BUILT_SHOWN).map((item) => (
            <li key={item.key} className="[overflow-wrap:anywhere]">
              Лист {item.key}: {item.reasons.join('; ')}
            </li>
          ))}
        </ul>
        {notBuilt.length > NOT_BUILT_SHOWN && (
          <p className="pt-[var(--s-2)]">… и ещё {notBuilt.length - NOT_BUILT_SHOWN}</p>
        )}
      </details>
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
        {volume !== null && <EmptyVolumeReasons notBuilt={volume.notBuilt} />}
      </>
    );
  }
  const storeyCount = (item: SheetFrame): number =>
    volume.storeys.filter((storey) => storey.frame === item).length;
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
                {`${FRAME_NAMES[item]} · ${storeyCount(item)} эт.`}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>
          Система координат: {FRAME_NAMES[frame]}
          <span>{` · ${storeyCount(frame)} эт.`}</span>
        </p>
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
  const rebarAudit = useFeatures()['cad.rebar_audit'] === true;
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
      {rebarAudit && state && (
        <RebarAuditPanel
          key={`rebar-${projectId}-${state.source.revisionId}-${state.source.jobId}`}
          projectId={projectId}
          revisionId={state.source.revisionId}
          masksJobId={state.source.jobId}
        />
      )}
    </section>
  );
};
