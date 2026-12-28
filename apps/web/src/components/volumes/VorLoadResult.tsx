import type { CadVorDocumentRead } from '@quantor/api-client';
import type { FC } from 'react';

import { vorItemQuantity, vorItemTitle } from '@/lib/cad/vor';

type LostLink = NonNullable<CadVorDocumentRead['links_carry']>['lost'][number];

const REASONS: Readonly<Record<LostLink['reason'], string>> = {
  not_found: 'такой позиции в новом ВОР нет',
  ambiguous: 'таких позиций в новом ВОР несколько',
};

interface IVorLoadResultProps {
  readonly document: CadVorDocumentRead;
  readonly previousKept: boolean;
}

/** Итог загрузки: сколько строк прочитано и что стало со связями прежнего ВОР. */
export const VorLoadResult: FC<IVorLoadResultProps> = ({ document, previousKept }) => {
  const carry = document.links_carry;
  return (
    <div role="status" className="flex flex-col gap-[var(--s-4)] text-sm">
      <p className="m-0 [overflow-wrap:anywhere]">
        {document.file_name}: прочитано строк {document.rows_count}
      </p>
      {previousKept && (
        <p className="m-0 text-warning">
          Прежний ВОР удалить не удалось. На сравнение он не влияет и будет удалён при следующей
          замене
        </p>
      )}
      {carry && (
        <p className="m-0">
          Связей перенесено: {carry.carried}
          {carry.lost.length > 0 && `, не перенесено: ${carry.lost.length}`}
        </p>
      )}
      {carry && carry.lost.length > 0 && (
        <>
          <p className="m-0 text-muted">Эти позиции свяжите заново в «Связи с ВОР»</p>
          <ul className="m-0 flex list-none flex-col p-0">
            {carry.lost.map((link) => (
              <li
                key={`${link.group_key}:${link.item.id}`}
                className="border-t border-border py-[var(--s-3)] [overflow-wrap:anywhere]"
              >
                {vorItemTitle(link.item)}
                <span className="block text-xs text-muted">
                  {vorItemQuantity(link.item)} · {REASONS[link.reason]}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
};
