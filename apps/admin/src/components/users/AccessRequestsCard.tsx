'use client';

import { Button, buttonClassName } from '@quantor/ui';
import Link from 'next/link';
import { useId, useState } from 'react';

import { Glyph } from '@/components/common/Glyph';
import { env } from '@/lib/env';
import { usePendingUsersCount } from '@/lib/queries';
import { pendingSummary, registrationUrl } from '@/lib/users';

export const AccessRequestsCard = ({ withLink = false }: { withLink?: boolean }) => {
  const pending = usePendingUsersCount();
  const titleId = useId();
  const [copyState, setCopyState] = useState<'idle' | 'done' | 'error'>('idle');
  const link = registrationUrl(env.portalUrl);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link);
      setCopyState('done');
    } catch {
      setCopyState('error');
    }
  };
  return (
    <section className="requests panel" aria-labelledby={titleId}>
      <div className="request-line">
        <span className="metric-icon" data-tone={pending.data ? 'warning' : 'accent'}>
          <Glyph name="users" size={21} />
        </span>
        <div className="flex-1">
          <h2 id={titleId}>Заявки на доступ</h2>
          <p className="text-sm text-muted" role="status">
            {pending.isSuccess
              ? pendingSummary(pending.data)
              : pending.isError
                ? 'Не удалось получить число заявок'
                : 'Проверяем заявки…'}
          </p>
        </div>
        {withLink && (
          <Link
            href="/users"
            className={buttonClassName({ variant: pending.data ? 'primary' : 'default' })}
          >
            {pending.data ? 'Рассмотреть заявки' : 'Пользователи и доступ'}{' '}
            <Glyph name="arrow" size={16} />
          </Link>
        )}
      </div>
      <div className="invite-line">
        <span>Ссылка для регистрации</span>
        <span className="mono select-all wrap-anywhere">{link}</span>
        <Button
          variant="ghost"
          compact
          icon={<Glyph name="copy" size={15} />}
          onClick={() => void copy()}
        >
          {copyState === 'done' ? 'Скопировано' : 'Скопировать'}
        </Button>
        {copyState === 'error' && <span role="alert">Выделите ссылку и скопируйте вручную</span>}
      </div>
      {!withLink && (
        <p className="text-sm text-muted px-4 pb-4">
          Отправьте ссылку коллеге. Когда он подаст заявку, нажмите «Одобрить» и выберите
          пространство и роль.
        </p>
      )}
    </section>
  );
};
