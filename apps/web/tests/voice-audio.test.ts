import assert from 'node:assert/strict'
import { test } from 'node:test'
import { SpeechDetector, decodePcm16, noiseLevels, nextFloor } from '../src/voice/audio.ts'

test('server audio is little-endian PCM16 scaled to -1..1', () => {
  const view = new DataView(new ArrayBuffer(6))
  view.setInt16(0, 0, true)
  view.setInt16(2, 16384, true)
  view.setInt16(4, -32768, true)
  const samples = decodePcm16(view.buffer)
  assert.deepEqual(Array.from(samples ?? []), [0, 0.5, -1])
})

test('empty or odd-length audio is dropped, not played', () => {
  assert.equal(decodePcm16(new ArrayBuffer(0)), null)
  assert.equal(decodePcm16(new ArrayBuffer(3)), null)
})

test('the noise floor drops at once and rises slowly', () => {
  assert.equal(nextFloor(0.01, 0.002), 0.002)
  const up = nextFloor(0.01, 0.1)
  assert.ok(up > 0.01 && up < 0.0125)
  assert.equal(nextFloor(0.01, 0), 0.0001)
})

test('noise levels are reported in dB against the floor', () => {
  const { level_db, snr_db } = noiseLevels(0.01, 0.1)
  assert.equal(Math.round(level_db), -40)
  assert.equal(Math.round(snr_db), 20)
  assert.equal(noiseLevels(0.01, 0.001).snr_db, 0)
})

const LOUD = 0.2
const QUIET = 0.001

test('speech starts only after two voiced frames, so a click is not a turn', () => {
  const vad = new SpeechDetector()
  assert.equal(vad.feed(LOUD, 0, true), null)
  assert.equal(vad.feed(QUIET, 20, true), null)
  assert.equal(vad.feed(LOUD, 40, true), null)
  assert.equal(vad.feed(LOUD, 60, true), 'start')
  assert.equal(vad.speaking, true)
})

test('speech ends after 700 ms without voice and reports the last voiced time', () => {
  const vad = new SpeechDetector()
  vad.feed(LOUD, 0, true)
  vad.feed(LOUD, 20, true)
  assert.equal(vad.feed(LOUD, 1000, false), null)
  assert.equal(vad.feed(QUIET, 1500, false), null)
  assert.equal(vad.feed(QUIET, 1699, false), null)
  assert.equal(vad.feed(QUIET, 1700, false), 'end')
  assert.equal(vad.lastVoiced, 1000)
  assert.equal(vad.speaking, false)
  assert.ok(vad.peak >= LOUD)
})

test('the floor follows quiet rooms only while nobody speaks or plays', () => {
  const vad = new SpeechDetector()
  vad.feed(0.002, 0, true)
  assert.equal(vad.floor, 0.002)
  vad.feed(0.0005, 20, false)
  assert.equal(vad.floor, 0.002)
})

test('room noise below the speech threshold is never a turn', () => {
  const vad = new SpeechDetector()
  for (let i = 0; i < 3000; i++) vad.feed(0.008, i * 20, true)
  assert.equal(vad.speaking, false)
})
