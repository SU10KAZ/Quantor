'use client';

import {
  EmptyState,
  ErrorState,
  SearchInput,
  SkeletonRows,
  StatusBadge,
  buttonClassName,
} from '@quantor/ui';
import Link from 'next/link';
import { useState } from 'react';

import { Section } from '@/components/common/Section';
import { useAdminWorkspaces, useSession } from '@/lib/queries';

const Page = () => {
  const spaces = useAdminWorkspaces();
  const session = useSession();
  const [query, setQuery] = useState('');
  const search = query.trim().toLowerCase();
  const rows = spaces.data?.filter((item) =>
    [item.name, item.slug].some((value) => value.toLowerCase().includes(search)),
  );
  return (
    <Section
      title="Рабочие пространства"
      description="Статус пространств и текущий выбор в портале. Роли участников меняются в разделе доступа."
      actions={
        <Link href="/users" className={buttonClassName()}>
          Пользователи и доступ
        </Link>
      }
    >
      <SearchInput
        className="w-full sm:max-w-sm"
        label="Название или код пространства"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onClear={() => setQuery('')}
      />
      {spaces.isPending ? (
        <SkeletonRows rows={4} />
      ) : spaces.isError ? (
        <ErrorState
          title="Пространства не загрузились"
          description="Проверьте соединение и повторите запрос."
          onRetry={() => void spaces.refetch()}
        />
      ) : !rows?.length ? (
        <EmptyState
          title={search ? 'Ничего не найдено' : 'Пространств пока нет'}
          description={
            search
              ? 'Измените запрос или очистите поле поиска.'
              : 'Здесь появится список рабочих пространств.'
          }
        />
      ) : (
        <div className="table-scroll">
          <table className="admin-table">
            <thead>
              <tr>
                <th>Пространство</th>
                <th>Код</th>
                <th>Статус</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <tr key={item.id}>
                  <td data-label="">
                    <div className="flex flex-wrap items-center gap-2 font-medium">
                      {item.name}
                      {session.data?.workspace_id === item.id && (
                        <StatusBadge tone="accent">текущее</StatusBadge>
                      )}
                    </div>
                  </td>
                  <td className="mono" data-label="Код">
                    {item.slug}
                  </td>
                  <td data-label="Статус">
                    <StatusBadge tone={item.status === 'active' ? 'success' : 'warning'}>
                      {item.status === 'active' ? 'активно' : 'приостановлено'}
                    </StatusBadge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
};
export default Page;
