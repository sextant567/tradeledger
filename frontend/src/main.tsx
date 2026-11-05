import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { AppTheme } from './theme'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AppTheme><App /></AppTheme>
  </StrictMode>,
)
