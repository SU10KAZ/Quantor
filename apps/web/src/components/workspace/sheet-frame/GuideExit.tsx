'use client';

import { useEffect } from 'react';
import { Button, ButtonLink } from '@/components/ui';
import { isTyping } from './sheet-keys';

interface Props {
  projectId: string;
  returnTo: string | null;
  params: URLSearchParams;
  busy: boolean;
  onExit: () => void;
}

/** Обычная ссылка работает ещё до загрузки JS. После загрузки учитываем черновики. */
export function GuideExit({ projectId, returnTo, params, busy, onExit }: Props) {
  useEffect(() => {
    if (busy) return;
    const escape = (event: KeyboardEvent) => {
      if (
        event.key !== 'Escape' ||
        event.defaultPrevented ||
        event.repeat ||
        event.isComposing ||
        event.altKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.metaKey ||
        isTyping(event.target) ||
        document.fullscreenElement ||
        document.querySelector(
          '[role="dialog"], [role="alertdialog"], [role="menu"], dialog[open]',
        ) ||
        (event.target instanceof Element &&
          event.target.closest('[role="menu"],[aria-expanded="true"]'))
      )
        return;
      event.preventDefault();
      onExit();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [busy, onExit]);

  const link = {
    compact: true,
    className: 'min-h-11 shrink-0 whitespace-nowrap font-medium',
    'aria-label': 'Выйти из проверки',
    'aria-keyshortcuts': 'Escape',
    title: 'Выйти из проверки (Esc)',
  };
  const label = (
    <>
      <span>
        ← Выйти<span className="max-lg:hidden"> из проверки</span>
      </span>
    </>
  );
  if (busy)
    return (
      <Button {...link} disabled>
        {label}
      </Button>
    );

  const sheet = new URLSearchParams(params.toString());
  for (const key of ['guide', 'from', 'frameIndex', 'frameVersion']) sheet.delete(key);
  const href =
    returnTo ?? '/projects/' + encodeURIComponent(projectId) + '/workspace?' + sheet.toString();
  return (
    <ButtonLink
      {...link}
      href={href}
      prefetch={false}
      replace
      onNavigate={(event) => {
        event.preventDefault();
        onExit();
      }}
    >
      {label}
    </ButtonLink>
  );
}
