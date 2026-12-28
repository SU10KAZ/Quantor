'use client';

import type { AdminUserRead, ApprovalStatus } from '@quantor/api-client';
import {
  Button,
  EmptyState,
  ErrorState,
  SearchInput,
  SegmentedControl,
  SkeletonRows,
} from '@quantor/ui';
import { useRef, useState } from 'react';

import { Section } from '@/components/common/Section';
import { AccessRequestsCard } from '@/components/users/AccessRequestsCard';
import { TemporaryPasswordDialog } from '@/components/users/TemporaryPasswordDialog';
import { UserAccessDialog } from '@/components/users/UserAccessDialog';
import { UsersTable } from '@/components/users/UsersTable';
import {
  useAdminUsers,
  usePendingUsersCount,
  useRejectUser,
  useSession,
  useSetUserActive,
} from '@/lib/queries';
import { failureText } from '@/lib/users';

/**
 * Пользователи и доступ (ADR-0031).
 *
 * Очередь заявок открывается первой: это то, ради чего сюда приходят. Решение по заявке
 * сразу выдаёт пространство и роль. Все изменения пишутся в журнал сервером.
 */

const PAGE_SIZE = 50;

/**
 * Поиска на сервере нет: ищем в браузере по самой большой странице, которую отдаёт API
 * (MAX_PAGE_SIZE). Если пользователей больше, переход к следующему блоку сохраняет запрос.
 */
const SEARCH_LIMIT = 500;

type Filter = ApprovalStatus | 'all';

const FILTERS: readonly { value: Filter; label: string }[] = [
  { value: 'pending', label: 'Заявки' },
  { value: 'approved', label: 'Одобренные' },
  { value: 'rejected', label: 'Отклонённые' },
  { value: 'all', label: 'Все' },
];

const EMPTY: Record<Exclude<Filter, 'pending'>, string> = {
  approved: 'Одобренных пользователей пока нет.',
  rejected: 'Отклонённых заявок нет.',
  all: 'Пользователей пока нет.',
};

const normalize = (value: string): string => value.toLocaleLowerCase('ru-RU').replaceAll('ё', 'е');

/** Каждое слово запроса должно найтись в имени или почте: порядок слов не важен. */
const matches = (user: AdminUserRead, words: readonly string[]): boolean => {
  const text = normalize(`${user.display_name ?? ''} ${user.email ?? ''}`);
  return words.every((word) => text.includes(word));
};

const Page = () => {
  const [filter, setFilter] = useState<Filter>('pending');
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const searchBox = useRef<HTMLDivElement>(null);
  const [access, setAccess] = useState<{
    user: AdminUserRead;
    mode: 'approve' | 'membership';
  } | null>(null);
  const [passwordFor, setPasswordFor] = useState<AdminUserRead | null>(null);

  const session = useSession();
  const pendingCount = usePendingUsersCount();
  const words = normalize(search).split(/\s+/).filter(Boolean);
  const searching = words.length > 0;
  const users = useAdminUsers({
    limit: searching ? SEARCH_LIMIT : PAGE_SIZE,
    offset,
    ...(filter === 'all' ? {} : { status: filter }),
  });
  const found = (users.data?.items ?? []).filter((user) => matches(user, words));
  const reject = useRejectUser();
  const toggle = useSetUserActive();

  const busyId =
    (reject.isPending ? reject.variables : null) ??
    (toggle.isPending ? toggle.variables?.userId : null) ??
    null;
  const failure = reject.isError ? reject.error : toggle.isError ? toggle.error : null;

  const changeFilter = (value: Filter) => {
    setFilter(value);
    setOffset(0);
  };

  const changeSearch = (value: string) => {
    setSearch(value);
    setOffset(0);
  };

  const clearSearch = () => {
    changeSearch('');
    searchBox.current?.querySelector('input')?.focus();
  };

  const summary = () => {
    if (!users.data) return null;
    const { items, total } = users.data;
    if (!searching) return `Всего: ${total}`;
    if (total > items.length) {
      return `Найдено: ${found.length}. В записях ${offset + 1}–${offset + items.length} из ${total}`;
    }
    return `Найдено: ${found.length} из ${total}`;
  };

  const content = () => {
    if (users.isPending) return <SkeletonRows rows={6} />;
    if (users.isError) {
      return (
        <ErrorState
          title="Список не загрузился"
          onRetry={() => void users.refetch()}
          description="Проверьте, что API отвечает."
        />
      );
    }

    const { items, total } = users.data;
    if (items.length === 0 && offset > 0)
      return <Button onClick={() => setOffset(0)}>Вернуться к началу списка</Button>;
    // Раньше пустой очереди: искать начинают на «Заявках», а человек обычно уже одобрен.
    if (searching && found.length === 0) {
      return (
        <EmptyState
          compact
          title={total > items.length ? 'На этой странице совпадений нет' : 'Никого не нашлось'}
          description={
            filter === 'all'
              ? 'Проверьте написание имени или почты.'
              : 'Поиск идёт только в выбранном списке. Проверьте написание или ищите среди всех.'
          }
          action={
            <div className="flex flex-wrap justify-center gap-[var(--s-3)]">
              {filter !== 'all' && (
                <Button variant="primary" onClick={() => changeFilter('all')}>
                  Искать среди всех
                </Button>
              )}
              <Button onClick={clearSearch}>Сбросить поиск</Button>
            </div>
          }
        />
      );
    }

    if (items.length === 0) {
      // Пустая очередь заявок — повод объяснить, откуда они берутся, а не просто «пусто».
      if (filter === 'pending') return <AccessRequestsCard />;
      return <EmptyState title="Пусто" description={EMPTY[filter]} />;
    }

    const shown = offset + items.length;
    return (
      <>
        {filter === 'pending' && (
          <p className="text-sm text-muted">
            При одобрении выберите пространство и роль. Пользователь сразу получит доступ.
          </p>
        )}
        <UsersTable
          items={found}
          busyId={busyId}
          selfId={session.data?.user?.id ?? null}
          onApprove={(user) => setAccess({ user, mode: 'approve' })}
          onMembership={(user) => setAccess({ user, mode: 'membership' })}
          onReject={(user) => reject.mutate(user.id)}
          onPassword={setPasswordFor}
          onToggleActive={(user) => toggle.mutate({ userId: user.id, active: !user.is_active })}
        />
        {!searching && total > PAGE_SIZE && (
          <div className="flex flex-wrap items-center justify-between gap-[var(--s-4)]">
            <span className="text-xs text-muted">
              показано {offset + 1}–{shown} из {total}
            </span>
            <div className="flex gap-[var(--s-3)]">
              <Button
                compact
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                Назад
              </Button>
              <Button
                compact
                disabled={shown >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                Дальше
              </Button>
            </div>
          </div>
        )}
      </>
    );
  };

  return (
    <Section
      title="Пользователи и доступ"
      description="Заявки, роли и временные пароли. Отключение пользователя завершает все его сеансы."
    >
      <div className="flex flex-wrap items-center gap-x-[var(--s-5)] gap-y-[var(--s-4)]">
        <div ref={searchBox} className="w-full md:w-[300px]">
          <SearchInput
            label="Поиск по имени или почте"
            className="w-full max-md:[&_input]:h-[44px]"
            autoComplete="off"
            value={search}
            onChange={(event) => changeSearch(event.target.value)}
            onClear={clearSearch}
          />
        </div>
        <SegmentedControl
          label="Показать"
          layout="wrap"
          compact
          value={filter}
          onChange={changeFilter}
          options={FILTERS.map((item) =>
            item.value === 'pending' && pendingCount.data
              ? { ...item, label: `${item.label} · ${pendingCount.data}` }
              : item,
          )}
        />
        <p aria-live="polite" className="tabular text-xs text-muted md:ml-auto">
          {summary()}
        </p>
      </div>

      {failure && (
        <p role="alert" className="text-xs text-danger">
          {failureText(failure)}
        </p>
      )}

      {searching && users.data && users.data.total > SEARCH_LIMIT && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-auto text-sm text-muted">Поиск по страницам</span>
          <Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - SEARCH_LIMIT))}>
            Назад
          </Button>
          <Button
            disabled={offset + SEARCH_LIMIT >= users.data.total}
            onClick={() => setOffset(offset + SEARCH_LIMIT)}
          >
            Искать дальше
          </Button>
        </div>
      )}
      {content()}

      <UserAccessDialog
        user={access?.user ?? null}
        mode={access?.mode ?? 'approve'}
        onClose={() => setAccess(null)}
      />
      <TemporaryPasswordDialog user={passwordFor} onClose={() => setPasswordFor(null)} />
    </Section>
  );
};

export default Page;
