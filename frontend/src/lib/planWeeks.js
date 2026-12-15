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
