import Link from 'next/link';
import type { ReactNode } from 'react';
import { DEFAULT_NEXT } from '@/lib/safe-next';
import styles from './access.module.css';

interface Props {
  mode: 'login' | 'register' | 'external';
  next: string;
  children: ReactNode;
}

export const accessHref = (path: '/signed-out' | '/register', next: string) =>
  next === DEFAULT_NEXT ? path : path + '?next=' + encodeURIComponent(next);

export const AccessPanel = ({ mode, next, children }: Props) => {
  const signup = mode === 'register';
  const brand = (
    <span className={styles.brand}>
      <span aria-hidden="true" />
      Quantor
    </span>
  );
  return (
    <main className={styles.screen}>
      <div className={styles.panel}>
        <div className={styles.blueprint} aria-hidden="true">
          {brand}
          <div className={styles.model} />
          <div className={styles.caption}>
            <strong>От чертежа к модели</strong>
            <p>Проверка конструкций, расчёт объёмов и выгрузка IFC</p>
          </div>
        </div>
        <section className={styles.content} aria-labelledby="access-heading">
          {brand}
          {mode !== 'external' && (
            <nav aria-label="Доступ к порталу" className={styles.tabs}>
              <Link
                href={accessHref('/signed-out', next)}
                aria-current={!signup ? 'page' : undefined}
              >
                Вход
              </Link>
              <Link href={accessHref('/register', next)} aria-current={signup ? 'page' : undefined}>
                Регистрация
              </Link>
            </nav>
          )}
          <div className={styles.intro}>
            <h1 id="access-heading">{signup ? 'Заявка на доступ' : 'Вход в портал'}</h1>
            <p>
              {signup
                ? 'Администратор рассмотрит заявку и назначит рабочее пространство.'
                : mode === 'external'
                  ? 'Продолжите вход через свою организацию.'
                  : 'Войдите, чтобы продолжить работу с проектами.'}
            </p>
          </div>
          {children}
        </section>
      </div>
    </main>
  );
};
