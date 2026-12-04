import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchEmails, reclassifyEmail } from '../services/api';
import { Email, EmailListResponse } from '../types';

const CATEGORIES = [
  'Application',
  'Interview Schedule',
  'Assessment Invitation',
  'Offer Letter',
  'Rejection',
  'Google Form',
  'Other',
];

const PRIORITIES = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO'];

const priorityColors: Record<string, string> = {
  CRITICAL: 'bg-red-100 text-red-800',
  HIGH: 'bg-orange-100 text-orange-800',
  MEDIUM: 'bg-yellow-100 text-yellow-800',
  LOW: 'bg-green-100 text-green-800',
  INFO: 'bg-blue-100 text-blue-800',
};

export function Emails() {
  const [data, setData] = useState<EmailListResponse>({ total: 0, skip: 0, limit: 100, emails: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState({
    search: '',
    status: '',
    classification: '',
    priority: '',
    page: 1,
    pageSize: 20,
  });

  useEffect(() => {
    loadEmails();
  }, [filters.page, filters.pageSize, filters.status, filters.classification, filters.priority]);

  async function loadEmails() {
    try {
      setLoading(true);
      const res = await fetchEmails({
        skip: (filters.page - 1) * filters.pageSize,
        limit: filters.pageSize,
        status_filter: filters.status || undefined,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load emails');
    } finally {
      setLoading(false);
    }
  }

  const filteredEmails = data.emails.filter((email) => {
    if (filters.search) {
      const search = filters.search.toLowerCase();
      return (
        email.subject.toLowerCase().includes(search) ||
        email.sender.toLowerCase().includes(search) ||
        email.classification.toLowerCase().includes(search)
      );
    }
    if (filters.classification && email.classification !== filters.classification) return false;
    if (filters.priority && email.priority !== filters.priority) return false;
    return true;
  });

  const totalPages = Math.ceil(data.total / filters.pageSize);

  async function handleReclassify(email: Email, newClassification: string) {
    try {
      await reclassifyEmail(email.id, newClassification);
      setData((prev) => ({
        ...prev,
        emails: prev.emails.map((e) => (e.id === email.id ? { ...e, classification: newClassification } : e)),
      }));
    } catch (err) {
      alert(`Failed to reclassify: ${err instanceof Error ? err.message : 'Unknown error'}`);
    }
  }

  if (loading && data.emails.length === 0) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-4 border-blue-500 border-t-transparent" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header & Filters */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Emails</h1>
          <p className="text-gray-500">{data.total} total emails</p>
        </div>
        <div className="flex flex-wrap gap-3">
          <input
            type="text"
            placeholder="Search subject, sender..."
            value={filters.search}
            onChange={(e) => setFilters({ ...filters, search: e.target.value, page: 1 })}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500 w-64"
          />
          <select
            value={filters.status}
            onChange={(e) => setFilters({ ...filters, status: e.target.value, page: 1 })}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
          >
            <option value="">All Statuses</option>
            <option value="NEW">NEW</option>
            <option value="CLASSIFIED">CLASSIFIED</option>
            <option value="PROCESSED">PROCESSED</option>
            <option value="ARCHIVED">ARCHIVED</option>
          </select>
          <select
            value={filters.classification}
            onChange={(e) => setFilters({ ...filters, classification: e.target.value, page: 1 })}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
          >
            <option value="">All Categories</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            value={filters.priority}
            onChange={(e) => setFilters({ ...filters, priority: e.target.value, page: 1 })}
            className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
          >
            <option value="">All Priorities</option>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Email Table */}
      <div className="bg-white rounded-lg shadow overflow-hidden">
        {error && (
          <div className="p-4 bg-red-50 text-red-700 border-b border-red-200">
            Error: {error}
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Subject</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Sender</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Received</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Classification</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Priority</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Status</th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Deadline</th>
                <th className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-200">
              {filteredEmails.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-12 text-center text-gray-500">
                    No emails found matching your criteria
                  </td>
                </tr>
              ) : (
                filteredEmails.map((email) => (
                  <tr key={email.id} className="hover:bg-gray-50">
                    <td className="px-4 py-3">
                      <Link
                        to={`/emails/${email.id}`}
                        className="font-medium text-gray-900 hover:text-blue-600 truncate block max-w-xs"
                      >
                        {email.subject}
                      </Link>
                    </td>
                    <td className="px-4 py-3 text-gray-500 truncate max-w-xs">{email.sender}</td>
                    <td className="px-4 py-3 text-gray-500 text-sm">
                      {email.received_at ? new Date(email.received_at).toLocaleString() : 'N/A'}
                    </td>
                    <td className="px-4 py-3">
                      <select
                        value={email.classification}
                        onChange={(e) => handleReclassify(email, e.target.value)}
                        className="px-2 py-1 text-sm border border-gray-300 rounded focus:ring-2 focus:ring-blue-500 focus:border-blue-500 bg-white"
                      >
                        {CATEGORIES.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`px-2 py-1 text-xs font-medium rounded-full ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}
                      >
                        {email.priority}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-gray-500">{email.status}</td>
                    <td className="px-4 py-3 text-gray-500 text-sm">
                      {email.deadline_date ? new Date(email.deadline_date).toLocaleDateString() : '—'}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <Link
                        to={`/emails/${email.id}`}
                        className="text-blue-600 hover:text-blue-800 text-sm font-medium"
                      >
                        View
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="px-4 py-3 border-t border-gray-200 flex items-center justify-between">
            <p className="text-sm text-gray-500">
              Page {filters.page} of {totalPages} ({data.total} total)
            </p>
            <div className="flex space-x-2">
              <button
                onClick={() => setFilters({ ...filters, page: filters.page - 1 })}
                disabled={filters.page === 1}
                className="px-3 py-1 text-sm border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Previous
              </button>
              <button
                onClick={() => setFilters({ ...filters, page: filters.page + 1 })}
                disabled={filters.page === totalPages}
                className="px-3 py-1 text-sm border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}