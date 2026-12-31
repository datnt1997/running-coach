import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import SignIn from './components/SignIn.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Garmin from './pages/Garmin.jsx'
import GoalForm from './pages/GoalForm.jsx'
import GoalHistory from './pages/GoalHistory.jsx'
import PlanChat from './pages/PlanChat.jsx'
import PlanView from './pages/PlanView.jsx'
import Profile from './pages/Profile.jsx'
import ProfileFacts from './pages/ProfileFacts.jsx'
import RunDetail from './pages/RunDetail.jsx'
import Runs from './pages/Runs.jsx'
import { AUTH_EXPIRED_EVENT, fetchMe, installUnauthorizedHandler, signOut } from './lib/auth.js'
import { forgetGarminSync, syncGarmin } from './lib/garmin.js'
import { t } from './i18n/index.js'

installUnauthorizedHandler()

export default function App() {
  // undefined: still asking the server; null: signed out; string: the signed-in email
  const [email, setEmail] = useState(undefined)

  useEffect(() => {
    fetchMe().then(setEmail, () => setEmail(null))
    const expired = () => setEmail(null)
    window.addEventListener(AUTH_EXPIRED_EVENT, expired)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, expired)
  }, [])

  // Opening the app pulls the key owner's new runs; the server refuses everyone else.
  useEffect(() => {
    if (email) syncGarmin()
    else if (email === null) forgetGarminSync()
  }, [email])

  if (email === undefined) return <main><p>{t('common.loading')}</p></main>
  if (email === null) return <SignIn onSignedIn={setEmail} />

  return (
    <BrowserRouter basename="/app">
      <nav>
        <span className="nav-brand">{t('nav.brand')}</span>
        <div className="nav-links">
          <NavLink to="/new">{t('nav.newGoal')}</NavLink>
          <NavLink to="/history">{t('nav.history')}</NavLink>
          <NavLink to="/chat">{t('nav.chat')}</NavLink>
          <NavLink to="/facts">{t('nav.facts')}</NavLink>
          <NavLink to="/profile">{t('nav.profile')}</NavLink>
          <NavLink to="/runs">{t('nav.runs')}</NavLink>
          <NavLink to="/connection">{t('nav.garmin')}</NavLink>
          <NavLink to="/" end>{t('nav.thisWeek')}</NavLink>
          <button
            type="button"
            className="nav-signout"
            title={email}
            onClick={async () => { await signOut(); setEmail(null) }}
          >
            {t('auth.signOut')}
          </button>
        </div>
      </nav>
      <main>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/new" element={<GoalForm />} />
          <Route path="/goals/:goalId" element={<PlanView />} />
          <Route path="/history" element={<GoalHistory />} />
          <Route path="/chat" element={<PlanChat />} />
          <Route path="/facts" element={<ProfileFacts />} />
          <Route path="/profile" element={<Profile />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/runs/:runId" element={<RunDetail />} />
          <Route path="/connection" element={<Garmin />} />
        </Routes>
      </main>
    </BrowserRouter>
  )
}
