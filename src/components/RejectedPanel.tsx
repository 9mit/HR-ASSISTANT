import { useCallback, useEffect, useMemo, useState } from 'react';
import { motion } from 'motion/react';
import { Candidate } from '../types';
import { Loader2, Mail, Send, ChevronRight, Copy, Check, RefreshCw, Search } from 'lucide-react';
import { buildApiHeaders, getApiUrl } from '../api';
import { useNotifications } from './NotificationContext';

interface RejectedPanelProps {
  onSelectCandidate: (c: Candidate) => void;
  refreshTrigger?: number;
}

const tableContainerVariants = {
  hidden: { opacity: 0, y: 15 },
  show: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.4,
      staggerChildren: 0.05,
    },
  },
};

const rowVariants = {
  hidden: { opacity: 0, x: -10 },
  show: { opacity: 1, x: 0, transition: { duration: 0.3 } },
};

export function RejectedPanel({ onSelectCandidate, refreshTrigger = 0 }: RejectedPanelProps) {
  const { showNotification } = useNotifications();
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [copiedEmails, setCopiedEmails] = useState(false);

  const apiUrl = getApiUrl();

  const loadRejected = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const res = await fetch(`${apiUrl}/api/pool/candidates?decision=rejected`, {
        headers: buildApiHeaders(),
      });
      if (!res.ok) throw new Error('Failed to fetch rejected candidates');
      const data: Candidate[] = await res.json();
      setCandidates(data);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to fetch rejected candidates');
    } finally {
      setLoading(false);
    }
  }, [apiUrl]);

  useEffect(() => {
    void loadRejected();
  }, [loadRejected, refreshTrigger]);

  const filteredCandidates = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return candidates;
    return candidates.filter((c) =>
      [c.name, c.alias, c.email].filter(Boolean).join(' ').toLowerCase().includes(q)
    );
  }, [candidates, searchQuery]);

  const validEmails = useMemo(
    () => Array.from(new Set(candidates.map((c) => c.email).filter((e): e is string => Boolean(e && e.trim())))),
    [candidates]
  );

  const mailtoHref = useMemo(() => {
    if (!validEmails.length) return '#';
    const subject = encodeURIComponent('Update on your application');
    const body = encodeURIComponent(
      'Thank you for your interest in our position.\n\nAfter careful consideration of your application, we have decided to move forward with other candidates whose qualifications more closely match our current needs.\n\nWe appreciate the time you invested in our process and encourage you to apply for future openings that align with your skills and experience.\n\nBest regards,\nHiring Team'
    );
    return `mailto:?bcc=${encodeURIComponent(validEmails.join(','))}&subject=${subject}&body=${body}`;
  }, [validEmails]);

  const handleCopyEmails = async () => {
    if (!validEmails.length) {
      showNotification('No email addresses found for rejected candidates.', 'error');
      return;
    }
    try {
      await navigator.clipboard.writeText(validEmails.join(', '));
      setCopiedEmails(true);
      showNotification(`Copied ${validEmails.length} email(s) to clipboard.`, 'success');
      setTimeout(() => setCopiedEmails(false), 2000);
    } catch {
      showNotification('Failed to copy emails.', 'error');
    }
  };

  if (loading) {
    return (
      <div className="p-20 flex flex-col items-center justify-center gap-4">
        <Loader2 className="w-10 h-10 animate-spin text-rose-400" />
        <span className="text-stone-500 font-medium text-sm">Loading rejected pool...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-10 text-center glass-panel rounded-2xl border border-rose-500/20 bg-rose-950/10">
        <p className="text-rose-400 font-semibold text-sm">Error: {error}</p>
        <button
          type="button"
          onClick={() => void loadRejected()}
          className="mt-4 px-4 py-2 bg-stone-900 border border-stone-850 rounded-xl text-stone-300 hover:bg-stone-850 transition-colors text-xs font-semibold"
        >
          Try Again
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center justify-between glass-panel p-6 rounded-[2rem] shadow-xl shadow-black/30 gap-4 border-l-4 border-l-rose-500/80">
        <div>
          <h2 className="text-xl font-display font-semibold text-stone-100 flex items-center gap-2">
            <Mail className="w-5 h-5 text-rose-400" />
            Rejected Candidates
          </h2>
          <p className="text-xs md:text-sm text-stone-400 mt-1">
            {validEmails.length} of {candidates.length} rejected candidate(s) have email addresses on file.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {candidates.length > 0 && (
            <div className="relative">
              <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-stone-500" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter rejected..."
                aria-label="Filter rejected candidates"
                className="w-40 rounded-xl border border-stone-850 bg-stone-900/50 py-2 pl-8 pr-3 text-xs text-stone-200 outline-none placeholder:text-stone-600 focus:border-rose-400/50"
              />
            </div>
          )}
          <button
            type="button"
            onClick={() => void loadRejected()}
            aria-label="Refresh rejected list"
            className="p-2.5 rounded-xl border border-stone-800 bg-stone-900/50 text-stone-400 hover:text-stone-200 transition-colors"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => void handleCopyEmails()}
            disabled={validEmails.length === 0}
            className="flex items-center gap-1.5 rounded-xl border border-stone-800 bg-stone-900/50 px-4 py-2.5 text-xs font-semibold text-stone-300 hover:bg-stone-800 disabled:opacity-50 transition-colors"
          >
            {copiedEmails ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
            Copy BCC
          </button>
          <a
            href={mailtoHref}
            onClick={(e) => {
              if (!validEmails.length) {
                e.preventDefault();
                showNotification('No email addresses found for the rejected candidates.', 'error');
              }
            }}
            aria-disabled={validEmails.length === 0}
            className={`relative overflow-hidden group bg-gradient-to-r from-rose-500 to-orange-500 hover:from-rose-400 hover:to-orange-400 text-stone-950 px-6 py-3 rounded-xl font-bold text-xs transition-all shadow-[0_0_25px_rgba(244,63,94,0.2)] hover:shadow-[0_0_35px_rgba(244,63,94,0.4)] flex items-center justify-center gap-2 ${
              validEmails.length === 0 ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'
            }`}
          >
            <Send className="w-4 h-4 text-stone-950" />
            <span>Open Mass Rejection</span>
            <span className="bg-stone-950/20 px-2 py-0.5 rounded-md text-[10px] font-black tracking-wider">
              {validEmails.length}
            </span>
          </a>
        </div>
      </div>

      {filteredCandidates.length > 0 ? (
        <motion.div
          variants={tableContainerVariants}
          initial="hidden"
          animate="show"
          className="overflow-hidden rounded-[2rem] glass-panel shadow-xl shadow-black/45"
        >
          <div className="overflow-x-auto custom-scrollbar">
            <table className="w-full text-left text-sm text-stone-300 min-w-[600px] border-collapse">
              <thead className="bg-stone-900/30 border-b border-stone-850/60 text-[10px] uppercase tracking-[0.15em] text-stone-500 font-bold">
                <tr>
                  <th className="px-8 py-4.5">Candidate Details</th>
                  <th className="px-6 py-4.5">Email</th>
                  <th className="px-6 py-4.5">Match Score</th>
                  <th className="px-8 py-4.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-850/50">
                {filteredCandidates.map((candidate) => (
                  <motion.tr
                    variants={rowVariants}
                    key={candidate.id}
                    className="group transition-all duration-300 hover:bg-stone-900/20"
                  >
                    <td className="px-8 py-5 align-middle">
                      <span className="font-display font-semibold text-stone-200 group-hover:text-rose-400 transition-colors text-sm md:text-base">
                        {candidate.name || candidate.alias}
                      </span>
                    </td>
                    <td className="px-6 py-5 align-middle text-xs text-stone-400 font-mono">
                      {candidate.email || 'No email provided'}
                    </td>
                    <td className="px-6 py-5 align-middle">
                      <span className="inline-flex items-center rounded-xl bg-stone-900/40 px-3 py-1.5 text-xs font-semibold text-rose-400 border border-rose-500/10">
                        {Number.isFinite(candidate.score) ? candidate.score.toFixed(1) : '0.0'}/100
                      </span>
                    </td>
                    <td className="px-8 py-5 align-middle text-right">
                      <button
                        type="button"
                        onClick={() => onSelectCandidate(candidate)}
                        className="inline-flex items-center gap-1.5 text-cyan-400 hover:text-cyan-300 text-xs uppercase tracking-wider font-bold transition-all group-hover:translate-x-1 duration-300 cursor-pointer"
                      >
                        View Profile <ChevronRight className="h-4 w-4" />
                      </button>
                    </td>
                  </motion.tr>
                ))}
              </tbody>
            </table>
          </div>
        </motion.div>
      ) : (
        <div className="p-16 text-center border border-dashed border-stone-850 rounded-[2rem] bg-stone-950/20 flex flex-col items-center justify-center gap-3">
          <Mail className="w-8 h-8 text-stone-600" />
          <p className="text-stone-500 text-sm max-w-sm">
            {candidates.length > 0 ? 'No rejected candidates match your filter.' : 'No rejected candidates yet.'}
          </p>
        </div>
      )}
    </div>
  );
}
