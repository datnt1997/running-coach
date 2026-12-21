// What the Week progress card shows for each answer of GET /week-progress (#95).
import assert from 'node:assert/strict'
import { createServer } from 'vite'

// Through Vite: the dictionaries are collected with import.meta.glob.
const vite = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom', logLevel: 'error' })
const { progressView } = await vite.ssrLoadModule('/src/lib/weekProgress.js')

const progress = over => ({
  weekNumber: 1,
  noRunsStored: false,
  distance: { targetKm: 55, doneKm: 60, met: true },
  quality: { target: 1, done: 0, met: false, cannotJudge: false },
  longRun: { target: 1, targetKm: 16, done: 0, met: false },
  met: false,
  runsWithoutRecords: 0,
  ...over,
})
const cells = view => view.rows.map(r => [r.key, r.target, r.done])
const synced = { available: true, error: null }

assert.equal(progressView(null, synced), null) // no Plan, not started or ended: no card

const usual = progressView(progress(), synced)
assert.deepEqual(cells(usual), [['distance', '55 km', '60 km ✓'], ['quality', '1', '0'], ['longRun', '1 (16 km)', '0']])
assert.deepEqual([usual.upload, usual.met, usual.warnings], [false, false, []])

// No run stored yet: invite an upload rather than showing zeroes.
const none = progressView(progress({ noRunsStored: true, distance: null, quality: null, longRun: null }), synced)
assert.deepEqual([none.upload, none.rows, none.warnings], [true, [], []])

// A week without a Quality workout or a Long run shows no such line.
assert.deepEqual(cells(progressView(progress({ quality: null, longRun: null }), synced)), [['distance', '55 km', '60 km ✓']])

// A Quality line that cannot be judged says so instead of "0".
const unjudged = progressView(progress({ quality: { target: 1, done: null, met: false, cannotJudge: true } }), synced)
assert.equal(unjudged.rows[1].done, 'không đánh giá được')
assert.deepEqual(unjudged.warnings, [])

// Some workouts judged, some not: the count stays and a note explains it.
const partly = progressView(progress({ quality: { target: 2, done: 1, met: false, cannotJudge: true } }), synced)
assert.equal(partly.rows[1].done, '1')
assert.equal(partly.warnings.length, 1)
assert.match(partly.warnings[0], /không đánh giá được/)

assert.match(progressView(progress({ runsWithoutRecords: 2 }), synced).warnings[0], /^2 buổi chạy/)

// A failed Garmin pull is told, with or without stored runs; other Runners have no Garmin.
const failedPull = { available: true, error: 'rate_limited' }
assert.match(progressView(progress(), failedPull).warnings[0], /Garmin/)
assert.match(progressView(progress({ noRunsStored: true, distance: null }), failedPull).warnings[0], /Garmin/)
assert.deepEqual(progressView(progress(), { available: false, error: null }).warnings, [])
assert.deepEqual(progressView(progress(), null).warnings, [])
await vite.close()
console.log('week progress card ok')
