import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// The Python server (uv run grove) serves the API on port 8000; in development Vite forwards
// /api there so the browser sees one origin, just like in production.
const API_SERVER = 'http://127.0.0.1:8000';

export default defineConfig({
  base: '/',
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: API_SERVER, changeOrigin: false },
    },
  },
  build: {
    outDir: 'dist',
    // Never inline files (fonts!) as data: URLs: the server's Content-Security-Policy only
    // allows fonts and images from our own origin, so inlined ones would be blocked.
    assetsInlineLimit: 0,
    emptyOutDir: true,
    rolldownOptions: {
      output: {
        // Libraries change less often than our code, so they get their own cached file.
        codeSplitting: {
          groups: [
            {
              name: 'markdown',
              test: /node_modules[\\/](react-markdown|remark|micromark|mdast|hast|unified|unist|vfile)/,
            },
            { name: 'vendor', test: /node_modules/ },
          ],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    restoreMocks: true,
  },
});
