import fs from 'node:fs'
import path from 'node:path'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

function seoEnvPlugin(mode) {
  const env = loadEnv(mode, process.cwd(), '')
  const siteUrl = (env.VITE_SITE_URL || 'http://localhost:5173').trim().replace(/\/+$/, '')
  const baiduCode = (env.VITE_BAIDU_VERIFICATION || 'codeva-REPLACE_ME').trim()
  let outDir = 'dist'

  return {
    name: 'seo-env-inject',
    configResolved(config) {
      outDir = config.build.outDir
    },
    transformIndexHtml(html) {
      return html
        .replaceAll('http://localhost:5173', siteUrl)
        .replaceAll('codeva-REPLACE_ME', baiduCode)
    },
    closeBundle() {
      for (const name of ['robots.txt', 'sitemap.xml']) {
        const target = path.resolve(process.cwd(), outDir, name)
        if (!fs.existsSync(target)) continue
        const content = fs.readFileSync(target, 'utf8')
        fs.writeFileSync(target, content.replaceAll('http://localhost:5173', siteUrl), 'utf8')
      }
    },
  }
}

export default defineConfig(({ mode }) => ({
  plugins: [vue(), seoEnvPlugin(mode)],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
}))
