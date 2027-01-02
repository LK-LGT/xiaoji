import { http } from './http'

export interface PersonalityPositionItem {
  code: string
  name: string
  active: boolean
  created_at: string | null
  entry_url: string
}

export interface PersonalityPositionsData {
  positions: PersonalityPositionItem[]
  general: { code: string; name: string; entry_url: string }
}

export interface PersonalitySubmissionRow {
  id: string
  created_at: string | null
  created_at_text: string
  name: string
  phone: string
  position_code: string
  position_name: string
  dominant: string
  dominant_text: string
  duration_ms: number | null
  duration_text: string
  counts: { D: number; I: number; S: number; C: number }
  counts_text: string
  report_url: string | null
  event_id: string | null
  feishu_status: 'sent' | 'pending' | 'dead' | string
  feishu_status_text: string
  feishu_error: string
  attempts: number
}

export interface PersonalitySubmissionsData {
  rows: PersonalitySubmissionRow[]
  total: number
  page: number
  pages: number
  page_size: number
  position: string
  positions: Array<{ code: string; name: string }>
}

const BASE = '/personality/admin'

export function fetchPersonalityPositions(): Promise<PersonalityPositionsData> {
  return http.get(`${BASE}/positions`) as unknown as Promise<PersonalityPositionsData>
}

export function createPersonalityPosition(name: string): Promise<{ position: PersonalityPositionItem }> {
  return http.post(`${BASE}/positions`, { name }) as unknown as Promise<{ position: PersonalityPositionItem }>
}

export function togglePersonalityPosition(code: string): Promise<{ position: PersonalityPositionItem }> {
  return http.post(`${BASE}/positions/${encodeURIComponent(code)}/toggle`) as unknown as Promise<{ position: PersonalityPositionItem }>
}

export function fetchPersonalitySubmissions(params: { position?: string; page?: number }): Promise<PersonalitySubmissionsData> {
  return http.get(`${BASE}/submissions`, { params }) as unknown as Promise<PersonalitySubmissionsData>
}

export function deletePersonalitySubmission(id: string): Promise<{ deleted: string }> {
  return http.delete(`${BASE}/submissions/${encodeURIComponent(id)}`) as unknown as Promise<{ deleted: string }>
}

export function retryPersonalityOutbox(eventId: string): Promise<{ event_id: string; status: string; error: string }> {
  return http.post(`${BASE}/outbox/${encodeURIComponent(eventId)}/retry`) as unknown as Promise<{ event_id: string; status: string; error: string }>
}

export async function fetchPersonalityQrBlob(code?: string): Promise<Blob> {
  const url = code ? `${BASE}/positions/${encodeURIComponent(code)}/qrcode.png` : `${BASE}/qrcode.png`
  return (await http.get(url, { responseType: 'blob' })) as unknown as Blob
}

export async function exportPersonalitySubmissionsCsv(position = ''): Promise<Blob> {
  return (await http.get(`${BASE}/submissions/export`, {
    params: position ? { position } : {},
    responseType: 'blob',
  })) as unknown as Blob
}
