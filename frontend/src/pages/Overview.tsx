import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchEmails, fetchDigestPreview } from '../services/api';
import { Email } from '../types';

interface OverviewStats {
  total: number;
  by_priority: Record<string, number>;
  by_category: Record<string, number>;
  upcoming_deadlines: Array<{ id: number; subject: string; deadline: string; priority: string }>;
}

export function Overview() {
  const [stats, setStats] = useState<OverviewStats>({
    total: 0,
    by_priority: {},
    by_category: {},
    upcoming_deadlines: [],
  });
  const [recentEmails, setRecentEmails] = useState<Email[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    loadData();
  }, []);

  async function loadData() {
    try {
      setLoading(true);
      const [emailsRes, digestRes] = await Promise.all([
        fetchEmails({ limit: 5 }),
        fetchDigestPreview(),
      ]);
      setRecentEmails(emailsRes.emails);
      setStats(digestRes.digest_preview);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load data');
    } finally {
      setLoading(false);
    }
  }

  const priorityColors: Record<string, string> = {
    CRITICAL: 'bg-red-100 text-red-800',
    HIGH: 'bg-orange-100 text-orange-800',
    MEDIUM: 'bg-yellow-100 text-yellow-800',
    LOW: 'bg-green-100 text-green-800',
    INFO: 'bg-blue-100 text-blue-800',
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
        <button onClick={loadData} className="mt-4 px-4 py-2 bg-blue-500 text-white rounded">
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Stats Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard
          title="Total Opportunities"
          value={stats.total}
          icon="📧"
          color="blue"
        />
        <StatCard
          title="High Priority"
          value={stats.by_priority.HIGH + stats.by_priority.CRITICAL}
          icon="🔥"
          color="red"
        />
        <StatCard
          title="Upcoming Deadlines"
          value={stats.upcoming_deadlines.length}
          icon="📅"
          color="orange"
        />
        <StatCard
          title="Categories"
          value={Object.keys(stats.by_category).length}
          icon="📂"
          color="purple"
        />
      </div>

      {/* Upcoming Deadlines & Recent Emails */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Upcoming Deadlines */}
        <div className="bg-white rounded-lg shadow p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-gray-900">Upcoming Deadlines</h2>
            <Link
              to="/deadlines"
              className="text-sm text-blue-600 hover:text-blue-800 font-medium"
            >
              View All →
            </Link>
          </div>
          {stats.upcoming_deadlines.length === 0 ? (
            <p className="text-gray-500 text-center py-8">No upcoming deadlines</p>
          ) : (
            <div className="space-y-3 max-h-96 overflow-y-auto">
              {stats.upcoming_deadlines.slice(0, 5).map((dl) => (
                <div
                  key={dl.id}
                  className="flex items-center justify-between p-3 bg-gray-50 rounded-lg hover:bg-gray-100 transition-colors"
                >
                  <div className="flex-1 min-w-0">
                    <p className="font-medium text-gray-900 truncate">{dl.subject}</p>
                    <p className="text-sm text-gray-500">
                      {new Date(dl.deadline).toLocaleDateString('en-US', {
                        weekday: 'short',
                        month: 'short',
                        day: 'numeric',
                        hour: '2-digit',
                        minute: '2-digit',
                      })}
                    </p>
                  </div>
                  <span
                    className={`px-2 py-1 text-xs font-medium rounded-full ml-3 ${priorityColors[dl.priority] || 'bg-gray-100 text-gray-700'}`}
                  >
                    {dl.priority}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Recent Emails */}
        <div className="bg-white rounded-lg shadow p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-gray-900">Recent Emails</h2>
            <Link
              to="/emails"
              className="text-sm text-blue-600 hover:text-blue-800 font-medium"
            >
              View All →
            </Link>
          </div>
          {recentEmails.length === 0 ? (
            <p className="text-gray-500 text-center py-8">No emails found</p>
          ) : (
            <div className="space-y-3 max-h-96 overflow-y-auto">
              {recentEmails.map((email) => (
                <Link
                  key={email.id}
                  to={`/emails/${email.id}`}
                  className="block p-3 bg-gray-50 rounded-lg hover:bg-gray-100 transition-colors"
                >
                  <div className="flex items-start justify-between">
                    <div className="flex-1 min-w-0">
                      <p className="font-medium text-gray-900 truncate">{email.subject}</p>
                      <p className="text-sm text-gray-500 truncate">{email.sender}</p>
                    </div>
                    <span
                      className={`px-2 py-1 text-xs font-medium rounded-full ml-3 ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}
                    >
                      {email.priority}
                    </span>
                  </div>
                  <p className="mt-1 text-sm text-gray-500">{email.classification}</p>
                </Link>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Priority Distribution */}
      <div className="bg-white rounded-lg shadow p-6">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">Priority Distribution</h2>
        <div className="flex flex-wrap gap-2">
          {Object.entries(stats.by_priority).map(([priority, count]) => (
            <div
              key={priority}
              className={`px-3 py-1 rounded-full text-sm font-medium ${priorityColors[priority] || 'bg-gray-100 text-gray-700'}`}
            >
              {priority}: {count}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function StatCard({
  title,
  value,
  icon,
  color,
}: {
  title: string;
  value: number;
  icon: string;
  color: 'blue' | 'red' | 'orange' | 'purple' | 'green';
}) {
  const colorClasses: Record<string, string> = {
    blue: 'bg-blue-50 text-blue-600',
    red: 'bg-red-50 text-red-600',
    orange: 'bg-orange-50 text-orange-600',
    purple: 'bg-purple-50 text-purple-600',
    green: 'bg-green-50 text-green-600',
  };

  return (
    <div className="bg-white rounded-lg shadow p-6">
      <div className="flex items-center justify-between">
        <div>
          <p className="text-sm font-medium text-gray-500">{title}</p>
          <p className="text-3xl font-bold text-gray-900 mt-1">{value}</p>
        </div>
        <div className={`p-3 rounded-full ${colorClasses[color]}`}>
          <span className="text-2xl">{icon}</span>
        </div>
      </div>
    </div>
  );
}