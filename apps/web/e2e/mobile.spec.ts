import { expect, test } from '@playwright/test';

// Для действий с проектами нужен явный сеанс инженера. Тесты других ролей задают свой ответ.
test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/auth/session', (route) =>
    route.fulfill({
      json: {
        authenticated: true,
        auth_mode: 'local',
        permissions: ['project.read', 'project.create', 'document.read', 'document.upload'],
        user: { display_name: 'Инженер', email: 'engineer@example.invalid' },
      },
    }),
  );
});

/**
 * Портал на телефоне.
 *
 * Проверяется то, ради чего делалась адаптивность: ничто не уезжает вбок, разделы
 * доступны снизу, до кнопок можно дотянуться, а лист открывается чертежом со своими
 * кнопками внизу.
 *
 * Бэкенд не поднят: сюда входит только оболочка.
 */

const horizontalOverflow = () =>
  document.documentElement.scrollWidth - document.documentElement.clientWidth;

/** Минимальная тап-цель: 44 px по рекомендациям Apple, 48 — по Material. */
const MIN_TAP = 44;

test.describe('телефон', () => {
  test('нет горизонтального скролла на всех страницах оболочки', async ({ page }) => {
    for (const path of ['/projects', '/settings', '/projects?create=1']) {
      await page.goto(path);
      expect(await page.evaluate(horizontalOverflow), path).toBeLessThanOrEqual(0);
    }
  });

  test('предложение обновиться не перекрывает навигацию', async ({ page }) => {
    // Тост об обновлении — фиксированный и поверх всего. Стоя на нижней панели, он
    // забирал себе нажатия по разделам: панель видна, но нажать нельзя.
    await page.goto('/projects');

    const bottom = page.getByRole('navigation', { name: 'Разделы портала' });
    const bar = await bottom.boundingBox();
    expect(bar).not.toBeNull();

    const toast = page.getByRole('status').filter({ hasText: 'Доступна новая версия' });
    if ((await toast.count()) === 0) return;

    const box = await toast.first().boundingBox();
    expect(box).not.toBeNull();
    expect((box?.y ?? 0) + (box?.height ?? 0)).toBeLessThanOrEqual(bar?.y ?? 0);
  });

  test('разделы доступны снизу, а не в боковой рейке', async ({ page }) => {
    await page.goto('/projects');

    const bottom = page.getByRole('navigation', { name: 'Разделы портала' });
    await expect(bottom).toBeVisible();

    await bottom.getByRole('link', { name: 'Настройки' }).click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole('heading', { name: 'Настройки', level: 1 })).toBeVisible();

    await bottom.getByRole('link', { name: 'Проекты' }).click();
    await expect(page).toHaveURL(/\/projects$/);
  });

  test('до главного действия можно дотянуться и попасть по нему', async ({ page }) => {
    await page.goto('/projects');

    const create = page.getByRole('button', { name: '+ Создать проект' });
    const box = await create.boundingBox();

    expect(box).not.toBeNull();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(MIN_TAP);

    await create.click();
    await expect(page.getByRole('dialog')).toBeVisible();
  });

  test('окно создания проекта помещается в экран', async ({ page }) => {
    await page.goto('/projects?create=1');

    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();

    const box = await dialog.boundingBox();
    const viewport = page.viewportSize();

    expect(box?.width ?? 0).toBeLessThanOrEqual((viewport?.width ?? 0) + 1);
    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
  });

  test('поля ввода не вызывают автозум Safari', async ({ page }) => {
    await page.goto('/projects?create=1');

    const input = page.getByRole('dialog').getByRole('textbox');
    await expect(input.first()).toBeVisible();

    // Шрифт мельче 16 px заставляет мобильный Safari зумить форму при фокусе.
    const sizes = await input.evaluateAll((nodes) =>
      nodes.map((node) => parseFloat(getComputedStyle(node).fontSize)),
    );

    expect(sizes.length).toBeGreaterThan(0);
    for (const size of sizes) expect(size).toBeGreaterThanOrEqual(16);
  });

  test('рабочая область открывается: свои кнопки снизу, общей навигации нет', async ({ page }) => {
    await page.goto('/projects/11111111-1111-4111-8111-111111111111/workspace');

    await expect(page.getByRole('button', { name: 'Листы', exact: true })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Разделы портала' })).toHaveCount(0);
    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
  });

  test('тема переключается и переживает перезагрузку', async ({ page }) => {
    await page.goto('/settings');

    const before = await page.evaluate(() => document.documentElement.dataset['theme'] ?? null);
    await page.getByRole('button', { name: /^Учётная запись/ }).click();
    await page
      .getByRole('menuitemradio', { name: before === 'dark' ? 'Светлая' : 'Тёмная' })
      .click();

    const after = await page.evaluate(() => document.documentElement.dataset['theme']);
    expect(after).not.toBe(before);

    await page.reload();
    // Тема ставится до первой отрисовки, иначе на загрузке мигает чужая палитра.
    expect(await page.evaluate(() => document.documentElement.dataset['theme'])).toBe(after);
  });
});

/**
 * Телефон: форма и отступы контролов.
 *
 * Правило тап-целей из base.css тянет кнопку до 44px по высоте. Пока служебные
 * классы лежали вне слоёв, явная ширина его не перебивала, и квадратные кнопки
 * превращались в овалы, а нижний отступ окна обнулялся.
 */
test.describe('телефон: контролы', () => {
  test('кнопки окна не прижаты к нижней границе', async ({ page }) => {
    await page.goto('/projects?create=1');

    const dialog = page.getByRole('dialog');
    const submit = dialog.getByRole('button', { name: 'Создать проект' });
    await expect(submit).toBeVisible();

    const card = await dialog.boundingBox();
    const button = await submit.boundingBox();

    const gap = (card?.y ?? 0) + (card?.height ?? 0) - ((button?.y ?? 0) + (button?.height ?? 0));
    expect(gap, 'между кнопкой и краем окна должен быть отступ').toBeGreaterThanOrEqual(12);
  });

  test('квадратная кнопка шапки не вытягивается в овал', async ({ page }) => {
    await page.goto('/projects');

    // Тап-цель тянет кнопку по высоте, и без такой же ширины квадрат превращается в овал.
    const account = page.getByRole('button', { name: /^Учётная запись/ });
    const box = await account.boundingBox();

    expect(box).not.toBeNull();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(MIN_TAP);
    expect(
      Math.abs((box?.width ?? 0) - (box?.height ?? 0)),
      'кнопка должна быть квадратной',
    ).toBeLessThanOrEqual(1);
  });

  test('крестик удаления файла квадратный и не мельче тап-цели', async ({ page }) => {
    await page.goto('/projects?create=1');

    const dialog = page.getByRole('dialog');
    await dialog.getByLabel('Выбрать файлы').setInputFiles({
      name: 'чертёж.pdf',
      mimeType: 'application/pdf',
      buffer: Buffer.from('%PDF-1.7'),
    });

    const remove = dialog.getByRole('button', { name: /Убрать/ });
    // WebKit во время появления диалога отдаёт промежуточную высоту после transform.
    // Проверяем фактическую высоту после анимации, порог для касания не меняем.
    await expect
      .poll(async () => (await remove.boundingBox())?.height ?? 0)
      .toBeGreaterThanOrEqual(MIN_TAP);
    const box = await remove.boundingBox();

    expect(box).not.toBeNull();
    expect(
      Math.abs((box?.width ?? 0) - (box?.height ?? 0)),
      'крестик должен быть квадратным',
    ).toBeLessThanOrEqual(1);
    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
  });

  test('сегменты сортировки не вылезают из дорожки', async ({ page }) => {
    await page.goto('/projects');

    const group = page.getByRole('group', { name: 'Сортировка' });
    const track = await group.boundingBox();
    const segment = await group.getByRole('button').first().boundingBox();

    expect(track).not.toBeNull();
    expect(segment).not.toBeNull();
    expect((segment?.height ?? 0) <= (track?.height ?? 0) + 1, 'сегмент выше дорожки').toBe(true);
  });
});

test('IFC на телефоне: поворот экрана, выбор этажа, план и возврат к 3D', async ({ page }) => {
  await page.goto('/projects');
  await page.getByRole('button', { name: 'Открыть IFC' }).tap();
  const viewer = page.frameLocator('iframe[title="Модель IFC"]');
  await viewer.locator('#example').tap();
  await expect(viewer.locator('#stats')).toContainText('504', { timeout: 15000 });
  const size = page.viewportSize()!;
  for (const viewport of [size, { width: size.height, height: size.width }, size]) {
    await page.setViewportSize(viewport);
    await expect
      .poll(() => viewer.locator('html').evaluate((node) => node.scrollWidth - node.clientWidth))
      .toBe(0);
    await expect(viewer.locator('#level')).toBeInViewport();
    await expect(viewer.locator('#fit')).toBeInViewport();
    await viewer.locator('#level').selectOption({ index: 1 });
    await viewer.locator('#plan').tap();
    await expect(viewer.locator('#stats')).toContainText('84 из 504');
    await viewer.locator('#iso').tap();
    await viewer.locator('#fit').tap();
    await expect(page.getByRole('button', { name: 'Закрыть просмотр' })).toBeInViewport();
  }
  await page.getByRole('button', { name: 'Закрыть просмотр' }).tap();
  await expect(page.getByRole('dialog')).toBeHidden();
});

test.describe('IFC из карточки', () => {
  test.use({ serviceWorkers: 'block' });
  test('показывает причину и открывает позицию листа с учётом пропущенных страниц', async ({
    page,
  }) => {
    const project = {
      id: '11111111-1111-4111-8111-111111111111',
      name: 'Проверка IFC · Жилой комплекс',
      document_count: 1,
      sheet_count: 22,
      status: 'active',
      last_job: null,
      created_at: '2026-12-22T10:00:00Z',
      updated_at: '2026-12-23T10:00:00Z',
    };
    const source = {
      revision_id: '22222222-2222-4222-8222-222222222222',
      job_id: 'job',
      filename: '01-04-00-11-06 ПД-423655-2024-КР2.ГЧ.К6.pdf',
    };
    const omit = { count: 0, volume_m3: 0, without_volume: 0 };
    await page.context().route('**/api/v1/**', (r) => {
      const u = new URL(r.request().url()).pathname;
      const json = u.endsWith('/meta')
        ? {
            api_version: 'v1',
            environment: 'test',
            features: {
              projects: true,
              uploads: true,
              viewer: true,
              'cad.export': true,
              'cad.ifc_export': true,
            },
          }
        : u.endsWith('/projects')
          ? { items: [project], total: 1, limit: 50, offset: 0 }
          : u.endsWith(project.id)
            ? project
            : u.endsWith('/floors')
              ? {
                  sheets_done: 0,
                  sheets_total: 1,
                  sheets_review: 1,
                  groups: [],
                  unknown_floor: [
                    {
                      revision_id: source.revision_id,
                      page_index: 7,
                      title: 'Технический этаж на отм. −3,150',
                      state: 'review',
                      document_id: 'd',
                    },
                  ],
                }
              : u.endsWith('/masks')
                ? {
                    project_id: project.id,
                    sources: [
                      {
                        ...source,
                        sheets: [
                          {
                            id: 's8',
                            revision_id: source.revision_id,
                            page_index: 8,
                            title: 'Технический этаж',
                            has_masks: true,
                            mask_status: 'needs_review',
                            qa_notes: [],
                            counts: {},
                            building_keys: [],
                          },
                        ],
                      },
                    ],
                  }
                : u.endsWith('/masks/sheets')
                  ? {
                      ...source,
                      views: [],
                      shapes_m: {},
                      verticals_m: {},
                      floors: [
                        {
                          view: '8',
                          frame: 'volume',
                          slabs: [],
                          verticals: null,
                          vertical_gaps: [],
                        },
                      ],
                      excluded: { '8': ['Схема «Технический этаж» без контуров'] },
                      omitted_zones: omit,
                      omitted_beams: omit,
                      omitted_capitals: omit,
                    }
                  : u.endsWith('/sheets')
                    ? { items: [{ page_index: 2 }, { page_index: 7 }] }
                    : u.endsWith('/documents')
                      ? { items: [{ id: 'd', display_name: source.filename }], total: 1 }
                      : u.endsWith('/ifc')
                        ? { file: null }
                        : [];
      return r.fulfill({ json });
    });
    await page.goto('/projects');
    const go = page.getByRole('link', { name: /Получить IFC/ });
    await expect(go).toBeVisible();
    expect((await go.boundingBox())?.height).toBeGreaterThanOrEqual(MIN_TAP);
    await go.click();
    await expect(page.getByText('Стр. 8')).toBeVisible();
    await expect(page.getByText(/Выделите область схемы/)).toBeVisible();
    expect(await page.evaluate(horizontalOverflow)).toBeLessThanOrEqual(0);
    await page.getByRole('link', { name: '3D-модель', exact: true }).click();
    await expect(page.getByText('Принято листов: 0 из 1')).toBeVisible();
    await page.getByRole('button', { name: 'Ещё по зданию' }).click();
    await page.getByRole('menuitem', { name: 'Листы КР' }).click();
    await page.getByRole('button', { name: /^(Проверить|Открыть) лист 8 →/ }).click();
    await expect(page).toHaveURL(/revision=22222222-2222-4222-8222-222222222222&page=2&tab=cad/);
  });
});
