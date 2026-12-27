// Builds the desktop app into build/: the main process, the preload script and the windows.
import { rm } from 'node:fs/promises';
import { builtinModules } from 'node:module';
import { resolve } from 'node:path';
import { build } from 'vite';

const root = resolve(import.meta.dirname, '..');
const pages = ['bar', 'overlay', 'settings', 'beacon', 'setup', 'guide'];
const external = ['electron', /^node:/, ...builtinModules];

await rm(resolve(root, 'build'), { recursive: true, force: true });
for (const name of ['main', 'preload']) {
  await build({
    root,
    configFile: false,
    logLevel: 'warn',
    build: {
      outDir: 'build',
      emptyOutDir: false,
      target: 'node24',
      minify: false,
      lib: { entry: `src/${name}.ts`, formats: ['cjs'], fileName: () => `${name}.cjs` },
      rollupOptions: { external },
    },
  });
}
await build({
  root,
  configFile: false,
  base: './',
  logLevel: 'warn',
  build: {
    outDir: 'build/ui',
    target: 'chrome140',
    modulePreload: false,
    rollupOptions: { input: Object.fromEntries(pages.map((page) => [page, resolve(root, `${page}.html`)])) },
  },
});
