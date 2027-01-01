'use client';

import type { CadVorDocumentRead, VorFillRead, VorObjectRead } from '@quantor/api-client';
import type { UseQueryResult } from '@tanstack/react-query';
import { useState, type FC } from 'react';

import { ErrorState, SkeletonRows } from '@/components/ui';
import { VorFillAiMap } from '@/components/vor-fill/VorFillAiMap';
import { VorFillObjects } from '@/components/vor-fill/VorFillObjects';
import { VorFillTable } from '@/components/vor-fill/VorFillTable';
import { vorItemTitle } from '@/lib/cad/vor';
import type { IVorShown } from '@/lib/cad/vor-trace-queries';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';
import { OBJECT_KIND_LABELS } from '@/lib/vor-fill/format';

import { ROW_BUTTON } from './cells';
import { Chevron } from './Chevron';
import { Lines } from './Lines';
import type { ILinkTarget } from './VolumeRowDetails';
import type { VorTraceTarget } from './VorTraceDrawer';

interface IVorLinksProps {
  readonly projectId: string;
  readonly fill: UseQueryResult<VorFillRead, unknown>;
  readonly document: CadVorDocumentRead | null;
  readonly canEdit: boolean;
  /** Текущие связи прочитаны: без них окно связи не открыть, «Сохранить» заменяет их все. */
  readonly linksReady: boolean;
  readonly onLink: (target: ILinkTarget) => void;
  /** Строки после фильтров готовности; `null` - фильтров нет, показывается весь ответ. */
  readonly shown: IVorShown | null;
  readonly onTrace: (target: VorTraceTarget) => void;
}

const HIDDEN_BY_FILTERS = 'По фильтрам ничего не нашлось: измените или сбросьте их';

const HEADING = 'm-0 text-lg font-semibold';

/**
 * «Связь с ВОР»: подсказки ИИ, связанные позиции, чего нет в ВОР и все объекты Quantor. Количества
 * Заказчика и Quantor стоят рядом и ни во что не подставляются.
 */
export const VorLinks: FC<IVorLinksProps> = ({
  projectId,
  fill,
  document,
  canEdit,
  linksReady,
  onLink,
  shown,
  onTrace,
}) => {
  const [allOpen, setAllOpen] = useState(false);
  const { data } = fill;
  if (fill.isError && !data) {
    return (
      <ErrorState
        title="Сравнение не загрузилось"
        code={extractCode(fill.error)}
        description={extractMessage(fill.error) ?? errorMessage(extractCode(fill.error))}
        onRetry={() => void fill.refetch()}
      />
    );
  }
  if (!data) return <SkeletonRows rows={6} />;

  const link = (object: VorObjectRead): void =>
    onLink({ groupKey: object.group_key, title: object.title });
  const traceObject = (object: VorObjectRead): void =>
    onTrace({ kind: 'object', groupKey: object.group_key, title: object.title });
  const items = shown?.items ?? data.items;
  const unlinked = shown?.unlinked ?? data.unlinked;
  const canLink = data.has_vor && canEdit && linksReady;
  return (
    <div className="flex flex-col gap-[var(--s-7)]">
      {document !== null && (
        <p className="m-0 text-sm text-muted [overflow-wrap:anywhere]">
          Файл: <span className="text-text">{document.file_name}</span>, строк {document.rows_count}
        </p>
      )}
      {data.warnings.length > 0 && (
        <ul
          role="note"
          className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0 text-sm text-warning"
        >
          {data.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      {data.unavailable.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-[var(--s-2)] p-0 text-sm text-muted">
          {data.unavailable.map((entry) => (
            <li key={entry.kind}>
              {OBJECT_KIND_LABELS[entry.kind]}: {entry.reason}
            </li>
          ))}
        </ul>
      )}

      {data.has_vor && <VorFillAiMap projectId={projectId} canEdit={canEdit} />}

      {data.has_vor && (
        <section aria-label="Позиции ВОР" className="flex flex-col gap-[var(--s-3)]">
          <h2 className={HEADING}>Позиции ВОР</h2>
          <VorFillTable
            projectId={projectId}
            objects={data.objects}
            items={items}
            emptyText={data.items.length > 0 ? HIDDEN_BY_FILTERS : undefined}
            onTrace={(row) =>
              onTrace({ kind: 'item', id: row.item.id, title: vorItemTitle(row.item) })
            }
          />
        </section>
      )}

      {data.has_vor && (
        <section aria-label="Нет в ВОР" className="flex flex-col gap-[var(--s-3)]">
          <h2 className={HEADING}>Нет в ВОР Заказчика</h2>
          <VorFillObjects
            projectId={projectId}
            objects={unlinked}
            canLink={canLink}
            emptyText={
              data.unlinked.length > 0
                ? HIDDEN_BY_FILTERS
                : 'Все объекты Quantor связаны с позициями ВОР'
            }
            onLink={link}
            onTrace={traceObject}
          />
        </section>
      )}

      <section aria-label="Все объекты Quantor">
        <button
          type="button"
          aria-expanded={allOpen}
          onClick={() => setAllOpen((value) => !value)}
          className={`${ROW_BUTTON} text-sm text-muted hover:text-text`}
        >
          <Chevron open={allOpen} />
          Все объекты Quantor ({data.objects.length})
        </button>
        {allOpen && (
          <VorFillObjects
            projectId={projectId}
            objects={data.objects}
            canLink={canLink}
            emptyText="Объектов нет"
            onLink={link}
            onTrace={traceObject}
          />
        )}
      </section>
      <Lines title="Пропущено листов" lines={data.skipped_sheets} />
    </div>
  );
};
