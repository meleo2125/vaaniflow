import { getApp, getApps, initializeApp } from 'firebase/app'
import { connectFirestoreEmulator, getFirestore } from 'firebase/firestore'

export function getDemoFirestore() {
  if (getApps().length > 0) return getFirestore(getApp())

  const projectId = import.meta.env.VITE_FIREBASE_PROJECT_ID || 'demo-no-project'
  const address = import.meta.env.VITE_FIRESTORE_EMULATOR_HOST || '127.0.0.1:8081'
  const emulator = new URL(`http://${address}`)
  const app = initializeApp({ projectId })
  const firestore = getFirestore(app)
  connectFirestoreEmulator(firestore, emulator.hostname, Number(emulator.port || 8081))
  return firestore
}
