import { t } from '../i18n/index.js'
import { weekState } from '../lib/planWeeks.js'

// TODO(#80): lazy detailing has no retry endpoint yet. When it exists, pass an `onRetry`
// that calls it and reloads the Plan; the button is only shown when one is given.
export default function SkeletonWeek({ week, onRetry }) {
  const failed = weekState(week) === 'failed'
  const km = week.weeklyVolumeKm
  return (
    <div className="skeleton-week">
      <strong>{failed ? t('plan.skeleton.failed') : t('plan.skeleton.title')}</strong>
      <p className="hint">
        {km != null ? t('plan.skeleton.body', { km }) : t('plan.skeleton.bodyNoVolume')}
      </p>
      {failed && onRetry && (
        <button type="button" onClick={onRetry}>{t('plan.skeleton.retry')}</button>
      )}
    </div>
  )
}
