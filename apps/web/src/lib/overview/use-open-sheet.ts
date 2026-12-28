'use client';

import type { ISheetRef } from '@/lib/cad/sheet-places';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { useCallback, useState } from 'react';

import { resolveSheetPosition } from '@/lib/cad/building3d-queries';
import { workspaceCadHref } from '@/lib/cad/workspace-url';
import { useMounted } from '@/lib/use-mounted';

import { sheetKey } from './floor-groups';

export interface IOpenSheet {
  readonly open: (sheet: ISheetRef) => void;
  /** Ключ листа, который открывается: позиция листа в файле запрашивается у сервера. */
  readonly pending: string | null;
}

/** Открыть лист из ответа по этажам: там страница PDF, а рабочей области нужна позиция листа. */
export const useOpenSheet = (projectId: string, guide = false): IOpenSheet => {
  const client = useQueryClient();
  const router = useRouter();
  const alive = useMounted();
  const [pending, setPending] = useState<string | null>(null);

  const open = useCallback(
    (sheet: ISheetRef): void => {
      setPending(sheetKey(sheet));
      void resolveSheetPosition(client, sheet.revision_id, sheet.page_index).then((position) => {
        // Пока позицию искали, человек мог уйти в другой раздел: уводить его оттуда нельзя.
        if (!alive.current) return;
        setPending(null);
        router.push(
          workspaceCadHref(projectId, {
            revision: sheet.revision_id,
            position,
            guide,
            job: null,
            view: null,
          }),
        );
      });
    },
    [alive, client, projectId, router, guide],
  );

  return { open, pending };
};
