// The app's pull of Garmin runs goes on while the server says more are waiting, even after a batch
// in which every activity failed.
import assert from 'node:assert/strict'
import { syncGarmin } from '../src/lib/garmin.js'

const answers = [
  { available: true, error: 'unavailable', synced: 0, remaining: 3 },
  { available: true, error: null, synced: 3, remaining: 0 },
]
let calls = 0
globalThis.fetch = async () => {
  const answer = answers[calls++]
  return { ok: true, json: async () => answer }
}

const result = await syncGarmin()

assert.equal(calls, 2)
assert.deepEqual(result, { ...answers[1], synced: 3 })
console.log('garmin sync loop ok')
