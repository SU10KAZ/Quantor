import type { FC } from 'react';

/**
 * Номер выкаченной сборки: короткий sha коммита, из которого собран портал.
 *
 * Нужен, чтобы после выкладки видеть, что вкладка работает на нужной сборке, а не на закэшированной
 * старой. Версию вшивает сборка образа (`NEXT_PUBLIC_BUILD_VERSION`, deploy/ship-local.sh); локально
 * её нет - тогда здесь честное «dev».
 */

const SHA_PATTERN = /^[0-9a-f]{7,40}$/i;

export const shortBuildVersion = (raw: string | undefined): string => {
  const version = raw?.trim() ?? '';
  if (version === '') return 'dev';
  return SHA_PATTERN.test(version) ? version.slice(0, 7).toLowerCase() : version;
};

export const BuildBadge: FC = () => {
  const full = process.env.NEXT_PUBLIC_BUILD_VERSION?.trim() || 'dev';
  return (
    <p
      title={full === 'dev' ? 'Локальная сборка' : `Выкачен коммит ${full}`}
      className="m-0 text-micro text-muted"
    >
      Сборка <span className="font-mono select-all">{shortBuildVersion(full)}</span>
    </p>
  );
};
