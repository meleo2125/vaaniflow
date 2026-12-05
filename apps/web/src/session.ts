export type ConnectTarget = { path: string; protocols: string[] }

/**
 * Where the rep screen opens its WebSocket. A rep never types a token.
 * By default the dev server's proxy adds DEMO_TOKEN on the server side, so the browser never holds it.
 * Setting VITE_DEMO_TOKEN when the page is built or served is an explicit opt-in for a device the
 * proxy cannot reach (a phone behind a tunnel): that value is then readable in the page's JavaScript.
 * A deployed API can publish a separate public session token in /api/web-config (D-95).
 */
export function connectTarget(
  buildToken: string | undefined,
  pageToken?: string,
): ConnectTarget {
  // A token set at build time wins; then the public session token the API publishes (it opens
  // limited rep sessions only, D-95); else the dev server's proxy.
  const token = buildToken?.trim() || pageToken?.trim()
  return token
    ? { path: '/ws/rep', protocols: ['vaaniflow', `vaaniflow.${token}`] }
    : { path: '/__voice-preview/ws', protocols: [] }
}
