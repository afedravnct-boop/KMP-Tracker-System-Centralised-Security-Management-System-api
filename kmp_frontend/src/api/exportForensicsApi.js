import { authFetch } from '../api';

export const MAX_FORENSIC_FILE_BYTES = 75 * 1024 * 1024; // 75 MB (matches backend cap)

/**
 * Verifies any uploaded document (Excel, Word, PowerPoint, PDF, ODF, RTF, text, image,
 * or plain/AES-256 encrypted ZIP folder) against `/api/v1/exports/verify-integrity`.
 *
 * @param {File} file - Selected file (any extension; backend inspects raw bytes).
 * @param {string | { zipPassword?: string, signal?: AbortSignal }} [options] - Optional ZIP password
 *   (e.g., officer Force Number for KMP AES-256 exports) or options object.
 */
export async function verifyExportIntegrity(file, options = {}) {
  if (!file) {
    throw new Error('Please select a file or ZIP archive to verify.');
  }

  if (typeof file.size === 'number' && file.size > MAX_FORENSIC_FILE_BYTES) {
    const mb = (file.size / (1024 * 1024)).toFixed(1);
    throw new Error(`File is too large (${mb} MB). Maximum forensic verification size is 75 MB.`);
  }

  const normalizedOpts =
    typeof options === 'string' ? { zipPassword: options } : options || {};
  const zipPassword = String(normalizedOpts.zipPassword || '').trim();

  const formData = new FormData();
  formData.append('file', file);
  if (zipPassword) {
    formData.append('zip_password', zipPassword);
  }

  const fetchOptions = {
    method: 'POST',
    body: formData,
  };
  if (normalizedOpts.signal) {
    fetchOptions.signal = normalizedOpts.signal;
  }

  const response = await authFetch('/api/v1/exports/verify-integrity', fetchOptions);

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `Verification failed (HTTP ${response.status})`);
  }
  return data;
}
