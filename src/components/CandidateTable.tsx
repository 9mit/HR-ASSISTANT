import { useEffect, useMemo, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { Candidate } from '../types';
import { AlertCircle, ArrowUpDown, Briefcase, Check, ChevronRight, Columns3, FileText, GitFork, Github, Search, ShieldCheck, X } from 'lucide-react';

interface CandidateTableProps {
  candidates: Candidate[];
  onSelect: (candidate: Candidate) => void;
}

const STAGGER_CAP = 12;

export function CandidateTable({ candidates, onSelect }: CandidateTableProps) {
  const reduceMotion = useReducedMotion();
  const [searchQuery, setSearchQuery] = useState('');
  const [decisionFilter, setDecisionFilter] = useState<string>('all');
  const [sortBy, setSortBy] = useState<'score' | 'experience' | 'skills'>('score');
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [isCompareOpen, setIsCompareOpen] = useState(false);

  useEffect(() => {
    const valid = new Set(candidates.map((c) => c.id));
    setCompareIds((prev) => prev.filter((id) => valid.has(id)));
  }, [candidates]);

  const decisionTone: Record<string, string> = {
    shortlist: 'border-emerald-500/20 bg-emerald-500/5 text-emerald-400',
    review: 'border-cyan-500/20 bg-cyan-500/5 text-cyan-400',
    under_consideration: 'border-emerald-400/25 bg-emerald-500/10 text-emerald-300',
    rejected: 'border-stone-800 bg-stone-900/40 text-stone-400',
    needs_clarification: 'border-amber-500/20 bg-amber-500/5 text-amber-400',
    salary_mismatch: 'border-rose-500/20 bg-rose-500/5 text-rose-400',
    invalid: 'border-rose-500/20 bg-rose-500/5 text-rose-400',
  };

  const decisionCounts = useMemo(() => {
    const counts: Record<string, number> = { all: candidates.length };
    for (const c of candidates) {
      const dec = c.decision || 'review';
      counts[dec] = (counts[dec] || 0) + 1;
    }
    return counts;
  }, [candidates]);

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = candidates.filter((c) => {
      if (decisionFilter !== 'all' && (c.decision || 'review') !== decisionFilter) {
        return false;
      }
      if (!q) return true;
      const haystack = [
        c.alias,
        c.file_name,
        c.summary,
        ...(c.skills || []),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });

    return [...list].sort((a, b) => {
      if (sortBy === 'experience') {
        return (b.experience_years ?? -1) - (a.experience_years ?? -1);
      }
      if (sortBy === 'skills') {
        return (b.matched_skills?.length ?? b.skills.length) - (a.matched_skills?.length ?? a.skills.length);
      }
      return (b.score ?? 0) - (a.score ?? 0);
    });
  }, [candidates, decisionFilter, searchQuery, sortBy]);

  const toggleCompare = (id: string) => {
    setCompareIds((prev) => {
      if (prev.includes(id)) return prev.filter((item) => item !== id);
      if (prev.length >= 3) return [...prev.slice(1), id];
      return [...prev, id];
    });
  };

  const comparedCandidates = useMemo(
    () => candidates.filter((c) => compareIds.includes(c.id)),
    [candidates, compareIds]
  );

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: reduceMotion
        ? { duration: 0 }
        : { staggerChildren: filtered.length > STAGGER_CAP ? 0.02 : 0.06 },
    },
  };

  const item = {
    hidden: reduceMotion ? { opacity: 1, y: 0 } : { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0 },
  };

  const filterChips = [
    { key: 'all', label: 'All' },
    { key: 'shortlist', label: 'Shortlist' },
    { key: 'review', label: 'Review' },
    { key: 'under_consideration', label: 'Pool' },
    { key: 'needs_clarification', label: 'Clarify' },
    { key: 'salary_mismatch', label: 'Salary Gate' },
    { key: 'rejected', label: 'Rejected' },
    { key: 'invalid', label: 'Invalid' },
  ].filter((chip) => chip.key === 'all' || (decisionCounts[chip.key] || 0) > 0);

  return (
    <motion.div
      variants={container}
      initial="hidden"
      animate="show"
      className="overflow-hidden rounded-[2rem] glass-panel shadow-xl shadow-black/45"
    >
      <div className="border-b border-stone-850 bg-stone-900/30 px-6 sm:px-8 py-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-display text-xl font-semibold text-stone-100">Anonymized Candidate Ranking</h2>
            <p className="mt-1 text-xs text-stone-500">Table view hides direct identifiers so ranking remains merit-first.</p>
          </div>
          <div className="flex items-center gap-2.5">
            {compareIds.length >= 2 && (
              <button
                type="button"
                onClick={() => setIsCompareOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-3.5 py-1.5 text-xs font-semibold text-cyan-300 hover:bg-cyan-500/20 transition-colors"
              >
                <Columns3 className="h-3.5 w-3.5" />
                Compare ({compareIds.length})
              </button>
            )}
            <span className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 px-3.5 py-1 text-xs font-semibold text-emerald-400">
              {filtered.length} of {candidates.length} candidates
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-1.5">
            {filterChips.map((chip) => (
              <button
                key={chip.key}
                type="button"
                onClick={() => setDecisionFilter(chip.key)}
                className={`rounded-xl border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  decisionFilter === chip.key
                    ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                    : 'border-stone-850 bg-stone-900/40 text-stone-400 hover:text-stone-200'
                }`}
              >
                {chip.label} ({decisionCounts[chip.key] || 0})
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-stone-500" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search skills or alias..."
                aria-label="Filter candidates"
                className="w-48 rounded-xl border border-stone-850 bg-stone-900/50 py-1.5 pl-8 pr-3 text-xs text-stone-200 outline-none placeholder:text-stone-600 focus:border-emerald-400/50"
              />
            </div>

            <div className="flex items-center gap-1.5 rounded-xl border border-stone-850 bg-stone-900/50 px-2.5 py-1.5 text-xs text-stone-400">
              <ArrowUpDown className="h-3.5 w-3.5 text-stone-500" />
              <select
                aria-label="Sort candidates"
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value as 'score' | 'experience' | 'skills')}
                className="bg-transparent text-xs text-stone-200 outline-none cursor-pointer"
              >
                <option value="score" className="bg-stone-950">Sort: Score</option>
                <option value="experience" className="bg-stone-950">Sort: Experience</option>
                <option value="skills" className="bg-stone-950">Sort: Skills</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      <div className="divide-y divide-stone-850/60" role="list">
        {filtered.map((candidate, index) => {
          const skills = candidate.skills || [];
          const matchedSet = new Set((candidate.matched_skills || []).map((s) => s.toLowerCase()));
          const merged = candidate.merged_duplicate_ids || [];
          const salaryStatus = (candidate.salary_status || 'unknown').replace(/_/g, ' ');
          const score = Number.isFinite(candidate.score) ? candidate.score : 0;
          const decision = candidate.decision || 'review';
          const isCompared = compareIds.includes(candidate.id);

          return (
            <motion.div
              variants={item}
              key={candidate.id}
              role="listitem"
              tabIndex={0}
              aria-label={`Open profile for ${candidate.alias}, score ${score.toFixed(1)} of 100`}
              onClick={() => onSelect(candidate)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onSelect(candidate);
                }
              }}
              className="group cursor-pointer p-6 transition-all hover:bg-stone-900/20 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400/40 focus-visible:ring-inset"
            >
              <div className="flex flex-col justify-between gap-8 md:flex-row">
                <div className="flex-1">
                  <div className="mb-4 flex flex-wrap items-center gap-3">
                    {!candidate.error && (
                      <button
                        type="button"
                        aria-label={`Compare ${candidate.alias}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleCompare(candidate.id);
                        }}
                        title="Select up to 3 candidates to compare side by side"
                        className={`flex h-5 w-5 items-center justify-center rounded-md border transition-colors ${
                          isCompared
                            ? 'border-cyan-400 bg-cyan-400 text-stone-950'
                            : 'border-stone-700 bg-stone-900/50 text-transparent hover:border-cyan-400/50'
                        }`}
                      >
                        <Check className="h-3.5 w-3.5 stroke-[3px]" />
                      </button>
                    )}
                    <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-cyan-500/20 bg-cyan-500/5 text-base font-bold text-cyan-300 shadow-[0_0_20px_rgba(6,182,212,0.1)]">
                      #{index + 1}
                    </span>
                    <div>
                      <h3 className="font-display text-xl font-semibold text-stone-100 transition-colors group-hover:text-cyan-300">
                        {candidate.alias}
                      </h3>
                      <p className="text-[11px] text-stone-500">Identity revealed only inside the post-score profile.</p>
                    </div>
                    <span className={`rounded-xl border px-3 py-1 text-[9px] font-bold uppercase tracking-[0.2em] ${decisionTone[decision] || decisionTone.review}`}>
                      {decision.replace(/_/g, ' ')}
                    </span>
                    {candidate.github_url && (
                      <a
                        href={candidate.github_url}
                        target="_blank"
                        rel="noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        aria-label={`GitHub profile for ${candidate.alias}`}
                        className="text-stone-500 transition-colors hover:text-stone-300"
                      >
                        <Github className="h-4 w-4" />
                      </a>
                    )}
                  </div>

                  {candidate.error ? (
                    <div className="mb-5 inline-flex items-center gap-2 rounded-lg border border-rose-500/20 bg-rose-500/10 px-4 py-2 text-rose-300">
                      <AlertCircle className="h-4 w-4" />
                      <span className="text-xs font-semibold">{candidate.error}</span>
                    </div>
                  ) : (
                    <p className="mb-4 max-w-3xl text-sm leading-relaxed text-stone-400">{candidate.summary}</p>
                  )}

                  <div className="mb-4 flex flex-wrap gap-2">
                    {skills.slice(0, 8).map((skill, i) => {
                      const isMatched = matchedSet.has(skill.toLowerCase());
                      return (
                        <span
                          key={i}
                          className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium ${
                            isMatched
                              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                              : 'border-stone-850 bg-stone-900/30 text-stone-300'
                          }`}
                        >
                          {skill}
                        </span>
                      );
                    })}
                    {skills.length > 8 && (
                      <span className="rounded-lg border border-stone-850 bg-stone-950 px-2.5 py-1 text-[11px] font-medium text-stone-500">
                        +{skills.length - 8} more
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-3 text-[11px] text-stone-500">
                    <span className="inline-flex items-center gap-1.5 rounded-lg border border-stone-850 bg-stone-900/20 px-2.5 py-1">
                      <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                      Salary gate: {salaryStatus}
                    </span>
                    {candidate.experience_years != null && (
                      <span className="inline-flex items-center gap-1.5 rounded-lg border border-stone-850 bg-stone-900/20 px-2.5 py-1">
                        <Briefcase className="h-3.5 w-3.5 text-cyan-400" />
                        {candidate.experience_years} yrs exp
                      </span>
                    )}
                    <span className="inline-flex items-center gap-1.5 rounded-lg border border-stone-850 bg-stone-900/20 px-2.5 py-1">
                      <FileText className="h-3.5 w-3.5 text-amber-400" />
                      {candidate.file_name || 'Resume'}
                    </span>
                    {merged.length > 0 && (
                      <span className="inline-flex items-center gap-1.5 rounded-lg border border-stone-850 bg-stone-900/20 px-2.5 py-1">
                        <GitFork className="h-3.5 w-3.5 text-cyan-400" />
                        {merged.length} duplicate{merged.length > 1 ? 's' : ''} merged
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex min-w-[180px] flex-col items-end justify-center">
                  <div className="mb-3 w-full max-w-[160px] text-right">
                    {candidate.error ? (
                      <div className="font-display text-xl font-bold text-rose-400">Invalid</div>
                    ) : (
                      <>
                        <div className="flex items-baseline justify-end gap-1">
                          <span className="font-display text-4xl font-bold tracking-tight text-transparent bg-clip-text bg-gradient-to-br from-emerald-300 to-cyan-300">
                            {score.toFixed(1)}
                          </span>
                          <span className="text-lg font-medium text-stone-600">/100</span>
                        </div>
                        <div
                          className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-stone-800"
                          role="meter"
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={Math.round(score)}
                          aria-label="Match score"
                        >
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-emerald-400 to-cyan-400"
                            style={{ width: `${Math.max(0, Math.min(100, score))}%` }}
                          />
                        </div>
                      </>
                    )}
                    <div className="mt-1 text-[9px] font-semibold uppercase tracking-widest text-stone-500">Match Score</div>
                  </div>

                  <div className="flex -translate-x-4 items-center gap-1 text-xs font-semibold text-cyan-400 opacity-0 transition-all duration-300 group-hover:translate-x-0 group-hover:opacity-100 group-focus-visible:translate-x-0 group-focus-visible:opacity-100">
                    View Profile <ChevronRight className="h-3.5 w-3.5" />
                  </div>
                </div>
              </div>
            </motion.div>
          );
        })}

        {filtered.length === 0 && (
          <div className="p-12 text-center text-sm text-stone-500">
            No candidates match the current filter.
          </div>
        )}
      </div>

      {/* Side-by-Side Comparison Modal */}
      {isCompareOpen && comparedCandidates.length >= 2 && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div
            onClick={() => setIsCompareOpen(false)}
            className="absolute inset-0 bg-stone-950/80 backdrop-blur-sm"
            aria-hidden="true"
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Candidate comparison"
            className="relative w-full max-w-5xl max-h-[85vh] overflow-y-auto rounded-3xl border border-stone-800 bg-stone-950 p-6 sm:p-8 shadow-2xl custom-scrollbar"
          >
            <div className="flex items-center justify-between mb-6">
              <div>
                <h3 className="font-display text-xl font-semibold text-stone-100">Side-by-Side Comparison</h3>
                <p className="text-xs text-stone-500">Comparing {comparedCandidates.length} anonymized profiles across factor weights.</p>
              </div>
              <button
                type="button"
                onClick={() => setIsCompareOpen(false)}
                aria-label="Close comparison"
                className="rounded-xl border border-stone-800 bg-stone-900 p-2 text-stone-400 hover:text-stone-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-stone-850">
                    <th className="py-3 pr-4 text-stone-500 uppercase tracking-wider">Dimension</th>
                    {comparedCandidates.map((c) => (
                      <th key={c.id} className="py-3 px-4 text-sm font-display font-semibold text-stone-100">
                        {c.alias}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-850/60 text-stone-300">
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Overall Score</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4 font-bold text-emerald-400 text-base">{c.score.toFixed(1)}/100</td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Decision</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4 uppercase tracking-wider font-semibold">{c.decision.replace(/_/g, ' ')}</td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Experience</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4">{c.experience_years != null ? `${c.experience_years} yrs` : 'Unknown'}</td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Salary Gate</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4">{c.salary_status.replace(/_/g, ' ')}</td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Matched Skills</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4 text-emerald-300">
                        {(c.matched_skills && c.matched_skills.length > 0) ? c.matched_skills.join(', ') : '—'}
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Missing Required</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4 text-amber-300">
                        {(c.missing_skills && c.missing_skills.length > 0) ? c.missing_skills.join(', ') : 'None'}
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <td className="py-3 pr-4 text-stone-500">Factor Scores</td>
                    {comparedCandidates.map((c) => (
                      <td key={c.id} className="py-3 px-4 space-y-1">
                        {(c.audit?.factor_contributions || []).map((f) => (
                          <div key={f.factor} className="flex justify-between gap-2 text-[11px]">
                            <span className="text-stone-400">{f.factor.replace(/_/g, ' ')}</span>
                            <span className="font-mono text-stone-200">{f.raw_score.toFixed(0)}</span>
                          </div>
                        ))}
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
}
