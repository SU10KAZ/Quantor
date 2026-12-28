'use client';

import { env } from '@/lib/env';
import { useExportVorFill } from '@/lib/vor-fill/queries';

/** «Скачать Excel» одним нажатием: сервер собирает копию формы, файл отдаёт ссылка из ответа. */
export const useExportDownload = (projectId: string) => {
  const exported = useExportVorFill(projectId);
  const file = exported.data
    ? { name: exported.data.file_name, href: `${env.apiBaseUrl}${exported.data.download_url}` }
    : null;
  const download = (): void =>
    exported.mutate(undefined, {
      onSuccess: (data) => {
        const link = document.createElement('a');
        link.href = `${env.apiBaseUrl}${data.download_url}`;
        link.download = data.file_name;
        link.click();
      },
    });
  return { download, pending: exported.isPending, error: exported.error, file };
};
