'use client';

import type { CadModelIfcReport } from '@quantor/api-client';
import type { FC } from 'react';

import { IfcPreview } from '@/components/projects/IfcPreview';
import { Button } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import {
  isModelIfcActive,
  useCreateModelIfc,
  useDownloadModelIfc,
  useModelIfc,
} from '@/lib/cad/model-ifc-queries';
import { formatWhen } from '@/lib/format';

const BUTTON = 'min-h-[44px]';

const Report: FC<{ readonly report: CadModelIfcReport }> = ({ report }) => {
  const elements = Object.values(report.elements).reduce((sum, count) => sum + count, 0);
  const skipped = report.skipped ?? [];
  return (
    <>
      <p>
        Этажей в файле: {report.floors_exported} из {report.floors_total}, элементов: {elements}
      </p>
      {(report.notes ?? []).map((note, index) => (
        <p key={index} className="[overflow-wrap:anywhere]">
          {note}
        </p>
      ))}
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

/**
 * Выгрузка модели здания в IFC (ADR-0071). В файл идут только виды, одобренные человеком; что не вошло
 * и почему - в отчёте под кнопками. Рисуется, когда выгрузка включена для пространства.
 */
export const BuildingIfcExport: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const query = useModelIfc(projectId);
  const create = useCreateModelIfc(projectId);
  const download = useDownloadModelIfc(projectId);
  const data = query.data ?? null;
  const active = create.isPending || isModelIfcActive(data);
  // Последний готовый файл: отказ повторной выгрузки его не прячет.
  const file = data?.file ?? null;
  const error = create.error ?? download.error ?? query.error;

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
        </>
      )}
    </section>
  );
};
