import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type ProxyOptions } from 'vite'

const api = { target: 'http://127.0.0.1:8080', ws: true }
const loopback = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
const repoRoot = fileURLToPath(new URL('../../', import.meta.url))

export default defineConfig(({ command, mode, isPreview }) => {
  const proxy: Record<string, ProxyOptions> = { '/ws': api, '/api': { target: api.target } }
  if (command === 'serve' && !isPreview) {
    const token = process.env.DEMO_TOKEN ?? loadEnv(mode, repoRoot, 'DEMO_TOKEN').DEMO_TOKEN
    if (token) {
      proxy['^/__voice-preview/ws(?:\\?|$)'] = {
        ...api,
        rewrite: (url) => url.replace('/__voice-preview/ws', '/ws/rep'),
        headers: { 'x-demo-token': token },
        bypass(req) {
          const { host, origin, upgrade } = req.headers
          const { localAddress, localPort, remoteAddress } = req.socket
          const localHost = ['localhost', '127.0.0.1', '[::1]']
            .some((name) => host === `${name}:${localPort}`)
          if (
            upgrade?.toLowerCase() !== 'websocket'
            || !loopback.has(localAddress ?? '')
            || !loopback.has(remoteAddress ?? '')
            || !localHost
            || origin !== `http://${host}`
            || req.headers.forwarded
            || req.headers['x-forwarded-for']
          ) return false
        },
      }
    }
  }

  return { plugins: [react()], server: { proxy } }
})
