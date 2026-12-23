// 'detailed' (days written), 'skeleton' (phase and volume only, not yet planned) or
// 'failed' (detailing failed: retry state). `detailFailed` is sent by the API
// when lazy detailing of the week failed (#80).
export function weekState(week) {
  if (week.detailed === false) return week.detailFailed ? 'failed' : 'skeleton'
  return 'detailed'
}

// i18n key for the week kind badge; plain build weeks and unknown kinds get none.
export function kindLabelKey(kind) {
  return ['cutback', 'taper', 'race'].includes(kind) ? `plan.kind.${kind}` : null
}

// Ask the server to detail a failed week again (the Thử lại button); resolves to the updated Plan, or null
// when the week still could not be detailed.
export async function retryWeekDetail(planId, weekNumber) {
  try {
    const res = await fetch(`/plan/${planId}/weeks/${weekNumber}/detail`, { method: 'POST' })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

// i18n key for the notice that the remaining skeleton weeks were rebased (#83); null when there is none.
export function rebaseNoticeKey(rebase) {
  if (!rebase) return null
  return rebase.trigger === 'vdot' ? 'plan.rebase.vdot' : 'plan.rebase.adherence'
}

// Tell the server the runner has read the rebase notice; true when it was recorded.
export async function dismissRebaseNotice(planId) {
  try {
    const res = await fetch(`/plan/${planId}/rebase/dismiss`, { method: 'POST' })
    return res.ok
  } catch {
    return false
  }
}

// Send the fitness chat's result the runner confirmed (#87); true when it was saved. Only the three numbers
// the route takes: it cannot change the Goal's race, distance or time.
export async function saveFitness(goalId, { vdot, weeklyKm, longestRunKm }) {
  try {
    const res = await fetch(`/goal/${goalId}/vdot`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vdot, weeklyKm, longestRunKm }),
    })
    return res.ok
  } catch {
    return false
  }
}

// How many weeks a VDOT refresh is still waiting to redo (#87): `pending` can be redone now, `failed` only
// after the server's wait.
export function redoCounts(weeks) {
  return {
    pending: weeks.filter(w => w.redoPending).length,
    failed: weeks.filter(w => w.redoFailed).length,
  }
}

const REDO_MS = 3000
const REDO_SLOW_MS = 60000

// How long to wait before asking the server to redo more weeks; null when none is left. `lastPending` is the
// pending count before the previous call (null before the first): a call that redid nothing is not repeated
// quickly, so the page never loops on a failing server.
export function redoDelay(weeks, lastPending) {
  const { pending, failed } = redoCounts(weeks)
  if (!pending && !failed) return null
  return pending && (lastPending == null || pending < lastPending) ? REDO_MS : REDO_SLOW_MS
}

// Redo the next weeks; resolves to the updated Plan, or null when the call did not go through.
export async function redoWeeks(planId) {
  try {
    const res = await fetch(`/plan/${planId}/redo`, { method: 'POST' })
    return res.ok ? await res.json() : null
  } catch {
    return null
  }
}

// Km the detailed week's workouts add up to when that differs from its Weekly volume by more than the
// rounding (for example a day of the first week already passed); null when they agree or the week has no days.
export function plannedKmDiffers(week) {
  if (week.detailed === false || week.weeklyVolumeKm == null || !week.workouts?.length) return null
  const total = Math.round(week.workouts.reduce((s, w) => s + (Number(w.distanceKm) || 0), 0) * 10) / 10
  return Math.abs(total - week.weeklyVolumeKm) > 0.15 ? total : null
}
