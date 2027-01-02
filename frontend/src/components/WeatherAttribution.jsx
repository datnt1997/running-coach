import { t } from '../i18n/index.js'

// Open-Meteo's CC BY 4.0 attribution, shown wherever its weather is.
export default function WeatherAttribution() {
  return (
    <p className="run-list__attribution">
      <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">{t('runs.weather.attribution')}</a>
      {' '}(<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>)
    </p>
  )
}
