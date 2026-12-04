import { useEffect, useState } from 'react';
import { fetchEmails } from '../services/api';
import { Email } from '../types';

export function Tasks() {
  const [emails, setEmails] = useState<Email[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filterStatus, setFilterStatus] = useState<string>('');
  const [filterPriority, setFilterPriority] = useState<string>('');
  const [showCreateModal, setShowCreateModal] = useState(false);

  useEffect(() => {
    loadEmails();
  }, []);

  async function loadEmails() {
    try {
      setLoading(true);
      const res = await fetchEmails({ limit: 200 });
      // Get emails with deadlines that relate to tasks
      const withDeadlines = res.emails.filter(e => e.deadline_date && e.status !== 'ARCHIVED');
      setEmails(withDeadlines);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load emails');
    } finally {
      setLoading(false);
    }
  }

  const filteredEmails = emails.filter((email) => {
    if (filterStatus && email.status !== filterStatus) return false;
    if (filterPriority && email.priority !== filterPriority) return false;
    return true;
  });

  const now = new Date();
  const getDaysUntil = (deadline: string) => {
    const diff = new Date(deadline).getTime() - now.getTime();
    return Math.ceil(diff / (1000 * 60 * 60 * 24));
  };

  const priorityColors: Record<string, string> = {
    CRITICAL: 'bg-red-100 text-red-800 border-red-200',
    HIGH: 'bg-orange-100 text-orange-800 border-orange-200',
    MEDIUM: 'bg-yellow-100 text-yellow-800 border-yellow-200',
    LOW: 'bg-green-100 text-green-800 border-green-200',
    INFO: 'bg-blue-100 text-blue-800 border-blue-200',
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-screen">
        <div className="animate-spin rounded-full h-12 w-12 border-4 border-blue-500 border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex items-center justify-center h-screen">
        <div className="text-center py-12 text-red-600">
          <p>Error: {error}</p>
          <button onClick={loadEmails} className="mt-4 px-4 py-2 bg-blue-500 text-white rounded">
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="h-screen flex flex-col">
      {/* Header - Full width */}
      <div className="bg-white border-b border-gray-200 px-6 py-4">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold text-gray-900">Application Tasks</h1>
            <p className="text-gray-500">{filteredEmails.length} opportunities with deadlines</p>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => setShowCreateModal(true)}
              className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors"
            >
              + Create Reminder
            </button>
            <div className="flex items-center gap-2">
              <select
                value={filterPriority}
                onChange={(e) => setFilterPriority(e.target.value)}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500"
              >
                <option value="">All Priorities</option>
                {Object.keys(priorityColors).map(p => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
              <select
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value)}
                className="px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500"
              >
                <option value="">All Statuses</option>
                <option value="NEW">NEW</option>
                <option value="CLASSIFIED">CLASSIFIED</option>
                <option value="PROCESSED">PROCESSED</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      {/* Task List - Scrollable content area */}
      <div className="flex-1 overflow-y-auto p-6 bg-gray-50">
        {filteredEmails.length === 0 ? (
          <div className="text-center py-12 text-gray-500">
            <p>No deadlines found</p>
          </div>
        ) : (
          <div className="space-y-3">
            {filteredEmails.map((email) => {
              const daysUntil = getDaysUntil(email.deadline_date!);
              const isOverdue = daysUntil < 0;
              const isUrgent = daysUntil <= 3 && daysUntil >= 0;

              return (
                <div
                  key={email.id}
                  className={`bg-white rounded-lg shadow-sm p-4 hover:shadow-md transition-shadow ${isOverdue ? 'border-l-4 border-red-500' : isUrgent ? 'border-l-4 border-orange-500' : 'border-l-4 border-green-500'}`}
                >
                  <div className="flex items-start justify-between">
                    <div className="flex-1">
                      <div className="flex items-center gap-3 mb-2">
                        <span className={`px-2 py-0.5 text-xs font-medium rounded-full ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}>
                          {email.priority}
                        </span>
                        <span className="text-xs text-gray-500">{email.status}</span>
                      </div>
                      <h3 className="font-medium text-gray-900 mb-1">{email.subject}</h3>
                      <p className="text-sm text-gray-500 mb-2">{email.sender}</p>
                      <div className="flex items-center gap-4 text-sm text-gray-500">
                        <span className={isOverdue ? 'text-red-600 font-medium' : isUrgent ? 'text-orange-600 font-medium' : 'text-gray-500'}>
                          📅 {new Date(email.deadline_date!).toLocaleDateString('en-US', {
                            weekday: 'short',
                            month: 'short',
                            day: 'numeric',
                            year: 'numeric',
                          })}
                          {isOverdue && ` (OVERDUE by ${Math.abs(daysUntil)}d)`}
                          {isUrgent && !isOverdue && ` (in ${daysUntil}d)`}
                        </span>
                        <button
                          onClick={() => {
                            // Set reminder logic would go here
                            console.log('Set reminder for:', email.id);
                          }}
                          className="text-blue-600 hover:text-blue-800 text-sm font-medium"
                        >
                          Set Reminder
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Create Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50">
          <div className="bg-white rounded-lg p-6 w-full max-w-md">
            <h2 className="text-xl font-bold mb-4">Create Google Task</h2>
            <div className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">Title</label>
                <input
                  type="text"
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500"
                  placeholder="Task title..."
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">Due Date</label>
                <input
                  type="datetime-local"
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700 mb-1">Notes</label>
                <textarea
                  rows={3}
                  className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500"
                  placeholder="Additional notes..."
                />
              </div>
            </div>
            <div className="flex justify-end gap-3 mt-6">
              <button
                onClick={() => setShowCreateModal(false)}
                className="px-4 py-2 text-gray-700 bg-gray-100 rounded-lg hover:bg-gray-200"
              >
                Cancel
              </button>
              <button
                onClick={() => setShowCreateModal(false)}
                className="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700"
              >
                Create Task
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}