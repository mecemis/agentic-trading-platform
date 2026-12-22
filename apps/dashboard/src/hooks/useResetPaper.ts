import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';

/** Start the paper account over; every cached view of it is stale afterwards. */
export function useResetPaper() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.resetPaper(),
    onSuccess: () => {
      void queryClient.invalidateQueries();
    },
  });
}
