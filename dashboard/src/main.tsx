import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { useStore } from './lib/store.ts'
import { watchBuilds } from './lib/updates.ts'

const { init, refresh, setConnected } = useStore.getState()
init()
watchBuilds(refresh, setConnected)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
