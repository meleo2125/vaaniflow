import type { Stage } from '../journey'

const MARK: Record<Stage['state'], string> = { done: '✓', waiting: '…', skipped: '–', stopped: '✕', pending: '' }
const SPOKEN: Record<Stage['state'], string> = {
  done: 'done', waiting: 'waiting', skipped: 'not needed', stopped: 'stopped', pending: 'not yet',
}

/** Heard, Checked, Owner, Booked, Told: one order's way from the rep's voice to the record. */
export default function JourneyStrip({ stages, title = 'Order progress', compact = false }: { stages: Stage[]; title?: string; compact?: boolean }) {
  const now = stages.find((stage) => stage.state === 'waiting' || stage.state === 'stopped')
    ?? [...stages].reverse().find((stage) => stage.state === 'done')
  return (
    <>
    <ol className="journey" data-compact={compact} aria-label={title}>
      {stages.map((stage) => (
        <li key={stage.key} data-state={stage.state}>
          <span className="journey-mark" aria-hidden="true">{MARK[stage.state]}</span>
          <span className="journey-label">{stage.label}</span>
          <span className="journey-note">{stage.note}<span className="sr-only"> ({SPOKEN[stage.state]})</span></span>
        </li>
      ))}
    </ol>
    {compact && now && <p className="journey-now" data-state={now.state}>{now.label}: {now.note}</p>}
    </>
  )
}
