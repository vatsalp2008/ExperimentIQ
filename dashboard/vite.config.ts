import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The FastAPI backend runs on :8000 (CORS allows this dev origin).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5173 },
})
