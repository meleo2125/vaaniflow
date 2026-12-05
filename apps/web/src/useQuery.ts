import { onSnapshot } from 'firebase/firestore'
import type { Firestore, Query } from 'firebase/firestore'
import { useEffect, useRef, useState } from 'react'
import { getDemoFirestore } from './firestore'

export type Live<T> =
  | { status: 'loading' | 'error' }
  | { status: 'ready'; rows: T[]; fromCache: boolean; changes: ReadonlyMap<string, number> }

/**
 * Live rows of one Firestore query. `changes` counts how often each document changed after the
 * first snapshot, so a screen can flash a row whose number moved. `key` names the query: the
 * listener restarts when it changes.
 */
export function useQuery<T extends { id: string }>(
  key: string,
  build: (db: Firestore) => Query,
  parse: (id: string, data: Record<string, unknown>) => T | null,
): Live<T> {
  const [state, setState] = useState<{ key: string; live: Live<T> }>({ key, live: { status: 'loading' } })
  const latest = useRef({ build, parse })
  useEffect(() => {
    latest.current = { build, parse }
  })

  useEffect(() => {
    let stop: (() => void) | undefined
    let closed = false
    let seeded = false
    const changes = new Map<string, number>()
    getDemoFirestore().then((db) => {
      if (closed) return
      stop = onSnapshot(
        latest.current.build(db),
        { includeMetadataChanges: true },
        (snapshot) => {
          const show = (live: Live<T>) => setState({ key, live })
          if (snapshot.empty && snapshot.metadata.fromCache) return
          if (seeded) {
            for (const change of snapshot.docChanges()) {
              if (change.type !== 'removed') changes.set(change.doc.id, (changes.get(change.doc.id) ?? 0) + 1)
            }
          }
          seeded = true
          const rows = snapshot.docs
            .map((doc) => latest.current.parse(doc.id, doc.data()))
            .filter((row) => row !== null)
          show({ status: 'ready', rows, fromCache: snapshot.metadata.fromCache, changes: new Map(changes) })
        },
        () => setState({ key, live: { status: 'error' } }),
      )
    }, () => setState({ key, live: { status: 'error' } }))
    return () => {
      closed = true
      stop?.()
    }
  }, [key])

  return state.key === key ? state.live : { status: 'loading' }
}
