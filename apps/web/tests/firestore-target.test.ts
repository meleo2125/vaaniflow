import assert from 'node:assert/strict'
import { test } from 'node:test'
import { chooseTarget } from '../src/firestore-target.ts'

const local = { projectId: undefined, emulatorHost: undefined }

test('the API names the emulator it uses, so the browser reads the same one', () => {
  assert.deepEqual(
    chooseTarget({ projectId: 'demo-no-project', emulatorHost: '127.0.0.1:8081' }, local),
    { kind: 'emulator', projectId: 'demo-no-project', host: '127.0.0.1:8081' },
  )
})

test('with no emulator in the config the browser reads Cloud Firestore', () => {
  assert.deepEqual(
    chooseTarget({ projectId: 'gen-lang-demo', apiKey: 'public-key' }, local),
    { kind: 'cloud', projectId: 'gen-lang-demo', apiKey: 'public-key' },
  )
  assert.deepEqual(chooseTarget({ projectId: 'gen-lang-demo' }, local), {
    kind: 'cloud', projectId: 'gen-lang-demo', apiKey: undefined,
  })
})

test('without a usable config the old local defaults apply', () => {
  const defaults = { kind: 'emulator', projectId: 'demo-no-project', host: '127.0.0.1:8081' }
  assert.deepEqual(chooseTarget(null, local), defaults)
  assert.deepEqual(chooseTarget({ projectId: 42 }, local), defaults)
  assert.deepEqual(chooseTarget('nope', local), defaults)
})

test('build-time variables only matter for local development', () => {
  assert.deepEqual(chooseTarget(null, { projectId: 'p', emulatorHost: 'localhost:9000' }), {
    kind: 'emulator', projectId: 'p', host: 'localhost:9000',
  })
})
