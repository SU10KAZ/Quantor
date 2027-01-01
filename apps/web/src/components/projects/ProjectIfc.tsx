'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useMemo, useState } from 'react';

import { cadCodeText } from '@/lib/cad/errors';
import { reviewSheets } from '@/lib/cad/ifc-review-queue';
import { useCadPipeline } from '@/lib/cad/pipeline-queries';
import { sheetSources } from '@/lib/cad/sheet-building';
import { useSheetBuilding } from '@/lib/cad/sheet-building-queries';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { extractCode } from '@/lib/errors';
import { allSheets } from '@/lib/overview/document-counts';
import { sheetKey } from '@/lib/overview/floor-groups';
import { ifcIssues, labels, type IIfcIssue } from '@/lib/overview/ifc-issues';
import { useProjectFloors } from '@/lib/overview/queries';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useHasPermission } from '@/lib/session';

import { useBuildingFrame } from './building3d/useBuildingFrame';
import { IfcQueue } from './IfcQueue';
import { SheetBuildingIfc, type IIfcChoice } from './building3d/SheetBuildingIfc';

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
                  rememberQueue({ volume: r.revision_id, filter, q: search, limit: String(limit) });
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
  params.delete('mode');
  for (const [k, v] of Object.entries(state))
    if (v) params.set(k, v);
    else params.delete(k);
  window.history.replaceState(
    null,
    '',
    location.pathname + '?' + params.toString() + location.hash,
  );
}

const STEP_TONES = { done: 'text-success', wait: 'text-muted', check: 'text-warning' };

interface IStep {
  readonly title: string;
  readonly note: string;
  readonly tone: keyof typeof STEP_TONES;
}

const Steps = ({ steps }: { steps: readonly IStep[] }) => (
  <ol aria-label="Этапы подготовки IFC" className="col-span-full grid gap-2 text-xs sm:grid-cols-3">
    {steps.map(({ title, note, tone }, index) => (
      <li
        key={title}
        className="flex min-w-0 items-center gap-2 rounded-md border border-border bg-surface px-3 py-2"
      >
        <span
          aria-hidden="true"
          className={`grid h-5 w-5 shrink-0 place-items-center rounded-full border border-current tabular-nums ${STEP_TONES[tone]}`}
        >
          {index + 1}
        </span>
        <span className="min-w-0">
          <strong className="block font-medium text-text">{title}</strong>
          <span className={STEP_TONES[tone]}>{note}</span>
        </span>
      </li>
    ))}
  </ol>
);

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
  const [choice, setChoice] = useState<IIfcChoice>(() => {
    const frame = params.get('frame');
    return {
      volume: params.get('volume'),
      frame: frame === 'building' || frame === 'volume' ? frame : null,
    };
  });
  const sources = useMemo(() => sheetSources(masks.data?.sources ?? []), [masks.data]);
  const source = choice.volume ? sources.find((s) => s.revisionId === choice.volume) : sources[0];
  const active = useMemo(() => (source && !masks.isError ? [source] : []), [source, masks.isError]);
  const volumes = useSheetBuilding(projectId, active);
  const state = volumes[0];
  const volume = state?.volume;
  const frame = useBuildingFrame(!state?.error ? volume : null, choice.frame ?? 'building');
  const floors = useProjectFloors(projectId, active.length > 0);
  const rows = useMemo(
    () =>
      volume && source
        ? ifcIssues(floors.data ? allSheets(floors.data) : [], new Map(), volume, source.filename)
        : [],
    [floors.data, volume, source],
  );
  const canWrite = useHasPermission('document.upload');
  const guide = useOpenSheet(projectId, true);
  const path = '/projects/' + projectId + '/building3d?source=masks';
  if (masks.isPending) return <p role="status">Загружаем тома КР…</p>;
  if (masks.isError)
    return (
      <div role="alert">
        <p>Не удалось загрузить тома КР.</p>
        <button type="button" className="q-ifc-go" onClick={() => void masks.refetch()}>
          Повторить
        </button>
      </div>
    );
  if (!source && choice.volume && sources.length > 0)
    return (
      <div role="alert">
        Том КР больше недоступен.{' '}
        <Link href={'/projects/' + projectId + '/building3d?download=ifc'}>Выбрать другой том</Link>
      </div>
    );
  if (!source)
    return (
      <div role="status">
        <p>
          Пока нет томов КР для выгрузки IFC. Проверьте на обзоре, загружены ли чертежи и запущен ли
          расчёт листов.
        </p>
        <Link href={'/projects/' + projectId} className="q-ifc-go mr-2">
          Открыть обзор
        </Link>
        <button type="button" className="q-ifc-go" onClick={() => void masks.refetch()}>
          Обновить список томов
        </button>
      </div>
    );

  const revision = source.revisionId;
  const reviewable = reviewSheets(
    (masks.data?.sources ?? []).filter((s) => s.revision_id === revision),
  );
  const todo = reviewable.filter((r) => r.state !== 'approved');
  const first = todo.find((r) => r.state !== 'returned') ?? todo[0];
  const built = !state?.error && volume ? volume : null;
  let masksStep: IStep = { title: 'Контуры КР', note: 'В процессе', tone: 'wait' };
  if (state?.error) masksStep = { ...masksStep, note: 'Требуется проверка', tone: 'check' };
  else if (built) masksStep = { ...masksStep, note: 'Готово', tone: 'done' };
  const exportable = built !== null && built.storeys.length > 0;
  const steps: readonly IStep[] = [
    masksStep,
    {
      title: 'Проверка листов',
      note:
        reviewable.length > 0
          ? `Принято ${reviewable.length - todo.length} из ${reviewable.length}`
          : 'По списку',
      tone: reviewable.length > 0 && todo.length === 0 ? 'done' : 'wait',
    },
    {
      title: 'Выгрузка IFC',
      note: exportable ? 'Доступна в панели тома' : 'Пока недоступна',
      tone: 'wait',
    },
  ];
  return (
    <div className="q-ifc-grid">
      <Steps steps={steps} />
      <aside>
        {sources.length > 1 ? (
          <select
            aria-label="Том КР"
            value={revision}
            onChange={(e) => {
              const volume = e.target.value;
              setChoice({ volume, frame: null });
              rememberQueue({ volume, frame: '', filter: '', q: '', limit: '' });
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
        {state?.error ? (
          <div role="alert">
            <p>Не удалось собрать том КР.</p>
            {extractCode(state.error) === 'CAD_RESULT_NOT_READY' && (
              <>
                <p>
                  Для сборки нужны готовые контуры. Проверьте обработку тома в разделе «Здание».
                </p>
                <Link href={path + '&list=1&revision=' + encodeURIComponent(revision)}>
                  Открыть том КР
                </Link>
              </>
            )}
            <button className="q-ifc-go" type="button" onClick={() => state.retry()}>
              Повторить
            </button>
          </div>
        ) : (
          <div className="q-ifc-panel">
            <SheetBuildingIfc
              projectId={projectId}
              volumes={volumes}
              solo={null}
              choice={{ volume: revision, frame }}
              onChoice={(next) => {
                setChoice(next);
                rememberQueue({ volume: revision, frame: next.frame ?? '' });
              }}
            />
          </div>
        )}
        {volume && (
          <Link href={path + '&volume=' + encodeURIComponent(revision) + '&frame=' + frame}>
            Проверить том в 3D →
          </Link>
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
                  rememberQueue({ volume: revision, frame });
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
        <h2>Что проверить в томе КР</h2>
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
        {floors.isError && (
          <button className="q-ifc-go" type="button" onClick={() => void floors.refetch()}>
            Листы не загружены · Повторить
          </button>
        )}
        {state?.loading && !volume ? (
          <p role="status">Проверяем геометрию…</p>
        ) : floors.isPending ? (
          <p role="status">Загружаем список листов…</p>
        ) : (
          volume &&
          (!floors.isError || rows.length > 0) && (
            <SheetList
              available={new Set(reviewable.map(sheetKey))}
              key={revision}
              projectId={projectId}
              rows={rows}
            />
          )
        )}
      </section>
    </div>
  );
};
