import type { Page, Route } from '@playwright/test';
import type {
  CadVorDocumentRead,
  CadVorLinkRead,
  ProjectVolumeObjectRead,
  ProjectVolumesRead,
  VorFillRead,
} from '@quantor/api-client';

import { vorDocument, vorItem } from '../src/lib/cad/vor-fixtures';
import {
  fillItem,
  floorPart,
  projectVolumes,
  volumeGroup,
  volumeObject,
  volumeSource,
  vorFill,
} from '../src/lib/volumes/fixtures';

/**
 * Синтетический сервер раздела «Объёмы». Ни один запрос наружу не уходит: чтение отвечает
 * образцами, любая запись, которой нет в списке, обрывается - данные стенда тест изменить не может.
 */

export const PROJECT = '11111111-1111-4111-8111-111111111111';

const m3 = (value: number) => ({ unit: 'm3', value }) as const;
const m2 = (value: number) => ({ unit: 'm2', value }) as const;
const pcs = (value: number) => ({ unit: 'pcs', value }) as const;
const EMPTY = { accepted: [], accepted_incomplete: false, review: [], review_incomplete: false };

/** Шесть этажей по листу на этаж; принято столько, сколько листов в `accepted`. */
const floorSources = (accepted: number) =>
  [12, 13, 14, 15, 16, 17].map((floor, at) =>
    volumeSource({
      label: `АР1.1, лист ${floor + 2}`,
      page_index: floor + 1,
      sheet_id: `s${floor}`,
      state: at < accepted ? 'done' : 'review',
      floors: [{ ...floorPart(floor, 28.7), quantities: [m3(28.7), m2(143.5)] }],
      quantities: [m3(28.7), m2(143.5)],
    }),
  );

const masonry = volumeObject({
  quantities: [m3(172.2), m2(861)],
  sources: floorSources(4),
  split: { ...EMPTY, accepted: [m3(114.8), m2(574)], review: [m3(57.4), m2(287)] },
});

const masonryAccepted = volumeObject({
  group_key: 'masonry|100|',
  title: 'Кладка, 100 мм, газобетонные блоки D500 на клеевом растворе',
  quantities: [m3(61.24), m2(612.4)],
  sources: [
    volumeSource({
      label: 'АР1.1, лист 20',
      page_index: 19,
      floors: [12, 13].map((floor) => floorPart(floor, 30.62)),
      quantities: [m3(61.24)],
    }),
  ],
  split: { ...EMPTY, accepted: [m3(61.24), m2(612.4)] },
});

const wall: ProjectVolumeObjectRead = volumeObject({
  group_key: 'monolith|250|',
  title: 'Монолитные стены, 250 мм',
  quantities: [m3(1204.6)],
  sources: [
    volumeSource({
      label: 'КР2, лист 7',
      page_index: 6,
      floors: [floorPart(-1, 1204.6)],
      quantities: [m3(1204.6)],
      incomplete: true,
    }),
  ],
  incomplete: true,
  split: { ...EMPTY, accepted: [m3(1204.6)], accepted_incomplete: true },
});

const doors = volumeObject({
  group_key: 'door|м|900x2100',
  title: 'Дверь металлическая 900 x 2100 мм',
  quantities: [pcs(48)],
  sources: [
    volumeSource({
      label: 'АР1.1, лист 21',
      page_index: 20,
      floors: [],
      quantities: [pcs(48)],
      note: 'Этаж на листе не указан',
    }),
  ],
  split: { ...EMPTY, accepted: [pcs(48)] },
});

/** Две перегородки под одной позицией ВОР; у первой этаж вычерчен на двух листах. */
const partition = (thickness: number, pages: readonly number[]): ProjectVolumeObjectRead =>
  volumeObject({
    group_key: `partition|${thickness}|`,
    title: `Перегородки, ${thickness} мм`,
    quantities: [m2(50 * pages.length)],
    sources: pages.map((page) =>
      volumeSource({
        label: `АР1.2, лист ${page + 1}`,
        page_index: page,
        floors: [{ floor: 14, label: '14 этаж', quantities: [m2(50)] }],
        quantities: [m2(50)],
      }),
    ),
    split: { ...EMPTY, accepted: [m2(50 * pages.length)] },
  });
const partitions = [partition(80, [40, 41]), partition(120, [42])];

export const VOLUMES: ProjectVolumesRead = projectVolumes({
  sheets_counted: 10,
  groups: [
    volumeGroup({
      kind: 'concrete',
      title: 'Бетон',
      quantities: [m3(1204.6)],
      objects: [wall],
      incomplete: true,
      incomplete_reason: 'у части конструкций нет высоты',
      split: { ...EMPTY, accepted: [m3(1204.6)], accepted_incomplete: true },
      gaps: [
        {
          revision_id: 'r1',
          page_index: 6,
          view: 1,
          label: 'КР2, лист 7',
          reasons: ['у двух стен нет высоты'],
        },
      ],
    }),
    volumeGroup({
      quantities: [m3(233.44)],
      objects: [masonry, masonryAccepted],
      split: { ...EMPTY, accepted: [m3(176.04)], review: [m3(57.4)] },
    }),
    volumeGroup({
      kind: 'partition',
      title: 'Перегородки',
      quantities: [m2(150)],
      objects: partitions,
      split: { ...EMPTY, accepted: [m2(150)] },
    }),
    volumeGroup({
      kind: 'door',
      title: 'Двери',
      quantities: [pcs(48)],
      objects: [doors],
      split: { ...EMPTY, accepted: [pcs(48)] },
    }),
    volumeGroup({
      kind: 'roof',
      title: 'Кровля',
      quantities: [],
      objects: [],
      split: null,
      unavailable: 'план кровли в проекте не обработан',
    }),
  ],
  skipped_sheets: ['АР1.1, лист 30: нет масштаба'],
});

/** Итог до разделения на принятое и непроверенное: его видно, пока объёмы не пересчитают. */
export const OLD_VOLUMES: ProjectVolumesRead = {
  ...VOLUMES,
  groups: VOLUMES.groups.map((group) => ({
    ...group,
    split: null,
    objects: group.objects.map((object) => ({
      ...object,
      split: null,
      sources: object.sources.map((source) => ({ ...source, state: null, floors: [] })),
    })),
  })),
};

const objectOf = (object: ProjectVolumeObjectRead, kind: VorFillRead['objects'][number]['kind']) =>
  ({ ...object, kind, missing_group_keys: [], linked: false }) as VorFillRead['objects'][number];

export const FILL: VorFillRead = vorFill({
  items: [
    fillItem({
      id: 'a',
      item: vorItem({ id: 'a', code: '3.1', name: 'Кладка стен 200 мм', quantity: 180 }),
      customer_quantity: 180,
      quantor_quantity: 172.2,
      accepted_quantity: 114.8,
      review_quantity: 57.4,
      awaiting: true,
      difference: null,
      difference_percent: null,
      sources: floorSources(4),
    }),
    fillItem({
      id: 'b',
      item: vorItem({ id: 'b', code: '3.2', name: 'Перегородки из газобетона', quantity: 58 }),
      customer_quantity: 58,
      quantor_quantity: 61.24,
      accepted_quantity: 61.24,
      difference: 3.24,
      difference_percent: 5.6,
      group_keys: ['masonry|100|'],
      sources: masonryAccepted.sources,
    }),
    fillItem({
      id: 'c',
      item: vorItem({ id: 'c', code: '2.4', name: 'Бетонирование стен подвала', quantity: 1250 }),
      customer_quantity: 1250,
      quantor_quantity: 1204.6,
      accepted_quantity: 1204.6,
      incomplete: true,
      difference: null,
      difference_percent: null,
      group_keys: ['monolith|250|'],
      sources: wall.sources,
    }),
    fillItem({
      id: 'd',
      item: vorItem({ id: 'd', code: '4.1', name: 'Перегородки', quantity: 140, unit: 'м2' }),
      customer_quantity: 140,
      unit: 'm2',
      quantor_quantity: 150,
      accepted_quantity: 150,
      difference: 10,
      difference_percent: 7.1,
      group_keys: partitions.map((object) => object.group_key),
      sources: partitions.flatMap((object) => object.sources),
    }),
  ],
  unlinked: [objectOf(doors, 'door')],
  objects: [
    objectOf(wall, 'construction'),
    objectOf(masonry, 'construction'),
    objectOf(masonryAccepted, 'construction'),
    objectOf(doors, 'door'),
  ],
  unavailable: [{ kind: 'finish', reason: 'зоны отделки на листах не размечены' }],
  warnings: ['1 лист этажа −1 не принят, его объёмы идут в «На проверке»'],
  skipped_sheets: ['АР1.1, лист 30: нет масштаба'],
});

const LINKS: CadVorLinkRead[] = FILL.items.flatMap(({ item, group_keys }) =>
  group_keys.map((group_key) => ({
    id: `l-${item.id}-${group_key}`,
    group_key,
    item,
    created_at: '2026-12-25T09:00:00Z',
  })),
);

/** Корпус листа: АР1.1 - первый, АР1.2 - второй, подвал и двери без корпуса. */
const building = (label: string, pages: readonly number[]) => ({
  key: label,
  label,
  corps: label,
  section: null,
  floors: [
    {
      floor: 12,
      label: '12 этаж',
      sheets: pages.map((page_index) => ({ revision_id: 'r1', page_index, state: 'done' })),
    },
  ],
});

const BOOKS = [
  { id: 'b1', name: 'ВОР.xlsx', sha: 'x' },
  { id: 'b2', name: 'ВОР редакция 2.xlsx', sha: 'y' },
];

export const LOADED: CadVorDocumentRead = vorDocument({
  id: 'd2',
  file_name: 'ВОР редакция 2.xlsx',
  rows_count: 214,
  links_carry: {
    from_document_id: 'd1',
    carried: 2,
    lost: [
      {
        group_key: 'masonry|100|',
        item: vorItem({ id: 'b', code: '3.2', name: 'Перегородки из газобетона' }),
        reason: 'not_found',
      },
    ],
  },
});

const SESSION = {
  authenticated: true,
  auth_mode: 'dev',
  user: {
    id: '00000000-0000-4000-8000-000000000002',
    email: 'dev@localhost',
    display_name: 'Инженер',
    is_platform_admin: false,
  },
  workspace_id: '00000000-0000-4000-8000-000000000001',
  role: 'member',
  workspaces: [],
  csrf_token: null,
  must_change_password: false,
};

export interface IBackend {
  readonly volumes?: ProjectVolumesRead;
  readonly fill?: VorFillRead;
  readonly hasVor?: boolean;
  readonly canUpload?: boolean;
}

/** Возвращает журнал записей: по нему видно, что именно страница попросила изменить. */
export const mockVolumes = async (page: Page, backend: IBackend = {}): Promise<string[]> => {
  const { volumes = VOLUMES, fill = FILL, hasVor = true, canUpload = true } = backend;
  const writes: string[] = [];
  let current: CadVorDocumentRead | null = hasVor ? vorDocument({ project_id: PROJECT }) : null;
  const project = `/projects/${PROJECT}`;
  const page1 = (items: readonly unknown[]) => ({
    items,
    total: items.length,
    limit: 200,
    offset: 0,
  });
  const reads: Record<string, () => unknown> = {
    '/auth/session': () => ({
      ...SESSION,
      permissions: [
        'project.read',
        'document.read',
        'jobs.read',
        ...(canUpload ? ['document.upload'] : []),
      ],
    }),
    '/meta': () => ({
      api_version: 'v1',
      schema_version: 1,
      environment: 'test',
      stage: 'test',
      auth_mode: 'dev',
      features: {
        projects: true,
        documents: true,
        uploads: true,
        viewer: true,
        'cad.export': true,
      },
    }),
    [project]: () => ({
      id: PROJECT,
      name: 'Жилой дом, секция 2',
      status: 'active',
      source: 'manual',
      external_ref: null,
      created_at: '2026-12-01T09:00:00Z',
      updated_at: '2026-12-25T09:00:00Z',
      document_count: 2,
      sheet_count: 24,
      last_job: null,
    }),
    [`${project}/volumes`]: () => volumes,
    [`${project}/vor/fill`]: () => fill,
    [`${project}/cad/vor`]: () => (current === null ? [] : [current]),
    [`${project}/cad/vor/links`]: () => (current === null ? [] : LINKS),
    [`${project}/cad/floors`]: () => ({
      sheets_review: 2,
      next_review: { revision_id: 'r1', page_index: 17 },
      groups: [
        building('Корпус 1', [13, 14, 15, 16, 17, 18, 19]),
        building('Корпус 2', [40, 41, 42]),
      ],
      unknown_floor: [],
    }),
    [`${project}/vor/ai-map`]: () => ({
      available: true,
      job_id: 'j1',
      status: 'succeeded',
      error_message: null,
      stale: false,
      model: 'test',
      prompt_version: 1,
      suggestions: [
        {
          item: vorItem({ id: 'e', code: '5.1', name: 'Блок дверной стальной', unit: 'шт' }),
          objects: [
            { group_key: doors.group_key, kind: 'door', title: doors.title, linked: false },
          ],
          confidence: 'high',
          rationale: 'совпали материал и размер',
        },
      ],
      unmatched: [],
      limitations: [],
    }),
    [`${project}/documents`]: () =>
      page1(
        BOOKS.map(({ id, name }) => ({
          id,
          project_id: PROJECT,
          display_name: name,
          discipline: null,
          document_kind: 'xlsx',
          include_in_calc: true,
          include_in_calc_override: null,
          created_at: '2026-12-01T09:00:00Z',
          updated_at: '2026-12-01T09:00:00Z',
        })),
      ),
    [`${project}/revisions`]: () =>
      BOOKS.map(({ id, name, sha }) => ({
        id: `r-${id}`,
        document_id: id,
        source_filename: name,
        source_sha256: sha,
        created_at: '2026-12-01T09:00:00Z',
      })),
  };

  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({
      status,
      contentType: 'application/json',
      headers: {
        'access-control-allow-origin': new URL(page.url()).origin,
        'access-control-allow-credentials': 'true',
      },
      body: JSON.stringify(body),
    });

  await page.route('**/api/v1/**', (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '');
    if (request.method() === 'GET') {
      const read = reads[path];
      return read === undefined
        ? json(route, { code: 'NOT_FOUND', message: 'нет в тесте' }, 404)
        : json(route, read());
    }
    if (request.method() !== 'OPTIONS') writes.push(`${request.method()} ${path}`);
    if (request.method() === 'POST' && path === `${project}/cad/vor/from-revision`) {
      current = LOADED;
      return json(route, LOADED, 201);
    }
    if (request.method() === 'DELETE' && path === `${project}/cad/vor/d1`) {
      return json(route, null);
    }
    return route.abort();
  });
  return writes;
};
