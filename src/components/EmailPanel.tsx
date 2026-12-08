import { useEffect, useState } from 'react';
import { motion } from 'motion/react';
import { Check, Copy, Loader2, Mail, Send } from 'lucide-react';
import { buildApiHeaders, getApiUrl } from '../api';
import { EmailStatus } from '../types';
import { useNotifications } from './NotificationContext';

interface EmailPanelProps {
  emailSubject?: string;
  emailContent: string;
  emailStatus?: string;
  candidateName: string;
  candidateEmail: string;
  candidateId: string;
  emailServerStatus?: EmailStatus | null;
  hrEmail?: string;
  hrName?: string;
  onEmailSent?: (subject: string, body: string, status: string) => void;
}

export function EmailPanel({
  emailSubject = 'Update on your application',
  emailContent,
  emailStatus = 'draft',
  candidateName,
  candidateEmail,
  candidateId,
  emailServerStatus,
  hrEmail,
  hrName,
  onEmailSent,
}: EmailPanelProps) {
  const { showNotification } = useNotifications();
  const [subject, setSubject] = useState(emailSubject || 'Update on your application');
  const [body, setBody] = useState(emailContent || '');
  const [status, setStatus] = useState(emailStatus || 'draft');
  const [copied, setCopied] = useState(false);
  const [isSending, setIsSending] = useState(false);

  useEffect(() => {
    setSubject(emailSubject || 'Update on your application');
    setBody(emailContent || '');
    setStatus(emailStatus || 'draft');
  }, [candidateId, emailSubject, emailContent, emailStatus]);

  const mailtoLink = `mailto:${encodeURIComponent(candidateEmail || '')}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(`To: ${candidateEmail || '(no email)'}\nSubject: ${subject}\n\n${body}`);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      showNotification('Unable to copy to clipboard.', 'error');
    }
  };

  const handleServerSend = async () => {
    if (!candidateEmail) {
      showNotification(`No email address available for ${candidateName}.`, 'error');
      return;
    }
    setIsSending(true);
    try {
      const response = await fetch(`${getApiUrl()}/api/send-email`, {
        method: 'POST',
        headers: buildApiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          candidate_id: candidateId,
          recipient_email: candidateEmail,
          subject,
          body,
          hr_email: hrEmail || undefined,
          hr_name: hrName || undefined,
        }),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({ detail: 'Failed to send email' }));
        throw new Error(err.detail || 'Failed to send email');
      }
      const data = await response.json();
      const newStatus = data?.data?.status || 'sent';
      setStatus(newStatus);
      onEmailSent?.(subject, body, newStatus);
      showNotification(data.message || `Email sent to ${candidateEmail}`, 'success');
    } catch (err) {
      showNotification(err instanceof Error ? err.message : 'Failed to send email', 'error');
    } finally {
      setIsSending(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.25 }}
      className="glass-panel rounded-2xl p-6 sm:p-8 flex flex-col gap-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-lg font-display font-semibold text-stone-100 flex items-center gap-2">
          <Mail className="w-5 h-5 text-emerald-400 text-glow-emerald" />
          Candidate Email Draft
        </h3>
        <div className="flex items-center gap-2">
          <span className={`text-[10px] font-bold tracking-wider px-3 py-1 rounded-full uppercase border ${
            status === 'sent'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : status === 'failed'
                ? 'border-rose-500/30 bg-rose-500/10 text-rose-300'
                : 'border-stone-800 bg-stone-900/50 text-stone-400'
          }`}>
            Status: {status}
          </span>
        </div>
      </div>

      <div className="space-y-3">
        <div>
          <label htmlFor="email-subject" className="block text-[10px] font-semibold uppercase tracking-wider text-stone-500 mb-1.5">
            Subject
          </label>
          <input
            id="email-subject"
            type="text"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            className="w-full rounded-xl border border-stone-850 bg-stone-950/60 px-4 py-2.5 text-sm text-stone-100 outline-none focus:border-emerald-400/50 focus:ring-2 focus:ring-emerald-400/15"
          />
        </div>

        <div>
          <label htmlFor="email-body" className="block text-[10px] font-semibold uppercase tracking-wider text-stone-500 mb-1.5">
            Body (To: {candidateEmail || 'No email on file'})
          </label>
          <textarea
            id="email-body"
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={10}
            placeholder="No email template available for this candidate."
            className="w-full bg-stone-950/60 border border-stone-850 rounded-xl p-4 text-xs sm:text-sm text-stone-300 font-mono leading-relaxed shadow-inner outline-none focus:border-emerald-400/50 focus:ring-2 focus:ring-emerald-400/15 resize-y custom-scrollbar"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3 pt-2">
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="flex items-center gap-2 rounded-xl border border-stone-800 bg-stone-900/50 px-4 py-2.5 text-xs font-semibold text-stone-300 hover:bg-stone-800 transition-colors"
        >
          {copied ? <Check className="w-4 h-4 text-emerald-400" /> : <Copy className="w-4 h-4" />}
          {copied ? 'Copied' : 'Copy Draft'}
        </button>

        <a
          href={mailtoLink}
          className="flex items-center gap-2 rounded-xl border border-cyan-500/25 bg-cyan-500/10 hover:bg-cyan-500/20 text-cyan-300 px-5 py-2.5 font-semibold text-xs transition-all"
        >
          <Mail className="w-4 h-4" />
          Open in Email App
        </a>

        {emailServerStatus?.auto_send_allowed && (
          <button
            type="button"
            onClick={() => void handleServerSend()}
            disabled={isSending || !candidateEmail || !subject.trim() || !body.trim()}
            className="flex items-center gap-2 bg-gradient-to-r from-emerald-500 to-teal-500 hover:from-emerald-400 hover:to-teal-400 text-stone-950 px-6 py-2.5 rounded-xl font-bold text-xs uppercase tracking-wider transition-all shadow-[0_0_20px_rgba(16,185,129,0.2)] disabled:opacity-50"
          >
            {isSending ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
            {isSending ? 'Sending…' : `Send via ${emailServerStatus.provider.toUpperCase()}`}
          </button>
        )}
      </div>
    </motion.div>
  );
}
