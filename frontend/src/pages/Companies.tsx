import { useEffect, useState } from 'react';
import { fetchEmails } from '../services/api';
import { Email } from '../types';

const priorityColors: Record<string, string> = {
  CRITICAL: 'bg-red-100 text-red-800',
  HIGH: 'bg-orange-100 text-orange-800',
  MEDIUM: 'bg-yellow-100 text-yellow-800',
  LOW: 'bg-green-100 text-green-800',
  INFO: 'bg-blue-100 text-blue-800',
};

export function Companies() {
  const [companies, setCompanies] = useState<CompanySummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [sortBy, setSortBy] = useState<'name' | 'count' | 'deadline' | 'priority'>('name');
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('asc');

  useEffect(() => {
    loadCompanies();
  }, []);

  async function loadCompanies() {
    try {
      setLoading(true);
      const res = await fetchEmails({ limit: 500 });
      const companyMap = buildCompanyMap(res.emails);
      setCompanies(Object.values(companyMap));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load companies');
    } finally {
      setLoading(false);
    }
  }

  function buildCompanyMap(emails: Email[]): Record<string, CompanySummary> {
    const map: Record<string, CompanySummary> = {};

    emails.forEach(email => {
      const extracted = email.extracted_data || {};
      const companyName = extracted.company_name || extracted.company || email.sender.split('@')[1]?.split('.')[0] || 'Unknown';

      if (!map[companyName]) {
        map[companyName] = {
          name: companyName,
          emailCount: 0,
          emails: [],
          latestDeadline: null,
          highestPriority: 'INFO',
          statuses: { NEW: 0, CLASSIFIED: 0, PROCESSED: 0, ARCHIVED: 0 },
          categories: {},
          channels: {},
        };
      }

      const company = map[companyName];
      company.emailCount++;
      company.emails.push(email);
      company.statuses[email.status] = (company.statuses[email.status] || 0) + 1;
      company.categories[email.classification] = (company.categories[email.classification] || 0) + 1;

      if (extracted.application_channel) {
        company.channels[extracted.application_channel] = (company.channels[extracted.application_channel] || 0) + 1;
      }

      if (email.deadline_date) {
        const deadline = new Date(email.deadline_date);
        if (!company.latestDeadline || deadline > new Date(company.latestDeadline)) {
          company.latestDeadline = email.deadline_date;
        }
      }

      const priorityOrder = { CRITICAL: 5, HIGH: 4, MEDIUM: 3, LOW: 2, INFO: 1 };
      if (priorityOrder[email.priority as keyof typeof priorityOrder] > priorityOrder[company.highestPriority as keyof typeof priorityOrder]) {
        company.highestPriority = email.priority;
      }
    });

    return map;
  }

  const filteredCompanies = companies
    .filter(c => c.name.toLowerCase().includes(searchTerm.toLowerCase()))
    .sort((a, b) => {
      let aVal: any, bVal: any;
      switch (sortBy) {
        case 'count':
          aVal = a.emailCount; bVal = b.emailCount; break;
        case 'deadline':
          aVal = a.latestDeadline ? new Date(a.latestDeadline).getTime() : 0;
          bVal = b.latestDeadline ? new Date(b.latestDeadline).getTime() : 0; break;
        case 'priority':
          const priorityOrder = { CRITICAL: 5, HIGH: 4, MEDIUM: 3, LOW: 2, INFO: 1 };
          aVal = priorityOrder[a.highestPriority as keyof typeof priorityOrder];
          bVal = priorityOrder[b.highestPriority as keyof typeof priorityOrder]; break;
        default:
          aVal = a.name.toLowerCase(); bVal = b.name.toLowerCase();
      }
      if (sortOrder === 'asc') return aVal > bVal ? 1 : -1;
      return aVal < bVal ? 1 : -1;
    });

  const handleSort = (field: 'name' | 'count' | 'deadline' | 'priority') => {
    if (sortBy === field) {
      setSortOrder(sortOrder === 'asc' ? 'desc' : 'asc');
    } else {
      setSortBy(field);
      setSortOrder('asc');
    }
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
        <button onClick={loadCompanies} className="mt-4 px-4 py-2 bg-blue-500 text-white rounded">
          Retry
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header & Search */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Companies</h1>
          <p className="text-gray-500">{companies.length} companies tracked</p>
        </div>
        <input
          type="text"
          placeholder="Search companies..."
          value={searchTerm}
          onChange={(e) => setSearchTerm(e.target.value)}
          className="px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500 w-64"
        />
      </div>

      {/* Companies Table */}
      <div className="bg-white rounded-lg shadow overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead className="bg-gray-50 border-b border-gray-200">
              <tr>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                    onClick={() => handleSort('name')}>
                  Company {sortBy === 'name' && (sortOrder === 'asc' ? ' ↑' : ' ↓')}
                </th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                    onClick={() => handleSort('count')}>
                  Emails {sortBy === 'count' && (sortOrder === 'asc' ? ' ↑' : ' ↓')}
                </th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                    onClick={() => handleSort('priority')}>
                  Highest Priority {sortBy === 'priority' && (sortOrder === 'asc' ? ' ↑' : ' ↓')}
                </th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                    onClick={() => handleSort('deadline')}>
                  Latest Deadline {sortBy === 'deadline' && (sortOrder === 'asc' ? ' ↑' : ' ↓')}
                </th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Status Breakdown
                </th>
                <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Channels
                </th>
                <th className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Categories
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-200">
              {filteredCompanies.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-12 text-center text-gray-500">
                    No companies found
                  </td>
                </tr>
              ) : (
                filteredCompanies.map((company) => (
                  <tr key={company.name} className="hover:bg-gray-50">
                    <td className="px-4 py-3">
                      <p className="font-medium text-gray-900">{company.name}</p>
                    </td>
                    <td className="px-4 py-3 text-gray-600">{company.emailCount}</td>
                    <td className="px-4 py-3">
                      <span className={`px-2 py-1 text-xs font-medium rounded-full ${priorityColors[company.highestPriority] || 'bg-gray-100 text-gray-700'}`}>
                        {company.highestPriority}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-gray-500 text-sm">
                      {company.latestDeadline ? new Date(company.latestDeadline).toLocaleDateString() : '—'}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {Object.entries(company.statuses).map(([status, count]) => count > 0 && (
                          <span key={status} className={`px-2 py-0.5 text-xs rounded ${
                            status === 'PROCESSED' ? 'bg-green-100 text-green-700' :
                            status === 'CLASSIFIED' ? 'bg-blue-100 text-blue-700' :
                            status === 'NEW' ? 'bg-yellow-100 text-yellow-700' :
                            'bg-gray-100 text-gray-700'
                          }`}>
                            {status}: {count}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1">
                        {Object.entries(company.channels).map(([channel, count]) => (
                          <span key={channel} className="px-2 py-0.5 text-xs bg-purple-50 text-purple-700 rounded">
                            {channel}: {count}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex flex-wrap gap-1 justify-end">
                        {Object.entries(company.categories)
                          .sort(([,a], [,b]) => b - a)
                          .slice(0, 3)
                          .map(([cat, count]) => (
                            <span key={cat} className="px-2 py-0.5 text-xs bg-gray-100 text-gray-700 rounded">
                              {cat}: {count}
                            </span>
                          ))}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Company Detail Modal would go here - for now showing as expandable rows */}
      <div className="space-y-4">
        {filteredCompanies.map((company) => (
          <CompanyDetailCard key={company.name} company={company} priorityColors={priorityColors} />
        ))}
      </div>
    </div>
  );
}

interface CompanySummary {
  name: string;
  emailCount: number;
  emails: Email[];
  latestDeadline: string | null;
  highestPriority: string;
  statuses: Record<string, number>;
  categories: Record<string, number>;
  channels: Record<string, number>;
}

interface CompanyDetailCardProps {
  company: CompanySummary;
  priorityColors: Record<string, string>;
}

function CompanyDetailCard({ company, priorityColors }: CompanyDetailCardProps) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="bg-white rounded-lg shadow border border-gray-200 overflow-hidden">
      <button
        onClick={() => setExpanded(!expanded)}
        className="w-full px-6 py-4 flex items-center justify-between hover:bg-gray-50 transition-colors"
      >
        <div className="flex items-center gap-4">
          <div className="w-10 h-10 rounded-full bg-blue-100 flex items-center justify-center text-blue-600 font-bold text-lg">
            {company.name.charAt(0).toUpperCase()}
          </div>
          <div>
            <p className="font-semibold text-gray-900">{company.name}</p>
            <p className="text-sm text-gray-500">{company.emailCount} emails • Highest: {company.highestPriority}</p>
          </div>
        </div>
        <span className={`px-3 py-1 text-sm font-medium rounded-full ${priorityColors[company.highestPriority] || 'bg-gray-100 text-gray-700'}`}>
          {company.highestPriority}
        </span>
      </button>

      {expanded && (
        <div className="border-t border-gray-200 bg-gray-50 p-6">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            {/* Emails List */}
            <div className="md:col-span-2">
              <h4 className="font-medium text-gray-900 mb-3">Recent Emails</h4>
              <div className="space-y-2 max-h-60 overflow-y-auto">
                {company.emails
                  .sort((a, b) => new Date(b.received_at || 0).getTime() - new Date(a.received_at || 0).getTime())
                  .slice(0, 10)
                  .map((email) => (
                    <div key={email.id} className="p-3 bg-white rounded border border-gray-200">
                      <p className="font-medium text-gray-900 truncate">{email.subject}</p>
                      <div className="flex flex-wrap gap-2 mt-1 text-xs text-gray-500">
                        <span>{new Date(email.received_at || '').toLocaleDateString()}</span>
                        <span className={`px-1.5 py-0.5 rounded ${priorityColors[email.priority] || 'bg-gray-100 text-gray-700'}`}>{email.priority}</span>
                        <span className="capitalize">{email.classification.toLowerCase()}</span>
                        <span className={`px-1.5 py-0.5 rounded ${email.status === 'PROCESSED' ? 'bg-green-100 text-green-700' : email.status === 'CLASSIFIED' ? 'bg-blue-100 text-blue-700' : 'bg-gray-100 text-gray-700'}`}>{email.status}</span>
                        {email.deadline_date && <span>📅 {new Date(email.deadline_date).toLocaleDateString()}</span>}
                      </div>
                    </div>
                  ))}
              </div>
            </div>

            {/* Summary Stats */}
            <div className="space-y-4">
              <div>
                <h4 className="font-medium text-gray-900 mb-2">Categories</h4>
                <div className="space-y-1">
                  {Object.entries(company.categories)
                    .sort(([,a], [,b]) => b - a)
                    .map(([cat, count]) => (
                      <div key={cat} className="flex justify-between text-sm">
                        <span className="text-gray-600 capitalize">{cat.toLowerCase()}</span>
                        <span className="font-medium text-gray-900">{count}</span>
                      </div>
                    ))}
                </div>
              </div>

              <div>
                <h4 className="font-medium text-gray-900 mb-2">Application Channels</h4>
                <div className="space-y-1">
                  {Object.entries(company.channels).map(([channel, count]) => (
                    <div key={channel} className="flex justify-between text-sm">
                      <span className="text-gray-600">{channel.replace(/_/g, ' ')}</span>
                      <span className="font-medium text-gray-900">{count}</span>
                    </div>
                  ))}
                  {Object.keys(company.channels).length === 0 && (
                    <p className="text-sm text-gray-500">No channel data</p>
                  )}
                </div>
              </div>

              {company.latestDeadline && (
                <div className="p-3 bg-orange-50 rounded-lg border border-orange-200">
                  <p className="text-sm font-medium text-orange-800">Upcoming Deadline</p>
                  <p className="text-orange-700">{new Date(company.latestDeadline).toLocaleDateString('en-US', {
                    weekday: 'short',
                    month: 'short',
                    day: 'numeric',
                    year: 'numeric',
                  })}</p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}