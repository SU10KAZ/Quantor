import { expect, test, type Page } from '@playwright/test';

/**
 * Дымовые сценарии оболочки.
 *
 * Проверяется то, что должно работать без поднятого бэкенда: маршруты, навигация,
 * отсутствие горизонтального скролла и честное поведение при недоступном API.
 * Данные проектов сюда не входят — для них нужна база, и это отдельный прогон.
 */

/** Пустая страница А4: таблицы ссылок нет, pdf.js восстанавливает её сам. */
const SHEET_PDF = `%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 842 595]>>endobj
trailer<</Root 1 0 R/Size 4>>
%%EOF`;

const horizontalOverflow = () =>
  document.documentElement.scrollWidth - document.documentElement.clientWidth;

test.describe('оболочка портала', () => {
  test('корень ведёт на список проектов', async ({ page }) => {
    await page.goto('/');

    await expect(page).toHaveURL(/\/projects$/);
    await expect(page.getByRole('heading', { name: 'Проекты', level: 1 })).toBeVisible();
  });

  test('список проектов: счётчик и карточка', async ({ page }) => {
    await page.route('**/api/v1/projects*', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: [
            {
              id: '11111111-1111-4111-8111-111111111111',
              name: 'Проверочный проект',
              status: 'active',
              source: 'manual',
              external_ref: null,
              created_at: '2026-09-01T10:00:00Z',
              updated_at: '2026-09-04T08:42:00Z',
              document_count: 2,
              sheet_count: 77,
              last_job: null,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      }),
    );

    await page.goto('/projects');

    await expect(page.getByText('1 проект · 2 документа')).toBeVisible();
    await expect(page.getByRole('link', { name: /Проверочный проект/ })).toHaveAttribute(
      'href',
      '/projects/11111111-1111-4111-8111-111111111111',
    );
  });

  test('нет горизонтального скролла', async ({ page }) => {
    await page.goto('/projects');

    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
  });

  test('недоступный API показывает ошибку, а не пустой экран', async ({ page }) => {
    await page.route('**/api/v1/projects*', (route) => route.abort());
    await page.goto('/projects');

    // Ищем внутри main: у Next есть собственный элемент с role="alert" для объявления
    // смены маршрута, и без уточнения селектор попадает в оба.
    // Запрос повторяется один раз, поэтому состояние ошибки появляется не мгновенно.
    await expect(page.getByRole('main').getByRole('alert')).toContainText(
      'Не удалось загрузить проекты',
      { timeout: 15_000 },
    );
  });

  test('боковой панели нет: одна строка шапки, меню учётной записи закрывается по Esc', async ({
    page,
  }) => {
    await page.goto('/projects');

    await expect(page.getByRole('navigation')).toHaveCount(0);
    const account = page.getByRole('button', { name: /^Учётная запись/ });
    await account.click();
    await expect(page.getByRole('menuitem', { name: 'Настройки' })).toBeVisible();
    await expect(page.getByRole('menu').locator(':focus')).toHaveCount(1);
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toHaveCount(0);
    await expect(account).toBeFocused();
  });

  test('навигация ведёт в настройки и обратно', async ({ page }) => {
    await page.goto('/projects');

    await page.getByRole('button', { name: /^Учётная запись/ }).click();
    await page.getByRole('menuitem', { name: 'Настройки' }).click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole('heading', { name: 'Настройки', level: 1 })).toBeVisible();

    await page.getByRole('banner').getByRole('link', { name: 'Проекты', exact: true }).click();
    await expect(page).toHaveURL(/\/projects$/);
  });

  test('создание проекта открывается по кнопке и по адресу', async ({ page }) => {
    await page.goto('/projects');
    await page.getByRole('button', { name: '+ Создать проект' }).click();

    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await expect(page).toHaveURL(/create=1/);
    // Пока имя не введено, создавать нечего.
    await expect(dialog.getByRole('button', { name: 'Создать проект' })).toBeDisabled();

    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();

    await page.goto('/projects/new');
    await expect(page.getByRole('dialog')).toBeVisible();
  });

  test('диалог объясняет, что будет с каждым типом файла', async ({ page }) => {
    await page.goto('/projects?create=1');
    const dialog = page.getByRole('dialog');

    await expect(dialog.getByText(/PDF, IFC, Excel \.xlsx/)).toBeVisible();
    await dialog.getByRole('textbox').first().fill('Проверочный проект');
    await expect(dialog.getByRole('button', { name: 'Создать проект' })).toBeEnabled();
  });

  test('фокус виден при обходе с клавиатуры', async ({ page }) => {
    await page.goto('/projects');
    await page.keyboard.press('Tab');

    const outline = await page.evaluate(() => {
      const active = document.activeElement;
      return active ? getComputedStyle(active).outlineWidth : '0px';
    });

    expect(outline).not.toBe('0px');
  });
});

test.describe('рабочая область', () => {
  const WORKSPACE = '/projects/11111111-1111-4111-8111-111111111111/workspace';

  /** Открывает лист: ревизия с одной страницей и её PDF, остальной бэкенд молчит. */
  const openSheet = async (page: Page, baseURL: string | undefined): Promise<void> => {
    const revision = '22222222-2222-4222-8222-222222222222';
    const answers: readonly (readonly [string, unknown])[] = [
      [
        `**/api/v1/revisions/${revision}`,
        {
          id: revision,
          document_id: '33333333-3333-4333-8333-333333333333',
          revision_label: null,
          source_filename: 'АР1.1.pdf',
          source_mime: 'application/pdf',
          source_size: SHEET_PDF.length,
          source_sha256: 'a'.repeat(64),
          processing_status: 'ready',
          processing_error_code: null,
          geometry_status: 'ready',
          geometry_error_code: null,
          sheet_count: 1,
          source_metadata: {},
          created_at: '2026-12-25T10:00:00Z',
        },
      ],
      [
        `**/api/v1/revisions/${revision}/sheets*`,
        {
          items: [
            {
              id: '44444444-4444-4444-8444-444444444444',
              revision_id: revision,
              page_index: 0,
              page_label: '1',
              width_px: 842,
              height_px: 595,
              rotation: 0,
              region_count: 0,
              title: 'План 2 этажа',
            },
          ],
        },
      ],
      [
        `**/api/v1/revisions/${revision}/content-url*`,
        {
          url: `${baseURL ?? ''}/e2e-sheet.pdf`,
          expires_in: 3600,
          filename: 'АР1.1.pdf',
          content_type: 'application/pdf',
        },
      ],
    ];
    for (const [url, body] of answers) {
      await page.route(url, (route) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) }),
      );
    }
    await page.route('**/e2e-sheet.pdf', (route) =>
      route.fulfill({ status: 200, contentType: 'application/pdf', body: SHEET_PDF }),
    );
    await page.goto(`${WORKSPACE}?revision=${revision}&page=1`);
  };

  test('на десктопе чертёж в центре, слева список, правая панель закрыта', async ({ page }) => {
    await page.goto(WORKSPACE);

    await expect(page.getByRole('complementary', { name: 'Список листов' })).toBeVisible();
    await expect(page.getByRole('main')).toBeVisible();
    await expect(page.getByRole('complementary', { name: 'Панель листа' })).toBeHidden();
    const drawing = await page.getByRole('main').boundingBox();
    const viewport = page.viewportSize();
    const share =
      ((drawing?.width ?? 0) * (drawing?.height ?? 0)) /
      ((viewport?.width ?? 1) * (viewport?.height ?? 1));
    expect(share, 'чертёж занимает больше половины экрана').toBeGreaterThan(0.55);
  });

  test('список листов сворачивается и разворачивается', async ({ page }) => {
    await page.goto(WORKSPACE);

    await page.getByRole('button', { name: 'Свернуть: Список листов' }).click();
    await expect(
      page.getByRole('complementary', { name: 'Список листов (свёрнут)' }),
    ).toBeVisible();

    await page.getByRole('button', { name: 'Развернуть: Список листов' }).click();
    await expect(
      page.getByRole('complementary', { name: 'Список листов', exact: true }),
    ).toBeVisible();
  });

  test.describe('пилот ручного обмера', () => {
    // Первая версия сценария с включённым пилотом падала через раз, и не из-за теста: если
    // `meta` приходила раньше, чем гидрировалась страница, вкладка оставалась выключенной
    // навсегда. Причина и защита — в `useFeatures` (features-hydration.test.tsx); сценарий
    // проверен десятью повторами на обоих разрешениях.
    test('ссылка на обмер открывает список строк, когда пилот включён', async ({ page }) => {
      // Была выключена и подписана «Этап 2» до Stage 2A, затем включена жёстко. Теперь ручной
      // обмер — пилотная возможность, и раздел открывает флаг пространства (ADR-0023). Раздел
      // виден, только пока измеряют: прежние ссылки на обмер ведут сразу в него.
      await page.route('**/api/v1/meta*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            api_version: '1.0.0',
            schema_version: 10,
            environment: 'test',
            stage: 'stage-2b',
            features: { viewer: true, 'takeoff.manual': true },
            auth_mode: 'dev',
          }),
        }),
      );
      await page.goto(`${WORKSPACE}?screen=sheets`);

      await expect(page.getByRole('tab', { name: 'Обмеры' })).toBeEnabled();
      await expect(page.getByText('Строк обмера нет')).toBeVisible();
    });

    test('без пилота обмер закрыт и сказано почему', async ({ page, baseURL }) => {
      // Флага обмера в ответе нет, а отсутствие флага — это «выключено», а не «включено». Полоса с
      // «Измерить» лежит на чертеже, поэтому лист открыт настоящий.
      await page.route('**/api/v1/meta*', (route) =>
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            api_version: '1.0.0',
            schema_version: 10,
            environment: 'test',
            stage: 'stage-2b',
            features: { viewer: true },
            auth_mode: 'dev',
          }),
        }),
      );
      await openSheet(page, baseURL);

      const measure = page.getByRole('button', { name: /^(Измерить|Обмеры)$/ });
      await expect(measure).toBeDisabled();
      await expect(measure).toHaveAttribute('title', /администратор/);
    });
  });

  test('без ревизии объясняет, что открывать нечего', async ({ page }) => {
    await page.goto(WORKSPACE);

    await expect(page.getByRole('main').getByText('Лист не выбран')).toBeVisible();
  });

  test('pdf.js не грузится вне рабочей области', async ({ page }) => {
    // Требование этапа: тяжёлые зависимости просмотрщика не должны попадать в бандл
    // списка проектов. Проверяем по фактически загруженным скриптам, а не по конфигу.
    const scripts: string[] = [];
    page.on('response', (response) => {
      const url = response.url();
      if (url.endsWith('.js')) scripts.push(url);
    });

    await page.goto('/projects');
    await page.waitForLoadState('networkidle');

    const sizes = await Promise.all(
      scripts.map(async (url) => {
        const response = await page.request.get(url);
        const body = await response.text();
        return body.includes('PDFDocumentProxy') || body.includes('pdfjs') ? url : null;
      }),
    );

    expect(sizes.filter(Boolean)).toHaveLength(0);
  });

  test('на планшете список и подробности листа открываются по запросу', async ({ page }) => {
    await page.setViewportSize({ width: 900, height: 800 });
    await page.goto(WORKSPACE);

    const list = page.getByRole('complementary', { name: 'Список листов' });
    await expect(list).toBeHidden();
    await page.getByRole('button', { name: 'Листы', exact: true }).click();
    await expect(list).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(list).toBeHidden();

    const pane = page.getByRole('complementary', { name: 'Панель листа' });
    await expect(pane).toBeHidden();
    await page.getByRole('button', { name: 'Меню листа' }).click();
    await page.getByRole('menuitem', { name: 'Подробности листа' }).click();
    await expect(pane).toBeVisible();
    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
  });
});

test.describe('карточка проекта', () => {
  const PROJECT_ID = '22222222-2222-4222-8222-222222222222';
  const DOCUMENT_ID = '33333333-3333-4333-8333-333333333333';
  const REVISION_ID = '44444444-4444-4444-8444-444444444444';

  /**
   * Обычный PDF: распознавание к нему не применяли и не применят. До промта 01 карточка
   * требовала `processing_status=ready`, и такой документ не открывался никогда.
   */
  const revision = (overrides: Record<string, unknown> = {}) => ({
    id: REVISION_ID,
    document_id: DOCUMENT_ID,
    revision_label: null,
    source_filename: 'План 3 этажа.pdf',
    source_mime: 'application/pdf',
    source_size: 2_400_000,
    source_sha256: 'a'.repeat(64),
    processing_status: 'unprocessed',
    processing_error_code: null,
    geometry_status: 'ready',
    geometry_error_code: null,
    sheet_count: 2,
    source_metadata: {},
    created_at: '2026-09-01T10:00:00Z',
    ...overrides,
  });

  const PDF_DOCUMENT = {
    id: DOCUMENT_ID,
    project_id: PROJECT_ID,
    display_name: 'План 3 этажа.pdf',
    discipline: null,
    document_kind: 'pdf',
    include_in_calc: true,
    include_in_calc_override: null,
    created_at: '2026-09-01T10:00:00Z',
    updated_at: '2026-09-01T10:00:00Z',
  };

  const json = (body: unknown) => ({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify(body),
  });

  const mockProject = async (
    page: Page,
    revisions: Record<string, unknown>[],
    documents: Record<string, unknown>[] = [PDF_DOCUMENT],
  ) => {
    await page.route(`**/api/v1/projects/${PROJECT_ID}`, (route) =>
      route.fulfill(
        json({
          id: PROJECT_ID,
          name: 'Обычный PDF',
          status: 'active',
          source: 'manual',
          external_ref: null,
          created_at: '2026-09-01T10:00:00Z',
          updated_at: '2026-09-01T10:00:00Z',
          document_count: 1,
          sheet_count: 2,
          last_job: null,
        }),
      ),
    );

    await page.route(`**/api/v1/projects/${PROJECT_ID}/documents*`, (route) =>
      route.fulfill(json({ items: documents, total: documents.length, limit: 200, offset: 0 })),
    );

    // Ревизии всех документов страница берёт одним запросом.
    await page.route(`**/api/v1/projects/${PROJECT_ID}/revisions`, (route) =>
      route.fulfill(json(revisions)),
    );

    // Планов для расчёта в проекте нет: главное действие - открыть листы.
    await page.route(`**/api/v1/projects/${PROJECT_ID}/cad/floors`, (route) =>
      route.fulfill(
        json({
          groups: [],
          unknown_floor: [],
          next_review: null,
          sheets_total: 0,
          sheets_done: 0,
          sheets_review: 0,
          sheets_failed: 0,
          sheets_running: 0,
          sheets_idle: 0,
        }),
      ),
    );
  };

  test('нераспознанный PDF с готовыми листами открывается', async ({ page }) => {
    await mockProject(page, [revision()]);
    await page.goto(`/projects/${PROJECT_ID}`);

    const top = page.getByRole('link', { name: 'Открыть листы', exact: true });
    await expect(top).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/workspace?revision=${REVISION_ID}`,
    );

    // Действие есть и у самого документа: документов в проекте бывает несколько.
    await page.getByRole('button', { name: /План 3 этажа/ }).click();
    await expect(
      page.getByRole('link', { name: 'Открыть листы: План 3 этажа.pdf', exact: true }),
    ).toBeVisible();
  });

  test('пока листы готовятся, открывать нечего и сказано почему', async ({ page }) => {
    await mockProject(page, [revision({ geometry_status: 'pending', sheet_count: 0 })]);
    await page.goto(`/projects/${PROJECT_ID}`);

    await expect(page.getByText(/^Готовим листы/)).toBeVisible();
    await expect(page.getByRole('link', { name: 'Открыть листы', exact: true })).toHaveCount(0);
    // Распознанный пакет больше не требуется ни в одном тексте карточки.
    await expect(page.getByText('Нужен распознанный PDF')).toHaveCount(0);
  });

  test('архив распознанного пакета не стоит в списке отдельным документом', async ({ page }) => {
    // После импорта рядом с архивом лежит PDF из него: показанные подряд, они выглядели
    // как дубли, хотя работают только с PDF.
    const PACKAGE_ID = '55555555-5555-4555-8555-555555555555';
    await mockProject(
      page,
      [
        revision(),
        revision({
          id: '66666666-6666-4666-8666-666666666666',
          document_id: PACKAGE_ID,
          source_filename: 'План 3 этажа.zip',
          source_mime: 'application/zip',
          processing_status: 'ready',
          geometry_status: 'not_applicable',
          sheet_count: 0,
        }),
      ],
      [
        {
          ...PDF_DOCUMENT,
          id: PACKAGE_ID,
          display_name: 'План 3 этажа.zip',
          document_kind: 'recognized_package',
          include_in_calc: false,
        },
        PDF_DOCUMENT,
      ],
    );
    await page.goto(`/projects/${PROJECT_ID}`);

    await expect(page.getByRole('button', { name: /План 3 этажа/ })).toHaveCount(1);
    await expect(page.getByText('План 3 этажа.zip')).toHaveCount(0);
    // Архив не сбивает и главную кнопку: она ведёт в PDF.
    await expect(page.getByRole('link', { name: 'Открыть листы', exact: true })).toHaveAttribute(
      'href',
      `/projects/${PROJECT_ID}/workspace?revision=${REVISION_ID}`,
    );
  });
});

/**
 * Геометрия модального окна.
 *
 * Отдельным блоком, потому что проверяется не поведение, а расстояния: ряд кнопок
 * лежал вплотную к нижней границе окна — служебный класс безопасной зоны стоял вне
 * слоёв CSS и обнулял нижний отступ, заданный разметкой.
 *
 * Пока окно открыто, фон помечен inert, поэтому искать в нём нечего: все запросы
 * идут внутрь getByRole('dialog').
 */
test.describe('модальное окно', () => {
  test('кнопки не прижаты к нижней границе', async ({ page }) => {
    await page.goto('/projects?create=1');

    const dialog = page.getByRole('dialog');
    const submit = dialog.getByRole('button', { name: 'Создать проект' });
    await expect(submit).toBeVisible();

    const card = await dialog.boundingBox();
    const button = await submit.boundingBox();
    expect(card).not.toBeNull();
    expect(button).not.toBeNull();

    const gap = (card?.y ?? 0) + (card?.height ?? 0) - ((button?.y ?? 0) + (button?.height ?? 0));
    // На десктопе безопасной зоны нет, поэтому это чистый отступ карточки.
    expect(gap, 'между кнопкой и краем окна должен быть отступ').toBeGreaterThanOrEqual(16);
  });

  test('страница под окном недоступна с клавиатуры', async ({ page }) => {
    await page.goto('/projects?create=1');
    await expect(page.getByRole('dialog')).toBeVisible();

    for (let step = 0; step < 12; step += 1) {
      await page.keyboard.press('Tab');
      const inside = await page.evaluate(
        () => document.activeElement?.closest('[role="dialog"]') !== null,
      );
      expect(inside, `после ${step + 1} нажатий Tab фокус ушёл на страницу`).toBe(true);
    }
  });

  test('фокус возвращается на кнопку, которой открыли окно', async ({ page }) => {
    await page.goto('/projects');

    const trigger = page.getByRole('button', { name: '+ Создать проект' });
    await trigger.click();
    await expect(page.getByRole('dialog')).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();

    // Иначе после закрытия обход начинается сначала, и место в интерфейсе теряется.
    await expect(trigger).toBeFocused();
  });
});

test('PDF из библиотеки открывает заполненный диалог, без отправки до подтверждения', async ({
  page,
}) => {
  await page.goto('/projects');
  await page.getByLabel('Выбрать PDF').setInputFiles({
    name: 'Корпус 2.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from(SHEET_PDF),
  });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('textbox').first()).toHaveValue('Корпус 2');
  await expect(dialog.getByText('Корпус 2.pdf')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Создать проект' })).toBeEnabled();
});

test('просмотр IFC по запросу, фильтр по этажу и смена темы', async ({ page }) => {
  await page.goto('/projects');
  await page.route('**/ifc.html', async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      headers: { ...response.headers(), 'x-frame-options': 'DENY' },
    });
  });
  await expect(page.locator('iframe[title="Модель IFC"]')).toHaveCount(0);
  await page.getByRole('button', { name: 'Открыть IFC' }).click();
  const model = page.frameLocator('iframe[title="Модель IFC"]');
  await model.locator('#example').click();
  await expect(model.locator('#stats')).toContainText('504', { timeout: 15000 });
  await model.locator('#level').selectOption({ index: 1 });
  await expect(model.locator('#stats')).toContainText('84 из 504');
  const theme = model.locator('#theme');
  const before = await theme.getAttribute('title');
  await theme.click();
  await expect(theme).not.toHaveAttribute('title', before!);
  await theme.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();
});

test('Проверка IFC ведёт от непринятого листа к месту и не принимает его стрелками', async ({
  page,
  baseURL,
}) => {
  const id = '11111111-1111-4111-8111-111111111111';
  const rev = '22222222-2222-4222-8222-222222222222';
  const project = { id, name: 'Проверка КР', status: 'active' };
  const doc = { id: '33333333-3333-4333-8333-333333333333', display_name: 'КР.pdf' };
  const sheets = [1, 2, 3].map((n) => ({
    id: 's' + n,
    page_index: n,
    revision_id: rev,
    has_masks: true,
    has_mask_3d: true,
    mask_status: n === 1 ? 'approved' : 'needs_review',
    title: 'План',
    counts: { wall: 1 },
    qa_notes: [],
    building_keys: [],
    updated_at: 'v1',
    review_frames: [],
  }));
  const source = { sheets, filename: doc.display_name, revision_id: rev, job_id: 'j' };
  const writes: string[] = [];
  const shape = (key: string, x: number, reason?: string) => ({
    id: key,
    element_class: 'wall',
    details: { view: '2.1', reason },
    polygons_pt: [
      [
        [
          [x, 100],
          [x + 10, 100],
          [x + 10, 165],
          [x, 165],
        ],
      ],
    ],
  });
  const answers: Record<string, unknown> = {
    '/meta': {
      api_version: 'v1',
      features: { projects: true, viewer: true, 'cad.export': true, 'cad.ifc_export': true },
    },
    '/auth/session': {
      authenticated: true,
      auth_mode: 'dev',
      user: { id, email: 'dev@localhost', display_name: 'Инженер' },
      permissions: ['document.upload', 'document.read', 'project.read', 'jobs.read'],
      workspaces: [],
    },
    ['/projects/' + id]: project,
    ['/revisions/' + rev]: {
      id: rev,
      document_id: doc.id,
      source_filename: doc.display_name,
      source_mime: 'application/pdf',
      source_sha256: 'a'.repeat(64),
      geometry_status: 'ready',
      processing_status: 'ready',
      sheet_count: 3,
      source_metadata: {},
    },
    ['/revisions/' + rev + '/content-url']: {
      url: baseURL + '/e2e-sheet.pdf',
      expires_in: 3600,
      filename: doc.display_name,
      content_type: 'application/pdf',
    },
    ['/revisions/' + rev + '/sheets']: {
      items: sheets.map((s, i) => ({
        ...s,
        page_index: i,
        page_label: String(i + 1),
        rotation: 0,
        region_count: 0,
        width_px: 842,
        height_px: 595,
      })),
    },
    ['/documents/' + doc.id]: doc,
    ['/projects/' + id + '/documents']: { items: [doc], total: 1 },
    ['/projects/' + id + '/cad/floors']: {
      sheets_done: 1,
      sheets_total: 3,
      groups: [],
      unknown_floor: [],
    },
    ['/projects/' + id + '/cad/building3d/masks']: {
      project_id: id,
      sources: [source],
      preview: null,
    },
    ['/projects/' + id + '/revisions/' + rev + '/cad/monolith/sheets']: {
      revision_id: rev,
      sheets,
      latest_job: { job_id: 'j', status: 'succeeded', stage_mode: 'auto_masks' },
      published_job_id: 'j',
    },
  };
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname.slice('/api/v1'.length);
    if (r.request().method() !== 'GET') {
      writes.push(path);
      if (writes.length === 1)
        return r.fulfill({ status: 409, json: { code: 'CAD_RESULT_NOT_READY' } });
      const selected = sheets[1]!;
      expect(r.request().postDataJSON()).toEqual({
        mask_status: 'approved',
        expected_updated_at: 'v1',
      });
      selected.mask_status = 'approved';
      selected.updated_at = 'v2';
      return r.fulfill({ json: selected });
    }
    const match = path.match(/monolith\/sheets\/(\d+)\/masks$/);
    const json = match
      ? {
          revision_id: rev,
          page_index: Number(match[1]),
          page_size_pt: [842, 595],
          rotation: 0,
          window_pt: null,
          elements: [shape('W1', 120, 'edge_cut'), shape('W2', 370)],
          axes: null,
          scale_confirmed: false,
        }
      : (answers[path] ??
        (path.endsWith('/pipeline') ? { sheets: [], revision_id: rev } : undefined));
    return json ? r.fulfill({ json }) : r.fulfill({ status: 404, json: {} });
  });
  const pdf = SHEET_PDF.replace('/Kids[3 0 R]/Count 1', '/Kids[3 0 R 4 0 R 5 0 R]/Count 3').replace(
    'trailer',
    [4, 5]
      .map((i) => i + ' 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 842 595]>>endobj')
      .join('\n') + '\ntrailer',
  );
  await page.route('**/e2e-sheet.pdf', (r) =>
    r.fulfill({ contentType: 'application/pdf', body: pdf }),
  );
  await page.goto('/projects/' + id + '/ifc');
  await page.getByRole('button', { name: 'Проверить лист 2 →' }).click();
  const panel = page.getByRole('region', { name: 'Проверка IFC' });
  await expect(panel).toContainText('Этап 1 из 4', { timeout: 15000 });
  await expect(page.getByTestId('scene-pane')).toBeVisible();
  await expect(page.getByTestId('plan-pane')).toBeVisible();
  await expect(page.getByRole('complementary', { name: 'Список листов' })).toBeHidden();
  await expect(panel.getByText('Дальше →')).toBeEnabled();
  for (let i = 0; i < 3; i++) await page.keyboard.press('ArrowRight');
  await expect(panel).toContainText('Элемент W1');
  await expect(panel).toContainText('Сверьте синий контур');
  await page.keyboard.press('m');
  const draft = page.getByRole('dialog', { name: /Комментарий к рамке/ });
  await expect(draft).toBeVisible();
  await draft.getByRole('textbox').fill('Сверить торец');
  await page.keyboard.press('ArrowRight');
  await expect(panel).toContainText('Этап 3 из 4');
  await draft.getByText('Отмена').click();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect(panel.getByText('Принять лист', { exact: true })).toBeEnabled();
  await page.keyboard.press('ArrowRight');
  expect(writes).toEqual([]);
  await panel.getByText('Принять лист', { exact: true }).click();
  await expect(panel.getByRole('alert')).toBeVisible();
  expect(writes).toEqual(['/projects/' + id + '/revisions/' + rev + '/cad/monolith/sheets/2']);
  await expect(page).toHaveURL(/page=2/);
  await panel.getByText('Принять лист', { exact: true }).click();
  await expect(page).toHaveURL(/page=3/);
  await expect(panel).toContainText('Лист 3');
  await expect(panel).toContainText('Этап 1 из 4');
  await expect(panel).toContainText('принято 2 из 3');
  expect(writes).toHaveLength(2);
});
