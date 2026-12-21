import { useEffect, useState } from 'react'
import { t } from '../i18n/index.js'
import { adherenceLabel, typeLabel } from '../lib/labels.js'
import { syncGarmin } from '../lib/garmin.js'
import { pace, uploadRunFile } from '../lib/runs.js'

export default function Runs() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState([]) // one line per uploaded file

  async function load() {
    try {
      const res = await fetch('/runs')
      if (!res.ok) throw new Error()
      setRuns((await res.json()).runs)
    } catch {
      setError(t('runs.loadError'))
    }
  }

  useEffect(() => {
    load()
    syncGarmin().then(answer => answer?.synced > 0 && load())
  }, [])

  async function upload(event) {
    const input = event.target
    const files = [...input.files]
    setBusy(true)
    setError(null)
    setResults([])
    for (const file of files) {
      const message = await uploadRunFile(file)
      setResults(previous => [...previous, `${file.name}: ${message}`])
    }
    input.value = '' // so the same file can be chosen again
    await load()
    setBusy(false)
  }

  return (
    <div className="strava-page">
      <h1>{t('runs.title')}</h1>
      <p className="strava-page__intro">{t('runs.intro')}</p>

      <label>
        {t('runs.upload')} <input type="file" accept=".fit,.zip" multiple disabled={busy} onChange={upload} />
      </label>
      {busy && <p>{t('runs.uploading')}</p>}
      {results.map((line, i) => (
        <p key={i} className="strava-runs__msg">{line}</p>
      ))}

      {error && <p className="error-msg">{error}</p>}
      {!runs && !error && <p>{t('common.loading')}</p>}

      {runs && (
        <section className="strava-runs">
          <h2>{t('runs.recent')}</h2>
          {runs.length === 0 ? (
            <p>{t('runs.none')}</p>
          ) : (
            <div className="strava-runs__scroll">
              <table className="strava-runs__table">
                <thead>
                  <tr>
                    <th>{t('runs.col.date')}</th>
                    <th>{t('runs.col.distance')}</th>
                    <th>{t('runs.col.pace')}</th>
                    <th>{t('runs.col.hr')}</th>
                    <th>{t('runs.col.match')}</th>
                    <th>{t('runs.col.feedback')}</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map(run => (
                    <tr key={run.id}>
                      <td>{run.date}</td>
                      <td>{run.distanceKm} km</td>
                      <td>{pace(run.paceSecPerKm)}</td>
                      <td>{run.avgHrBpm == null ? t('runs.hrUnavailable') : Math.round(run.avgHrBpm)}</td>
                      <td>
                        {run.match
                          ? [typeLabel(run.match.workoutType), run.match.mismatch && t('runs.mismatch')].filter(Boolean).join(' · ')
                          : t('runs.unmatched')}
                      </td>
                      <td>
                        {[
                          ['runs.paceAdherence', run.match?.paceAdherence],
                          ['runs.hrAdherence', run.match?.hrAdherence],
                          ['runs.loadAdherence', run.match?.loadAdherence],
                        ]
                          .filter(([, value]) => value)
                          .map(([key, value]) => t(key, { value: adherenceLabel(value) }))
                          .join(' · ') || '–'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
