// The AudioContext resamples the input to 16 kHz before it reaches this worklet.
class VoiceCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.samples = new Int16Array(320)
    this.offset = 0
    this.energy = 0
  }

  process(inputs) {
    for (const sample of inputs[0]?.[0] ?? []) {
      const clipped = Math.max(-1, Math.min(1, sample))
      this.samples[this.offset++] = clipped * 32767
      this.energy += clipped * clipped
      if (this.offset === this.samples.length) {
        const pcm = this.samples.buffer
        this.port.postMessage({ pcm, rms: Math.sqrt(this.energy / this.offset) }, [pcm])
        this.samples = new Int16Array(320)
        this.offset = 0
        this.energy = 0
      }
    }
    return true
  }
}

registerProcessor('voice-capture', VoiceCapture)
