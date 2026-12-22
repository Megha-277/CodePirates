import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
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
