import { useQuery } from '@tanstack/react-query'
import api from './client'

export const useClearanceByPort = () => useQuery({
  queryKey: ['analytics', 'clearance_by_port'],
  queryFn: () => api.get('/api/analytics/clearance_time_by_port/').then(r => r.data)
})

export const useDutyRevenue = () => useQuery({
  queryKey: ['analytics', 'duty_revenue'],
  queryFn: () => api.get('/api/analytics/duty_revenue_by_month/').then(r => r.data)
})

export const useFlaggedShipments = () => useQuery({
  queryKey: ['analytics', 'flagged'],
  queryFn: () => api.get('/api/analytics/flagged_shipments/').then(r => r.data)
})
