import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api from './client'

export const useShipments = (params = {}) => useQuery({
  queryKey: ['shipments', params],
  queryFn: () => api.get('/api/shipments/', { params }).then(r => r.data)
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
