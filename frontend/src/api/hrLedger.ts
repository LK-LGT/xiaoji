import { http } from './http'

export interface HrLedgerTableMeta {
  tableId: string
  name: string
  sortOrder: number
  columns: string[]
  recordCount: number
  lastSyncedAt: string | null
  lastError: string
}

export interface HrLedgerRecordItem {
  recordId: string
  fields: Record<string, string>
}

export interface HrLedgerTableDetail {
  tableId: string
  name: string
  columns: string[]
  records: HrLedgerRecordItem[]
  total: number
  pageNo: number
  pageSize: number
  lastSyncedAt: string | null
  lastError: string
}

export interface HrLedgerSyncSummary {
  status: 'ok' | 'partial' | 'error'
  syncedAt: string
  tableCount: number
  okCount: number
  failedCount: number
  totalRecords: number
  tables: Array<{
    tableId: string
    name: string
    status: string
    recordCount: number
    columnCount: number
    error: string
  }>
}

export const getHrLedgerTables = () =>
  http.get<unknown, { tables: HrLedgerTableMeta[] }>('/hr-ledger/tables')

export const getHrLedgerTable = (tableId: string, params: Record<string, unknown>) =>
  http.get<unknown, HrLedgerTableDetail>(`/hr-ledger/tables/${tableId}`, { params })

export const syncHrLedger = () =>
  http.post<unknown, HrLedgerSyncSummary>('/hr-ledger/sync', undefined, { timeout: 120000 })
