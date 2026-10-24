import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发时页面在 5173，接口转给 8100；server.py 只认本站的 Host 和 Origin，这里替换掉
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8100',
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('proxyReq', (req) => {
            if (req.getHeader('origin')) req.setHeader('origin', 'http://127.0.0.1:8100')
          })
        },
      },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
})
