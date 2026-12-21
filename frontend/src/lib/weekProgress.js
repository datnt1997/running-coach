import { t } from '../i18n/index.js'

const tick = (text, met) => (met ? `${text} ✓` : `${text}`)

// What the card shows for `progress` from GET /week-progress and the answer of the Garmin status;
// null when there is no card.
export function progressView(progress, garmin) {
  if (!progress) return null
  const { distance, quality, longRun } = progress
  const rows = []
  const row = (key, target, done, met) => rows.push({ key, target: `${target}`, done: tick(done, met) })
  if (distance) row('distance', `${distance.targetKm} km`, `${distance.doneKm} km`, distance.met)
  if (quality) row('quality', quality.target, quality.done ?? t('progress.cannotJudge'), quality.met)
  if (longRun) row('longRun', `${longRun.target} (${longRun.targetKm} km)`, longRun.done, longRun.met)

  const warnings = []
  if (garmin?.available && garmin.error) warnings.push(t('progress.garminFailed'))
  if (quality?.cannotJudge && quality.done != null) warnings.push(t('progress.partlyJudged'))
  if (progress.runsWithoutRecords > 0) {
    warnings.push(t('progress.withoutRecords', { count: progress.runsWithoutRecords }))
  }
  return { upload: progress.noRunsStored, rows, met: progress.met, warnings }
}
