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
