import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { fetchEmail, confirmApply, setReminder, snoozeReminder, recordAction } from '../services/api';
import { Email } from '../types';

const priorityColors: Record<string, string> = {
  CRITICAL: 'bg-red-100 text-red-800',
  HIGH: 'bg-orange-100 text-orange-800',
  MEDIUM: 'bg-yellow-100 text-yellow-800',
  LOW: 'bg-green-100 text-green-800',
  INFO: 'bg-blue-100 text-blue-800',
};

export function EmailDetail() {
  const { id } = useParams<{ id: string }>();
  const [email, setEmail] = useState<Email | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState<string | null>(null);

  useEffect(() => {
    if (id) loadEmail();
  }, [id]);

  async function loadEmail() {
    try {
      setLoading(true);
      const data = await fetchEmail(parseInt(id!));
      setEmail(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load email');
    } finally {
      setLoading(false);
    }
  }

  async function handleConfirmApply(applied: boolean) {
    if (!email) return;
    setActionLoading('confirm');
    try {
      await confirmApply(email.id, applied);
      setEmail((prev) => prev ? { ...prev, status: applied ? 'PROCESSED' : 'CLASSIFIED' } : null);
      alert(applied ? 'Marked as applied!' : 'Marked as not applied');
    } catch (err) {
      alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
    } finally {
      setActionLoading(null);
    }
  }

  async function handleSetReminder(reminderType: 'calendar' | 'tasks', advanceMinutes: number) {
    if (!email) return;
    setActionLoading(`reminder-${reminderType}`);
    try {
      const res = await setReminder(email.id, advanceMinutes, reminderType);
      alert(`${reminderType} reminder: ${res.status} - ${res.event_id ? 'Event: ' + res.event_id : res.task_id ? 'Task: ' + res.task_id : 'No ID'}`);
    } catch (err) {
      alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
    } finally {
      setActionLoading(null);
    }
  }

  async function handleSnooze(reminderType: 'calendar' | 'tasks', snoozeMinutes: number) {
    if (!email) return;
    setActionLoading(`snooze-${reminderType}`);
    try {
      const res = await snoozeReminder(email.id, snoozeMinutes, reminderType);
      alert(`Snooze (${reminderType}): ${res.status} - ${res.message}`);
    } catch (err) {
      alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
    } finally {
      setActionLoading(null);
    }
  }

  async function handleAction(action: 'applied' | 'snooze_selected', reminderType: 'calendar' | 'tasks') {
    if (!email) return;
    setActionLoading(`action-${action}`);
    try {
      const res = await recordAction(email.id, action, reminderType);
      alert(`Action ${action}: ${res.status} - ${res.message}`);
    } catch (err) {
      alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
    } finally {
      setActionLoading(null);
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-4 border-blue-500 border-t-transparent" />
      </div>
    );
  }

  if (error || !email) {
    return (
      <div className="text-center py-12 text-red-600">
        <p>{error || 'Email not found'}</p>
        <Link to="/emails" className="mt-4 inline-block px-4 py-2 bg-blue-500 text-white rounded">
          Back to Emails
        </Link>
      </div>
    );
  }

  const extractedData = email.extracted_data || {};

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <Link to="/emails" className="text-blue-600 hover:text-blue-800 text-sm font-medium mb-2 inline-block">
            ← Back to Emails
          </Link>
          <h1 className="text-2xl font-bold text-gray-900">{email.subject}</h1>
        </div>
        <span className={`px-3 py-1 text-sm font-medium rounded-full ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}>
          {email.priority}
        </span>
      </div>

      {/* Meta Info */}
      <div className="bg-white rounded-lg shadow p-6 grid grid-cols-1 md:grid-cols-2 gap-4">
        <div>
          <p className="text-sm text-gray-500">From</p>
          <p className="font-medium text-gray-900">{email.sender}</p>
        </div>
        <div>
          <p className="text-sm text-gray-500">Received</p>
          <p className="font-medium text-gray-900">
            {email.received_at ? new Date(email.received_at).toLocaleString() : 'N/A'}
          </p>
        </div>
        <div>
          <p className="text-sm text-gray-500">Classification</p>
          <p className="font-medium text-gray-900 capitalize">{email.classification.toLowerCase()}</p>
        </div>
        <div>
          <p className="text-sm text-gray-500">Status</p>
          <p className="font-medium text-gray-900">{email.status}</p>
        </div>
        <div>
          <p className="text-sm text-gray-500">Deadline</p>
          <p className="font-medium text-gray-900">
            {email.deadline_date ? new Date(email.deadline_date).toLocaleString() : 'Not set'}
          </p>
        </div>
        <div>
          <p className="text-sm text-gray-500">Gmail Message ID</p>
          <p className="font-mono text-sm text-gray-600">{email.gmail_message_id}</p>
        </div>
      </div>

      {/* Extracted Data */}
      {Object.keys(extractedData).length > 0 && (
        <div className="bg-white rounded-lg shadow p-6">
          <h2 className="text-lg font-semibold text-gray-900 mb-4">Extracted Information</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Object.entries(extractedData).map(([key, value]) => (
              <div key={key} className="bg-gray-50 p-3 rounded">
                <p className="text-xs font-medium text-gray-500 uppercase tracking-wide">
                  {key.replace(/_/g, ' ')}
                </p>
                <p className="font-medium text-gray-900">{String(value)}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Email Body Preview */}
      {email.body_preview && (
        <div className="bg-white rounded-lg shadow p-6">
          <h2 className="text-lg font-semibold text-gray-900 mb-4">Email Preview</h2>
          <div className="prose max-w-none text-gray-700 whitespace-pre-wrap bg-gray-50 p-4 rounded">
            {email.body_preview}
          </div>
        </div>
      )}

      {/* Actions */}
      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">Actions</h2>

        <div className="space-y-6">
          {/* Application Confirmation */}
          <div className="p-4 border border-gray-200 rounded-lg">
            <h3 className="font-medium text-gray-900 mb-3">Application Status</h3>
            <div className="flex flex-wrap gap-3">
              <button
                onClick={() => handleConfirmApply(true)}
                disabled={actionLoading === 'confirm'}
                className="px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 disabled:opacity-50"
              >
                {actionLoading === 'confirm' ? 'Saving...' : '✅ I\'ve Applied'}
              </button>
              <button
                onClick={() => handleConfirmApply(false)}
                disabled={actionLoading === 'confirm'}
                className="px-4 py-2 bg-gray-200 text-gray-700 rounded-lg hover:bg-gray-300 disabled:opacity-50"
              >
                Not Applied
              </button>
            </div>
          </div>

          {/* Advance Reminders */}
          <div className="p-4 border border-gray-200 rounded-lg">
            <h3 className="font-medium text-gray-900 mb-3">Set Advance Reminder</h3>
            <p className="text-sm text-gray-500 mb-3">
              Choose when to be reminded before the deadline (user selects 3/2/1 day before, NOT at exact deadline)
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {[
                { label: '3 Days (4320 min)', minutes: 4320 },
                { label: '2 Days (2880 min)', minutes: 2880 },
                { label: '1 Day (1440 min)', minutes: 1440 },
              ].map((opt) => (
                <div key={opt.minutes} className="space-y-2">
                  <button
                    onClick={() => handleSetReminder('calendar', opt.minutes)}
                    disabled={actionLoading?.startsWith('reminder-')}
                    className="w-full px-3 py-2 bg-blue-50 text-blue-700 border border-blue-200 rounded-lg hover:bg-blue-100 disabled:opacity-50 text-sm"
                  >
                    📅 {opt.label}
                  </button>
                  <button
                    onClick={() => handleSetReminder('tasks', opt.minutes)}
                    disabled={actionLoading?.startsWith('reminder-')}
                    className="w-full px-3 py-2 bg-purple-50 text-purple-700 border border-purple-200 rounded-lg hover:bg-purple-100 disabled:opacity-50 text-sm"
                  >
                    ✅ {opt.label}
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* Snooze */}
          <div className="p-4 border border-gray-200 rounded-lg">
            <h3 className="font-medium text-gray-900 mb-3">Snooze Reminder</h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {[
                { label: '4 Hours (240 min)', minutes: 240 },
                { label: '1 Day (1440 min)', minutes: 1440 },
                { label: '2 Days (2880 min)', minutes: 2880 },
              ].map((opt) => (
                <div key={opt.minutes} className="space-y-2">
                  <button
                    onClick={() => handleSnooze('calendar', opt.minutes)}
                    disabled={actionLoading?.startsWith('snooze-')}
                    className="w-full px-3 py-2 bg-orange-50 text-orange-700 border border-orange-200 rounded-lg hover:bg-orange-100 disabled:opacity-50 text-sm"
                  >
                    📅 {opt.label}
                  </button>
                  <button
                    onClick={() => handleSnooze('tasks', opt.minutes)}
                    disabled={actionLoading?.startsWith('snooze-')}
                    className="w-full px-3 py-2 bg-amber-50 text-amber-700 border border-amber-200 rounded-lg hover:bg-amber-100 disabled:opacity-50 text-sm"
                  >
                    ✅ {opt.label}
                  </button>
                </div>
              ))}
            </div>
          </div>

          {/* Record Action */}
          <div className="p-4 border border-gray-200 rounded-lg">
            <h3 className="font-medium text-gray-900 mb-3">Record Action</h3>
            <div className="flex flex-wrap gap-3">
              <button
                onClick={() => handleAction('applied', 'calendar')}
                disabled={actionLoading?.startsWith('action-')}
                className="px-4 py-2 bg-green-600 text-white rounded-lg hover:bg-green-700 disabled:opacity-50"
              >
                {actionLoading === 'action-applied' ? 'Recording...' : '✅ Mark Applied'}
              </button>
              <button
                onClick={() => handleAction('snooze_selected', 'calendar')}
                disabled={actionLoading?.startsWith('action-')}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50"
              >
                {actionLoading === 'action-snooze_selected' ? 'Recording...' : '😴 Snooze Selected'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}