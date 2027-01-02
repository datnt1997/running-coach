import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import TargetPaces from '../components/TargetPaces.jsx'
import WeatherAttribution from '../components/WeatherAttribution.jsx'
import { label, t } from '../i18n/index.js'
import { typeLabel } from '../lib/labels.js'
import { adherenceText, commentRun, matchText, pace, weatherLines } from '../lib/runs.js'

// m:ss, or h:mm:ss from an hour.
function clock(seconds) {
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
  const two = n => String(n).padStart(2, '0')
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}

const orDash = value => value ?? '–'

function offTarget(sec) {
  if (sec == null) return '–'
  if (sec === 0) return t('runs.off.onTarget')
  return t(sec > 0 ? 'runs.off.slower' : 'runs.off.faster', { sec: Math.abs(sec) })
}

const role = row => [
  row.role === 'work' ? t('runs.role.rep', { rep: row.rep }) : label('runs.role', row.role),
  row.intensity && `(${row.intensity})`,
].filter(Boolean).join(' ')

// The Laps of a run. With the reps identified each row has its role and how far off its target it was;
// otherwise the rows are the watch's laps and a note says why.
function LapTable({ laps }) {
  if (laps.rows.length === 0) return <p>{t('runs.detail.noLaps')}</p>
  const { identified, note } = laps
  const figures = row => (
    <>
      <td>{row.distanceKm.toFixed(2)} km</td>
      <td>{clock(row.movingSeconds)}</td>
      <td>{pace(row.paceSecPerKm)}</td>
      {identified && <td>{offTarget(row.offSecPerKm)}</td>}
      <td>{orDash(row.avgHr)}</td>
      <td>{orDash(row.maxHr)}</td>
      <td>{orDash(row.cadenceSpm)}</td>
    </>
  )
  return (
    <>
      {note && <p className="run-detail__note">{t(`runs.lapsNote.${note}`)}</p>}
      <div className="run-list__scroll">
        <table className="run-list__table run-detail__laps">
          <thead>
            <tr>
              <th>{t('runs.col.lap')}</th>
              {identified && <th>{t('runs.col.role')}</th>}
              <th>{t('runs.col.distance')}</th>
              <th>{t('runs.col.time')}</th>
              <th>{t('runs.col.pace')}</th>
              {identified && <th>{t('runs.col.off')}</th>}
              <th>{t('runs.col.hr')}</th>
              <th>{t('runs.col.maxHr')}</th>
              <th>{t('runs.col.cadence')}</th>
            </tr>
          </thead>
          <tbody>
            {laps.rows.map(row => (
              <tr key={row.lap} className={row.role === 'work' ? 'run-detail__rep' : undefined}>
                <td>{row.lap}</td>
                {identified && <td>{role(row)}</td>}
                {figures(row)}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th colSpan={identified ? 2 : 1}>{t('runs.detail.total')}</th>
              {figures(laps.total)}
            </tr>
          </tfoot>
        </table>
      </div>
    </>
  )
}

export default function RunDetail() {
  const { runId } = useParams()
  const [run, setRun] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [commenting, setCommenting] = useState(false)
  const [commentError, setCommentError] = useState(null)

  useEffect(() => {
    setRun(null)
    setLoadError(null)
    fetch(`/runs/${runId}`)
      .then(async res => {
        if (res.status === 404 || res.status === 422) return setLoadError(t('runs.detail.notFound'))
        if (!res.ok) throw new Error()
        setRun(await res.json())
      })
      .catch(() => setLoadError(t('runs.detail.loadError')))
  }, [runId])

  async function comment() {
    setCommenting(true)
    setCommentError(null)
    const answer = await commentRun(runId)
    if (answer.ok) setRun(answer.run)
    else setCommentError(answer.message) // the earlier comment stays
    setCommenting(false)
  }

  const back = <p><Link to="/runs">← {t('runs.detail.back')}</Link></p>
  if (loadError) return <div className="run-page">{back}<p className="api-error">{loadError}</p></div>
  if (!run) return <div className="run-page">{back}<p>{t('common.loading')}</p></div>

  const { planned, match } = run
  const totals = [
    ['runs.col.distance', `${run.distanceKm} km`],
    ['runs.col.time', clock(run.movingSeconds)],
    ['runs.col.pace', pace(run.paceSecPerKm)],
    ['runs.col.hr', run.avgHrBpm == null ? t('runs.hrUnavailable') : Math.round(run.avgHrBpm)],
  ]

  return (
    <div className="run-page run-detail">
      {back}
      <h1>{t('runs.detail.title', { date: run.date })}</h1>

      <dl className="run-detail__totals">
        {totals.map(([key, value]) => (
          <div key={key}><dt>{t(key)}</dt><dd>{value}</dd></div>
        ))}
        {run.weather && (
          <div>
            <dt>{t('runs.col.weather')}</dt>
            <dd>{weatherLines(run.weather).map(line => <div key={line}>{line}</div>)}</dd>
          </div>
        )}
      </dl>
      {run.weather && <WeatherAttribution />}

      {planned && (
        <section>
          <h2>{t('runs.detail.planned')}</h2>
          <p>
            <strong>{typeLabel(planned.type)}</strong>
            {planned.distanceKm > 0 && ` · ${planned.distanceKm} km`}
            {planned.paceZone && ` · ${planned.paceZone}`}
            {match?.mismatch && ` · ${t('runs.mismatch')}`}
          </p>
          {planned.targetPaces && <TargetPaces workout={planned} />}
        </section>
      )}

      <section>
        <h2>{t('runs.detail.comment')}</h2>
        {match && adherenceText(match) && (
          <p className="run-detail__adherence">{matchText(match)} · {adherenceText(match)}</p>
        )}
        {run.comment && (
          <div className="run-detail__comment">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{run.comment}</ReactMarkdown>
          </div>
        )}
        <button type="button" disabled={commenting} onClick={comment}>
          {commenting ? t('runs.commenting') : run.comment ? t('runs.recomment') : t('runs.comment')}
        </button>
        {commentError && <p className="api-error" role="alert">{commentError}</p>}
      </section>

      <section>
        <h2>{t('runs.detail.laps')}</h2>
        <LapTable laps={run.laps} />
      </section>
    </div>
  )
}
