import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SITES_SRC = path.resolve(__dirname, '..', 'sites');

function copyMockSitesPlugin() {
  return {
    name: 'veto-copy-mock-sites',
    apply: 'build',
    closeBundle() {
      if (!fs.existsSync(SITES_SRC)) {
        return;
      }
      const outDir = path.resolve(__dirname, 'dist', 'sites');
      fs.cpSync(SITES_SRC, outDir, { recursive: true, force: true });
    },
  };
}

export default defineConfig({
  plugins: [react(), copyMockSitesPlugin()],
  server: {
    port: 5173,
    proxy: {
      '/health': 'http://127.0.0.1:8000',
      '/workflows': 'http://127.0.0.1:8000',
      '/session': 'http://127.0.0.1:8000',
      '/sites': 'http://127.0.0.1:8000',
      '/mock-state': 'http://127.0.0.1:8000',
    },
  },
});
