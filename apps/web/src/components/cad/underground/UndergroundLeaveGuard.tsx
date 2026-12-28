'use client';

import { useRouter } from 'next/navigation';
import { useEffect, type FC } from 'react';

import { Button, Dialog, DialogActions } from '@/components/ui';
import type { ICadDraftGuard } from '@/components/workspace/cad/cad-drafts';

interface ILeaveGuardProps {
  readonly draftGuard: ICadDraftGuard;
}

/** Ссылка, по которой уйдут с этой страницы в этой же вкладке. */
const leavingLink = (event: MouseEvent): HTMLAnchorElement | null => {
  if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
    return null;
  }
  const link = event.target instanceof Element ? event.target.closest('a') : null;
  if (link === null || (link.target !== '' && link.target !== '_self')) return null;
  const { origin, pathname } = window.location;
  return link.origin === origin && link.pathname !== pathname ? link : null;
};

/**
 * Переход внутри портала страницу не перезагружает, и вопроса браузера о несохранённом нет: при
 * незаконченном вводе спрашивает страж, тот же, что на листе CAD. Щелчки ловятся на всём документе:
 * на телефоне разделы проекта стоят в нижней полосе, вне шапки страницы.
 */
export const UndergroundLeaveGuard: FC<ILeaveGuardProps> = ({ draftGuard }) => {
  const router = useRouter();
  const { drafts, guard, asking, unsaved, stay, discard } = draftGuard;
  useEffect(() => {
    const onClick = (event: MouseEvent): void => {
      if (drafts.size === 0) return;
      const link = leavingLink(event);
      if (link === null) return;
      event.preventDefault();
      const href = `${link.pathname}${link.search}${link.hash}`;
      guard(() => router.push(href));
    };
    document.addEventListener('click', onClick, true);
    return () => document.removeEventListener('click', onClick, true);
  }, [drafts, guard, router]);
  return (
    <Dialog
      open={asking}
      onClose={stay}
      title="Уйти без сохранения?"
      footer={
        <DialogActions>
          <Button onClick={stay}>Остаться</Button>
          <Button variant="danger" onClick={discard}>
            Не сохранять
          </Button>
        </DialogActions>
      }
    >
      <p className="m-0 text-sm text-muted">
        Несохранённые правки будут потеряны: {unsaved.join(', ')}.
      </p>
    </Dialog>
  );
};
