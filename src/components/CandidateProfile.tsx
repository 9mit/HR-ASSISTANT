import { Suspense, lazy, useEffect, useCallback, useState } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Candidate, EmailStatus } from '../types';
import {
  XCircle,
  Github,
  ShieldCheck,
  FileText,
  Mail,
  User,
  Briefcase,
  GraduationCap,
  AlertCircle,
  StickyNote,
  Loader2,
  Award,
  ExternalLink,
  GitFork,
  Star,
  Wallet,
  Sparkles,
} from 'lucide-react';
import { buildApiHeaders, downloadAuthenticatedFile, getApiUrl } from '../api';
import { useNotifications } from './NotificationContext';

const AuditLog = lazy(() => import('./AuditLog').then((m) => ({ default: m.AuditLog })));
const EmailPanel = lazy(() => import('./EmailPanel').then((m) => ({ default: m.EmailPanel })));
const NotesPanel = lazy(() => import('./NotesPanel').then((m) => ({ default: m.NotesPanel })));

interface CandidateProfileProps {
  candidate: Candidate;
  onClose: () => void;
  onUpdateCandidate: (updatedCandidate: Candidate) => void;
  emailServerStatus?: EmailStatus | null;
  hrEmail?: string;
  hrName?: string;
}

type Tab = 'overview' | 'resume' | 'audit' | 'github' | 'email' | 'notes';

function TabFallback() {
  return (
    <div className="flex items-center justify-center py-16 text-stone-500 text-xs gap-2">
      <Loader2 className="w-4 h-4 animate-spin" />
      Loading…
    </div>
  );
}

export function CandidateProfile({
  candidate,
  onClose,
  onUpdateCandidate,
  emailServerStatus,
  hrEmail,
  hrName,
}: CandidateProfileProps) {
  const { showNotification } = useNotifications();
  const [activeTab, setActiveTab] = useState<Tab>('overview');
  const [isUpdatingDecision, setIsUpdatingDecision] = useState(false);
  const [isDownloading, setIsDownloading] = useState(false);
  const apiUrl = getApiUrl();
  const score = Number.isFinite(candidate.score) ? candidate.score : 0;

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const updateDecision = async (decision: Candidate['decision']) => {
    if (candidate.id.startsWith('failed_')) return;
    setIsUpdatingDecision(true);
    try {
      const response = await fetch(`${apiUrl}/api/candidates/${candidate.id}/decision`, {
        method: 'PUT',
        headers: buildApiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ decision }),
      });
      if (!response.ok) throw new Error('Failed to update decision');
      onUpdateCandidate({ ...candidate, decision });
      showNotification(`Decision updated to ${decision.replace(/_/g, ' ')}.`, 'success');
    } catch {
      showNotification('Error updating candidate decision.', 'error');
    } finally {
      setIsUpdatingDecision(false);
    }
  };

  const handleDownload = useCallback(async () => {
    if (!candidate.stored_file) return;
    setIsDownloading(true);
    try {
      await downloadAuthenticatedFile(
        `${apiUrl}/api/uploads/${candidate.stored_file}`,
        candidate.file_name || 'resume'
      );
    } catch {
      showNotification('Unable to download resume. Check API key and try again.', 'error');
    } finally {
      setIsDownloading(false);
    }
  }, [apiUrl, candidate.file_name, candidate.stored_file, showNotification]);

  const tabs = [
    { id: 'overview' as const, label: 'Overview', icon: User },
    { id: 'resume' as const, label: 'Resume & Text', icon: FileText },
    { id: 'audit' as const, label: 'Fairness Audit', icon: ShieldCheck },
    { id: 'github' as const, label: 'GitHub Projects', icon: Github },
    { id: 'email' as const, label: 'Email Draft', icon: Mail },
    { id: 'notes' as const, label: 'Notes', icon: StickyNote },
  ];

  const matchedSet = new Set((candidate.matched_skills || []).map((s) => s.toLowerCase()));
  const missingSkills = candidate.missing_skills || [];
  const isInvalid = Boolean(candidate.error) || candidate.id.startsWith('failed_');

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6">
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        onClick={onClose}
        className="absolute inset-0 bg-stone-950/80 backdrop-blur-sm"
        aria-hidden="true"
      />

      <motion.div
        role="dialog"
        aria-modal="true"
        aria-labelledby="candidate-profile-title"
        initial={{ opacity: 0, y: 40, scale: 0.95 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 20, scale: 0.95 }}
        transition={{ type: 'spring', damping: 25, stiffness: 300 }}
        className="relative glass-panel rounded-3xl shadow-2xl w-full max-w-5xl max-h-[90vh] overflow-hidden flex flex-col"
      >
        <div className="px-6 sm:px-8 py-5 border-b border-stone-850 bg-stone-900/30 flex flex-wrap justify-between items-start gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-3 mb-1">
              <h2 id="candidate-profile-title" className="text-2xl font-display font-bold text-stone-50">
                {candidate.name || candidate.alias}
              </h2>
              <span className="rounded-lg border border-stone-800 bg-stone-900/60 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-stone-300">
                {candidate.decision.replace(/_/g, ' ')}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-4 text-xs text-stone-400">
              <span className="flex items-center gap-1.5">
                <Mail className="w-3.5 h-3.5 text-stone-500" /> {candidate.email || 'No email provided'}
              </span>
              {score > 0 && (
                <span className="flex items-center gap-1 text-emerald-400 font-semibold">
                  Match Score: {score.toFixed(1)}/100
                </span>
              )}
              {candidate.experience_years != null && (
                <span className="flex items-center gap-1 text-cyan-300">
                  <Briefcase className="w-3.5 h-3.5" /> {candidate.experience_years} yrs exp
                </span>
              )}
              {candidate.salary_expectation != null && (
                <span className="flex items-center gap-1 text-amber-300">
                  <Wallet className="w-3.5 h-3.5" /> Expected: {candidate.salary_expectation.toLocaleString()}
                </span>
              )}
            </div>
          </div>
          <div className="flex items-center gap-2.5">
            {!isInvalid && candidate.decision !== 'under_consideration' && candidate.decision !== 'shortlist' && (
              <button
                type="button"
                onClick={() => void updateDecision('under_consideration')}
                disabled={isUpdatingDecision}
                className="bg-stone-100 hover:bg-white text-stone-950 px-4 py-2 rounded-xl text-xs font-semibold transition-all flex items-center gap-2 shadow-lg disabled:opacity-50"
              >
                {isUpdatingDecision ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : 'Move to Pool'}
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label="Close candidate profile"
              className="text-stone-500 hover:text-stone-300 bg-stone-900/40 hover:bg-stone-800 p-2 rounded-xl border border-stone-850/50 transition-all"
            >
              <XCircle className="w-5 h-5" />
            </button>
          </div>
        </div>

        <div className="flex px-6 sm:px-8 border-b border-stone-850 bg-stone-900/10 overflow-x-auto hide-scrollbar" role="tablist" aria-label="Candidate profile sections">
          {tabs.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveTab(tab.id)}
                className={`relative flex items-center gap-2 px-5 py-4 text-xs font-semibold tracking-wide transition-colors whitespace-nowrap ${isActive ? 'text-emerald-400' : 'text-stone-500 hover:text-stone-300'}`}
              >
                <tab.icon className="w-3.5 h-3.5" />
                {tab.label}
                {isActive && (
                  <motion.div
                    layoutId="activeProfileTab"
                    className="absolute bottom-0 left-0 right-0 h-0.5 bg-emerald-400"
                  />
                )}
              </button>
            );
          })}
        </div>

        <div className="p-6 sm:p-8 overflow-y-auto flex-1 bg-stone-950/20 custom-scrollbar" role="tabpanel">
          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={{ duration: 0.15 }}
            >
              {activeTab === 'overview' && (
                <div className="space-y-8">
                  {candidate.error && (
                    <div className="bg-rose-500/10 border border-rose-500/20 rounded-2xl p-5">
                      <h3 className="text-xs font-bold text-rose-400 uppercase tracking-wider mb-1.5 flex items-center gap-2">
                        <AlertCircle className="w-4 h-4" />
                        Validation Error
                      </h3>
                      <p className="text-rose-300 text-xs leading-relaxed">{candidate.error}</p>
                    </div>
                  )}

                  {candidate.summary && !candidate.error && (
                    <div className="glass-panel-interactive rounded-2xl p-5 flex items-start gap-3">
                      <Sparkles className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                      <p className="text-xs sm:text-sm text-stone-300 leading-relaxed">{candidate.summary}</p>
                    </div>
                  )}

                  {candidate.missing_info_flags && candidate.missing_info_flags.length > 0 && (
                    <div className="rounded-2xl border border-amber-500/20 bg-amber-500/5 p-4 flex flex-wrap items-center gap-2">
                      <span className="text-[11px] font-semibold uppercase tracking-wider text-amber-300 mr-1">Missing Info:</span>
                      {candidate.missing_info_flags.map((flag) => (
                        <span key={flag} className="rounded-lg border border-amber-500/20 bg-amber-500/10 px-2.5 py-0.5 text-[11px] text-amber-200">
                          {flag.replace(/_/g, ' ')}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* Skills + Missing Required */}
                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                    <section className="glass-panel-interactive rounded-2xl p-6 space-y-3">
                      <h3 className="text-xs font-semibold text-stone-300 uppercase tracking-wider">
                        Extracted Skills ({candidate.skills.length})
                      </h3>
                      {candidate.skills.length > 0 ? (
                        <div className="flex flex-wrap gap-2">
                          {candidate.skills.map((skill, idx) => {
                            const matched = matchedSet.has(skill.toLowerCase());
                            return (
                              <span
                                key={`${skill}-${idx}`}
                                className={`rounded-lg border px-2.5 py-1 text-xs font-medium ${
                                  matched
                                    ? 'border-emerald-500/30 bg-emerald-500/15 text-emerald-300'
                                    : 'border-stone-800 bg-stone-900/50 text-stone-300'
                                }`}
                              >
                                {skill}
                              </span>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="text-xs text-stone-500">No skills extracted.</p>
                      )}
                      {missingSkills.length > 0 && (
                        <div className="pt-2 border-t border-stone-850/60">
                          <p className="text-[10px] uppercase tracking-wider text-amber-400 mb-2 font-semibold">
                            Missing Role Requirements
                          </p>
                          <div className="flex flex-wrap gap-2">
                            {missingSkills.map((skill) => (
                              <span key={skill} className="rounded-lg border border-amber-500/20 bg-amber-500/10 px-2.5 py-1 text-xs text-amber-300">
                                {skill}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </section>

                    <section className="glass-panel-interactive rounded-2xl p-6 space-y-3">
                      <h3 className="text-xs font-semibold text-stone-300 uppercase tracking-wider flex items-center gap-2">
                        <Award className="w-4 h-4 text-emerald-400" />
                        Certifications &amp; Links
                      </h3>
                      {candidate.certifications && candidate.certifications.length > 0 ? (
                        <ul className="space-y-1.5 text-xs text-stone-300 list-disc list-inside">
                          {candidate.certifications.map((cert, idx) => (
                            <li key={idx}>{cert}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-xs text-stone-500">No certifications detected.</p>
                      )}
                      <div className="flex flex-wrap gap-3 pt-2">
                        {candidate.github_url && (
                          <a
                            href={candidate.github_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-800 bg-stone-900/60 px-3 py-1.5 text-xs text-cyan-300 hover:border-cyan-500/30"
                          >
                            <Github className="w-3.5 h-3.5" /> GitHub <ExternalLink className="w-3 h-3" />
                          </a>
                        )}
                        {candidate.portfolio_url && (
                          <a
                            href={candidate.portfolio_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-800 bg-stone-900/60 px-3 py-1.5 text-xs text-emerald-300 hover:border-emerald-500/30"
                          >
                            Portfolio <ExternalLink className="w-3 h-3" />
                          </a>
                        )}
                      </div>
                    </section>
                  </div>

                  <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                    <div className="space-y-8">
                      <section>
                        <h3 className="text-sm font-semibold text-stone-300 uppercase tracking-wider mb-4 flex items-center gap-2">
                          <Briefcase className="w-4 h-4 text-emerald-400" />
                          Experience
                        </h3>
                        <div className="glass-panel-interactive rounded-2xl p-6 text-sm text-stone-300 whitespace-pre-wrap leading-relaxed">
                          {candidate.experience_summary || 'No experience summary available'}
                        </div>
                      </section>

                      <section>
                        <h3 className="text-sm font-semibold text-stone-300 uppercase tracking-wider mb-4 flex items-center gap-2">
                          <GraduationCap className="w-4 h-4 text-emerald-400" />
                          Education
                        </h3>
                        <div className="glass-panel-interactive rounded-2xl p-6 text-sm text-stone-300 whitespace-pre-wrap leading-relaxed">
                          {candidate.education || 'Not specified'}
                        </div>
                      </section>
                    </div>

                    <div className="space-y-8">
                      <section>
                        <h3 className="text-sm font-semibold text-stone-300 uppercase tracking-wider mb-4 flex items-center gap-2">
                          <FileText className="w-4 h-4 text-emerald-400" />
                          Suggested Interview Questions
                        </h3>
                        <ul className="space-y-4">
                          {(candidate.interview_questions || []).map((q, i) => (
                            <li key={i} className="flex gap-4 glass-panel-interactive rounded-2xl p-5">
                              <span className="flex items-center justify-center w-7 h-7 rounded-lg bg-emerald-500/10 text-emerald-400 font-bold text-xs shrink-0">
                                {i + 1}
                              </span>
                              <span className="text-xs md:text-sm text-stone-300 leading-relaxed pt-0.5">{q}</span>
                            </li>
                          ))}
                          {(!candidate.interview_questions || candidate.interview_questions.length === 0) && (
                            <p className="text-stone-600 text-xs">No questions suggested.</p>
                          )}
                        </ul>
                      </section>
                    </div>
                  </div>
                </div>
              )}

              {activeTab === 'resume' && (
                <div className="h-full min-h-[420px] flex flex-col gap-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <h3 className="text-sm font-semibold text-stone-300 uppercase tracking-wider flex items-center gap-2">
                      <FileText className="w-4 h-4 text-emerald-400" />
                      {candidate.file_name || 'Resume'}
                    </h3>
                    {candidate.stored_file && (
                      <button
                        type="button"
                        onClick={() => void handleDownload()}
                        disabled={isDownloading}
                        className="px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-stone-950 text-xs font-bold rounded-xl transition-all disabled:opacity-50"
                      >
                        {isDownloading ? 'Downloading…' : 'Download Original File'}
                      </button>
                    )}
                  </div>

                  {candidate.redacted_preview ? (
                    <div className="glass-panel rounded-2xl p-6 space-y-2">
                      <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-400">
                        PII-Redacted Parsed Text Preview
                      </p>
                      <pre className="whitespace-pre-wrap font-mono text-xs text-stone-300 leading-relaxed max-h-[380px] overflow-y-auto custom-scrollbar">
                        {candidate.redacted_preview}
                      </pre>
                    </div>
                  ) : (
                    <div className="flex-1 flex items-center justify-center glass-panel rounded-2xl p-8 text-center min-h-[300px]">
                      <p className="text-stone-500 text-xs">
                        {candidate.stored_file
                          ? 'Text preview unavailable; use Download Original File above.'
                          : 'Resume file is not available.'}
                      </p>
                    </div>
                  )}
                </div>
              )}

              {activeTab === 'audit' && (
                <Suspense fallback={<TabFallback />}>
                  <AuditLog
                    audit={candidate.audit}
                    counterfactuals={candidate.counterfactuals || []}
                  />
                </Suspense>
              )}

              {activeTab === 'github' && (
                <div className="space-y-6">
                  {candidate.github?.primary_languages && candidate.github.primary_languages.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[11px] uppercase tracking-wider text-stone-500 font-semibold">Languages:</span>
                      {candidate.github.primary_languages.map((lang) => (
                        <span key={lang} className="rounded-lg border border-stone-800 bg-stone-900/50 px-2.5 py-1 text-xs text-stone-300">
                          {lang}
                        </span>
                      ))}
                    </div>
                  )}

                  {candidate.github?.repos?.length ? (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                      {candidate.github.repos.map((repo, i) => (
                        <motion.a
                          href={repo.url || candidate.github?.profile_url || '#'}
                          target="_blank"
                          rel="noreferrer"
                          initial={{ opacity: 0, scale: 0.95 }}
                          animate={{ opacity: 1, scale: 1 }}
                          transition={{ delay: Math.min(i, 8) * 0.05 }}
                          key={repo.url || `${repo.name}-${i}`}
                          className="glass-panel-interactive rounded-2xl p-6 group block"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <h4 className="font-display font-semibold text-stone-100 group-hover:text-emerald-400 transition-colors">
                              {repo.name}
                            </h4>
                            <ExternalLink className="w-3.5 h-3.5 text-stone-600 group-hover:text-emerald-400 shrink-0" />
                          </div>
                          <p className="text-xs text-stone-400 mt-2 mb-4 line-clamp-2 leading-relaxed">
                            {repo.description || 'No description provided.'}
                          </p>
                          <div className="flex flex-wrap items-center gap-4 text-[10px] font-semibold text-stone-500">
                            {repo.primary_language && (
                              <span className="flex items-center gap-1.5 text-stone-300">
                                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                                {repo.primary_language}
                              </span>
                            )}
                            <span className="flex items-center gap-1">
                              <Star className="w-3 h-3 text-amber-400" /> {repo.stars}
                            </span>
                            <span className="flex items-center gap-1">
                              <GitFork className="w-3 h-3 text-cyan-400" /> {repo.forks}
                            </span>
                            {repo.readme_quality_score > 0 && (
                              <span>Quality: {repo.readme_quality_score.toFixed(0)}/100</span>
                            )}
                          </div>
                        </motion.a>
                      ))}
                    </div>
                  ) : (
                    <div className="text-center py-12 glass-panel rounded-2xl">
                      <Github className="w-10 h-10 text-stone-700 mx-auto mb-4" />
                      <p className="text-stone-500 text-xs">No GitHub repositories retrieved for this candidate.</p>
                      {candidate.github?.note && (
                        <div className="mt-6 inline-flex items-center gap-2 bg-amber-500/10 border border-amber-500/20 text-amber-300 px-4 py-2 rounded-lg text-xs">
                          <AlertCircle className="w-3.5 h-3.5" />
                          {candidate.github.note}
                        </div>
                      )}
                    </div>
                  )}

                  {candidate.github?.fallback_url && !candidate.github?.repos?.length && (
                    <div className="bg-emerald-500/5 border border-emerald-500/10 rounded-2xl p-6 mt-4">
                      <h3 className="text-xs font-bold text-emerald-400 uppercase tracking-wider mb-2 flex items-center gap-2">
                        <Github className="w-4 h-4" />
                        Open Profile Directly
                      </h3>
                      <p className="text-xs text-emerald-300/80 mb-4">
                        {candidate.github.note || 'Inspect repositories directly on GitHub.'}
                      </p>
                      <a
                        href={candidate.github.fallback_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-2 bg-emerald-500 text-stone-950 px-5 py-2.5 rounded-xl font-semibold text-xs hover:bg-emerald-400 transition-all shadow-lg shadow-emerald-500/10"
                      >
                        Open GitHub Profile
                      </a>
                    </div>
                  )}
                </div>
              )}

              {activeTab === 'email' && (
                <Suspense fallback={<TabFallback />}>
                  <EmailPanel
                    emailSubject={candidate.communication?.subject || 'Update on your application'}
                    emailContent={candidate.communication?.body || ''}
                    emailStatus={candidate.communication?.status || 'draft'}
                    candidateName={candidate.name || candidate.alias}
                    candidateEmail={candidate.email || ''}
                    candidateId={candidate.id}
                    emailServerStatus={emailServerStatus}
                    hrEmail={hrEmail}
                    hrName={hrName}
                    onEmailSent={(subject, body, status) => {
                      onUpdateCandidate({
                        ...candidate,
                        communication: { subject, body, status },
                      });
                    }}
                  />
                </Suspense>
              )}

              {activeTab === 'notes' && (
                <Suspense fallback={<TabFallback />}>
                  <NotesPanel
                    key={candidate.id}
                    candidateId={candidate.id}
                    initialNotes={candidate.notes}
                    onUpdateNotes={(notes) => onUpdateCandidate({ ...candidate, notes })}
                  />
                </Suspense>
              )}
            </motion.div>
          </AnimatePresence>
        </div>

        <div className="px-6 sm:px-8 py-5 border-t border-stone-850 bg-stone-900/30 flex flex-wrap justify-between items-center gap-3">
          <div className="flex flex-wrap gap-2">
            {!isInvalid && candidate.decision !== 'rejected' && (
              <button
                type="button"
                disabled={isUpdatingDecision}
                onClick={() => void updateDecision('rejected')}
                className="px-4 py-2 border border-rose-500/25 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20 rounded-xl text-xs font-semibold transition-all disabled:opacity-50"
              >
                Reject
              </button>
            )}
            {!isInvalid && candidate.decision !== 'review' && (
              <button
                type="button"
                disabled={isUpdatingDecision}
                onClick={() => void updateDecision('review')}
                className="px-4 py-2 border border-cyan-500/25 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 rounded-xl text-xs font-semibold transition-all disabled:opacity-50"
              >
                Move to Review
              </button>
            )}
          </div>

          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onClose}
              className="px-5 py-2 text-stone-400 font-semibold hover:text-stone-100 hover:bg-stone-900/40 rounded-xl transition-all border border-transparent hover:border-stone-850 text-xs"
            >
              Close Profile
            </button>
            {!isInvalid && candidate.decision !== 'shortlist' && (
              <button
                type="button"
                disabled={isUpdatingDecision}
                onClick={async () => {
                  await updateDecision('shortlist');
                  onClose();
                }}
                className="px-5 py-2 bg-emerald-500 text-stone-950 font-bold hover:bg-emerald-400 rounded-xl transition-all shadow-lg shadow-emerald-500/10 text-xs disabled:opacity-50"
              >
                Shortlist Candidate
              </button>
            )}
          </div>
        </div>
      </motion.div>
    </div>
  );
}
