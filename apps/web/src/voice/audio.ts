/** Server audio (PCM16, little-endian) as Web Audio samples, or null when it is not valid. */
export function decodePcm16(buffer: ArrayBuffer): Float32Array | null {
  if (buffer.byteLength === 0 || buffer.byteLength % 2 !== 0) return null
  const input = new DataView(buffer)
  const output = new Float32Array(buffer.byteLength / 2)
  for (let i = 0; i < output.length; i++) output[i] = input.getInt16(i * 2, true) / 32768
  return output
}

/** The noise floor drops at once to a quieter room and creeps up slowly. */
export function nextFloor(floor: number, rms: number): number {
  return Math.max(0.0001, rms < floor ? rms : floor + (rms - floor) * 0.003)
}

export function noiseLevels(floor: number, peak: number): { level_db: number; snr_db: number } {
  return {
    level_db: 20 * Math.log10(floor),
    snr_db: 20 * Math.log10(Math.max(peak, floor) / floor),
  }
}

const HANGOVER_MS = 700

/**
 * Client voice activity from microphone energy, as measured in the SP1 spike (D-22): two voiced
 * frames start a turn, 700 ms without voice end it. The caller sends every frame to the server
 * regardless; this only decides when to say "speech_end" and to mute local playback.
 */
export class SpeechDetector {
  floor = 0.005
  peak = 0
  speaking = false
  lastVoiced = 0
  private voicedFrames = 0

  /** `idle`: nothing is playing and nobody is mid-sentence, so the frame is room noise. */
  feed(rms: number, now: number, idle: boolean): 'start' | 'end' | null {
    if (!this.speaking && idle) this.floor = nextFloor(this.floor, rms)
    const voiced = rms > Math.max(0.01, this.floor * 2.5)
    this.voicedFrames = voiced ? this.voicedFrames + 1 : 0
    if (voiced && (this.speaking || this.voicedFrames >= 2)) {
      const started = !this.speaking
      if (started) {
        this.speaking = true
        this.peak = 0
      }
      this.lastVoiced = now
      this.peak = Math.max(this.peak, rms)
      return started ? 'start' : null
    }
    if (this.speaking && now - this.lastVoiced >= HANGOVER_MS) {
      this.speaking = false
      this.voicedFrames = 0
      return 'end'
    }
    return null
  }
}
