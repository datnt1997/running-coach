import { t } from '../i18n/index.js'
import { weekState } from '../lib/planWeeks.js'

// `onRetry` (the Plan page's call to the retry endpoint) shows the Thử lại button on a failed week.
export default function SkeletonWeek({ week, onRetry }) {
  const failed = weekState(week) === 'failed'
  const km = week.weeklyVolumeKm
  return (
    <div className="skeleton-week">
      <strong>{failed ? t('plan.skeleton.failed') : t('plan.skeleton.title')}</strong>
      <p className="hint">
        {km != null ? t('plan.skeleton.body', { km }) : t('plan.skeleton.bodyNoVolume')}
        {week.raceKm != null && ` ${t('plan.skeleton.race', { race: week.raceKm, other: Math.round((km - week.raceKm) * 10) / 10 })}`}
      </p>
      {failed && onRetry && (
        <button type="button" onClick={onRetry}>{t('plan.skeleton.retry')}</button>
      )}
    </div>
  )
}
