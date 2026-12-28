import { HydrationBoundary } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { redirect } from 'next/navigation';

import { BottomNav } from '@/components/shell/BottomNav';
import { fetchServerSession } from '@/lib/server-session';
import { fetchServerMeta, shellState } from '@/lib/server-shell';

/**
 * Оболочка портала.
 *
 * Шапку ставит сама страница (`TopBar`): в ней имя проекта и действия. Здесь - только нижняя полоса
 * разделов для телефона.
 *
 * Высота фиксирована по окну — рабочая область должна занимать её целиком, а не
 * растягивать страницу.
 *
 * Сеанс проверяется здесь, на сервере, до отрисовки. Клиентская проверка опоздала бы:
 * разметка уже ушла бы в браузер, а запросы за проектами — на сервер.
 */
const PortalLayout = async ({ children }: { children: ReactNode }) => {
  const [session, meta] = await Promise.all([fetchServerSession(), fetchServerMeta()]);

  // Отказ и недоступность API — разные вещи. Первое ведёт на страницу входа; второе
  // оставляет оболочку, и запросы внутри честно покажут, что сервер не отвечает.
  if (session !== null && !session.authenticated) {
    redirect('/signed-out');
  }
  // Пароль, выданный администратором, знают двое: работать с ним дальше нельзя (ADR-0031).
  if (session?.must_change_password) {
    redirect('/account/password');
  }

  return (
    <HydrationBoundary state={shellState(meta, session)}>
      <div className="flex h-dvh flex-col">
        <div className="scroll-area flex min-h-0 min-w-0 flex-1 flex-col">{children}</div>
        <BottomNav />
      </div>
    </HydrationBoundary>
  );
};

export default PortalLayout;
