'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { useSearchParams } from 'next/navigation';
import { useCadPipeline } from '@/lib/cad/pipeline-queries';
import { extractCode } from '@/lib/errors';
import { cadCodeText } from '@/lib/cad/errors';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { sheetSources } from '@/lib/cad/sheet-building';
import { useSheetBuilding } from '@/lib/cad/sheet-building-queries';
import { allSheets } from '@/lib/overview/document-counts';
import { sheetKey } from '@/lib/overview/floor-groups';
import { ifcIssues, labels, type IIfcIssue } from '@/lib/overview/ifc-issues';
import { useProjectFloors } from '@/lib/overview/queries';
import { useHasPermission } from '@/lib/session';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useProjectDocuments } from '@/lib/queries';

import { reviewSheets } from '@/lib/cad/ifc-review-queue';
import { IfcQueue } from './IfcQueue';
import { BuildingIfcExport } from './building3d/BuildingIfcExport';
import { NO_IFC_CHOICE, SheetBuildingIfc } from './building3d/SheetBuildingIfc';

const PAGE_SIZE = 8;
const omissions = { zones: 'Участки другой толщины', beams: 'Балки', capitals: 'Капители' };

const Failure = ({ projectId, row }: { projectId: string; row: IIfcIssue }) => {
  const pipeline = useCadPipeline(projectId, row.revision_id, true);
  const page = pipeline.data?.sheets.find((s) => s.page_index === row.page_index);
  const zone = page?.views?.find((v) => v.zones?.status === 'failed');
  const walls = page?.views?.find((v) => v.walls?.status === 'failed');
  const code = page?.convert?.error_code;
  if (page?.convert?.status === 'failed' && code)
    return (
      <p className="q-ifc-tip">
        {cadCodeText(code)}{' '}
        {code === 'CAD_ENGINE_FAILED' &&
          'Проверьте границы плана и преобразуйте лист повторно. При повторной ошибке передайте номер листа в поддержку.'}
      </p>
    );
  if (zone)
    return (
      <>
        <p>Не удалось рассчитать зоны помещений. {zone.walls?.quality_reasons?.join('. ')}</p>
        <p className="q-ifc-tip">
          Откройте подробности расчёта зон. При нехватке памяти передайте ошибку администратору.
          После исправления повторите этап зон.
        </p>
      </>
    );
  if (walls)
    return (
      <p className="q-ifc-tip">
        Ошибка расчёта конструкций. Проверьте контуры стен и отметки, затем повторите этап.
      </p>
    );
  return <p className="q-ifc-tip">{pipeline.isPending ? 'Уточняем причину…' : row.action}</p>;
};

const SheetList = ({
  rows,
  projectId,
  available,
}: {
  rows: IIfcIssue[];
  projectId: string;
  available: ReadonlySet<string>;
}) => {
  const params = useSearchParams();
  const [filter, setFilter] = useState(params.get('filter') ?? '');
  const [search, setSearch] = useState(params.get('q') ?? '');
  const [limit, setLimit] = useState(Math.max(PAGE_SIZE, Number(params.get('limit')) || 0));
  const { open, pending, error } = useOpenSheet(projectId, true);
  const needle = search.trim().toLowerCase();
  const found = rows.filter(
    (r) =>
      (!filter || r.kind === filter) &&
      (!needle ||
        (/^\d+$/.test(needle)
          ? r.page_index + 1 === Number(needle)
          : [r.file, r.title, ...r.reasons].join(' ').toLowerCase().includes(needle))),
  );
  if (!rows.length)
    return <p>В этом списке нет замечаний. Полноту модели проверьте в 3D и в отчёте IFC.</p>;
  return (
    <>
      <div className="q-ifc-tools">
        <select
          aria-label="Состояние листа"
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            setLimit(PAGE_SIZE);
          }}
        >
          <option value="">Все листы в списке · {rows.length}</option>
          {Object.entries(labels).map(([id, label]) => {
            const count = rows.filter((r) => r.kind === id).length;
            return (
              count > 0 && (
                <option key={id} value={id}>
                  {label} · {count}
                </option>
              )
            );
          })}
        </select>
        <input
          type="search"
          aria-label="Найти лист"
          placeholder="Страница, файл или причина"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setLimit(PAGE_SIZE);
          }}
        />
      </div>
      {error && <p role="alert">{error}</p>}
      {!found.length && <p role="status">Ничего не найдено. Измените запрос или фильтр.</p>}
      <ol>
        {found.slice(0, limit).map((r) => (
          <li key={sheetKey(r)}>
            <div className="q-ifc-line">
              <strong>Стр. {r.page_index + 1}</strong>
              <span data-kind={r.kind}>{labels[r.kind]}</span>
              <button
                type="button"
                className="q-ifc-go"
                disabled={pending !== null}
                onClick={() => {
                  rememberQueue({ filter, q: search, limit: String(limit) });
                  open(r, available.has(sheetKey(r)));
                }}
              >
                {pending === sheetKey(r) ? 'Открываем…' : 'Открыть лист'}
              </button>
            </div>
            <small>{r.file}</small>
            {r.title && <h3>{r.title}</h3>}
            {r.reasons.map((reason) => (
              <p key={reason}>{reason}</p>
            ))}
            {r.kind === 'failed' ? (
              <Failure row={r} projectId={projectId} />
            ) : (
              <p className="q-ifc-tip">{r.action}</p>
            )}
          </li>
        ))}
      </ol>
      {found.length > limit && (
        <button type="button" className="q-ifc-go" onClick={() => setLimit(limit + PAGE_SIZE)}>
          Показать ещё · {limit} из {found.length}
        </button>
      )}
    </>
  );
};

function rememberQueue(state: Record<string, string>) {
  const params = new URLSearchParams(location.search);
  for (const [k, v] of Object.entries(state))
    if (v) params.set(k, v);
    else params.delete(k);
  window.history.replaceState(null, '', location.pathname + '?' + params.toString());
}

export const ProjectIfc = ({
  projectId,
  checking = false,
}: {
  projectId: string;
  checking?: boolean;
}) => {
  const masks = useBuildingMasks(projectId, true);
  return checking ? (
    <IfcQueue projectId={projectId} masks={masks} />
  ) : (
    <IfcExport projectId={projectId} masks={masks} />
  );
};
const IfcExport = ({
  projectId,
  masks,
}: {
  projectId: string;
  masks: ReturnType<typeof useBuildingMasks>;
}) => {
  const params = useSearchParams();
  const floors = useProjectFloors(projectId, true);
  const documents = useProjectDocuments(projectId);
  const [mode, setMode] = useState<'draft' | 'model' | null>(
    params.get('mode') === 'draft' ? 'draft' : params.get('mode') === 'model' ? 'model' : null,
  );
  const [choice, setChoice] = useState({ ...NO_IFC_CHOICE, volume: params.get('volume') });
  const sources = useMemo(() => sheetSources(masks.data?.sources ?? []), [masks.data]);
  const selected = sources.find((s) => s.revisionId === choice.volume) ?? sources[0];
  const draft =
    !!selected && (mode === 'draft' || (mode === null && floors.data?.sheets_done === 0));
  const source = draft ? selected : undefined;
  const active = useMemo(() => (source ? [source] : []), [source]);
  const volumes = useSheetBuilding(projectId, active);
  const state = volumes[0];
  const volume = state?.volume;
  const path = '/projects/' + projectId + '/building3d';
  const rows = useMemo(
    () =>
      ifcIssues(
        floors.data ? allSheets(floors.data) : [],
        new Map(documents.data?.items?.map((d) => [d.id, d.display_name])),
        volume,
        source?.filename,
      ),
    [floors.data, documents.data, volume, source],
  );
  const canWrite = useHasPermission('document.upload');
  const guide = useOpenSheet(projectId, true);
  const reviewable = reviewSheets(masks.data?.sources ?? []).filter(
    (r) => !source || r.revision_id === source.revisionId,
  );
  const todo = reviewable.filter((r) => r.state !== 'approved');
  const first = todo.find((r) => r.state !== 'returned') ?? todo[0];
  const pending = mode === null && (masks.isPending || floors.isPending);
  if (pending) return <p role="status">Проверяем листы и доступные модели…</p>;
  return (
    <div className="q-ifc-grid">
      <aside>
        {sources.length > 0 && (
          <div className="q-ifc-switch">
            <button
              type="button"
              aria-pressed={!draft}
              onClick={() => {
                setMode('model');
                rememberQueue({ mode: 'model', filter: '', q: '', limit: '' });
              }}
            >
              Модель здания
            </button>
            <button
              type="button"
              aria-pressed={draft}
              onClick={() => {
                setMode('draft');
                rememberQueue({ mode: 'draft', filter: '', q: '', limit: '' });
              }}
            >
              Черновик КР
            </button>
          </div>
        )}
        {masks.isError && (
          <button type="button" className="q-ifc-go" onClick={() => void masks.refetch()}>
            Не удалось загрузить тома · Повторить
          </button>
        )}
        {source ? (
          <>
            {sources.length > 1 ? (
              <select
                aria-label="Том КР"
                value={source.revisionId}
                onChange={(e) => {
                  setChoice({ volume: e.target.value, frame: null });
                  rememberQueue({ volume: e.target.value, filter: '', q: '', limit: '' });
                }}
              >
                {sources.map((s) => (
                  <option key={s.revisionId} value={s.revisionId}>
                    {s.filename}
                  </option>
                ))}
              </select>
            ) : (
              <p>{source.filename}</p>
            )}
            <div className="q-ifc-panel">
              <SheetBuildingIfc
                projectId={projectId}
                volumes={volumes}
                solo={null}
                choice={choice}
                onChoice={setChoice}
              />
            </div>
            <Link href={path + '?source=masks&volume=' + source.revisionId}>
              Проверить том в 3D →
            </Link>
          </>
        ) : (
          <>
            <div className="q-ifc-panel">
              <BuildingIfcExport projectId={projectId} />
            </div>
            <Link href={path + '?source=sheets'}>Проверить модель в 3D →</Link>
          </>
        )}
      </aside>
      <section className="q-ifc-check">
        {guide.error && <p role="alert">{guide.error}</p>}
        {reviewable.length > 0 && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface p-3">
            <div>
              <strong>Проверка IFC · лист и 3D</strong>
              <p>
                Принято {reviewable.length - todo.length} из {reviewable.length} листов КР
              </p>
            </div>
            {first && (
              <button
                type="button"
                className="q-ifc-go"
                disabled={guide.pending !== null}
                onClick={() => {
                  rememberQueue({
                    mode: draft ? 'draft' : 'model',
                    volume: source?.revisionId ?? '',
                  });
                  guide.open(first);
                }}
              >
                {guide.pending
                  ? 'Открываем…'
                  : (canWrite ? 'Проверить лист ' : 'Открыть лист ') +
                    first.sheet.page_index +
                    ' →'}
              </button>
            )}
          </div>
        )}
        <h2>{draft ? 'Что проверить в томе КР' : 'Что проверить в проекте'}</h2>
        {draft ? (
          <>
            <p>
              Сначала показаны пропуски в текущей геометрии тома. Остальные листы могут требовать
              проверки. Состав готового файла указан в его отчёте.
            </p>
            {volume && volume.omitted.some((o) => o.count > 0) && (
              <div className="q-ifc-note">
                <strong>Вне 3D-модели тома</strong>
                <p>
                  {volume.omitted
                    .filter((o) => o.count > 0)
                    .map((o) => omissions[o.kind] + ' · ' + o.count)
                    .join(' / ')}
                </p>
              </div>
            )}
          </>
        ) : (
          <>
            <p>
              Для IFC нужны одобренные виды с высотной отметкой и привязкой к осям. Проверьте
              геометрию и закройте замечания. Справочные листы можно пропустить.
            </p>
            {floors.data && (
              <div className="q-ifc-note">
                <strong>
                  Принято листов · {floors.data.sheets_done} из {floors.data.sheets_total}
                </strong>
                <p>
                  Ошибки · {floors.data.sheets_failed ?? 0}　На проверке ·{' '}
                  {floors.data.sheets_review ?? 0}　Без расчёта · {floors.data.sheets_idle ?? 0}
                </p>
              </div>
            )}
          </>
        )}
        {floors.isError && (
          <button className="q-ifc-go" type="button" onClick={() => void floors.refetch()}>
            Листы не загружены · Повторить
          </button>
        )}
        {state?.error &&
          (extractCode(state.error) === 'CAD_RESULT_NOT_READY' ? (
            <div role="status">
              <p>
                Для сборки тома нужны готовые автоматически построенные контуры. Проверьте обработку
                КР в разделе «Здание».
              </p>
              <Link
                className="q-ifc-go"
                href={
                  path +
                  '?source=masks&list=1&revision=' +
                  encodeURIComponent(source?.revisionId ?? '')
                }
              >
                Открыть том КР
              </Link>
            </div>
          ) : (
            <button className="q-ifc-go" type="button" onClick={() => state.retry()}>
              Не удалось собрать том · Повторить
            </button>
          ))}
        {state?.loading && !volume ? (
          <p role="status">Проверяем геометрию…</p>
        ) : (
          (!draft || volume) &&
          (!floors.isError || rows.length > 0) && (
            <SheetList
              available={new Set(reviewable.map(sheetKey))}
              key={source?.revisionId ?? 'model'}
              projectId={projectId}
              rows={rows}
            />
          )
        )}
      </section>
    </div>
  );
};
