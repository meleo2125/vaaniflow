import { initializeApp } from 'firebase/app'
import { connectFirestoreEmulator, getFirestore } from 'firebase/firestore'
import type { Firestore } from 'firebase/firestore'
import { chooseTarget } from './firestore-target'

let database: Promise<Firestore> | undefined

async function webConfig(): Promise<unknown> {
  try {
    const response = await fetch('/api/web-config', { signal: AbortSignal.timeout(4000) })
    return response.ok ? await response.json() : null
  } catch {
    return null
  }
}

/** One Firestore for the page: the emulator or Cloud Firestore, whichever the API itself uses. */
export function getDemoFirestore(): Promise<Firestore> {
  database ??= webConfig().then((config) => {
    const target = chooseTarget(config, {
      projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
      emulatorHost: import.meta.env.VITE_FIRESTORE_EMULATOR_HOST,
    })
    const app = initializeApp({
      projectId: target.projectId,
      ...(target.kind === 'cloud' && target.apiKey ? { apiKey: target.apiKey } : {}),
    })
    const firestore = getFirestore(app)
    if (target.kind === 'emulator') {
      const emulator = new URL(`http://${target.host}`)
      connectFirestoreEmulator(firestore, emulator.hostname, Number(emulator.port || 8081))
    }
    return firestore
  })
  return database
}
