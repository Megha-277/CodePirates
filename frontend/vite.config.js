import fs from 'node:fs';
import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const DEFAULT_PROD_API_BASE = 'https://codepirates.onrender.com';

function injectMockSiteApiBase() {
  return {
    name: 'inject-mock-site-api-base',
    apply: 'build',
    closeBundle() {
      const apiBase = (
        process.env.VITE_API_BASE_URL || DEFAULT_PROD_API_BASE
      ).trim().replace(/\/+$/, '');
      if (!apiBase) return;
      const sitesDir = path.resolve(__dirname, 'dist', 'sites');
      if (!fs.existsSync(sitesDir)) return;
      const snippet = `<script>window.__VETO_API_BASE__=${JSON.stringify(apiBase)};</script>`;
      for (const site of ['streamly', 'cookienest', 'flyclaim']) {
        const htmlPath = path.join(sitesDir, site, 'index.html');
        if (!fs.existsSync(htmlPath)) continue;
        const html = fs.readFileSync(htmlPath, 'utf8');
        if (!html.includes('window.__VETO_API_BASE__') && html.includes('</head>')) {
          fs.writeFileSync(htmlPath, html.replace('</head>', `  ${snippet}\n</head>`), 'utf8');
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), injectMockSiteApiBase()],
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
