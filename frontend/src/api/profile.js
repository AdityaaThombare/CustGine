import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api from './client'

export const useProfile = () => useQuery({
  queryKey: ['profile'],
  queryFn: () => api.get('/api/profile/').then(r => r.data),
  staleTime: 5 * 60 * 1000
})

export const useUpdateProfile = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data) => api.patch('/api/profile/', data).then(r => r.data),
    onSuccess: (updatedData) => {
      qc.setQueryData(['profile'], updatedData)
      try {
        const currentUser = JSON.parse(localStorage.getItem('user') || '{}')
        const merged = { ...currentUser, ...updatedData }
        localStorage.setItem('user', JSON.stringify(merged))
      } catch {
        // no-op
      }
    }
  })
}
