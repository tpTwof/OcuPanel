import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import { applyPreferences } from './preferences.js'
import './styles.css'

applyPreferences()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
)
