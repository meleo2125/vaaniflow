export type ConnectTarget = { path: string; protocols: string[] }

/**
 * Where the rep screen opens its WebSocket. A rep never types a token.
 * By default the dev server's proxy adds DEMO_TOKEN on the server side, so the browser never holds it.
 * Setting VITE_DEMO_TOKEN when the page is built or served is an explicit opt-in for a device the
 * proxy cannot reach (a phone behind a tunnel): that value is then readable in the page's JavaScript.
 */
export function connectTarget(buildToken: string | undefined): ConnectTarget {
  const token = buildToken?.trim()
  return token
    ? { path: '/ws/rep', protocols: ['vaaniflow', `vaaniflow.${token}`] }
    : { path: '/__voice-preview/ws', protocols: [] }
}
