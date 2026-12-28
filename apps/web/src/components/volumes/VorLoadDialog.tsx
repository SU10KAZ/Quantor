'use client';

import type { CadVorDocumentRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { Button, cx, Dialog, DialogActions, ProgressRow } from '@/components/ui';
import { useCadVorLinks, useCadVorSources, vorErrorText } from '@/lib/cad/vor-queries';
import { useLoadVor, type VorSourceChoice } from '@/lib/vor-fill/load-vor';

import { TEXT_BUTTON } from './cells';
import { VorFileDrop } from './VorFileDrop';
import { VorLoadResult } from './VorLoadResult';

interface IVorLoadDialogProps {
  readonly projectId: string;
  readonly open: boolean;
  /** Документы ВОР проекта, текущий - первый; пусто - загружается первый ВОР. */
  readonly current: readonly CadVorDocumentRead[];
  readonly onClose: () => void;
  readonly onOpenLinks: () => void;
}

/** «Загрузить ВОР» и «Заменить ВОР»: книга с диска или уже загруженная в проект. */
export const VorLoadDialog: FC<IVorLoadDialogProps> = ({
  projectId,
  open,
  current,
  onClose,
  onOpenLinks,
}) => {
  const [choice, setChoice] = useState<VorSourceChoice | null>(null);
  const loading = useLoadVor(projectId);
  const books = useCadVorSources(projectId, open);
  const links = useCadVorLinks(projectId, open && current.length > 0);

  const { state } = loading;
  const [document] = current;
  const busy = state.stage === 'sending' || state.stage === 'reading';
  const done = state.stage === 'done';
  const linked = links.data?.length ?? 0;
  // Пока связи не прочитаны, не сказать, что пропадёт при замене.
  const linksUnknown = document !== undefined && links.data === undefined;
  // Та же книга с диска - новая версия документа проекта, а не второй документ рядом.
  const file = choice?.kind === 'file' ? choice.file : null;
  const sameBook =
    file === null
      ? undefined
      : books.sources.find((book) => book.fileName.toLowerCase() === file.name.toLowerCase());
  const verb = document === undefined ? 'Загрузить' : 'Заменить';

  return (
    <Dialog
      open={open}
      onClose={onClose}
      busy={busy}
      title={done ? 'ВОР загружен' : `${verb} ВОР Заказчика`}
      description={
        done ? undefined : 'ВОР стоит рядом с объёмами для сравнения, на расчёт он не влияет'
      }
      onExited={() => {
        setChoice(null);
        loading.reset();
      }}
      footer={
        done ? (
          <DialogActions>
            <Button onClick={onClose}>Готово</Button>
            <Button
              variant="primary"
              onClick={() => {
                onClose();
                onOpenLinks();
              }}
            >
              Связь с ВОР
            </Button>
          </DialogActions>
        ) : (
          <>
            {state.stage === 'sending' && (
              <Button variant="danger" onClick={loading.cancel}>
                Прервать
              </Button>
            )}
            <DialogActions>
              <Button onClick={onClose} disabled={busy}>
                Отмена
              </Button>
              <Button
                variant="primary"
                disabled={choice === null || linksUnknown || (file !== null && books.loading)}
                loading={busy}
                onClick={() => {
                  if (choice)
                    void loading.load(
                      choice.kind === 'file'
                        ? { ...choice, documentId: sameBook?.documentId }
                        : choice,
                      current.map((item) => item.id),
                    );
                }}
              >
                {verb}
              </Button>
            </DialogActions>
          </>
        )
      }
    >
      {state.stage === 'done' ? (
        <VorLoadResult document={state.document} previousKept={state.previousKept} />
      ) : (
        <>
          {document !== undefined && (
            <p className="m-0 rounded-[var(--radius-md)] bg-warning-soft px-[var(--s-5)] py-[var(--s-4)] text-sm [overflow-wrap:anywhere]">
              Сейчас загружен «{document.file_name}», он будет удалён.{' '}
              {linksUnknown && !links.isError && 'Читаем связи с ним'}
              {linksUnknown && links.isError && (
                <>
                  Связи с ним не прочитаны, заменить пока нельзя: {vorErrorText(links.error)}{' '}
                  <button
                    type="button"
                    className={TEXT_BUTTON}
                    onClick={() => void links.refetch()}
                  >
                    Повторить
                  </button>
                </>
              )}
              {!linksUnknown &&
                (linked > 0
                  ? `Связей с ним: ${linked}. Перенесутся те, у чьих позиций совпали номер, наименование и единица, остальные покажем списком`
                  : 'Связей с ним нет')}
            </p>
          )}
          <VorFileDrop
            file={file}
            disabled={busy}
            onFile={(picked) => setChoice(picked === null ? null : { kind: 'file', file: picked })}
          />
          {sameBook !== undefined && (
            <p className="m-0 text-sm text-muted [overflow-wrap:anywhere]">
              «{sameBook.fileName}» уже есть в документах проекта: файл станет новой версией
            </p>
          )}
          {books.sources.length > 0 && (
            <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
              <legend className="p-0 pb-[var(--s-3)] text-sm font-medium">
                Или книга из документов проекта
              </legend>
              {books.sources.map((book) => {
                const used = book.sha256 === document?.sha256;
                const checked =
                  choice?.kind === 'revision' && choice.revisionId === book.revisionId;
                return (
                  <label
                    key={book.revisionId}
                    className={cx(
                      'flex min-h-[44px] items-center gap-[var(--s-4)] border-t border-border text-sm',
                      used ? 'text-muted' : 'cursor-pointer',
                    )}
                  >
                    <input
                      type="radio"
                      name="vor-book"
                      checked={checked}
                      disabled={used}
                      onChange={() => setChoice({ kind: 'revision', revisionId: book.revisionId })}
                      className="size-5 flex-none"
                    />
                    <span className="min-w-0 [overflow-wrap:anywhere]">
                      {book.fileName}
                      {used && ' · загружен сейчас'}
                    </span>
                  </label>
                );
              })}
            </fieldset>
          )}
          {state.stage === 'sending' && (
            <ProgressRow value={state.fraction} label="Отправляем файл" />
          )}
          {state.stage === 'reading' && <ProgressRow value={null} label="Читаем позиции ВОР" />}
          {state.stage === 'failed' && (
            <p role="alert" className="m-0 text-sm text-danger [overflow-wrap:anywhere]">
              ВОР не загружен: {state.text}
            </p>
          )}
        </>
      )}
    </Dialog>
  );
};
