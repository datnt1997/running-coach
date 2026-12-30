// An upload the server refused is told apart from one it took, so the page can show it as an error.
import assert from 'node:assert/strict'
import { createServer } from 'vite'

// Through Vite: the dictionaries are collected with import.meta.glob.
const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'error' })
const { uploadRunFile, onRunStored } = await vite.ssrLoadModule('/src/lib/runs.js')

const answer = (ok, body) => {
  globalThis.fetch = async () => ({ ok, json: async () => body })
}

answer(true, { duplicate: false, matched: false })
assert.equal((await uploadRunFile('file')).ok, true)

// A run received again says whether it gave the stored one anything it lacked.
answer(true, { duplicate: true, matched: false, added: true })
const added = await uploadRunFile('file')
answer(true, { duplicate: true, matched: false, added: false })
const before = await uploadRunFile('file')
answer(true, { duplicate: false, matched: false, added: false })
const fresh = await uploadRunFile('file')
assert.equal(new Set([added.message, before.message, fresh.message]).size, 3)
assert.ok(added.ok && before.ok)

answer(false, { detail: 'not_a_run' })
const refused = await uploadRunFile('file')
assert.equal(refused.ok, false)
assert.ok(refused.message)

globalThis.fetch = async () => {
  throw new Error('offline')
}
assert.equal((await uploadRunFile('file')).ok, false)

// Whoever shows stored runs is told when an upload may have stored one, and only then.
let stored = 0
const stop = onRunStored(() => stored++)
answer(true, { duplicate: false, matched: false })
await uploadRunFile('file')
answer(false, { detail: 'not_a_run' })
await uploadRunFile('file')
assert.equal(stored, 1)
stop()
answer(true, { duplicate: false, matched: false })
await uploadRunFile('file')
assert.equal(stored, 1)
console.log('upload results ok')

// A run's weather in one line: rounded, a range only when it changed, the wind by where it comes from.
const { weatherText } = await vite.ssrLoadModule('/src/lib/runs.js')
const hot = {
  temperatureStartC: 28.4, temperatureEndC: 31.2, humidityStartPct: 80, humidityEndPct: 68,
  windKmh: 8.3, windFromDeg: 45,
}
assert.equal(weatherText(hot), '28–31°C · ẩm 80–68% · gió Đông Bắc 8 km/h')
const steady = { ...hot, temperatureEndC: 28, humidityEndPct: 80, windKmh: null, windFromDeg: null }
assert.equal(weatherText(steady), '28°C · ẩm 80%')
assert.equal(weatherText({ ...steady, windKmh: 3, windFromDeg: 350 }), '28°C · ẩm 80% · gió Bắc 3 km/h')
assert.equal(weatherText(null), '–')
console.log('weather line ok')
await vite.close()
