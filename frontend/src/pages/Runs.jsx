import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { t } from '../i18n/index.js'
import WeatherAttribution from '../components/WeatherAttribution.jsx'
import { syncGarmin } from '../lib/garmin.js'
import { adherenceLines, commentRun, matchText, pace, uploadRunFile, weatherLines } from '../lib/runs.js'

export default function Runs() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState([]) // one line per uploaded file
  const [commenting, setCommenting] = useState(null) // id of the run being commented
  const [commentErrors, setCommentErrors] = useState({}) // run id -> why its comment was not made
  const navigate = useNavigate()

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

  async function comment(id) {
    setCommenting(id)
    setCommentErrors(previous => ({ ...previous, [id]: null }))
    const { ok, message } = await commentRun(id)
    setCommenting(null)
    if (ok) navigate(`/runs/${id}`) // where the comment is shown
    else setCommentErrors(previous => ({ ...previous, [id]: message }))
  }

  // A click anywhere on a row opens the run; its own link and button keep what they do.
  function open(event, id) {
    if (!event.target.closest('a, button')) navigate(`/runs/${id}`)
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
                    <th>{t('runs.col.comment')}</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map(run => (
                    <tr key={run.id} className="run-list__row" onClick={event => open(event, run.id)}>
                      <td><Link to={`/runs/${run.id}`}>{run.date}</Link></td>
                      <td>{run.distanceKm} km</td>
                      <td>{pace(run.paceSecPerKm)}</td>
                      <td>{run.avgHrBpm == null ? t('runs.hrUnavailable') : Math.round(run.avgHrBpm)}</td>
                      <td className="run-list__weather">
                        {run.weather ? weatherLines(run.weather).map(line => <div key={line}>{line}</div>) : '–'}
                      </td>
                      <td>
                        {run.match
                          ? matchText(run.match)
                          : run.beforePlan
                            ? <span className="run-list__muted">{t('runs.beforePlan')}</span>
                            : t('runs.unmatched')}
                      </td>
                      <td>
                        {adherenceLines(run.match).map(line => <div key={line}>{line}</div>)}
                        <div className="run-list__action">
                          {run.commented
                            ? <Link to={`/runs/${run.id}`}>{t('runs.seeComment')}</Link>
                            : (
                              <button
                                type="button"
                                className="run-list__comment"
                                disabled={commenting !== null}
                                aria-label={t('runs.commentLabel', { date: run.date, km: run.distanceKm })}
                                onClick={() => comment(run.id)}
                              >
                                {commenting === run.id ? t('runs.commenting') : t('runs.comment')}
                              </button>
                            )}
                        </div>
                        {commentErrors[run.id] && <p className="api-error" role="alert">{commentErrors[run.id]}</p>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {runs.some(run => run.weather) && <WeatherAttribution />}
        </section>
      )}
    </div>
  )
}
