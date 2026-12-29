// Pins the fixed strides numbers in the SPA to the backend's (app/segments.py), and the segments text.
import { readFileSync } from 'node:fs'
import { STRIDES, segmentsText, stridesText } from '../src/lib/segments.js'

let failed = false
const fail = msg => { console.error('FAIL', msg); failed = true }

const py = readFileSync(new URL('../../app/segments.py', import.meta.url), 'utf8')
const num = name => Number(py.match(new RegExp(`^${name}\\s*=\\s*(\\d+)`, 'm'))?.[1])
const backend = { reps: num('STRIDES_REPS'), seconds: num('STRIDES_SECONDS'), recoverySeconds: num('STRIDES_RECOVERY_SECONDS') }
for (const k of Object.keys(backend)) {
  if (backend[k] !== STRIDES[k]) fail(`strides ${k}: SPA ${STRIDES[k]}, backend ${backend[k]}`)
}

import vi from '../src/i18n/vi.js'
const translate = (key, params) => vi[key].replace(/\{(\w+)\}/g, (_, k) => params[k])
const text = stridesText(translate)
for (const n of [STRIDES.reps, STRIDES.seconds, STRIDES.recoverySeconds]) {
  if (!text.includes(String(n))) fail(`strides text "${text}" lacks ${n}`)
}
if (segmentsText([{ intensity: 'E', km: 2 }, { intensity: 'T', km: 6 }]) !== 'E 2 km + T 6 km') fail('segments text')
if (segmentsText([{ intensity: 'T', km: 1.6 }, { rest_s: 60 }, { intensity: 'T', km: 1.6 }]) !== 'T 1.6 km + nghỉ 60 giây + T 1.6 km') fail('rest text')
if (segmentsText([{ rest_s: 60, mode: 'walk' }, { rest_s: 90, mode: 'jog' }, { rest_s: 30, mode: 'stand' }]) !== 'nghỉ đi bộ 60 giây + nghỉ chạy nhẹ 90 giây + nghỉ đứng nghỉ 30 giây') fail('rest mode text')
if (segmentsText(null) !== '') fail('no segments gives an empty text')

if (failed) process.exit(1)
console.log('strides ok')
