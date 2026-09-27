import { useQuery } from '@tanstack/react-query'
import api from './client'

export const useShipmentStats = () => useQuery({
  queryKey: ['stats', 'shipments'],
  queryFn: () => api.get('/api/statistics/shipments/').then(r => r.data)
})

export const useRiskStats = () => useQuery({
  queryKey: ['stats', 'risk'],
  queryFn: () => api.get('/api/statistics/risk/').then(r => r.data)
})

export const usePaymentStats = () => useQuery({
  queryKey: ['stats', 'payments'],
  queryFn: () => api.get('/api/statistics/payments/').then(r => r.data)
})

export const usePerformanceMetrics = () => useQuery({
  queryKey: ['stats', 'performance'],
  queryFn: () => api.get('/api/statistics/performance/').then(r => r.data)
})
