import assert from 'node:assert/strict'
import { test } from 'node:test'
import { connectTarget } from '../src/session.ts'

test('without a build-time token the page uses the dev proxy, which adds the token on the server', () => {
  assert.deepEqual(connectTarget(undefined), { path: '/__voice-preview/ws', protocols: [] })
  assert.deepEqual(connectTarget('   '), { path: '/__voice-preview/ws', protocols: [] })
})

test('a build-time token is sent as a subprotocol, trimmed, never in the URL', () => {
  const target = connectTarget(' synthetic-test\n')
  assert.equal(target.path, '/ws/rep')
  assert.deepEqual(target.protocols, ['vaaniflow', 'vaaniflow.synthetic-test'])
})

test('the public session token from the API is used when no build token is set', () => {
  const target = connectTarget(undefined, ' page-token ')
  assert.equal(target.path, '/ws/rep')
  assert.deepEqual(target.protocols, ['vaaniflow', 'vaaniflow.page-token'])
  assert.deepEqual(connectTarget(undefined, '  '), { path: '/__voice-preview/ws', protocols: [] })
})

test('a build token wins over the published one', () => {
  assert.deepEqual(connectTarget('built', 'page').protocols, ['vaaniflow', 'vaaniflow.built'])
})
