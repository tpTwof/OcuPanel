import { t } from '../../i18n.js'

export default function PatientHome() {
  return (
    <li className="message message-assistant chat-welcome">
      <h1 className="welcome-title">{t('很高兴能够帮您')}</h1>
    </li>
  )
}
