import { useState } from 'react'
import FitnessChat from './FitnessChat.jsx'
import { t } from '../i18n/index.js'
import { distanceLabel } from '../lib/labels.js'
import { saveFitness } from '../lib/planWeeks.js'

// "Cập nhật thể lực" on the Plan page (#87): the fitness chat again, then the runner confirms or cancels its
// result. Nothing is sent before the confirm. `onSaved` reloads the Plan.
export default function UpdateFitness({ goalId, onSaved }) {
  const [open, setOpen] = useState(false)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [savedVdot, setSavedVdot] = useState(null)

  function close() {
    setOpen(false)
    setResult(null)
    setFailed(false)
  }

  async function confirm() {
    setBusy(true)
    setFailed(false)
    if (await saveFitness(goalId, result)) {
      await onSaved()
      setSavedVdot(result.vdot)
      close()
    } else {
      setFailed(true)
    }
    setBusy(false)
  }

  if (!open) return (
    <div className="update-fitness">
      {savedVdot != null && (
        <p className="hint" role="status">{t('plan.fitness.saved', { vdot: savedVdot })}</p>
      )}
      <button type="button" onClick={() => { setSavedVdot(null); setOpen(true) }}>{t('plan.fitness.open')}</button>
    </div>
  )

  return (
    <div className="update-fitness">
      {!result ? (
        <div className="assessment-chat-wrap">
          <FitnessChat onResult={setResult} />
        </div>
      ) : (
        <div className="assessment-result">
          <div className="assessment-result__meta">
            <span className="vdot-pill">VDOT {result.vdot}</span>
            <span className="meta-chip">{result.weeklyKm} {t('goal.weeklyKmUnit')}</span>
            <span className="meta-chip">{result.longestRunKm} {t('goal.longRunKmUnit')}</span>
          </div>
          {result.predictions && (
            <div className="assessment-result__predictions">
              <span className="field__label">{t('goal.predictions')}</span>
              <ul>
                {Object.entries(result.predictions).map(([key, time]) => (
                  <li key={key}>{distanceLabel(key)}: <strong>{time}</strong></li>
                ))}
              </ul>
            </div>
          )}
          {result.reasoning && <p className="assessment-result__reasoning">{result.reasoning}</p>}
          <p className="hint">{t('plan.fitness.confirmHint')}</p>
        </div>
      )}
      {failed && <p className="api-error">{t('plan.fitness.error')}</p>}
      <div className="update-fitness__actions">
        {result && (
          <button type="button" onClick={confirm} disabled={busy}>
            {busy ? t('plan.fitness.saving') : t('plan.fitness.confirm')}
          </button>
        )}
        <button type="button" className="link-subtle" onClick={close} disabled={busy}>{t('plan.fitness.cancel')}</button>
      </div>
    </div>
  )
}
