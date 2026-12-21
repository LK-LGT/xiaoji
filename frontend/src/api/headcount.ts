import { http } from './http'

export interface PageResult<T> {
  records: T[]
  total: number
  pageNo: number
  pageSize: number
}

export interface HeadcountDepartmentOption {
  id: string
  name: string
  parentId: string
}

export interface HeadcountRequestOptions {
  departments: HeadcountDepartmentOption[]
  canSubmit: boolean
  canApprove: boolean
}

export interface HeadcountApprovalItem {
  id: string
  action: string
  actionLabel: string
  operatorId: string
  operatorName: string
  comment: string
  createdAt: string
}

export interface HeadcountRequestItem {
  id: string
  requestNo: string
  departmentId: string
  departmentName: string
  position: string
  headcount: number
  reason: string
  requirements: string
  expectedOn: string | null
  priority: 'normal' | 'urgent'
  status: 'pending' | 'approved' | 'rejected' | 'cancelled'
  applicantId: string
  applicantName: string
  decidedBy: string | null
  decidedByName: string
  decidedAt: string | null
  createdAt: string
  updatedAt: string
  canApprove: boolean
  canCancel: boolean
  approvals?: HeadcountApprovalItem[]
}

export interface HeadcountRequestCreatePayload {
  departmentId: string
  position: string
  headcount: number
  reason: string
  requirements?: string
  expectedOn?: string | null
  priority?: 'normal' | 'urgent'
}

export const getHeadcountRequestOptions = () =>
  http.get<unknown, HeadcountRequestOptions>('/headcount-requests/options')

export const listHeadcountRequests = (params: Record<string, unknown>) =>
  http.get<unknown, PageResult<HeadcountRequestItem>>('/headcount-requests', { params })

export const getHeadcountRequest = (id: string) =>
  http.get<unknown, HeadcountRequestItem>(`/headcount-requests/${id}`)

export const createHeadcountRequest = (data: HeadcountRequestCreatePayload) =>
  http.post<unknown, HeadcountRequestItem>('/headcount-requests', data)

export const approveHeadcountRequest = (id: string, comment?: string) =>
  http.post<unknown, HeadcountRequestItem>(`/headcount-requests/${id}/approve`, { comment })

export const rejectHeadcountRequest = (id: string, comment: string) =>
  http.post<unknown, HeadcountRequestItem>(`/headcount-requests/${id}/reject`, { comment })

export const cancelHeadcountRequest = (id: string) =>
  http.post<unknown, HeadcountRequestItem>(`/headcount-requests/${id}/cancel`)
