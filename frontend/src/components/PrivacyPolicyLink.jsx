import { t } from '../i18n.js'

const policyUrl = import.meta.env.VITE_PRIVACY_POLICY_URL?.trim()

export default function PrivacyPolicyLink() {
  if (!policyUrl || !/^https:\/\/[^/]/i.test(policyUrl)) return null
  return <a href={policyUrl} target="_blank" rel="noopener noreferrer">{t('查看本站隐私政策')}</a>
}
