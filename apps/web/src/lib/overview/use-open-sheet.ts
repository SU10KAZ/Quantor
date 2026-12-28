'use client';

import type { ISheetRef } from '@/lib/cad/sheet-places';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useCallback, useState } from 'react';

import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { workspaceCadHref, type IWorkspaceCadTarget } from '@/lib/cad/workspace-url';
import { useMounted } from '@/lib/use-mounted';

import { sheetKey } from './floor-groups';

export interface IOpenSheet {
  readonly open: (
    sheet: ISheetRef,
    guide?: boolean,
    guideFrame?: IWorkspaceCadTarget['guideFrame'],
  ) => void;
  /** Ключ листа, который открывается: позиция листа в файле запрашивается у сервера. */
  readonly pending: string | null;
  readonly error?: string | null;
}

/** Открыть лист из ответа по этажам: там страница PDF, а рабочей области нужна позиция листа. */
export const useOpenSheet = (projectId: string, defaultGuide = false): IOpenSheet => {
  const client = useQueryClient();
  const router = useRouter();
  const alive = useMounted();
  const [pending, setPending] = useState<string | null>(null);

  const [error, setError] = useState<string | null>(null);
  const open = useCallback(
    (
      sheet: ISheetRef,
      guide = defaultGuide,
      guideFrame?: IWorkspaceCadTarget['guideFrame'],
    ): void => {
      setError(null);
      setPending(sheetKey(sheet));
      const guideFrom = guide
        ? window.location.pathname + window.location.search + window.location.hash
        : undefined;
      void resolveSheetPosition(client, sheet.revision_id, sheet.page_index, guide)
        .then((position) => {
          // Пока позицию искали, человек мог уйти в другой раздел: уводить его оттуда нельзя.
          if (!alive.current) return;
          setPending(null);
          router.push(
            workspaceCadHref(projectId, {
              revision: sheet.revision_id,
              position,
              guide,
              guideFrom,
              guideFrame,
              job: null,
              view: null,
            }),
          );
        })
        .catch(() => {
          if (alive.current) {
            setPending(null);
            setError('Не удалось найти страницу в ревизии. Обновите список и повторите.');
          }
        });
    },
    [alive, client, projectId, router, defaultGuide],
  );

  return { open, pending, error };
};
