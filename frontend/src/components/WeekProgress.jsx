import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { syncGarmin } from '../lib/garmin.js'
import { onRunStored } from '../lib/runs.js'
import { progressView } from '../lib/weekProgress.js'
import { t } from '../i18n/index.js'

const LINES = {
  distance: t('progress.line.distance'),
  quality: t('progress.line.quality'),
  longRun: t('progress.line.longRun'),
}

const getJson = async url => {
  const res = await fetch(url)
  if (!res.ok) throw new Error()
  return res.json()
}

// This week's targets against the runs done (#95). Read again when the Plan changes, when the
// app-open Garmin pull finishes and when an upload that is still going stores a run.
export default function WeekProgress({ plan }) {
  const [answer, setAnswer] = useState(null) // { progress, garmin }, or { failed: true }

  useEffect(() => {
    let latest = 0 // only the newest read is shown
    async function load() {
      const read = ++latest
      try {
        const [{ progress }, garmin] = await Promise.all([
          getJson('/week-progress'),
          getJson('/garmin/status').catch(() => null),
        ])
        if (read === latest) setAnswer({ progress, garmin })
      } catch {
        if (read === latest) setAnswer(previous => previous ?? { failed: true })
      }
    }
    load()
    syncGarmin().then(load)
    const stop = onRunStored(load)
    return () => {
      latest = Infinity
      stop()
    }
  }, [plan])

  if (answer?.failed) return <p className="api-error">{t('progress.loadError')}</p>
  const view = answer && progressView(answer.progress, answer.garmin)
  if (!view) return null

  return (
    <section className="week-progress">
      <h2>{t('progress.title')}</h2>
      {view.upload ? (
        <p>
          {t('progress.upload')} <Link to="/runs">{t('progress.uploadLink')}</Link>
        </p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t('progress.col.line')}</th>
              <th>{t('progress.col.target')}</th>
              <th>{t('progress.col.done')}</th>
            </tr>
          </thead>
          <tbody>
            {view.rows.map(row => (
              <tr key={row.key}>
                <td>{LINES[row.key]}</td>
                <td>{row.target}</td>
                <td>{row.done}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {view.met && <p className="week-progress__met">{t('progress.met')}</p>}
      {view.warnings.map(text => <p key={text} className="week-progress__warning">{text}</p>)}
    </section>
  )
}
