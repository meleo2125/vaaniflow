const element = (id) => document.getElementById(id)
const rep = 'R-01'
const pack = 'distributor_orders'
const localQuestions = new Map([
  ['Awaaz clear nahi aayi, dobara bolna?', 'आवाज़ क्लियर नहीं आई, दोबारा बोलना?'],
  ['Kaunsa product chahiye? Sirf product ka naam boliye.', 'कौन सा प्रोडक्ट चाहिए? सिर्फ प्रोडक्ट का नाम बोलिए।'],
  ['Kaunsa product chahiye? Product ka naam aur pack size boliye.', 'कौन सा प्रोडक्ट चाहिए? प्रोडक्ट का नाम और पैक साइज़ बोलिए।'],
  ['Kitne bag ya case chahiye? Quantity aur unit dobara boliye.', 'कितने बैग या केस चाहिए? संख्या और यूनिट दोबारा बोलिए।'],
])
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
  session.audibleFor = 0
  window.speechSynthesis?.cancel()
}

function play(session, pcm) {
  if (!pcm.byteLength || pcm.byteLength % 2) return
  if (session.pushToTalk && session.pressed) return
  if (session.replyFrom) {
    log(`Last voiced chunk to first received audio: ${Date.now() - session.replyFrom} ms`)
    session.audibleFor = session.replyFrom
    session.replyFrom = 0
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
  if (session.audibleFor) {
    // Both timestamps use this browser's clock, so the server needs no clock correction.
    const latency = session.playback.outputLatency ?? session.playback.baseLatency
    send(session, {
      type: 'audio.started',
      client_ts: Date.now() + Math.round((start - session.playback.currentTime) * 1000),
      last_voiced_ts: session.audibleFor,
      ...(Number.isFinite(latency) ? { output_latency_ms: Math.round(latency * 1000) } : {}),
    })
    session.audibleFor = 0
  }
  session.playAt = start + buffer.duration
  session.sources.add(source)
  source.onended = () => session.sources.delete(source)
}

function showStatus(session) {
  const messages = { thinking: 'Processing your turn', speaking: 'VaaniFlow is speaking' }
  const label = session.pressed || session.speaking
    ? 'Hearing you'
    : messages[session.serverState] ??
      (session.pushToTalk ? 'Microphone muted · hold to talk' : 'Microphone on · waiting for speech')
  if (element('status').textContent !== label) element('status').textContent = label
}

function sendNoise(session, now) {
  session.noiseAt = now
  send(session, {
    type: 'noise',
    level_db: 20 * Math.log10(session.floor),
    snr_db: 20 * Math.log10(Math.max(session.peak, session.floor) / session.floor),
  })
}

function endSpeech(session, now) {
  session.speaking = false
  session.voicedFrames = 0
  if (session.peak) {
    session.replyFrom = session.lastVoiced || now
    sendNoise(session, now)
    send(session, { type: 'speech_end', client_ts: now })
    session.serverState = 'thinking'
  }
  showStatus(session)
}

function setPressed(session, pressed) {
  if (!session.ready || !session.pushToTalk || session.pressed === pressed) return
  session.pressed = pressed
  element('talk').setAttribute('aria-pressed', String(pressed))
  if (pressed) {
    session.onset = session.sources.size ? Date.now() : undefined
    flush(session)
    session.peak = 0
    session.lastVoiced = 0
    session.replyFrom = 0
  } else {
    endSpeech(session, Date.now())
  }
  showStatus(session)
}

function capture(session, { pcm, rms }) {
  if (!session.ready || session.socket.readyState !== WebSocket.OPEN) return
  const now = Date.now()
  if (!session.speaking && !session.pressed && !session.sources.size) {
    session.floor = Math.max(.0001, rms < session.floor
      ? rms : session.floor + (rms - session.floor) * .003)
  }
  if (session.pushToTalk && !session.pressed) {
    session.socket.send(session.silence ??= new ArrayBuffer(pcm.byteLength))
    return
  }
  // The hands-free path preserves every microphone frame.
  const voiced = rms > Math.max(.01, session.floor * 2.5)
  if (session.pushToTalk) {
    if (rms > session.floor) {
      session.lastVoiced = now
      const first = !session.peak
      session.peak = Math.max(session.peak, rms)
      if (first || now - session.noiseAt >= 500) sendNoise(session, now)
    }
  } else {
    session.voicedFrames = voiced ? (session.voicedFrames ?? 0) + 1 : 0
    if (voiced && (session.speaking || session.voicedFrames >= 2)) {
      if (!session.speaking) {
        session.speaking = true
        session.peak = 0
        session.onset = session.sources.size ? now : undefined
        showStatus(session)
      }
      session.lastVoiced = now
      session.peak = Math.max(session.peak, rms)
      if (!session.noiseAt || now - session.noiseAt >= 500) sendNoise(session, now)
    } else if (session.speaking && now - session.lastVoiced >= 700) {
      endSpeech(session, now)
    }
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
  element('manual').disabled = false
  element('talk').hidden = true
  element('status').textContent = 'Disconnected'
  element('hearing').textContent = ''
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
      element('talk').hidden = !session.pushToTalk
      showStatus(session)
      break
    case 'state':
      session.serverState = event.value
      showStatus(session)
      if (event.value === 'listening') element('hearing').textContent = ''
      break
    case 'audio.flush':
      flush(session)
      log(session.onset
        ? `Playback flushed ${Date.now() - session.onset} ms after microphone onset`
        : 'Playback flushed')
      session.onset = undefined
      break
    case 'transcript.user':
      element('hearing').textContent = !event.final && (session.pressed || session.speaking)
        ? `Hearing: ${event.text}` : ''
      if (event.final) log(`You: ${event.text}`)
      break
    case 'transcript.agent':
      if (event.final) log(`VaaniFlow: ${event.text}`)
      const question = localQuestions.get(event.text)
      if (question && event.final && session.pushToTalk && !session.pressed) {
        const voice = window.speechSynthesis?.getVoices()
          .find((candidate) => candidate.localService && candidate.lang.startsWith('hi'))
        if (voice) {
          const utterance = new SpeechSynthesisUtterance(question)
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
  const session = {
    sources: new Set(), playAt: 0, floor: .005, peak: 0, noiseAt: 0,
    pressed: false, pushToTalk: element('manual').checked,
  }
  active = session
  element('start').disabled = true
  element('manual').disabled = true
  element('status').textContent = 'Connecting'
  element('events').replaceChildren()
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
    const url = new URL('/__voice-preview/ws', location.href)
    url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    url.search = new URLSearchParams({ session_id: crypto.randomUUID(), rep_id: rep, pack })
    session.socket = new WebSocket(url, 'vaaniflow')
    session.socket.binaryType = 'arraybuffer'
    session.socket.onopen = () => send(session, {
      type: 'start', pack, rep_id: rep, device: 'voice-preview',
    })
    session.socket.onmessage = (frame) => receive(session, frame)
    session.socket.onerror = () => log('Couldn’t connect. Run the local API and Vite with the same DEMO_TOKEN, then retry.')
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

const talk = element('talk')
talk.addEventListener('pointerdown', (event) => {
  if (event.button !== 0 || !active) return
  talk.setPointerCapture(event.pointerId)
  setPressed(active, true)
})
for (const name of ['pointerup', 'pointercancel', 'lostpointercapture', 'blur']) {
  talk.addEventListener(name, () => { if (active) setPressed(active, false) })
}
for (const name of ['keydown', 'keyup']) {
  talk.addEventListener(name, (event) => {
    if (!active || ![' ', 'Enter'].includes(event.key)) return
    event.preventDefault()
    if (!event.repeat) setPressed(active, name === 'keydown')
  })
}
window.addEventListener('blur', () => { if (active) setPressed(active, false) })
