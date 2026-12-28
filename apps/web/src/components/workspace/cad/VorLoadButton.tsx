'use client';

import type { CadVorDocumentRead } from '@quantor/api-client';
import { useRouter } from 'next/navigation';
import { useState, type FC } from 'react';

import { Button } from '@/components/ui';
import { VorLoadDialog } from '@/components/volumes/VorLoadDialog';

interface IVorLoadButtonProps {
  readonly projectId: string;
  /** Документы ВОР проекта, текущий - первый. */
  readonly documents: readonly CadVorDocumentRead[];
  readonly disabled: boolean;
}

/** Окно вместе с переходом в «Объёмы»: до первого нажатия не монтируется. */
const LoadWindow: FC<{
  readonly projectId: string;
  readonly documents: readonly CadVorDocumentRead[];
  readonly open: boolean;
  readonly onClose: () => void;
}> = ({ projectId, documents, open, onClose }) => {
  const router = useRouter();
  return (
    <VorLoadDialog
      projectId={projectId}
      open={open}
      current={documents}
      onClose={onClose}
      onOpenLinks={() => router.push(`/projects/${projectId}/vor?view=vor`)}
    />
  );
};

/** «Загрузить ВОР» и «Заменить ВОР» с листа: то же окно, что в «Объёмах». */
export const VorLoadButton: FC<IVorLoadButtonProps> = ({ projectId, documents, disabled }) => {
  const [open, setOpen] = useState(false);
  // После закрытия окно остаётся в дереве: иначе не доиграет закрытие и не сбросится выбор.
  const [opened, setOpened] = useState(false);
  return (
    <>
      <Button
        disabled={disabled}
        className="max-md:h-[44px]"
        onClick={() => {
          setOpened(true);
          setOpen(true);
        }}
      >
        {documents.length === 0 ? 'Загрузить ВОР' : 'Заменить ВОР'}
      </Button>
      {opened && (
        <LoadWindow
          projectId={projectId}
          documents={documents}
          open={open}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
};
