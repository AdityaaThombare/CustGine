import { useMutation, useQueryClient } from '@tanstack/react-query'
import api from './client'

export const useCreateDeclaration = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data) => api.post('/api/declarations/', data).then(r => r.data),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ['shipment', vars.shipment] })
      qc.invalidateQueries({ queryKey: ['shipments'] })
    }
  })
}

export const useSuggestHSCode = () => useMutation({
  mutationFn: (description) =>
    api.post('/api/ml-tools/suggest_hs_code/', { product_description: description }).then(r => r.data)
})
