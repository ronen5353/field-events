// Production build for a hosted UI (Vercel): bakes the server address into the bundle.
// Usage: API_URL=https://<server-host> node scripts/build-hosted.mjs
// A Node script (not a shell one-liner) so the env var is read the same way on Linux and Windows.
import { spawnSync } from 'node:child_process';

const apiUrl = (process.env.API_URL ?? '').trim();
if (!/^https:\/\/[^\s'"]+$/.test(apiUrl)) {
  console.error('API_URL must be set to the https:// address of the server (e.g. https://field-events-api.onrender.com)');
  process.exit(1);
}

const result = spawnSync('npx', ['ng', 'build', '--define', `__API_URL__='${apiUrl}'`], {
  stdio: 'inherit',
  shell: process.platform === 'win32',
});
process.exit(result.status ?? 1);
