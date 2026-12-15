import { t } from '../i18n/index.js'
import { rebaseNoticeKey } from '../lib/planWeeks.js'

// Tells the runner the remaining skeleton weeks were recomputed (#83). `onDismiss` hides it for good.
export default function RebaseNotice({ rebase, onDismiss }) {
  const key = rebaseNoticeKey(rebase)
  if (!key) return null
  return (
    <div className="hint rebase-notice" role="status">
      <p>{t(key)}</p>
      {rebase.weeks?.length > 0 && <p>{t('plan.rebase.weeks', { weeks: rebase.weeks.join(', ') })}</p>}
      <button type="button" onClick={onDismiss}>{t('plan.rebase.dismiss')}</button>
    </div>
  )
}
