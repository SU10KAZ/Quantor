#!/usr/bin/env node
/**
 * Локальный CAD-исполнитель (`python -m app.cad_worker`) с настройками образа `quantor-cad-worker`.
 *
 * Движок — соседний клон `../CAD_engine` (или CAD_ENGINE_SRC), окружения — в CAD_ENVS_ROOT
 * (по умолчанию `~/.local/share/quantor-cad`): `engine` и `model`, из lock-файлов
 * `tools/cad_engine` и `tools/cad_model`. Уже заданные переменные CAD_* не перекрываются.
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { apiDir, repoRoot, venvPython } from './paths.mjs';

const engineSrc = resolve(process.env.CAD_ENGINE_SRC || join(repoRoot, '..', 'CAD_engine'));
const envsRoot = process.env.CAD_ENVS_ROOT || join(homedir(), '.local', 'share', 'quantor-cad');
const runnerDir = join(repoRoot, 'tools', 'cad_engine');
const pins = JSON.parse(readFileSync(join(runnerDir, 'pins.json'), 'utf8'));
const generators = join(engineSrc, 'generators');

const env = {
  CAD_ENGINE_PYTHON: join(envsRoot, 'engine', 'bin', 'python'),
  CAD_ENGINE_RUNNER: join(runnerDir, 'quantor_cad_runner.py'),
  CAD_ENGINE_ARCHIVE: join(engineSrc, pins.engine.archive_path),
  CAD_GENERATORS_ROOT: generators,
  CAD_MODEL_PYTHON: join(envsRoot, 'model', 'bin', 'python'),
  CAD_WORK_ROOT: join(envsRoot, 'work'),
};
for (const name of ['mep', 'walls', 'eom', 'facades', 'monolith', 'model']) {
  const dir = join(generators, `cad_${name}`);
  env[`CAD_${name.toUpperCase()}_RUNNER`] = join(dir, `run_${name}.py`);
  env[`CAD_${name.toUpperCase()}_PARAMS`] = join(dir, 'params', 'v1.json');
}
Object.assign(env, process.env);

const missing = Object.entries(env)
  .filter(([key]) => /^CAD_.*(PYTHON|RUNNER|PARAMS|ARCHIVE)$/.test(key))
  .filter(([, path]) => !existsSync(path));
if (missing.length > 0) {
  console.error('CAD-исполнитель не запущен, не найдено:');
  for (const [key, path] of missing) console.error(`  ${key}: ${path}`);
  process.exit(1);
}
mkdirSync(env.CAD_WORK_ROOT, { recursive: true, mode: 0o700 });

const child = spawn(venvPython(), ['-m', 'app.cad_worker'], { cwd: apiDir, stdio: 'inherit', env });
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal));
child.on('error', (error) => {
  console.error(error.message);
  process.exit(1);
});
child.on('exit', (code) => process.exit(code ?? 1));
