import type { Metadata } from 'next';
import { redirect } from 'next/navigation';

import { accessHref, AccessPanel } from '@/components/auth/AccessPanel';
import { RegisterForm } from '@/components/auth/RegisterForm';
import { safeNextPath } from '@/lib/safe-next';
import { fetchServerSession } from '@/lib/server-session';

/**
 * Заявка на доступ (ADR-0031).
 *
 * Есть только при локальном входе: при внешнем провайдере учётные записи заводятся там,
 * и форма здесь обещала бы то, чего портал не делает.
 */

export const metadata: Metadata = {
  title: 'Заявка на доступ — Quantor',
};

const RegisterPage = async ({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) => {
  const next = safeNextPath((await searchParams).next);
  const session = await fetchServerSession();

  if (session?.authenticated) redirect(next);
  if (session && session.auth_mode !== 'local') redirect(accessHref('/signed-out', next));

  return (
    <AccessPanel mode="register" next={next}>
      <RegisterForm next={next} />
    </AccessPanel>
  );
};
export default RegisterPage;
