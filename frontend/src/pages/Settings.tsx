import { useEffect, useState } from 'react';
import { fetchSettings, updateSettings, googleOAuthStatus } from '../services/api';

interface Setting {
  key: string;
  label: string;
  description: string;
  type: 'text' | 'number' | 'boolean' | 'select';
  options?: string[];
  value: string;
  saving?: boolean;
}

const SETTING_DEFINITIONS: Setting[] = [
  {
    key: 'GMAIL_QUERY',
    label: 'Gmail Search Query',
    description: 'Gmail search query to fetch placement-related emails',
    type: 'text',
    value: '',
  },
  {
    key: 'GEMINI_API_KEY',
    label: 'Gemini API Key',
    description: 'API key for Google Gemini AI (used for email classification)',
    type: 'text',
    value: '',
  },
  {
    key: 'GEMINI_MODEL',
    label: 'Gemini Model',
    description: 'Gemini model to use for classification',
    type: 'select',
    options: ['gemini-1.5-flash', 'gemini-1.5-pro', 'gemini-2.0-flash-exp'],
    value: '',
  },
  {
    key: 'DIGEST_RECIPIENT_EMAIL',
    label: 'Digest Recipient Email',
    description: 'Email address to send daily digest summaries',
    type: 'text',
    value: '',
  },
  {
    key: 'DIGEST_SEND_TIME',
    label: 'Digest Send Time',
    description: 'Time to send daily digest (HH:MM format, 24-hour)',
    type: 'text',
    value: '',
  },
  {
    key: 'DEFAULT_ADVANCE_DAYS',
    label: 'Default Advance Reminder Days',
    description: 'Default number of days before deadline for advance reminders (1, 2, or 3)',
    type: 'select',
    options: ['1', '2', '3'],
    value: '',
  },
  {
    key: 'DEFAULT_REMINDER_TYPE',
    label: 'Default Reminder Type',
    description: 'Default reminder type for new deadlines',
    type: 'select',
    options: ['calendar', 'tasks'],
    value: '',
  },
  {
    key: 'MAX_EMAILS_PER_FETCH',
    label: 'Max Emails Per Fetch',
    description: 'Maximum number of emails to process in a single fetch',
    type: 'number',
    value: '',
  },
  {
    key: 'FETCH_INTERVAL_MINUTES',
    label: 'Fetch Interval (Minutes)',
    description: 'How often to automatically fetch new emails (0 to disable)',
    type: 'number',
    value: '',
  },
];

export function Settings() {
  const [settings, setSettings] = useState<Setting[]>(SETTING_DEFINITIONS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [savedKeys, setSavedKeys] = useState<Set<string>>(new Set());
  const [oauthLoading, setOauthLoading] = useState(false);
  const [oauthStatus, setOauthStatus] = useState<any>(null);

  useEffect(() => {
    loadSettings();
  }, []);

  async function loadSettings() {
    try {
      setLoading(true);
      const res = await fetchSettings();
      setSettings(prev => prev.map(s => ({
        ...s,
        value: res[s.key] !== undefined && res[s.key] !== null ? String(res[s.key]) : s.value,
      })));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load settings');
    } finally {
      setLoading(false);
    }
  }

  async function handleSave(key: string, value: string) {
    setSettings(prev => prev.map(s => s.key === key ? { ...s, saving: true } : s));
    try {
      await updateSettings(key, value);
      setSavedKeys(prev => new Set([...prev, key]));
      setTimeout(() => setSavedKeys(prev => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      }), 2000);
    } catch (err) {
      alert(`Failed to save: ${err instanceof Error ? err.message : 'Unknown error'}`);
    } finally {
      setSettings(prev => prev.map(s => s.key === key ? { ...s, saving: false } : s));
    }
  }

  function handleChange(key: string, value: string) {
    setSettings(prev => prev.map(s => s.key === key ? { ...s, value } : s));
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-4 border-blue-500 border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="text-center py-12 text-red-600">
        <p>Error: {error}</p>
        <button onClick={loadSettings} className="mt-4 px-4 py-2 bg-blue-500 text-white rounded">
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="max-w-3xl mx-auto space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Settings</h1>
        <p className="text-gray-500 mt-1">Configure Gmail Agent behavior and integrations</p>
      </div>

      {/* Gmail & AI Configuration */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">📧</span>
          Gmail & AI Configuration
        </h2>
        <div className="space-y-6">
          <SettingField
            setting={settings.find(s => s.key === 'GMAIL_QUERY')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'GMAIL_QUERY')?.saving}
            isSaved={savedKeys.has('GMAIL_QUERY')}
          />
          <SettingField
            setting={settings.find(s => s.key === 'GEMINI_API_KEY')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'GEMINI_API_KEY')?.saving}
            isSaved={savedKeys.has('GEMINI_API_KEY')}
            maskValue
          />
          <SettingField
            setting={settings.find(s => s.key === 'GEMINI_MODEL')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'GEMINI_MODEL')?.saving}
            isSaved={savedKeys.has('GEMINI_MODEL')}
          />
        </div>
      </section>

      {/* Digest Configuration */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">📬</span>
          Daily Digest
        </h2>
        <div className="space-y-6">
          <SettingField
            setting={settings.find(s => s.key === 'DIGEST_RECIPIENT_EMAIL')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'DIGEST_RECIPIENT_EMAIL')?.saving}
            isSaved={savedKeys.has('DIGEST_RECIPIENT_EMAIL')}
          />
          <SettingField
            setting={settings.find(s => s.key === 'DIGEST_SEND_TIME')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'DIGEST_SEND_TIME')?.saving}
            isSaved={savedKeys.has('DIGEST_SEND_TIME')}
          />
        </div>
      </section>

      {/* Reminder Defaults */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">⏰</span>
          Reminder Defaults
        </h2>
        <p className="text-sm text-gray-500 mb-4">
          User selects advance reminder timing (3/2/1 day before deadline), NOT at exact deadline.
        </p>
        <div className="space-y-6">
          <SettingField
            setting={settings.find(s => s.key === 'DEFAULT_ADVANCE_DAYS')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'DEFAULT_ADVANCE_DAYS')?.saving}
            isSaved={savedKeys.has('DEFAULT_ADVANCE_DAYS')}
          />
          <SettingField
            setting={settings.find(s => s.key === 'DEFAULT_REMINDER_TYPE')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'DEFAULT_REMINDER_TYPE')?.saving}
            isSaved={savedKeys.has('DEFAULT_REMINDER_TYPE')}
          />
        </div>
      </section>

      {/* Processing Configuration */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">⚙️</span>
          Processing Configuration
        </h2>
        <div className="space-y-6">
          <SettingField
            setting={settings.find(s => s.key === 'MAX_EMAILS_PER_FETCH')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'MAX_EMAILS_PER_FETCH')?.saving}
            isSaved={savedKeys.has('MAX_EMAILS_PER_FETCH')}
          />
          <SettingField
            setting={settings.find(s => s.key === 'FETCH_INTERVAL_MINUTES')!}
            onChange={handleChange}
            onSave={handleSave}
            isSaving={settings.find(s => s.key === 'FETCH_INTERVAL_MINUTES')?.saving}
            isSaved={savedKeys.has('FETCH_INTERVAL_MINUTES')}
          />
        </div>
      </section>

      {/* Google OAuth Configuration */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">🔐</span>
          Google OAuth (Calendar & Tasks)
        </h2>
        <p className="text-sm text-gray-500 mb-4">
          Connect Google Calendar and Tasks to enable advance reminders and snooze functionality.
          Requires calendar.events and tasks scopes.
        </p>
        <div className="flex flex-wrap gap-4 items-center">
          <button
            onClick={async () => {
              try {
                window.location.href = '/api/auth/google/start';
              } catch (err) {
                alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
              }
            }}
            className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700"
            disabled={oauthLoading}
          >
            {oauthLoading ? 'Connecting...' : 'Connect Google Account'}
          </button>
          <button
            onClick={async () => {
              setOauthLoading(true);
              try {
                const status = await googleOAuthStatus();
                setOauthStatus(status);
              } catch (err) {
                alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
              } finally {
                setOauthLoading(false);
              }
            }}
            className="px-4 py-2 bg-gray-600 text-white rounded-lg hover:bg-gray-700"
            disabled={oauthLoading}
          >
            Check Status
          </button>
        </div>
        {oauthStatus && (
          <div className="mt-4 p-4 bg-gray-50 rounded-lg text-sm">
            <pre className="text-gray-700">{JSON.stringify(oauthStatus, null, 2)}</pre>
          </div>
        )}
      </section>

      {/* Actions */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">🔧</span>
          Actions
        </h2>
        <div className="flex flex-wrap gap-4">
          <button
            onClick={async () => {
              try {
                const res = await fetch('/api/process-emails', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json', 'X-API-Key': 'demo-key' },
                  body: JSON.stringify({ max_results: 50 }),
                });
                const data = await res.json();
                alert(`Processed: ${data.unique_processed} new, ${data.saved} saved, ${data.failed} failed`);
              } catch (err) {
                alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
              }
            }}
            className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700"
          >
            Fetch & Process Emails Now
          </button>
          <button
            onClick={async () => {
              try {
                const res = await fetch('/api/digest/send', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json', 'X-API-Key': 'demo-key' },
                });
                const data = await res.json();
                alert(`Digest: ${data.message}`);
              } catch (err) {
                alert(`Failed: ${err instanceof Error ? err.message : 'Unknown error'}`);
              }
            }}
            className="px-4 py-2 bg-purple-600 text-white rounded-lg hover:bg-purple-700"
          >
            Send Test Digest
          </button>
        </div>
      </section>

      {/* Info */}
      <section className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4 flex items-center gap-2">
          <span className="text-xl">ℹ️</span>
          Information
        </h2>
        <div className="space-y-2 text-sm text-gray-600">
          <p><strong>Zero-Budget Mode:</strong> This agent uses only free Google services (Calendar, Tasks, Gmail).</p>
          <p><strong>Advance Reminders:</strong> Users choose 3, 2, or 1 day before deadline (4320/2880/1440 minutes).</p>
          <p><strong>Application Channels:</strong> 7 types detected - neopat, company_portal, google_form, email, both, external, unclear.</p>
          <p><strong>Dual Portal Check:</strong> When both Neopat and company portal mentioned, both are checked.</p>
          <p><strong>Snooze Options:</strong> 4 hours (240 min), 1 day (1440 min), 2 days (2880 min).</p>
          <p><strong>Actions:</strong> "applied" or "snooze_selected" recorded per reminder channel.</p>
        </div>
      </section>
    </div>
  );
}

interface SettingFieldProps {
  setting: Setting;
  onChange: (key: string, value: string) => void;
  onSave: (key: string, value: string) => Promise<void>;
  isSaving?: boolean;
  isSaved?: boolean;
  maskValue?: boolean;
}

function SettingField({ setting, onChange, onSave, isSaving, isSaved, maskValue }: SettingFieldProps) {
  return (
    <div className="space-y-2">
      <label className="block text-sm font-medium text-gray-700">{setting.label}</label>
      <p className="text-sm text-gray-500">{setting.description}</p>
      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        {setting.type === 'select' ? (
          <select
            value={setting.value}
            onChange={(e) => onChange(setting.key, e.target.value)}
            className="flex-1 px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
            disabled={isSaving}
          >
            {setting.options?.map(opt => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
        ) : setting.type === 'number' ? (
          <input
            type="number"
            value={setting.value}
            onChange={(e) => onChange(setting.key, e.target.value)}
            className="flex-1 px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
            disabled={isSaving}
          />
        ) : setting.type === 'boolean' ? (
          <label className="flex items-center gap-2 cursor-pointer">
            <input
              type="checkbox"
              checked={setting.value === 'true'}
              onChange={(e) => onChange(setting.key, e.target.checked ? 'true' : 'false')}
              className="w-4 h-4 text-blue-600 border-gray-300 rounded focus:ring-blue-500"
              disabled={isSaving}
            />
            <span className="text-sm text-gray-700">Enabled</span>
          </label>
        ) : (
          <input
            type={maskValue ? 'password' : 'text'}
            value={setting.value}
            onChange={(e) => onChange(setting.key, e.target.value)}
            className="flex-1 px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
            disabled={isSaving}
            placeholder="Enter value..."
          />
        )}
        <div className="flex items-center gap-3 sm:flex-none">
          {isSaving && <span className="text-sm text-blue-600 animate-pulse">Saving...</span>}
          {isSaved && !isSaving && <span className="text-sm text-green-600">✓ Saved</span>}
          {!isSaving && !isSaved && (
            <button
              onClick={() => onSave(setting.key, setting.value)}
              className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 text-sm disabled:opacity-50"
              disabled={!setting.value.trim()}
            >
              Save
            </button>
          )}
        </div>
      </div>
    </div>
  );
}