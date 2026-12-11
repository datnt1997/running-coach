// 'detailed' (days written), 'skeleton' (phase and volume only, not yet planned) or
// 'failed' (detailing failed: retry state). `detailFailed` is not sent by the API yet (#80).
export function weekState(week) {
  if (week.detailed === false) return week.detailFailed ? 'failed' : 'skeleton'
  return 'detailed'
}

// i18n key for the week kind badge; plain build weeks and unknown kinds get none.
export function kindLabelKey(kind) {
  return ['cutback', 'taper', 'race'].includes(kind) ? `plan.kind.${kind}` : null
}
