'use client';

import { loginWithPassword } from '@quantor/api-client';
import { useState, type FormEvent } from 'react';

import { SubmitArrow } from './SubmitArrow';
import { TextField } from '@/components/auth/TextField';
import { Button, ErrorState } from '@/components/ui';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

/**
 * Вход по почте и паролю (ADR-0031).
 *
 * После входа — полный переход, а не маршрутизатор: серверная оболочка портала должна
 * прочитать только что выставленную cookie сеанса, а переход внутри приложения её не
 * спросил бы. Пароль, выданный администратором, сначала меняется.
 */

interface ISignInFormProps {
  next: string;
}

export const SignInForm = ({ next }: ISignInFormProps) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ code: string; text: string } | null>(null);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (pending || !email.trim() || !password) return;
    setFailure(null);
    setPending(true);

    try {
      const response = await loginWithPassword({ throwOnError: true, body: { email, password } });
      const target = response.data?.must_change_password
        ? `/account/password?next=${encodeURIComponent(next)}`
        : next;
      window.location.assign(target);
    } catch (error) {
      setPending(false);
      const code = extractCode(error);
      setFailure({ code, text: errorMessage(code, extractMessage(error)) });
    }
  };

  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-[var(--s-5)]">
      <TextField
        label="Почта"
        type="email"
        name="email"
        autoComplete="username"
        inputMode="email"
        placeholder="name@company.ru"
        required
        value={email}
        onClear={() => setEmail('')}
        disabled={pending}
        onChange={(event) => setEmail(event.target.value)}
      />
      <TextField
        label="Пароль"
        type="password"
        placeholder="Введите пароль"
        name="password"
        autoComplete="current-password"
        required
        value={password}
        onClear={() => setPassword('')}
        disabled={pending}
        onChange={(event) => setPassword(event.target.value)}
      />

      {failure && (
        <ErrorState title="Вход не выполнен" code={failure.code} description={failure.text} />
      )}

      <Button
        type="submit"
        variant="primary"
        loading={pending}
        loadingLabel="Входим…"
        disabled={!email.trim() || !password}
        className="max-md:h-[44px]"
      >
        Войти
        <SubmitArrow />
      </Button>
    </form>
  );
};
