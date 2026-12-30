'use client';

import type { CadModelIfcReport, CadModelIfcVerificationRead } from '@quantor/api-client';
import type { FC } from 'react';

import { IfcPreview } from '@/components/projects/IfcPreview';
import { Button } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import {
  isModelIfcActive,
  useCreateModelIfc,
  useDownloadModelIfc,
  useDownloadModelIfcReport,
  useModelIfc,
} from '@/lib/cad/model-ifc-queries';
import { formatWhen } from '@/lib/format';

import { SkippedSummaryList } from './ifc-report-summary';

const BUTTON = 'min-h-[44px]';

const Report: FC<{ readonly report: CadModelIfcReport }> = ({ report }) => {
  const elements = Object.values(report.elements).reduce((sum, count) => sum + count, 0);
  const skipped = report.skipped ?? [];
  return (
    <>
      <p>
        Этажей в файле: {report.floors_exported} из {report.floors_total}, элементов: {elements}
      </p>
      {report.view_definition && (
        <p className="[overflow-wrap:anywhere]">
          Профиль IFC: {report.view_definition}
          {report.view_definition === 'ReferenceView_V1.2' ? ' (Москва)' : ''}
        </p>
      )}
      {(report.notes ?? []).map((note, index) => (
        <p key={index} className="[overflow-wrap:anywhere]">
          {note}
        </p>
      ))}
      <SkippedSummaryList skipped={skipped} />
      {skipped.length > 0 && (
        <details>
          <summary className="min-h-[44px] cursor-pointer content-center text-text focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">
            Не вошло: {skipped.length}
          </summary>
          <ul aria-label="Не вошло в IFC" className="flex flex-col gap-[var(--s-2)]">
            {skipped.map((item, index) => (
              <li key={index} className="[overflow-wrap:anywhere]">
                {[item.building, item.floor].filter(Boolean).join(', ')}: {item.reason}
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
  readonly report: CadModelIfcReport;
}> = ({ verification, report }) => {
  if (verification.status === 'queued' || verification.status === 'running') {
    return <p role="status">Проверка IFC выполняется…</p>;
  }
  if (verification.status === 'failed') {
    return (
      <p role="status" className="text-warning [overflow-wrap:anywhere]">
        Проверка IFC не выполнена: {verification.error_message ?? 'ошибка проверки'}
      </p>
    );
  }
  if (verification.status !== 'succeeded') return null;
  if (verification.moscow_content_verified === true) {
    return <p role="status">Проверка RV 1.2 пройдена (требуются внешние проверки для сдачи)</p>;
  }

  const totalIssues =
    (verification.issues?.length ?? 0) +
    (verification.disallowed_entities?.length ?? 0) +
    (verification.schema_issues?.length ?? 0);
  if (
    report.view_definition === 'CoordinationView' ||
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

/**
 * Выгрузка модели здания в IFC (ADR-0071). В файл идут только виды, одобренные человеком; что не вошло
 * и почему - в отчёте под кнопками. Рисуется, когда выгрузка включена для пространства.
 */
export const BuildingIfcExport: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const query = useModelIfc(projectId);
  const create = useCreateModelIfc(projectId);
  const download = useDownloadModelIfc(projectId);
  const downloadReport = useDownloadModelIfcReport(projectId);
  const data = query.data ?? null;
  const active = create.isPending || isModelIfcActive(data);
  // Последний готовый файл: отказ повторной выгрузки его не прячет.
  const file = data?.file ?? null;
  const error = create.error ?? download.error ?? downloadReport.error ?? query.error;

  let failure: string | null = null;
  if (error !== null) failure = cadErrorText(error);
  else if (data?.status === 'failed') failure = data.error_message ?? 'Выгрузка не удалась';
  else if (data?.status === 'cancelled') failure = 'Выгрузка отменена';

  return (
    <section
      aria-label="Выгрузка в IFC"
      className="flex flex-col gap-[var(--s-2)] p-[var(--s-4)] text-xs text-muted"
    >
      <h3 className="text-sm font-medium text-text">Модель в IFC</h3>
      <p>В файл входят только одобренные виды.</p>
      <div className="flex flex-wrap gap-[var(--s-2)]">
        <Button
          className={BUTTON}
          disabled={active || query.isPending}
          onClick={() => create.mutate()}
        >
          {active ? 'Готовим файл…' : file === null ? 'Подготовить IFC' : 'Подготовить заново'}
        </Button>
        {file !== null && <IfcPreview model={{ projectId, jobId: file.job_id }} />}
        {file !== null && (
          <Button
            variant="primary"
            className={BUTTON}
            disabled={download.isPending}
            onClick={() => download.mutate(file.job_id)}
          >
            {download.isPending ? 'Скачиваем…' : 'Скачать IFC'}
          </Button>
        )}
        {file !== null && file.verification?.report_ready === true && (
          <Button
            className={BUTTON}
            disabled={downloadReport.isPending}
            onClick={() => downloadReport.mutate(file.job_id)}
          >
            {downloadReport.isPending ? 'Скачиваем отчёт…' : 'Скачать отчёт проверки'}
          </Button>
        )}
      </div>
      {failure !== null && (
        <p role="alert" className="text-danger [overflow-wrap:anywhere]">
          {failure}
        </p>
      )}
      {file !== null && (
        <>
          <p>Файл от {formatWhen(file.created_at)}</p>
          <Report report={file.report} />
          {file.verification != null && (
            <Verification verification={file.verification} report={file.report} />
          )}
        </>
      )}
    </section>
  );
};
