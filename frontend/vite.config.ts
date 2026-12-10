import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In dev, the Studio API (backend/server.py) runs on :7860 and Vite proxies /api to it.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': 'http://localhost:7860' },
  },
})
