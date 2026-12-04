import { useEffect, useState } from 'react';
import { fetchEmails } from '../services/api';
import { Email } from '../types';

const priorityColors: Record<string, string> = {
  CRITICAL: 'bg-red-100 text-red-800 border-red-200',
  HIGH: 'bg-orange-100 text-orange-800 border-orange-200',
  MEDIUM: 'bg-yellow-100 text-yellow-800 border-yellow-200',
  LOW: 'bg-green-100 text-green-800 border-green-200',
  INFO: 'bg-blue-100 text-blue-800 border-blue-200',
};

export function Deadlines() {
  const [emails, setEmails] = useState<Email[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<'list' | 'calendar'>('list');
  const [filterPriority, setFilterPriority] = useState<string>('');
  const [filterStatus, setFilterStatus] = useState<string>('');

  useEffect(() => {
    loadEmails();
  }, []);

  async function loadEmails() {
    try {
      setLoading(true);
      const res = await fetchEmails({ limit: 200 });
      const withDeadlines = res.emails.filter(e => e.deadline_date);
      setEmails(withDeadlines);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load deadlines');
    } finally {
      setLoading(false);
    }
  }

  const filteredEmails = emails.filter((email) => {
    if (filterPriority && email.priority !== filterPriority) return false;
    if (filterStatus && email.status !== filterStatus) return false;
    return true;
  });

  const sortedEmails = [...filteredEmails].sort((a, b) => {
    if (!a.deadline_date) return 1;
    if (!b.deadline_date) return -1;
    return new Date(a.deadline_date).getTime() - new Date(b.deadline_date).getTime();
  });

  const now = new Date();
  const getDaysUntil = (deadline: string) => {
    const diff = new Date(deadline).getTime() - now.getTime();
    return Math.ceil(diff / (1000 * 60 * 60 * 24));
  };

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
        <button onClick={loadEmails} className="mt-4 px-4 py-2 bg-blue-500 text-white rounded">
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header & Filters */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Deadlines</h1>
          <p className="text-gray-500">{sortedEmails.length} emails with deadlines</p>
        </div>
        <div className="flex flex-wrap gap-3">
          <select
            value={filterPriority}
            onChange={(e) => setFilterPriority(e.target.value)}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
          >
            <option value="">All Priorities</option>
            {Object.keys(priorityColors).map(p => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>
          <select
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value)}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
          >
            <option value="">All Statuses</option>
            <option value="NEW">NEW</option>
            <option value="CLASSIFIED">CLASSIFIED</option>
            <option value="PROCESSED">PROCESSED</option>
            <option value="ARCHIVED">ARCHIVED</option>
          </select>
          <div className="flex space-x-2">
            <button
              onClick={() => setViewMode('list')}
              className={`px-4 py-2 rounded-lg text-sm font-medium ${viewMode === 'list' ? 'bg-blue-500 text-white' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'}`}
            >
              List
            </button>
            <button
              onClick={() => setViewMode('calendar')}
              className={`px-4 py-2 rounded-lg text-sm font-medium ${viewMode === 'calendar' ? 'bg-blue-500 text-white' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'}`}
            >
              Calendar
            </button>
          </div>
        </div>
      </div>

      {viewMode === 'list' ? (
        <DeadlinesList emails={sortedEmails} getDaysUntil={getDaysUntil} priorityColors={priorityColors} />
      ) : (
        <DeadlinesCalendar emails={sortedEmails} priorityColors={priorityColors} />
      )}
    </div>
  );
}

function DeadlinesList({
  emails,
  getDaysUntil,
  priorityColors,
}: {
  emails: Email[];
  getDaysUntil: (deadline: string) => number;
  priorityColors: Record<string, string>;
}) {
  return (
    <div className="bg-white rounded-lg shadow overflow-hidden">
      {emails.length === 0 ? (
        <div className="p-12 text-center text-gray-500">
          No deadlines found
        </div>
      ) : (
        <div className="divide-y divide-gray-200">
          {emails.map((email) => {
            const daysUntil = getDaysUntil(email.deadline_date!);
            const isOverdue = daysUntil < 0;
            const isUrgent = daysUntil <= 3 && daysUntil >= 0;
            return (
              <div
                key={email.id}
                className={`p-4 hover:bg-gray-50 transition-colors ${isOverdue ? 'bg-red-50' : isUrgent ? 'bg-orange-50' : ''}`}
              >
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-start justify-between gap-4">
                      <div className="flex-1 min-w-0">
                        <p className="font-medium text-gray-900 truncate">{email.subject}</p>
                        <p className="text-sm text-gray-500 truncate">{email.sender}</p>
                      </div>
                      <span
                        className={`px-2 py-1 text-xs font-medium rounded-full flex-shrink-0 ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}
                      >
                        {email.priority}
                      </span>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-4 text-sm">
                      <span className={`flex items-center gap-1 ${isOverdue ? 'text-red-600 font-medium' : isUrgent ? 'text-orange-600 font-medium' : 'text-gray-500'}`}>
                        📅 {new Date(email.deadline_date!).toLocaleDateString('en-US', {
                          weekday: 'short',
                          month: 'short',
                          day: 'numeric',
                          year: 'numeric',
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                        {isOverdue && <span className="text-red-600 font-medium">(OVERDUE by {Math.abs(daysUntil)} day{Math.abs(daysUntil) !== 1 ? 's' : ''})</span>}
                        {isUrgent && !isOverdue && <span className="text-orange-600 font-medium">(in {daysUntil} day{daysUntil !== 1 ? 's' : ''})</span>}
                      </span>
                      <span className="text-gray-500 capitalize">{email.classification.toLowerCase()}</span>
                      <span className={`px-2 py-0.5 text-xs rounded ${email.status === 'PROCESSED' ? 'bg-green-100 text-green-700' : email.status === 'CLASSIFIED' ? 'bg-blue-100 text-blue-700' : 'bg-gray-100 text-gray-700'}`}>
                        {email.status}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function DeadlinesCalendar({
  emails,
  priorityColors,
}: {
  emails: Email[];
  priorityColors: Record<string, string>;
}) {
  const now = new Date();
  const currentMonth = now.getMonth();
  const currentYear = now.getFullYear();

  const daysInMonth = new Date(currentYear, currentMonth + 1, 0).getDate();
  const firstDayOfMonth = new Date(currentYear, currentMonth, 1).getDay();

  const deadlinesByDay: Record<number, Email[]> = {};
  emails.forEach(email => {
    if (email.deadline_date) {
      const date = new Date(email.deadline_date);
      if (date.getMonth() === currentMonth && date.getFullYear() === currentYear) {
        const day = date.getDate();
        if (!deadlinesByDay[day]) deadlinesByDay[day] = [];
        deadlinesByDay[day].push(email);
      }
    }
  });

  const monthNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

  return (
    <div className="bg-white rounded-lg shadow overflow-hidden">
      <div className="p-4 border-b border-gray-200">
        <h2 className="text-lg font-semibold text-gray-900">{monthNames[currentMonth]} {currentYear}</h2>
      </div>
      <div className="grid grid-cols-7 gap-0 border border-gray-200">
        {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map((day, i) => (
          <div key={i} className="p-2 bg-gray-50 text-center text-xs font-medium text-gray-500 border-b border-r border-gray-200 last:border-r-0">
            {day}
          </div>
        ))}
        {Array.from({ length: firstDayOfMonth }).map((_, i) => (
          <div key={`empty-${i}`} className="p-2 border-b border-r border-gray-200 last:border-r-0 min-h-[100px]" />
        ))}
        {Array.from({ length: daysInMonth }).map((_, i) => {
          const day = i + 1;
          const dayDeadlines = deadlinesByDay[day] || [];
          const isToday = day === now.getDate();
          return (
            <div
              key={day}
              className={`p-2 border-b border-r border-gray-200 last:border-r-0 min-h-[100px] relative ${isToday ? 'bg-blue-50' : ''}`}
            >
              <div className={`text-sm font-medium ${isToday ? 'text-blue-600' : 'text-gray-900'}`}>
                {day}
              </div>
              {dayDeadlines.length > 0 && (
                <div className="mt-1 space-y-1 overflow-hidden">
                  {dayDeadlines.slice(0, 3).map((email) => (
                    <div
                      key={email.id}
                      className={`text-xs px-1.5 py-0.5 rounded truncate ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}
                    >
                      {email.subject}
                    </div>
                  ))}
                  {dayDeadlines.length > 3 && (
                    <div className="text-xs text-gray-500 truncate">
                      +{dayDeadlines.length - 3} more
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}