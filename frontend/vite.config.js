import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  base: '/app',
  server: {
    proxy: {
      '/goal': 'http://localhost:8000',
      '/fitness-chat': 'http://localhost:8000',
      '/goals': 'http://localhost:8000',
      '/plan': 'http://localhost:8000',
      '/auth': 'http://localhost:8000',
      '/activities': 'http://localhost:8000',
      '/health': 'http://localhost:8000',
      '/runs': 'http://localhost:8000',
      '/garmin': 'http://localhost:8000',
      '/profile': 'http://localhost:8000',
      '/weekly-summary': 'http://localhost:8000',
      '/week-progress': 'http://localhost:8000',
    },
  },
})
