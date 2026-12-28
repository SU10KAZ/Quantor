'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { reviewState } from '@/lib/cad/manual-mask-review';
import { useCadPipeline } from '@/lib/cad/pipeline-queries';
import { cadCodeText } from '@/lib/cad/errors';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { sheetSources } from '@/lib/cad/sheet-building';
import { useSheetBuilding } from '@/lib/cad/sheet-building-queries';
import { allSheets } from '@/lib/overview/document-counts';
import { sheetKey } from '@/lib/overview/floor-groups';
import { ifcIssues, labels, type IIfcIssue } from '@/lib/overview/ifc-issues';
import { useProjectFloors } from '@/lib/overview/queries';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useProjectDocuments } from '@/lib/queries';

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

const SheetList = ({ rows, projectId }: { rows: IIfcIssue[]; projectId: string }) => {
  const [filter, setFilter] = useState('');
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(PAGE_SIZE);
  const { open, pending } = useOpenSheet(projectId, true);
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
                onClick={() => open(r)}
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

export const ProjectIfc = ({ projectId }: { projectId: string }) => {
  const masks = useBuildingMasks(projectId, true);
  const floors = useProjectFloors(projectId, true);
  const documents = useProjectDocuments(projectId);
  const [mode, setMode] = useState<'draft' | 'model' | null>(null);
  const [choice, setChoice] = useState(NO_IFC_CHOICE);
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
  const guide = useOpenSheet(projectId, true);
  const reviewable = (masks.data?.sources ?? [])
    .filter((s) => !source || source.revisionId === s.revision_id)
    .flatMap((s) =>
      (s.sheets ?? []).map((sheet) => ({
        sheet,
        state: reviewState(sheet, s.job_id),
        revision_id: s.revision_id,
        page_index: sheet.page_index - 1,
      })),
    )
    .filter((r) => r.state !== 'blocked');
  const todo = reviewable.filter((r) => r.state !== 'approved');
  const first = todo.find((r) => r.state !== 'returned') ?? todo[0];
  const pending = mode === null && (masks.isPending || floors.isPending);
  if (pending) return <p role="status">Проверяем листы и доступные модели…</p>;
  return (
    <div className="q-ifc-grid">
      <aside>
        {sources.length > 0 && (
          <div className="q-ifc-switch">
            <button type="button" aria-pressed={!draft} onClick={() => setMode('model')}>
              Модель здания
            </button>
            <button type="button" aria-pressed={draft} onClick={() => setMode('draft')}>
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
                onChange={(e) => setChoice({ volume: e.target.value, frame: null })}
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
                onClick={() => guide.open(first)}
              >
                {guide.pending ? 'Открываем…' : 'Проверить лист ' + first.sheet.page_index + ' →'}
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
        {state?.error && (
          <button className="q-ifc-go" type="button" onClick={() => state.retry()}>
            Не удалось собрать том · Повторить
          </button>
        )}
        {state?.loading && !volume ? (
          <p role="status">Проверяем геометрию…</p>
        ) : (
          (!draft || volume) &&
          (!floors.isError || rows.length > 0) && (
            <SheetList key={source?.revisionId ?? 'model'} projectId={projectId} rows={rows} />
          )
        )}
      </section>
    </div>
  );
};
