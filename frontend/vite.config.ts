import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Build output (frontend/dist) is served by FastAPI's SPA fallback.
// Dev server proxies API + media to the backend on :8765.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true },
      '/media': { target: 'http://127.0.0.1:8765', changeOrigin: true },
      '/events': { target: 'http://127.0.0.1:8765', changeOrigin: true },
    },
  },
})
