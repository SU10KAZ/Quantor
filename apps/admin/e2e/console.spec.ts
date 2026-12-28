import { expect, test, type BrowserContext } from '@playwright/test';

/**
 * Оболочка контура управления: навигация, честность панели и изоляция бандла.
 */

const asAdmin = async (context: BrowserContext): Promise<void> => {
  await context.addCookies([
    { name: 'quantor_session', value: 'admin', domain: '127.0.0.1', path: '/' },
  ]);
};

test.beforeEach(async ({ context }) => {
  await asAdmin(context);
});

test('все десять разделов доступны', async ({ page }) => {
  await page.goto('/dashboard');
  const nav = page.getByRole('navigation', { name: 'Разделы управления' });

  const sections = [
    'Обзор',
    'Пространства',
    'Пользователи и доступ',
    'Настройки',
    'Флаги возможностей',
    'Интеграции',
    'Провайдеры моделей',
    'Задания и воркеры',
    'Состояние системы',
    'Журнал',
  ];
  for (const label of sections) {
    await expect(nav.getByRole('link', { name: new RegExp(label) })).toBeVisible();
  }
});

test('переход между разделами работает', async ({ page }) => {
  await page.goto('/dashboard');
  const nav = page.getByRole('navigation', { name: 'Разделы управления' });

  await nav.getByRole('link', { name: /Флаги возможностей/ }).click();
  await expect(page).toHaveURL(/\/feature-flags/);
  await expect(page.getByRole('heading', { name: 'Флаги возможностей' })).toBeVisible();

  await nav.getByRole('link', { name: /Журнал/ }).click();
  await expect(page).toHaveURL(/\/audit/);
});

test('незавершённую возможность включить нельзя', async ({ page }) => {
  await page.goto('/feature-flags');

  // «Просмотрщик» готов — кнопка активна; «Автоматический подсчёт» нет — заблокирована.
  const rows = page.locator('.admin-table tbody tr');
  await expect(
    rows.filter({ hasText: 'Просмотрщик' }).getByRole('button', { name: 'Выключить' }),
  ).toBeEnabled();
  await expect(
    rows.filter({ hasText: 'Автоматический подсчёт' }).getByRole('button', { name: 'Включить' }),
  ).toBeDisabled();
});

test('пилотную возможность можно включить в пространстве', async ({ page }) => {
  await page.goto('/feature-flags');

  // Ручной обмер — пилот (ADR-0023): у него есть включение на текущее пространство, а у
  // незавершённого «Автоматического подсчёта» такой кнопки нет вовсе.
  const rows = page.locator('.admin-table tbody tr');
  await expect(
    rows
      .filter({ hasText: 'Ручные измерения' })
      .getByRole('button', { name: 'Включить в пространстве', exact: true }),
  ).toBeEnabled();
  await expect(
    rows
      .filter({ hasText: 'Автоматический подсчёт' })
      .getByRole('button', { name: 'Включить в пространстве', exact: true }),
  ).toHaveCount(0);
});

test('панель показывает числа сервера, а не выдуманные', async ({ page }) => {
  await page.goto('/dashboard');

  // Пульс исполнителей стал измеримым вместе с выносом заданий в отдельный процесс,
  // и панель обязана показывать ровно то, что ответил сервер, — ни больше ни меньше.
  const workers = page.locator('div', { hasText: 'Исполнители заданий' }).last();
  await expect(workers).toContainText('1 из 1');

  const failures = page.locator('div', { hasText: 'Отказы заданий за сутки' }).last();
  await expect(failures).toContainText('2');
});

test('панель не опрашивает сервер сама', async ({ page }) => {
  await page.goto('/dashboard');
  await page.waitForLoadState('networkidle');

  let requests = 0;
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/')) requests += 1;
  });

  await page.waitForTimeout(6000);
  expect(requests, 'обновление должно быть по кнопке, а не по таймеру').toBe(0);
});

test('в бандле админки нет просмотрщика', async ({ page }) => {
  const scripts: string[] = [];
  page.on('response', (response) => {
    if (response.url().endsWith('.js')) scripts.push(response.url());
  });

  await page.goto('/dashboard');
  await page.waitForLoadState('networkidle');
  expect(scripts.length).toBeGreaterThan(0);

  for (const url of scripts) {
    const body = await (await page.request.get(url)).text();
    expect(body, `${url} содержит код просмотрщика`).not.toContain('PDFDocumentProxy');
  }
});

test('секрет интеграции не показывается', async ({ page }) => {
  await page.goto('/integrations');
  await expect(page.getByRole('heading', { name: 'TenderHUB' })).toBeVisible();

  const text = await page.locator('body').innerText();
  expect(text).not.toContain('thk_');
  await expect(page.getByText('Значение не показывается и не логируется')).toBeVisible();
});

test('битый архив нельзя повторить', async ({ page }) => {
  await page.goto('/jobs');

  const row = page.locator('.admin-table tbody tr').filter({ hasText: 'ARCHIVE_UNSAFE_PATH' });
  await expect(row.getByRole('button', { name: 'Повторить' })).toBeDisabled();
  // Отмена доступна только тому, что ещё не начали.
  await expect(row.getByRole('button', { name: 'Отменить' })).toBeDisabled();
});

test('состояние показывает, что исполнителя не запускали, и как это починить', async ({ page }) => {
  await page.goto('/health');

  await expect(page.getByText('исполнитель ни разу не запускался')).toBeVisible();
  await expect(page.getByText('pnpm dev:worker')).toBeVisible();
  // Ненастроенное не выдаётся за исправное.
  await expect(page.getByText('не настроено').first()).toBeVisible();
});

test('страница состояния не опрашивает сервер сама', async ({ page }) => {
  await page.goto('/health');
  await page.waitForLoadState('networkidle');

  let requests = 0;
  page.on('request', (request) => {
    if (request.url().includes('/diagnostics')) requests += 1;
  });

  await page.waitForTimeout(6000);
  expect(requests, 'обновление только по кнопке').toBe(0);

  await page.getByRole('button', { name: 'Проверить снова' }).click();
  await expect.poll(() => requests).toBe(1);
});

test('реестр моделей честно сообщает, что поставщиков нет', async ({ page }) => {
  await page.goto('/model-providers');

  await expect(page.getByText('Поставщики не описаны')).toBeVisible();
  await expect(page.getByText('MODEL_PROVIDERS')).toBeVisible();
  // Ни одного обращения к моделям при открытии — и никакой выдуманной таблицы.
  await expect(page.locator('.admin-table')).toHaveCount(0);
});

test('заявка на доступ видна в очереди и открывает окно одобрения', async ({ page }) => {
  await page.goto('/users');

  await expect(page.getByRole('heading', { name: 'Пользователи и доступ' })).toBeVisible();
  const row = page.locator('.admin-table tbody tr').filter({ hasText: 'Инженер Заявкин' });
  await expect(row.getByText('ждёт решения')).toBeVisible();

  await row.getByRole('button', { name: 'Одобрить' }).click();
  const dialog = page.getByRole('dialog', { name: 'Одобрить заявку' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('combobox')).toHaveValue('00000000-0000-4000-8000-000000000001');
});

test('обзор показывает, где одобрять заявки, и ведёт туда', async ({ page }) => {
  await page.goto('/dashboard');

  const card = page.getByRole('region', { name: 'Заявки на доступ' });
  await expect(card).toBeVisible();
  await expect(card.getByText('1 заявка ждёт решения')).toBeVisible();
  await expect(card.getByText('/register')).toBeVisible();

  // Ссылка в шапке видна и там, где навигация свёрнута.
  await expect(page.getByRole('link', { name: 'Заявки: 1' })).toBeVisible();

  await card.getByRole('link', { name: 'Рассмотреть заявки' }).click();
  await expect(page).toHaveURL(/\/users/);
  await expect(page.getByRole('button', { name: /Заявки · 1/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});

test('с показателя отказов можно перейти к отфильтрованным заданиям', async ({ page }) => {
  await page.goto('/dashboard');
  const request = page.waitForRequest(
    (req) =>
      req.url().includes('/admin/jobs?') &&
      new URL(req.url()).searchParams.get('status') === 'failed',
  );
  await page.getByRole('link', { name: /Отказы заданий за сутки/ }).click();
  await request;
  await expect(page.getByRole('button', { name: 'отказы' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});

test('числа недоступной очереди не заменяются нулём, обновление возвращает данные', async ({
  page,
}) => {
  const path = '**/admin/jobs/stats';
  await page.route(path, (route) => route.fulfill({ status: 503, json: {} }));
  await page.goto('/dashboard');
  await expect(page.getByText(/Часть данных недоступна/)).toBeVisible();
  const failures = page.getByRole('link', { name: /Отказы заданий за сутки/ });
  await expect(failures).toContainText('—');
  await page.unroute(path);
  await page.getByRole('button', { name: 'Обновить', exact: true }).click();
  await expect(failures).toContainText('2');
});

test('пространства загружаются с сервера и фильтруются по коду', async ({ page }) => {
  await page.goto('/workspaces');
  await expect(page.getByText('текущее', { exact: true })).toBeVisible();
  const field = page.getByRole('searchbox');
  await field.fill('нет совпадений');
  await expect(page.getByText('Ничего не найдено')).toBeVisible();
  await field.fill('DEFAULT');
  await expect(page.getByRole('row').filter({ hasText: 'default' })).toContainText('активно');
});

test('поиск по части имени и почты, переход к следующему блоку', async ({ page }) => {
  await page.route('**/admin/users?*', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('limit') !== '500') return route.continue();
    const response = await route.fetch();
    const data = await response.json();
    const offset = Number(params.get('offset'));
    const items =
      offset === 0
        ? Array.from({ length: 500 }, (_, id) => ({
            ...data.items[0],
            id: String(id),
            display_name: 'Пользователь',
            email: 'test@example.ru',
          }))
        : data.items;
    await route.fulfill({ response, json: { ...data, items, total: 501, limit: 500, offset } });
  });
  await page.goto('/users');
  await page.getByRole('searchbox').fill('ENGINEER заявкин');
  await expect(page.getByText('На этой странице совпадений нет')).toBeVisible();
  await page.getByRole('button', { name: 'Искать дальше' }).click();
  await expect(page.getByText('Инженер Заявкин')).toBeVisible();
});

test('ответ 503 с диагностикой показывает отказ конкретной службы', async ({ page }) => {
  await page.route('**/health/ready', (route) =>
    route.fulfill({
      status: 503,
      json: {
        status: 'degraded',
        schema_revision: 'test',
        components: [{ name: 'database', required: true, status: 'unavailable', duration_ms: 13 }],
      },
    }),
  );
  await page.goto('/dashboard');
  await expect(page.getByRole('link', { name: /Сбой обязательных/ })).toBeVisible();
  await expect(page.locator('.info-row').filter({ hasText: 'PostgreSQL' })).toContainText(
    'недоступно',
  );
});
