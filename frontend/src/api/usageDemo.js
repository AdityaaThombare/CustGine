import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api from './client'

export const useUsageDemo = () => useQuery({
  queryKey: ['usage-demo'],
  queryFn: () => api.get('/api/usage-demo/').then((response) => response.data),
  refetchInterval: (query) => {
    const status = query.state.data?.session?.status
    return status === 'RUNNING' || status === 'PAUSED' ? 1200 : 5000
  },
  refetchOnWindowFocus: true,
})

export const useStartUsageDemo = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.post('/api/usage-demo/').then((response) => response.data),
    onSuccess: (data) => {
      queryClient.setQueryData(['usage-demo'], data)
      queryClient.invalidateQueries()
    },
  })
}

export const useControlUsageDemo = () => {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (action) => api.post('/api/usage-demo/control/', { action }).then((response) => response.data),
    onSuccess: (data) => {
      queryClient.setQueryData(['usage-demo'], data)
      queryClient.invalidateQueries()
    },
  })
}
