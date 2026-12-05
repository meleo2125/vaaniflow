import { SpeechDetector, decodePcm16, nextFloor, noiseLevels } from './audio'

export type VoiceStatus = 'connecting' | 'hearing' | 'thinking' | 'speaking' | 'muted' | 'waiting'

export type VoiceOptions = {
  /** Hold a button to talk: the microphone sends silence otherwise (noisy rooms). */
  pushToTalk: boolean
  /** What the microphone is doing now. The screen turns it into words in the rep's language. */
  onStatus: (status: VoiceStatus) => void
}

type ServerEvent = { type: string; value?: string }

// D-54: playback goes quiet the moment the rep starts talking over it. The server confirms with
// audio.flush; if it does not within this time, the reply was not interrupted and playback resumes.
const RESUME_AFTER_MS = 700
const NOISE_EVERY_MS = 500

/**
 * Microphone in, agent voice out, for one /ws/rep voice session. The page owns the WebSocket and
 * passes it to attach(); every server event and binary frame is handed back to this class.
 */
export class VoiceClient {
  private readonly playback: AudioContext
  private readonly mic: AudioContext
  private readonly stream: MediaStream
  private readonly volume: GainNode
  private readonly options: VoiceOptions
  private readonly detector = new SpeechDetector()
  private readonly sources = new Set<AudioBufferSourceNode>()
  private socket: WebSocket | undefined
  private ready = false
  private pressed = false
  private serverState = ''
  private playAt = 0
  private peak = 0
  private lastVoiced = 0
  private noiseAt = 0
  private replyFrom = 0
  private audibleFor = 0
  private resumeTimer: number | undefined
  private silence: ArrayBuffer | undefined
  private closed = false

  private constructor(options: VoiceOptions, playback: AudioContext, mic: AudioContext, stream: MediaStream) {
    this.options = options
    this.playback = playback
    this.mic = mic
    this.stream = stream
    this.volume = playback.createGain()
    this.volume.connect(playback.destination)
  }

  /** Ask for the microphone and build the audio graph. Call from a click so browsers allow audio. */
  static async open(options: VoiceOptions): Promise<VoiceClient> {
    const playback = new AudioContext()
    await playback.resume()
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    })
    const mic = new AudioContext({ sampleRate: 16000 })
    const client = new VoiceClient(options, playback, mic, stream)
    try {
      await mic.audioWorklet.addModule('/voice-capture.js')
      const worklet = new AudioWorkletNode(mic, 'voice-capture')
      worklet.port.onmessage = (frame: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) =>
        client.capture(frame.data.pcm, frame.data.rms)
      mic.createMediaStreamSource(stream).connect(worklet)
      const mute = mic.createGain()
      mute.gain.value = 0
      worklet.connect(mute).connect(mic.destination)
      await mic.resume()
    } catch (error) {
      await client.stop()
      throw error
    }
    return client
  }

  attach(socket: WebSocket): void {
    socket.binaryType = 'arraybuffer'
    this.socket = socket
  }

  /** Every parsed JSON event from the server. */
  handleEvent(event: ServerEvent): void {
    if (event.type === 'session.ready') {
      this.ready = true
    } else if (event.type === 'state' && event.value) {
      this.serverState = event.value
    } else if (event.type === 'audio.flush') {
      this.flush()
    } else {
      return
    }
    this.showStatus()
  }

  /** Agent speech: PCM16, 24 kHz, mono. */
  handleAudio(buffer: ArrayBuffer): void {
    const samples = decodePcm16(buffer)
    if (!samples || this.closed || (this.options.pushToTalk && this.pressed)) return
    if (this.replyFrom) {
      this.audibleFor = this.replyFrom
      this.replyFrom = 0
    }
    const audio = this.playback.createBuffer(1, samples.length, 24000)
    audio.copyToChannel(new Float32Array(samples), 0)
    const source = this.playback.createBufferSource()
    source.buffer = audio
    source.connect(this.volume)
    const start = Math.max(this.playAt, this.playback.currentTime + 0.02)
    source.start(start)
    if (this.audibleFor) {
      // Both clocks are this browser's, so the server needs no clock correction.
      const latency = this.playback.outputLatency ?? this.playback.baseLatency
      this.send({
        type: 'audio.started',
        client_ts: Date.now() + Math.round((start - this.playback.currentTime) * 1000),
        last_voiced_ts: this.audibleFor,
        ...(Number.isFinite(latency) ? { output_latency_ms: Math.round(latency * 1000) } : {}),
      })
      this.audibleFor = 0
    }
    this.playAt = start + audio.duration
    this.sources.add(source)
    source.onended = () => this.sources.delete(source)
  }

  /** Hold-to-talk button down or up. */
  setPressed(pressed: boolean): void {
    if (!this.ready || !this.options.pushToTalk || this.pressed === pressed) return
    this.pressed = pressed
    if (pressed) {
      this.flush()
      this.peak = 0
      this.lastVoiced = 0
      this.replyFrom = 0
    } else {
      this.endSpeech(Date.now())
    }
    this.showStatus()
  }

  async stop(): Promise<void> {
    if (this.closed) return
    this.closed = true
    this.ready = false
    window.clearTimeout(this.resumeTimer)
    this.stream.getTracks().forEach((track) => track.stop())
    this.flush()
    await Promise.allSettled([this.mic.close(), this.playback.close()])
  }

  private send(event: object): void {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(event))
  }

  private flush(): void {
    for (const source of this.sources) source.stop()
    this.sources.clear()
    this.playAt = 0
    this.audibleFor = 0
    window.clearTimeout(this.resumeTimer)
    this.volume.gain.value = 1
  }

  private muteForBargeIn(): void {
    this.volume.gain.value = 0
    window.clearTimeout(this.resumeTimer)
    this.resumeTimer = window.setTimeout(() => {
      this.volume.gain.value = 1
    }, RESUME_AFTER_MS)
  }

  private showStatus(): void {
    const talking = this.pressed || this.detector.speaking
    const byServer: Record<string, VoiceStatus> = { thinking: 'thinking', speaking: 'speaking' }
    this.options.onStatus(
      !this.ready ? 'connecting'
        : talking ? 'hearing'
        : byServer[this.serverState]
          ?? (this.options.pushToTalk ? 'muted' : 'waiting'),
    )
  }

  private sendNoise(now: number): void {
    this.noiseAt = now
    this.send({ type: 'noise', ...noiseLevels(this.detector.floor, this.peak) })
  }

  private endSpeech(now: number): void {
    if (this.peak) {
      this.replyFrom = this.lastVoiced || now
      this.sendNoise(now)
      this.send({ type: 'speech_end', client_ts: now })
      this.serverState = 'thinking'
    }
    this.showStatus()
  }

  private capture(pcm: ArrayBuffer, rms: number): void {
    if (!this.ready || this.socket?.readyState !== WebSocket.OPEN) return
    const now = Date.now()
    if (this.options.pushToTalk) {
      if (!this.pressed) {
        if (this.sources.size === 0) this.detector.floor = nextFloor(this.detector.floor, rms)
        this.socket.send((this.silence ??= new ArrayBuffer(pcm.byteLength)))
        return
      }
      if (rms > this.detector.floor) {
        this.lastVoiced = now
        const first = this.peak === 0
        this.peak = Math.max(this.peak, rms)
        if (first || now - this.noiseAt >= NOISE_EVERY_MS) this.sendNoise(now)
      }
    } else {
      const playing = this.sources.size > 0
      const change = this.detector.feed(rms, now, !playing)
      this.peak = this.detector.peak
      this.lastVoiced = this.detector.lastVoiced
      if (change === 'start') {
        if (playing) this.muteForBargeIn()
        this.showStatus()
      } else if (change === 'end') {
        this.endSpeech(now)
      }
      if (this.detector.speaking && (!this.noiseAt || now - this.noiseAt >= NOISE_EVERY_MS)) this.sendNoise(now)
    }
    this.socket.send(pcm)
  }
}
