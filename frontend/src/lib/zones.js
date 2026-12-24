// The zone column of a Planned workout: the heart-rate target's zone and bpm when the profile has zones, else the
// zone the plan wrote for the run (`paceZone`) with no bpm. { zone, bpm }, each null when there is nothing to show.
export function zoneParts(workout) {
  const [zone, bpm] = (targetZoneText(workout.targetZone) ?? '').split(' · ')
  const isRun = workout.type !== 'rest' && workout.distanceKm > 0 // a rest day's zone is only a default
  return { zone: zone || (isRun ? workout.paceZone : null) || null, bpm: bpm || null }
}

// Display text for a Planned workout's heart-rate target, as the API sends it:
// { minZone, maxZone, min, max } (min is null for Z1), or null when there is none.
export function targetZoneText(target) {
  if (!target) return null
  const zone = target.minZone === target.maxZone
    ? `Z${target.minZone}`
    : `Z${target.minZone}-Z${target.maxZone}`
  const bpm = target.min == null ? `≤ ${target.max}` : `${target.min}–${target.max}`
  return `${zone} · ${bpm} bpm`
}
