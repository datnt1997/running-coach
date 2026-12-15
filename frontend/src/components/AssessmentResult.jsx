import { t } from '../i18n/index.js'
import { distanceLabel } from '../lib/labels.js'
import { MAX_LONGEST_RUN_KM, MAX_WEEKLY_KM } from '../lib/load.js'

const LOAD = [
  { field: 'weeklyKm', max: MAX_WEEKLY_KM, label: 'goal.manualWeeklyKm', unit: 'goal.weeklyKmUnit' },
  { field: 'longestRunKm', max: MAX_LONGEST_RUN_KM, label: 'goal.manualLongestRun', unit: 'goal.longRunKmUnit' },
]

// The fitness assessment's result card. With `onLoadChange(field, raw)` the runner may correct the load numbers;
// without it they are read-only. `loadNote` goes under them, `advice` under the predictions, and `children`
// at the end of the card.
export default function AssessmentResult({ result, onLoadChange, loadNote, advice, children }) {
  return (
    <div className="assessment-result">
      <div className="assessment-result__meta">
        <span className="vdot-pill">VDOT {result.vdot}</span>
        {LOAD.map(({ field, max, label, unit }) => onLoadChange ? (
          <label key={field} className="meta-chip meta-chip--edit">
            <input
              type="number"
              min={0}
              max={max}
              aria-label={t(label)}
              value={result[field]}
              onChange={e => onLoadChange(field, e.target.value)}
            />
            {t(unit)}
          </label>
        ) : (
          <span key={field} className="meta-chip">{result[field]} {t(unit)}</span>
        ))}
      </div>
      {loadNote}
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
      {advice}
      {result.reasoning && <p className="assessment-result__reasoning">{result.reasoning}</p>}
      {children}
    </div>
  )
}
