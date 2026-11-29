const element = (id) => document.getElementById(id)
const rep = 'R-01'
const pack = 'distributor_orders'
const reask = 'Awaaz clear nahi aayi, dobara bolna?'
let active

function log(text) {
  const item = document.createElement('li')
  item.textContent = text
  element('events').append(item)
}

function send(session, event) {
  if (session.socket?.readyState === WebSocket.OPEN) {
    session.socket.send(JSON.stringify(event))
  }
}

function flush(session) {
  for (const source of session.sources) source.stop()
  session.sources.clear()
  session.playAt = 0
  window.speechSynthesis?.cancel()
}

function play(session, pcm) {
  if (!pcm.byteLength || pcm.byteLength % 2) return
  if (!session.hasAudio) {
    session.hasAudio = true
    if (session.lastVoiced) {
      log(`Last voiced chunk to first received audio: ${Date.now() - session.lastVoiced} ms`)
    }
  }
  const input = new DataView(pcm)
  const buffer = session.playback.createBuffer(1, pcm.byteLength / 2, 24000)
  const output = buffer.getChannelData(0)
  for (let i = 0; i < output.length; i++) output[i] = input.getInt16(i * 2, true) / 32768
  const source = session.playback.createBufferSource()
  source.buffer = buffer
  source.connect(session.playback.destination)
  const start = Math.max(session.playAt, session.playback.currentTime + .02)
  source.start(start)
  session.playAt = start + buffer.duration
  session.sources.add(source)
  source.onended = () => session.sources.delete(source)
}

function capture(session, { pcm, rms }) {
  if (!session.ready) return
  const now = Date.now()
  // Reuse the SP1 adaptive noise floor and silence wait. All PCM frames reach Gemini.
  session.floor = Math.max(.0001, rms < session.floor
    ? rms : session.floor + (rms - session.floor) * .003)
  if (rms > Math.max(.01, session.floor * 2.5)) {
    if (!session.speaking) {
      session.hasAudio = false
      session.speaking = true
      session.peak = 0
      session.onset = session.sources.size ? now : undefined
    }
    session.lastVoiced = now
    session.peak = Math.max(session.peak, rms)
  } else if (session.speaking && now - session.lastVoiced >= 700) {
    session.speaking = false
    send(session, { type: 'speech_end', client_ts: now })
  }
  if (now - session.noiseAt >= 500) {
    session.noiseAt = now
    send(session, {
      type: 'noise',
      level_db: 20 * Math.log10(session.floor),
      snr_db: 20 * Math.log10(Math.max(session.peak, session.floor) / session.floor),
    })
  }
  session.socket.send(pcm)
}

async function stop(session) {
  if (active !== session) return
  active = undefined
  session.ready = false
  send(session, { type: 'stop' })
  session.socket?.close()
  session.stream?.getTracks().forEach((track) => track.stop())
  flush(session)
  await Promise.allSettled([session.mic?.close(), session.playback?.close()])
  element('start').disabled = false
  element('stop').disabled = true
  element('status').textContent = 'Disconnected'
}

function receive(session, frame) {
  if (active !== session) return
  if (typeof frame.data !== 'string') {
    play(session, frame.data)
    return
  }
  const event = JSON.parse(frame.data)
  switch (event.type) {
    case 'session.ready':
      session.ready = true
      element('status').textContent = 'Listening'
      break
    case 'state':
      element('status').textContent = event.value
      break
    case 'audio.flush':
      flush(session)
      log(session.onset
        ? `Playback flushed ${Date.now() - session.onset} ms after microphone onset`
        : 'Playback flushed')
      session.onset = undefined
      break
    case 'transcript.user':
    case 'transcript.agent':
      if (event.final) log(`${event.type.endsWith('user') ? 'You' : 'VaaniFlow'}: ${event.text}`)
      if (event.type === 'transcript.agent' && event.final && event.text === reask) {
        const voice = window.speechSynthesis?.getVoices()
          .find((candidate) => candidate.localService && candidate.lang.startsWith('hi'))
        if (voice) {
          const utterance = new SpeechSynthesisUtterance('आवाज़ क्लियर नहीं आई, दोबारा बोलना?')
          utterance.voice = voice
          window.speechSynthesis.speak(utterance)
        }
      }
      break
    case 'order.update':
      log(`Order ${event.order_id} · ${event.status}`)
      break
    case 'latency':
      log(`Speech end to gateway audio: ${event.first_audio_ms} ms · tools: ${event.tool_ms_total} ms`)
      break
    case 'error':
      log(event.message)
      break
  }
}

element('connect').addEventListener('submit', async (event) => {
  event.preventDefault()
  if (active) return
  const session = { sources: new Set(), playAt: 0, floor: .005, peak: 0, noiseAt: 0 }
  active = session
  element('start').disabled = true
  element('status').textContent = 'Connecting'
  element('events').replaceChildren()
  const input = element('token')
  const token = input.value.trim()
  input.value = ''
  try {
    session.playback = new AudioContext()
    await session.playback.resume()
    session.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    })
    session.mic = new AudioContext({ sampleRate: 16000 })
    await session.mic.audioWorklet.addModule('/voice-capture.js')
    const worklet = new AudioWorkletNode(session.mic, 'voice-capture')
    worklet.port.onmessage = (frame) => capture(session, frame.data)
    session.mic.createMediaStreamSource(session.stream).connect(worklet)
    const silent = session.mic.createGain()
    silent.gain.value = 0
    worklet.connect(silent).connect(session.mic.destination)
    await session.mic.resume()
    const url = new URL('/ws/rep', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    url.search = new URLSearchParams({ session_id: crypto.randomUUID(), rep_id: rep, pack })
    session.socket = new WebSocket(url, ['vaaniflow', `vaaniflow.${token}`])
    session.socket.binaryType = 'arraybuffer'
    session.socket.onopen = () => send(session, {
      type: 'start', pack, rep_id: rep, device: 'voice-preview',
    })
    session.socket.onmessage = (frame) => receive(session, frame)
    session.socket.onerror = () => log('Couldn’t connect. Check the demo token and local API.')
    session.socket.onclose = () => void stop(session)
    element('stop').disabled = false
  } catch {
    log('Couldn’t start the microphone or connect. Check browser microphone permission and the local API.')
    await stop(session)
  }
})

element('stop').addEventListener('click', () => {
  if (active) void stop(active)
})
