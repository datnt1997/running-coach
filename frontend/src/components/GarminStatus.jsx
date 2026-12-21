import { useEffect, useState } from 'react'
import { syncGarmin } from '../lib/garmin.js'
import { t } from '../i18n/index.js'

// Why the last pull failed; each maps to the i18n key `garmin.error.<code>`.
const ERRORS = {
  key_rejected: t('garmin.error.key_rejected'),
  rate_limited: t('garmin.error.rate_limited'),
  unavailable: t('garmin.error.unavailable'),
}

// What the key's owner sees of Garmin. Renders nothing for everyone else unless `elsewise` is given.
export default function GarminStatus({ elsewise = null }) {
  const [status, setStatus] = useState(null) // { available, error, syncedAt }
  const [pulling, setPulling] = useState(true)

  useEffect(() => {
    let current = true
    fetch('/garmin/status')
      .then(res => (res.ok ? res.json() : null))
      .then(answer => current && answer && setStatus(previous => previous ?? answer), () => {})
    syncGarmin().then(answer => {
      if (!current) return
      if (answer) setStatus(answer)
      setPulling(false)
    })
    return () => { current = false }
  }, [])

  if (!status) return null
  if (!status.available) return elsewise

  return (
    <div className="strava-card">
      <p>{t('garmin.connected')}</p>
      {pulling && <p>{t('garmin.syncing')}</p>}
      {!pulling && status.synced > 0 && <p className="strava-card__ok">{t('garmin.synced', { synced: status.synced })}</p>}
      {status.error && <p className="error-msg">{ERRORS[status.error] ?? t('garmin.error.unavailable')}</p>}
      {status.syncedAt && <p>{t('garmin.lastSync', { time: new Date(status.syncedAt).toLocaleString('vi-VN') })}</p>}
    </div>
  )
}
