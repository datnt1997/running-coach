import { Link } from 'react-router-dom'
import GarminStatus from '../components/GarminStatus.jsx'
import { t } from '../i18n/index.js'

export default function Garmin() {
  return (
    <div className="strava-page">
      <h1>{t('garmin.title')}</h1>
      <p className="strava-page__intro">{t('garmin.intro')}</p>
      <GarminStatus elsewise={<p>{t('garmin.unavailable')}</p>} />
      <p><Link to="/runs">{t('garmin.runs')}</Link></p>
    </div>
  )
}
