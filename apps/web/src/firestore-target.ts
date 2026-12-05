export type Target =
  | { kind: 'emulator'; projectId: string; host: string }
  | { kind: 'cloud'; projectId: string; apiKey: string | undefined }

type Defaults = { projectId: string | undefined; emulatorHost: string | undefined }

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

/** Decide which Firestore the browser reads, from the API's /api/web-config answer. */
export function chooseTarget(config: unknown, defaults: Defaults): Target {
  const record = config && typeof config === 'object' ? (config as Record<string, unknown>) : {}
  const projectId = text(record.projectId)
  if (projectId) {
    const host = text(record.emulatorHost)
    return host
      ? { kind: 'emulator', projectId, host }
      : { kind: 'cloud', projectId, apiKey: text(record.apiKey) }
  }
  return {
    kind: 'emulator',
    projectId: defaults.projectId || 'demo-no-project',
    host: defaults.emulatorHost || '127.0.0.1:8081',
  }
}
