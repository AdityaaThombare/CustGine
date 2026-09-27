import { useQuery } from '@tanstack/react-query'
import api from './client'

export const useMLLogs = (params = {}) => useQuery({
  queryKey: ['ml-logs', params],
  queryFn: () => api.get('/api/ml-prediction-logs/', { params }).then(r => r.data)
})

export const useAuditLogs = (params = {}, enabled = true) => useQuery({
  queryKey: ['audit-logs', params],
  queryFn: () => api.get('/api/audit-logs/', { params }).then(r => r.data),
  enabled
})
