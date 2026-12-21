import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const target = process.env.KIVORA_API || 'http://127.0.0.1:8000'
const server = {
  port: 5173,
  strictPort: true,
  cors: false,
  proxy: { '^/(auth|workspaces)(/|$|\\?)': { target } },
}

export default defineConfig({
  plugins: [react()],
  server,
  preview: server,
})
