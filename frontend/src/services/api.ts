import type { Email, EmailListResponse, DigestPreview } from '../types';

const API_BASE = '/api';
const API_KEY = 'demo-key';

async function fetchApi<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const response = await fetch(`${API_BASE}${endpoint}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'X-API-Key': API_KEY,
      ...options.headers,
    },
  });

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Unknown error' }));
    throw new Error(error.detail || `HTTP ${response.status}`);
  }

  return response.json();
}

// Health
export async function healthCheck(): Promise<{ status: string; service: string }> {
  return fetchApi('/healthz');
}

export async function healthCheckAuth(): Promise<{ status: string; service: string; api_key_verified: boolean }> {
  return fetchApi('/health');
}

// Emails
export async function fetchEmails(params?: {
  skip?: number;
  limit?: number;
  status_filter?: string;
}): Promise<EmailListResponse> {
  const search = new URLSearchParams();
  if (params?.skip) search.set('skip', String(params.skip));
  if (params?.limit) search.set('limit', String(params.limit));
  if (params?.status_filter) search.set('status_filter', params.status_filter);
  const query = search.toString();
  return fetchApi(`/emails${query ? `?${query}` : ''}`);
}

export async function fetchEmail(id: number): Promise<Email> {
  return fetchApi(`/emails/${id}`);
}

export async function reclassifyEmail(id: number, classification: string): Promise<{ id: number; new_classification: string; updated_at: string }> {
  return fetchApi(`/emails/${id}/reclassify`, {
    method: 'POST',
    body: JSON.stringify({ new_classification: classification }),
  });
}

// Dead Letter
export async function fetchDeadLetter(): Promise<{ total: number; dead_letter: any[] }> {
  return fetchApi('/dead-letter');
}

export async function retryDeadLetter(id: number): Promise<{ id: number; new_retry_count: number; status: string }> {
  return fetchApi(`/dead-letter/retry/${id}`, { method: 'POST' });
}

// Digest
export async function fetchDigestPreview(): Promise<{ digest_preview: DigestPreview; generated_at: string }> {
  return fetchApi('/digest/preview');
}

export async function sendDigest(): Promise<{ status: string; total_emails: number; message: string }> {
  return fetchApi('/digest/send', { method: 'POST' });
}

// Application Channels & Reminders
export async function confirmApply(email_id: number, applied: boolean): Promise<{ status: string; email_id: number; confirmed_at?: string }> {
  return fetchApi('/confirm-apply', {
    method: 'POST',
    body: JSON.stringify({ email_id, applied }),
  });
}

export async function setReminder(
  email_id: number,
  advance_minutes: number,
  reminder_type: 'calendar' | 'tasks'
): Promise<{ status: string; reminder_type: string; event_id?: string | null; task_id?: string | null; email_id: number }> {
  return fetchApi('/set-reminder', {
    method: 'POST',
    body: JSON.stringify({ email_id, advance_minutes, reminder_type }),
  });
}

export async function snoozeReminder(
  email_id: number,
  snooze_minutes: number,
  reminder_type: 'calendar' | 'tasks'
): Promise<{ status: string; message: string; reminder_type: string; snooze_minutes: number }> {
  return fetchApi('/snooze', {
    method: 'POST',
    body: JSON.stringify({ email_id, snooze_minutes, reminder_type }),
  });
}

export async function recordAction(
  email_id: number,
  action: 'applied' | 'snooze_selected',
  reminder_type: 'calendar' | 'tasks'
): Promise<{ status: string; message: string; action: string; channel_status: string }> {
  return fetchApi('/action', {
    method: 'POST',
    body: JSON.stringify({ email_id, action, reminder_type }),
  });
}

// Email Processing
export async function processEmails(max_results: number = 50): Promise<{
  status: string;
  total_fetched: number;
  unique_processed: number;
  saved: number;
  failed: number;
  classifications: Record<string, number>;
  priority: Record<string, number>;
}> {
  return fetchApi('/process-emails', {
    method: 'POST',
    body: JSON.stringify({ max_results }),
  });
}

// Settings
export async function fetchSettings(): Promise<Record<string, any>> {
  return fetchApi('/settings');
}

export async function updateSettings(key: string, value: string): Promise<{ key: string; value_encrypted: string | null; updated_at: string }> {
  return fetchApi('/settings', {
    method: 'PUT',
    body: JSON.stringify({ key, value }),
  });
}

// Google OAuth
export async function googleOAuthStart(): Promise<void> {
  // This redirects the browser, so we don't use fetchApi
  window.location.href = '/api/auth/google/start';
}

export async function googleOAuthStatus(): Promise<{ configured: boolean; has_refresh_token: boolean; access_token_valid: boolean }> {
  return fetchApi('/auth/google/status');
}

// Tasks
export async function createTask(title: string, due: string, notes: string = ''): Promise<{ status: string; task_id: string }> {
  return fetchApi('/notify/tasks', {
    method: 'POST',
    body: JSON.stringify({ title, due, notes }),
  });
}

export async function createCalendarEvent(title: string, deadline: string, advance_minutes: number, description: string = ''): Promise<{ status: string; event_id: string }> {
  return fetchApi('/notify/calendar', {
    method: 'POST',
    body: JSON.stringify({ title, deadline, advance_minutes, description }),
  });
}