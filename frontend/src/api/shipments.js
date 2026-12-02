import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api from './client'

export const useShipments = (params = {}) => useQuery({
  queryKey: ['shipments', params],
  queryFn: () => api.get('/api/shipments/', { params }).then(r => r.data)
})

export const useHSCodes = ({ enabled = true } = {}) => useQuery({
  queryKey: ['hs-codes'],
  enabled,
  staleTime: 5 * 60 * 1000,
  queryFn: async () => {
    const rows = []
    let page = 1
    while (page <= 20) {
      const { data } = await api.get('/api/hs-codes/', { params: { page } })
      rows.push(...(Array.isArray(data) ? data : data.results || []))
      if (Array.isArray(data) || !data.next) break
      page += 1
    }
    return rows
  },
})

export const useShipment = (id) => useQuery({
  queryKey: ['shipment', id],
  queryFn: () => api.get(`/api/shipments/${id}/`).then(r => r.data),
  enabled: !!id
})

export const useCreateShipment = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data) => api.post('/api/shipments/', data).then(r => r.data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['shipments'] })
  })
}
