import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Dev server proxies the API + websockets to the FastAPI backend (stackhull web).
export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist', emptyOutDir: true },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8800',
      '/ws': { target: 'ws://127.0.0.1:8800', ws: true },
    },
  },
  test: {
    // unit tests live in src/ — keep vitest out of e2e/ (those are Playwright *.spec.ts)
    include: ['src/**/*.{test,spec}.{ts,tsx}'],
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.ts',
    css: false,
    testTimeout: 15_000,
    coverage: { provider: 'v8', reporter: ['text'], include: ['src/**'] },
  },
})
