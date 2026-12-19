import { authFetch } from '../api';

export async function verifyExportIntegrity(file) {
  const formData = new FormData();
  formData.append('file', file);

  const response = await authFetch('/api/v1/exports/verify-integrity', {
    method: 'POST',
    body: formData,
  });

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `Verification failed (HTTP ${response.status})`);
  }
  return data;
}
