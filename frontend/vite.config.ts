import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// `xfwd: true` добавляет X-Forwarded-For с адресом браузера: без него гейтвей видел
// бы только адрес самого dev-сервера, и в журнале/сессиях оседал бы 127.0.0.1.
//
// Dev-сервер проксирует запросы через gateway, который проверяет сессию и
// формирует доверенные заголовки X-User-* для внутренних сервисов.
const gatewayUrl = process.env.GATEWAY_URL || 'http://127.0.0.1:8080'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': { target: gatewayUrl, changeOrigin: true, xfwd: true },
    },
  },
})
