/** Пути базы, чтение файлов, вывод с маскировкой секретов и git. */

import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

export const root = resolve(
  process.env.QUANTOR_AI_ROOT || join(dirname(fileURLToPath(import.meta.url)), '..', '..'),
);

export const aiDir = join(root, 'docs', 'ai');
export const statePath = join(aiDir, 'STATE.md');
export const stateDir = join(aiDir, 'state');
export const tasksDir = join(aiDir, 'experiments', 'tasks');
export const runsPath = join(aiDir, 'experiments', 'runs.jsonl');
export const reportPath = join(aiDir, 'experiments', 'REPORT.md');

export const SECRETS = [
  ['ключ sk-', /(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}/g],
  ['токен GitHub', /ghp_[A-Za-z0-9]{20,}/g],
  ['Bearer-токен', /Bearer\s+[A-Za-z0-9._~+/=-]{20,}/g],
  // Замаскированный пароль (***, <pass>, ${PASS}) секретом не считается.
  [
    'строка подключения с паролем',
    /postgres(?:ql)?(?:\+\w+)?:\/\/[^\s:/@]*:(?!(?:\*+|<[^>\s]*>|\$\{?\w+\}?|…|\.\.\.)@)[^\s@/]+@/g,
  ],
  ['приватный ключ', /-----BEGIN [A-Z ]*PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z ]*-----)?/g],
];

export const mask = (text) => SECRETS.reduce((acc, [, re]) => acc.replace(re, '***'), String(text));
export const out = (text = '') => console.log(mask(text));
export const warn = (text) => console.error(mask(text));
export const fail = (errors) => {
  for (const error of [errors].flat()) warn(`- ${error}`);
  process.exitCode = 1;
};

export const read = (path) => readFileSync(path, 'utf8').replace(/\r\n/g, '\n');
export const rel = (path) => relative(root, path).split(sep).join('/');
export const listDir = (dir) => (existsSync(dir) ? readdirSync(dir).sort() : []);
export const walk = (dir) =>
  listDir(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });

export const git = (...args) => {
  try {
    return execFileSync('git', ['--no-optional-locks', ...args], {
      cwd: root,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      maxBuffer: 64 * 1024 * 1024,
    });
  } catch {
    return null;
  }
};
export const head = () => git('rev-parse', '--short', 'HEAD')?.trim() || null;
