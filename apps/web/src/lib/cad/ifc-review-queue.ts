import type { CadMaskSourceRead, CadProjectFloorsRead } from '@quantor/api-client';
import { sheetKey } from '@/lib/overview/floor-groups';
import { allSheets } from '@/lib/overview/document-counts';
import { reviewLabels, reviewState } from './manual-mask-review';
import { priorities } from './review-groups';
import { sheetPriority } from './site-review-groups';

const priority = { recheck: 0, open: 1, returned: 2, approved: 3, blocked: 4 };

export function reviewSheets(sources: readonly CadMaskSourceRead[], includeBlocked = false) {
  const rows = sources
    .flatMap((source) =>
      (source.sheets ?? []).map((sheet) => ({
        source,
        file: source.filename,
        revision_id: source.revision_id,
        page_index: sheet.page_index - 1,
        sheet,
        state: reviewState(sheet, source.job_id),
      })),
    )
    .filter(
      (r) => (includeBlocked || r.state !== 'blocked') && r.sheet.revision_id === r.revision_id,
    );
  return [...new Map(rows.map((r) => [sheetKey(r), r])).values()].sort(
    (a, b) =>
      priority[a.state] - priority[b.state] ||
      sheetPriority(a.sheet) - sheetPriority(b.sheet) ||
      a.file.localeCompare(b.file, 'ru', { numeric: true }) ||
      a.revision_id.localeCompare(b.revision_id) ||
      a.page_index - b.page_index,
  );
}

export type ReviewRow = ReturnType<typeof reviewSheets>[number];
type Row = ReviewRow;

const knownBodies = new Set([
  'slab',
  'foundation',
  'wall',
  'column',
  'vertical',
  'core',
  'pillar',
  'slab_hole',
]);

// Для выборки нужны положительные признаки качества. Неизвестный тип, спорные элементы
// или неполный ответ оставляют лист в явной очереди. Отметки разных этажей могут отличаться.
const issue = ({ sheet, state, source }: Row): string | null => {
  if (state === 'recheck') return 'Сверьте замечания на новой версии контуров';
  if (!sheet.scale_confirmed || !sheet.has_axes) return 'Проверьте оси и масштаб';
  if (!sheet.has_mask_3d) return 'Проверьте, почему лист не вошёл в 3D';
  if (sheet.mask_status !== 'ready' && state !== 'approved') return 'Разбор требует проверки';
  if (sheet.review_frames?.length || sheet.marks?.length) return 'Есть отметки инженера';
  if (!sheet.qa_notes || !sheet.counts) return 'Недостаточно данных для сравнения';
  const rank = sheetPriority(sheet);
  if (rank < 6) return priorities[rank];
  const counts = Object.entries(sheet.counts);
  if (counts.some(([k, n]) => !Number.isSafeInteger(n) || n < 0 || (n > 0 && !knownBodies.has(k))))
    return 'Проверьте состав конструкций';
  if (
    !source.job_id ||
    !source.revision_id ||
    !sheet.building_keys?.length ||
    sheet.building_keys.some((key) => !key.trim()) ||
    !sheet.sheet_kind ||
    sheet.sheet_kind === 'unknown' ||
    !sheet.extraction_mode ||
    sheet.extraction_mode === 'unknown' ||
    !Number.isFinite(sheet.elevation_m) ||
    !counts.some(([k, n]) => k !== 'slab_hole' && n > 0) ||
    !sheet.areas_m2 ||
    !Object.values(sheet.areas_m2).some((area) => area > 0) ||
    Object.values(sheet.areas_m2).some((area) => !Number.isFinite(area) || area < 0)
  )
    return 'Недостаточно данных для сравнения';
  return null;
};

const kinds = new Set(['horizontal', 'vertical', 'foundation', 'combined']);
const issueKey =
  /review|unresolved|candidate|disput|conflict|uncertain|missing|skip|unknown|invalid|^(frame|stairs|side_slab)$/i;
const hasAnswers = ({ sheet }: Row) =>
  Boolean(sheet.guide_progress && Object.keys(sheet.guide_progress.answers).length);

// В этом списке совпадают только категории замечаний. У каждой страницы собственная
// диагностика и своё решение. Пустой массив корпусов обозначает явную группу «не определён».
function cause(row: Row) {
  const { sheet, state, source } = row;
  if (
    state !== 'open' ||
    sheet.mask_status !== 'needs_review' ||
    !source.revision_id ||
    !source.job_id ||
    sheet.review_frames?.length ||
    sheet.marks?.length ||
    hasAnswers(row) ||
    !kinds.has(sheet.sheet_kind) ||
    !Array.isArray(sheet.building_keys) ||
    sheet.building_keys.some((key) => !key.trim()) ||
    !Array.isArray(sheet.qa_notes) ||
    !sheet.counts ||
    typeof sheet.scale_confirmed !== 'boolean' ||
    typeof sheet.has_axes !== 'boolean' ||
    typeof sheet.has_mask_3d !== 'boolean'
  )
    return null;
  const counts = Object.entries(sheet.counts);
  if (!counts.some(([, n]) => n > 0) || counts.some(([, n]) => !Number.isSafeInteger(n) || n < 0))
    return null;
  const flags = counts.filter(([key, n]) => n > 0 && issueKey.test(key));
  const key = JSON.stringify([
    source.revision_id,
    source.job_id,
    [...sheet.building_keys].sort(),
    sheet.sheet_kind,
    sheet.scale_confirmed,
    sheet.has_axes,
    sheet.has_mask_3d,
    sheet.qa_notes.length > 0,
    flags.map(([name]) => name).sort(),
  ]);
  const issues = flags.reduce((sum, [, n]) => sum + n, 0);
  return { key, issues };
}

function groupRisks(risks: readonly Row[], reasons: Map<Row, string>) {
  const buckets = new Map<string, { row: Row; issues: number }[]>();
  for (const row of risks) {
    const info = cause(row);
    if (!info) continue;
    const bucket = buckets.get(info.key) ?? [];
    bucket.push({ row, issues: info.issues });
    buckets.set(info.key, bucket);
    const rank = sheetPriority(row.sheet);
    if (rank < 6) reasons.set(row, priorities[rank]);
  }
  const groups = new Map<Row, Row[]>();
  const rest = new Set<Row>();
  for (const entries of buckets.values()) {
    if (entries.length < 2) continue;
    entries.sort(
      (a, b) =>
        b.issues - a.issues ||
        b.row.sheet.qa_notes.length - a.row.sheet.qa_notes.length ||
        a.row.page_index - b.row.page_index,
    );
    const first = entries[0]!.row;
    const others = entries.slice(1).map(({ row }) => row);
    groups.set(first, others);
    for (const row of others) rest.add(row);
  }
  return { groups, leads: risks.filter((row) => !rest.has(row)), grouped: rest.size + groups.size };
}

const sortedEntries = (record: Record<string, number>) =>
  Object.keys(record)
    .sort()
    .map((key) => [key, record[key]]);

/** Отбор для первого прохода. Сходство сводок не доказывает тождество геометрии.
 * Берём самую раннюю страницу группы, в том числе если её уже приняли. Иначе после
 * приёмки каждого примера все остальные листы по очереди стали бы «первыми». */
export function reviewFocus(rows: readonly Row[]) {
  const samples = new Map<string, Row[]>();
  const reasons = new Map<Row, string>();
  const risks: Row[] = [];
  const examples: Row[] = [];
  let returned = 0;
  let similar = 0;
  for (const row of rows) {
    if (row.state === 'blocked') continue;
    if (row.state === 'returned') {
      returned++;
      continue;
    }
    const reason = issue(row);
    if (reason) {
      if (row.state !== 'approved') {
        risks.push(row);
        reasons.set(row, reason);
      }
      continue;
    }
    const { sheet, revision_id, source } = row;
    const key = JSON.stringify([
      revision_id,
      source.job_id,
      [...sheet.building_keys].sort(),
      sheet.sheet_kind,
      sheet.extraction_mode,
      sortedEntries(sheet.counts),
      sortedEntries(sheet.areas_m2),
    ]);
    const group = samples.get(key);
    if (group) group.push(row);
    else samples.set(key, [row]);
  }
  for (const group of samples.values()) {
    const first = group.reduce((a, b) => (a.page_index < b.page_index ? a : b));
    for (const row of group) {
      if (row.state === 'approved') continue;
      const progress = row.sheet.guide_progress;
      if (progress?.snapshot_id === row.source.job_id && Object.keys(progress.answers).length) {
        risks.push(row);
        reasons.set(row, 'Продолжите начатую проверку');
      } else if (row === first) {
        examples.push(row);
        reasons.set(
          row,
          group.length > 1
            ? 'Для выборочной сверки · похожих листов ' + group.length
            : 'Выборочная сверка',
        );
      } else {
        similar++;
        reasons.set(row, 'Похож на лист ' + first.sheet.page_index + ' по составу и площадям');
      }
    }
  }
  const { groups, leads, grouped } = groupRisks(risks, reasons);
  return {
    rows: [...leads, ...examples],
    groups,
    grouped,
    risks,
    examples,
    similar,
    returned,
    reasons,
  };
}

/** Один отбор для списка «Листы КР» и перехода к следующей проверке. */
export function maskQueueRows(rows: readonly Row[], filter: string, focus = reviewFocus(rows)) {
  if (filter === 'focus') return focus.rows;
  if (filter === 'risks') return focus.risks;
  return rows.filter(({ sheet, state }) => {
    if (Object.hasOwn(reviewLabels, filter)) return state === filter;
    if (filter === 'sample') return sheetPriority(sheet) === 6;
    if (filter === 'review') return sheet.mask_status !== 'approved';
    if (filter === 'fragments') return (sheet.counts.review ?? 0) > 0;
    if (filter === 'notes') return !!sheet.review_frames?.length;
    if (filter === 'axes') return !sheet.has_axes || !sheet.scale_confirmed;
    if (filter === 'missing') return !sheet.has_masks;
    if (filter === 'no3d') return !sheet.has_mask_3d;
    return !filter || (sheet.counts[filter] ?? 0) > 0;
  });
}

// По номеру и названию можно найти и лист внутри группы. Без поиска виден один представитель.
export function focusedRows(focus: ReturnType<typeof reviewFocus>, query: string) {
  if (!query.trim()) return focus.rows;
  return focus.rows.flatMap((row) => {
    if (matchesReviewSearch(row, query)) return [row];
    return (focus.groups.get(row) ?? []).filter((item) => matchesReviewSearch(item, query));
  });
}

export function matchesReviewSearch({ sheet, file }: Row, query: string) {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return /^\d+$/.test(needle)
    ? sheet.page_index === Number(needle)
    : [file, sheet.title].join(' ').toLowerCase().includes(needle);
}

/** Ограничиваем «Далее» тем же томом и выборкой, что в списке. Подбор примера идёт
 * до поиска, иначе любой найденный повтор превращался бы в первый лист своей группы. */
export function reviewScope(rows: readonly Row[], from: string | null, projectId: string) {
  if (!from) return rows;
  const { pathname, searchParams } = new URL(from, 'https://portal.invalid');
  const root = '/projects/' + encodeURIComponent(projectId);
  if (pathname === root) return reviewFocus(rows).rows;
  if (pathname !== root + '/building3d' && pathname !== root + '/ifc') return rows;
  const checking = searchParams.get('check') === '1';
  const volume = searchParams.get(checking ? 'volume' : 'revision');
  const scoped = volume ? rows.filter((row) => row.revision_id === volume) : rows;
  const filter = checking ? (searchParams.get('status') ?? 'focus') : searchParams.get('filter');
  if (!checking && searchParams.get('list') === '1')
    return maskQueueRows(scoped, filter ?? 'focus');
  const query = checking ? searchParams.get('q') : null;
  if (filter === 'focus') return focusedRows(reviewFocus(scoped), query ?? '');
  const selected =
    filter === 'risks'
      ? reviewFocus(scoped).risks
      : checking && (filter === 'recheck' || filter === 'open')
        ? scoped.filter((row) => row.state === filter)
        : scoped;
  return query ? selected.filter((row) => matchesReviewSearch(row, query)) : selected;
}

// При ручном переходе продолжаем от выбранного места, затем проходим начало очереди.
export function nextReviewSheet(rows: readonly Row[], current: Row) {
  const at = rows.indexOf(current);
  const ordered = at < 0 ? rows : [...rows.slice(at + 1), ...rows.slice(0, at)];
  return ordered.find(
    (row) =>
      (row.state === 'recheck' || row.state === 'open') && sheetKey(row) !== sheetKey(current),
  );
}

// У АР и ошибок конвейера собственные действия. Заменяем только цель проверки КР.
export function overviewReview(floors: CadProjectFloorsRead, rows: readonly Row[]) {
  const next = floors.next_review;
  if (!next || (!rows.some((row) => sheetKey(row) === sheetKey(next)) && next.section !== 'kr'))
    return { sheet: next, guide: false };
  const pending = new Map(
    allSheets(floors)
      .filter((s) => s.state === 'review')
      .map((s) => [sheetKey(s), s]),
  );
  pending.set(sheetKey(next), next);
  const row =
    reviewFocus(rows).rows.find((r) => pending.has(sheetKey(r))) ??
    rows.find((r) => r.state !== 'approved' && pending.has(sheetKey(r)));
  return row ? { sheet: pending.get(sheetKey(row))!, guide: true } : { sheet: next, guide: false };
}
