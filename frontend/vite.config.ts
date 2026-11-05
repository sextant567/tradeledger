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
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1000, // 本机的网站，图表库一个包大一点没关系
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules\/(echarts|zrender)\//.test(id)) return 'echarts'
          if (/node_modules\/@mantine\//.test(id)) return 'mantine'
          if (/node_modules\/(@tiptap|prosemirror-[^/]+)\//.test(id)) return 'tiptap'
          if (/node_modules\/(lightweight-charts|fancy-canvas)\//.test(id)) return 'kline'
        },
      },
    },
  },
})
