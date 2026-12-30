import { useEffect, useState } from 'react'
import { t } from '../i18n/index.js'
import { adherenceLabel, typeLabel } from '../lib/labels.js'
import { syncGarmin } from '../lib/garmin.js'
import { analyseRun, pace, uploadRunFile, weatherLines } from '../lib/runs.js'

// "Pace: đúng mục tiêu · Nhịp tim: …" for a run with an analysis; empty without one.
function feedback(run) {
  return [
    ['runs.paceAdherence', run.match?.paceAdherence],
    ['runs.hrAdherence', run.match?.hrAdherence],
    ['runs.loadAdherence', run.match?.loadAdherence],
  ]
    .filter(([, value]) => value)
    .map(([key, value]) => t(key, { value: adherenceLabel(value) }))
    .join(' · ')
}

export default function Runs() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState([]) // one line per uploaded file
  const [analysing, setAnalysing] = useState(null) // id of the run being analysed
  const [analyseErrors, setAnalyseErrors] = useState({}) // run id -> why its analysis was not made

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
      const { ok, message } = await uploadRunFile(file)
      setResults(previous => [...previous, { ok, text: `${file.name}: ${message}` }])
    }
    input.value = '' // so the same file can be chosen again
    await load()
    setBusy(false)
  }

  async function analyse(id) {
    setAnalysing(id)
    setAnalyseErrors(previous => ({ ...previous, [id]: null }))
    const { ok, code } = await analyseRun(id)
    if (!ok) setAnalyseErrors(previous => ({ ...previous, [id]: t(`runs.analyseError.${code}`) }))
    if (ok || code === 'already_analysed') await load()
    setAnalysing(null)
  }

  return (
    <div className="run-page">
      <h1>{t('runs.title')}</h1>
      <p className="run-page__intro">{t('runs.intro')}</p>

      <label>
        {t('runs.upload')} <input type="file" accept=".fit,.zip" multiple disabled={busy} onChange={upload} />
      </label>
      {busy && <p>{t('runs.uploading')}</p>}
      {results.map(({ ok, text }, i) => (
        <p key={i} className={ok ? 'run-list__msg' : 'api-error'}>{text}</p>
      ))}

      {error && <p className="api-error">{error}</p>}
      {!runs && !error && <p>{t('common.loading')}</p>}

      {runs && (
        <section className="run-list">
          <h2>{t('runs.recent')}</h2>
          {runs.length === 0 ? (
            <p>{t('runs.none')}</p>
          ) : (
            <div className="run-list__scroll">
              <table className="run-list__table">
                <thead>
                  <tr>
                    <th>{t('runs.col.date')}</th>
                    <th>{t('runs.col.distance')}</th>
                    <th>{t('runs.col.pace')}</th>
                    <th>{t('runs.col.hr')}</th>
                    <th>{t('runs.col.weather')}</th>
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
                      <td className="run-list__weather">
                        {run.weather ? weatherLines(run.weather).map(line => <div key={line}>{line}</div>) : '–'}
                      </td>
                      <td>
                        {run.match
                          ? [typeLabel(run.match.workoutType), run.match.mismatch && t('runs.mismatch')].filter(Boolean).join(' · ')
                          : run.analyseBlock === 'before_plan'
                            ? <span className="run-list__muted">{t('runs.beforePlan')}</span>
                            : t('runs.unmatched')}
                      </td>
                      <td>
                        {feedback(run) || (run.canAnalyse ? null : '–')}
                        {run.canAnalyse && (
                          <button
                            type="button"
                            className="run-list__analyse"
                            disabled={analysing !== null}
                            aria-label={t('runs.analyseLabel', { date: run.date, km: run.distanceKm })}
                            onClick={() => analyse(run.id)}
                          >
                            {analysing === run.id ? t('runs.analysing') : t('runs.analyse')}
                          </button>
                        )}
                        {analyseErrors[run.id] && <p className="api-error" role="alert">{analyseErrors[run.id]}</p>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {runs.some(run => run.weather) && (
            <p className="run-list__attribution">
              <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">{t('runs.weather.attribution')}</a>
              {' '}(<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>)
            </p>
          )}
        </section>
      )}
    </div>
  )
}
