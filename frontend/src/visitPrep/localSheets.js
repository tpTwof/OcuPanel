import { t } from '../i18n.js'
import { newMessageId } from '../api.js'
import { makeItem, validAppointment } from './content.js'

const DATABASE = 'ocupanel.visitPrep'
export const LEGACY_KEY = 'ocupanel.visitPrep.v1'
const MIGRATION_KEY = 'legacy-v1'
let opening

class LocalSheetError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

function openDatabase() {
  if (!opening) {
    opening = new Promise((resolve, reject) => {
      const request = indexedDB.open(DATABASE, 1)
      request.onupgradeneeded = () => {
        request.result.createObjectStore('sheets', { keyPath: 'id' })
        request.result.createObjectStore('metadata')
      }
      request.onblocked = () => reject(new Error(t('准备单存储正在被其他标签页占用')))
      request.onerror = () => reject(request.error)
      request.onsuccess = () => {
        const database = request.result
        database.onversionchange = () => { database.close(); opening = null }
        database.onclose = () => { opening = null }
        resolve(database)
      }
    }).catch((error) => {
      opening = null
      throw error
    })
  }
  return opening
}

function readRequest(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function transact(stores, mode, work) {
  const database = await openDatabase()
  const transaction = database.transaction(stores, mode)
  const complete = new Promise((resolve, reject) => {
    transaction.oncomplete = resolve
    transaction.onabort = () => reject(transaction.error ?? new Error(t('本机准备单事务已取消')))
  })
  try {
    const [result] = await Promise.all([work(transaction), complete])
    return result
  } catch (error) {
    try { transaction.abort() } catch { /* transaction already ended */ }
    throw error
  }
}

function newSheet(content, reviewLegacyItem = false) {
  const now = new Date().toISOString()
  return { id: newMessageId(), revision: 1, created_at: now, updated_at: now, content, reviewLegacyItem }
}

function getCurrent(sheet, expectedRevision) {
  if (!sheet) throw new LocalSheetError(404, t('准备单不存在'))
  if (expectedRevision !== undefined && sheet.revision !== expectedRevision) {
    throw new LocalSheetError(409, t('这份准备单已更新，请查看最新版本'))
  }
  return sheet
}

export async function listLocalSheets() {
  const sheets = await transact(['sheets'], 'readonly', (tx) => readRequest(tx.objectStore('sheets').getAll()))
  const items = sheets
    .map(({ id, revision, updated_at, content }) => (
      // 旧版本或被手工改坏的记录没有完整 content：跳过，别让整份列表读不出来。
      content && typeof content === 'object'
        ? {
          id, revision, updated_at: updated_at || '',
          title: content.title, subject_label: content.subject_label,
          location: content.location, appointment: content.appointment,
        }
        : null
    ))
    .filter(Boolean)
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id.localeCompare(a.id))
  return { items, next_cursor: null }
}

export async function getLocalSheet(id) {
  return getCurrent(await transact(['sheets'], 'readonly', (tx) => readRequest(tx.objectStore('sheets').get(id))))
}

export function createLocalSheet(content) {
  const sheet = newSheet(content)
  return transact(['sheets'], 'readwrite', async (tx) => {
    await readRequest(tx.objectStore('sheets').add(sheet))
    return sheet
  })
}

export function updateLocalSheet(id, expectedRevision, content) {
  return transact(['sheets'], 'readwrite', async (tx) => {
    const store = tx.objectStore('sheets')
    const current = getCurrent(await readRequest(store.get(id)), expectedRevision)
    const sheet = {
      ...current, revision: current.revision + 1, updated_at: new Date().toISOString(),
      content, reviewLegacyItem: false,
    }
    await readRequest(store.put(sheet))
    return sheet
  })
}

export function deleteLocalSheet(id, expectedRevision) {
  return transact(['sheets'], 'readwrite', async (tx) => {
    const store = tx.objectStore('sheets')
    getCurrent(await readRequest(store.get(id)), expectedRevision)
    await readRequest(store.delete(id))
  })
}

// A change detector for the old value, including sites where SubtleCrypto is unavailable.
function legacyDigest(raw) {
  let hash = 0xcbf29ce484222325n
  for (let index = 0; index < raw.length; index++) {
    hash = BigInt.asUintN(64, (hash ^ BigInt(raw.charCodeAt(index))) * 0x100000001b3n)
  }
  return `${raw.length}:${hash.toString(16)}`
}

function readLegacyRaw() {
  try {
    return localStorage.getItem(LEGACY_KEY)
  } catch {
    return null // 存储被禁用或隐私模式：当作没有旧版存档
  }
}

function dropLegacyIfUnchanged(raw) {
  try {
    if (localStorage.getItem(LEGACY_KEY) === raw) localStorage.removeItem(LEGACY_KEY)
  } catch {
    /* 不可写就留到下次再清 */
  }
}

function convertLegacy(raw) {
  let parsed
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new Error(t('无法读取旧版准备单'))
  }
  const { details, items, newItem, questions } = parsed ?? {}
  if (!['person', 'campus', 'appointment'].every((field) => typeof details?.[field] === 'string') ||
      !Array.isArray(items) || !items.every((item) => typeof item?.text === 'string' && typeof item.included === 'boolean') ||
      typeof newItem !== 'string' || !Array.isArray(questions) ||
      !questions.every((question) => typeof question === 'string')) {
    throw new Error(t('无法读取旧版准备单'))
  }
  const [date, time] = details.appointment.split('T')
  if (details.appointment && (!/^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?$/.test(details.appointment) ||
      !validAppointment(date, time))) {
    throw new Error(t('无法读取旧版预约时间'))
  }
  const convertedItems = items.map(({ text, included }) => makeItem(text, included))
  if (newItem.trim()) convertedItems.push(makeItem(newItem.trim()))
  return newSheet({
    title: null,
    subject_label: details.person.trim() || null,
    location: details.campus.trim() || null,
    appointment: date ? { date, time: time || null } : null,
    items: convertedItems,
    questions: questions.map((question) => question.trim()).filter(Boolean),
  }, Boolean(newItem.trim()))
}

export async function migrateLegacy(confirmedDigest) {
  const raw = readLegacyRaw()
  if (raw === null) return null
  const digest = legacyDigest(raw)
  const result = await transact(['metadata', 'sheets'], 'readwrite', async (tx) => {
    const metadata = tx.objectStore('metadata')
    const migrated = await readRequest(metadata.get(MIGRATION_KEY)) ?? []
    if (migrated.includes(digest)) return { recognized: true }
    if (migrated.length && confirmedDigest !== digest) return { pending: digest }
    const sheet = convertLegacy(raw)
    await readRequest(tx.objectStore('sheets').add(sheet))
    await readRequest(metadata.put([...migrated, digest], MIGRATION_KEY))
    return { imported: sheet.id }
  })
  if (!result?.pending) dropLegacyIfUnchanged(raw)
  return result
}
