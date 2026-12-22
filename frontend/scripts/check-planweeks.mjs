// Pins how a Plan week is shown: detailed (days), skeleton (not yet planned) or failed (retry).
import { weekState, kindLabelKey, rebaseNoticeKey, redoCounts, redoDelay, plannedKmDiffers } from '../src/lib/planWeeks.js'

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
if (rebaseNoticeKey(null) !== null) fail('no rebase, no notice')
if (rebaseNoticeKey({ trigger: 'vdot' }) !== 'plan.rebase.vdot') fail('vdot notice key')
if (rebaseNoticeKey({ trigger: 'adherence' }) !== 'plan.rebase.adherence') fail('adherence notice key')

const W = (vol, kms) => ({ detailed: true, weeklyVolumeKm: vol, workouts: kms.map(k => ({ distanceKm: k })) })
if (plannedKmDiffers(W(44.2, [0, 3, 10, 3, 3, 11.1, 11.1])) !== 41.2) fail('week short of its volume shows the planned km')
if (plannedKmDiffers(W(44.2, [3, 3, 10, 3, 3, 11.1, 11.1])) !== null) fail('a matching week shows one figure')
if (plannedKmDiffers({ detailed: false, weeklyVolumeKm: 44.2, workouts: [] }) !== null) fail('skeleton week has no planned km')

const P = { redoPending: true }, F = { redoFailed: true }
if (JSON.stringify(redoCounts([P, P, F, {}])) !== '{"pending":2,"failed":1}') fail('redo counts')
if (redoDelay([{}], null) !== null) fail('nothing to redo, no more calls')
if (redoDelay([P, P], null) !== 3000) fail('weeks pending: ask again soon')
if (redoDelay([P], 3) !== 3000) fail('progress: ask again soon')
if (redoDelay([P, P], 2) !== 60000) fail('no progress: slow down')
if (redoDelay([F], 2) !== 60000) fail('only failed weeks: slow')

if (failed) process.exit(1)
console.log('planweeks ok')
