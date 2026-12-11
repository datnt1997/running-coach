// Pins how a Plan week is shown: detailed (days), skeleton (not yet planned) or failed (retry).
import { weekState, kindLabelKey } from '../src/lib/planWeeks.js'

let failed = false
const fail = msg => { console.error('FAIL', msg); failed = true }

const CASES = [
  [{ workouts: [{}], detailed: true }, 'detailed'],
  [{ workouts: [], detailed: true }, 'detailed'],       // older Plan: no flag semantics change
  [{ workouts: [], detailed: false }, 'skeleton'],
  [{ workouts: [], detailed: false, detailFailed: true }, 'failed'],
  [{ workouts: [{}] }, 'detailed'],                      // flag absent: treat as detailed
]
for (const [week, want] of CASES) {
  const got = weekState(week)
  if (got !== want) fail(`${JSON.stringify(week)}: ${got}, want ${want}`)
}
if (kindLabelKey('cutback') !== 'plan.kind.cutback') fail('cutback key')
if (kindLabelKey('build') !== null) fail('build has no badge')
if (kindLabelKey(null) !== null) fail('missing kind has no badge')

if (failed) process.exit(1)
console.log('planweeks ok')
