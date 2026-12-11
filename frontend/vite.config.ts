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
    coverage: {
      provider: 'v8',
      reporter: ['text'],
      // Only source files: a bare `src/**` also matched the vendored icons' LICENSE
      // and other non-code files, which the v8 provider cannot parse.
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/test/**', 'src/**/*.d.ts'],
      // Conservative bootstrap floor, matching the backend policy in pyproject.toml:
      // below the current total, raised to the first CI-reported total minus two
      // points, never lowered. `npm test` in CI runs without coverage; the workflow
      // runs `npm run test:coverage`, which applies these thresholds.
      thresholds: { lines: 60, statements: 60, functions: 60, branches: 60 },
    },
  },
})
