import React, { useState, useEffect, useMemo, useRef } from 'react';
import {
  FileText,
  X,
  CheckCircle,
  Upload,
  Loader2,
  Sparkles,
  Download,
  Save,
} from 'lucide-react';
import { jsPDF } from 'jspdf';
import { authFetch } from '../../api';

const stripHtmlTags = (str) => {
  if (str === null || str === undefined) return '';
  return String(str).replace(/<[^>]*>?/gm, '');
};

const StatementRecorder = ({ report, currentUser, onClose, onStatementSaved }) => {
  const [category, setCategory] = useState('COMPLAINANT');
  const [personName, setPersonName] = useState(stripHtmlTags(report?.complainant_name || ''));
  const [content, setContent] = useState('');
  const [isSaving, setIsSaving] = useState(false);

  // 'WRITE' | 'PREVIEW' | 'DOCX' | 'HANDWRITTEN'
  const [viewMode, setViewMode] = useState('WRITE');
  const [docxFile, setDocxFile] = useState(null);
  const [handwrittenFile, setHandwrittenFile] = useState(null);
  const [isParsingHandwritten, setIsParsingHandwritten] = useState(false);
  const [statusBanner, setStatusBanner] = useState(null);

  const [clientPhone, setClientPhone] = useState(stripHtmlTags(report?.client_phone || ''));
  const [clientEmail, setClientEmail] = useState(stripHtmlTags(report?.client_email || ''));
  const [sendClientReceipt, setSendClientReceipt] = useState(true);
  const [nextStep, setNextStep] = useState('AWAITING FURTHER POLICE INVESTIGATION');

  const [pageAlert, setPageAlert] = useState(null);
  const prevPageCountRef = useRef(1);

  const [meta, setMeta] = useState({
    date: '',
    time: '',
    place: stripHtmlTags(report?.station || currentUser?.station || 'UNKNOWN STATION'),
    sdRef: stripHtmlTags(report?.sdRef || report?.sd_ref || 'UNKNOWN REF'),
  });

  useEffect(() => {
    const now = new Date();
    const dateStr = now
      .toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit' })
      .replace(/ /g, ' ')
      .toUpperCase();
    const timeStr =
      now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'C';
    setMeta((prev) => ({ ...prev, date: dateStr, time: timeStr }));
  }, []);

  const dynamicTitle = `STATEMENT OF ${category}`;
  const formattedRefHeader = /^(SD|CRB|CRR|DEF|GEF|CID|TAR)/i.test(meta.sdRef.trim())
    ? meta.sdRef.trim().toUpperCase()
    : `SD REF: ${meta.sdRef.trim().toUpperCase()}`;

  // A4 Line-Wrap & Multi-Page Break Calculator
  const pagination = useMemo(() => {
    const CHARS_PER_LINE = 78;
    const CONT_PAGE_LINES = 41;

    const wrapTextToLines = (text) => {
      if (!text) return [];
      const paragraphs = String(text).split('\n');
      const wrapped = [];
      paragraphs.forEach((para) => {
        if (para.length === 0) {
          wrapped.push('');
          return;
        }
        let remaining = para;
        while (remaining.length > CHARS_PER_LINE) {
          let breakIdx = remaining.lastIndexOf(' ', CHARS_PER_LINE);
          if (breakIdx <= 0) breakIdx = CHARS_PER_LINE;
          wrapped.push(remaining.slice(0, breakIdx));
          remaining = remaining.slice(breakIdx).trimStart();
        }
        wrapped.push(remaining);
      });
      return wrapped;
    };

    const profileHeader = `${(personName || '').trim().toUpperCase()} STATES THAT;`;
    const headerLines = Math.max(1, wrapTextToLines(profileHeader).length);
    const firstPageCapacity = Math.max(18, 38 - headerLines);

    const allLines = wrapTextToLines(content);
    const pages = [];

    if (allLines.length === 0) {
      pages.push([]);
    } else {
      pages.push(allLines.slice(0, firstPageCapacity));
      let cursor = firstPageCapacity;
      while (cursor < allLines.length) {
        pages.push(allLines.slice(cursor, cursor + CONT_PAGE_LINES));
        cursor += CONT_PAGE_LINES;
      }
    }

    const totalPages = pages.length;
    const activeCapacity = totalPages === 1 ? firstPageCapacity : CONT_PAGE_LINES;
    const currentPageLines = pages[totalPages - 1]?.length || 0;
    const linesRemaining = Math.max(0, activeCapacity - currentPageLines);
    const fillPercent = Math.min(100, Math.round((currentPageLines / activeCapacity) * 100));

    return {
      pages,
      totalPages,
      totalLines: allLines.length,
      currentPageLines,
      activeCapacity,
      linesRemaining,
      fillPercent,
    };
  }, [personName, content]);

  useEffect(() => {
    if (pagination.totalPages > prevPageCountRef.current) {
      setPageAlert(`Page ${pagination.totalPages - 1} is full — proceeding to Page ${pagination.totalPages}.`);
      const timer = setTimeout(() => setPageAlert(null), 5000);
      prevPageCountRef.current = pagination.totalPages;
      return () => clearTimeout(timer);
    }
    prevPageCountRef.current = pagination.totalPages;
  }, [pagination.totalPages]);

  // 1. Commit System-Typed (or Reviewed Handwritten) Statement
  const handleSave = async (e) => {
    e.preventDefault();
    setIsSaving(true);
    setStatusBanner(null);

    const payload = {
      statement_category: category,
      person_name: personName,
      date_recorded: meta.date,
      time_recorded: meta.time,
      place_recorded: meta.place,
      sd_ref: meta.sdRef,
      offence: stripHtmlTags(report?.offence || '').trim().toUpperCase() || null,
      content: content,
      client_phone: category === 'COMPLAINANT' ? stripHtmlTags(clientPhone).trim() || null : null,
      client_email: category === 'COMPLAINANT' ? stripHtmlTags(clientEmail).trim() || null : null,
      send_client_receipt: category === 'COMPLAINANT' ? sendClientReceipt : false,
      next_step: category === 'COMPLAINANT' ? nextStep : null,
    };

    try {
      const reportId = report.sn || report.id;
      const res = await authFetch(`/api/v1/reports/${reportId}/statements`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Failed to save statement.');
      }
      alert('Statement securely attached to case file.');
      if (onStatementSaved) onStatementSaved();
      onClose();
    } catch (err) {
      alert(`Error: ${err.message}`);
    } finally {
      setIsSaving(false);
    }
  };

  // 2. Upload Typed Word (.docx) Statement Directly
  const handleUploadDocx = async () => {
    if (!docxFile) return alert('Please select a .docx file first.');
    if (!personName.trim()) return alert('Please enter the Name & Particulars of the statement maker.');

    setIsSaving(true);
    setStatusBanner(null);
    try {
      const reportId = report.sn || report.id;
      const fd = new FormData();
      fd.append('statement_category', category);
      fd.append('person_name', personName.trim());
      fd.append('date_recorded', meta.date);
      fd.append('time_recorded', meta.time);
      fd.append('place_recorded', meta.place);
      fd.append('sd_ref', meta.sdRef);
      fd.append('offence', stripHtmlTags(report?.offence || '').trim().toUpperCase());
      fd.append('client_phone', category === 'COMPLAINANT' ? stripHtmlTags(clientPhone).trim() : '');
      fd.append('client_email', category === 'COMPLAINANT' ? stripHtmlTags(clientEmail).trim() : '');
      fd.append('send_client_receipt', String(category === 'COMPLAINANT' && sendClientReceipt));
      fd.append('next_step', category === 'COMPLAINANT' ? nextStep : '');
      fd.append('file', docxFile);

      const res = await authFetch(`/api/v1/reports/${reportId}/statements/upload-docx`, {
        method: 'POST',
        body: fd,
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to upload .docx statement.');

      alert(`✅ Word statement extracted (${data.extracted_chars || 0} chars) and archived to case file.`);
      if (onStatementSaved) onStatementSaved();
      onClose();
    } catch (err) {
      alert(`Upload Failed: ${err.message}`);
    } finally {
      setIsSaving(false);
    }
  };

  // 3. Parse Handwritten Statement (PDF / Image) via Gemini Vision -> Pre-fills Editor
  const handleParseHandwritten = async () => {
    if (!handwrittenFile) return alert('Please select a PDF or photo of the handwritten statement.');

    setIsParsingHandwritten(true);
    setStatusBanner(null);
    try {
      const reportId = report.sn || report.id;
      const fd = new FormData();
      fd.append('file', handwrittenFile);

      const res = await authFetch(`/api/v1/reports/${reportId}/statements/parse-handwritten`, {
        method: 'POST',
        body: fd,
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Handwritten parsing failed.');

      const parsed = data.parsed || {};
      if (parsed.statement_category) {
        const cat = parsed.statement_category.toUpperCase();
        if (['COMPLAINANT', 'WITNESS', 'ACCUSED', 'SUSPECT', 'CHARGE AND CAUTION'].includes(cat)) {
          setCategory(cat);
        }
      }
      if (parsed.person_name) setPersonName(parsed.person_name);
      if (parsed.content) setContent(parsed.content);
      setMeta((prev) => ({
        date: parsed.date_recorded || prev.date,
        time: parsed.time_recorded || prev.time,
        place: parsed.place_recorded || prev.place,
        sdRef: parsed.sd_ref || prev.sdRef,
      }));

      setStatusBanner(
        '✅ Handwritten statement transcribed! Please review and correct any names or dates below before committing.'
      );
      setViewMode('WRITE');
    } catch (err) {
      alert(`Handwriting Parse Error: ${err.message}`);
    } finally {
      setIsParsingHandwritten(false);
    }
  };

  const generatePDF = () => {
    const doc = new jsPDF();
    doc.setFont('helvetica');

    const leftMargin = 14;
    const dividerX = 52;
    const contentLeft = 57;
    const rightMargin = 196;
    const maxLineWidth = rightMargin - contentLeft;
    const rightCenterX = contentLeft + maxLineWidth / 2;
    const pageBottomLimit = 272;

    // Vertical margin divider on Page 1
    doc.setDrawColor(180);
    doc.line(dividerX, 16, dividerX, 276);

    // Left Margin: ONLY Date, Time, Place, Ref
    let leftY = 22;
    const leftMeta = [
      { label: 'DATE', val: meta.date },
      { label: 'TIME', val: meta.time },
      { label: 'PLACE', val: meta.place },
      { label: 'REF', val: formattedRefHeader },
    ];
    leftMeta.forEach(({ label, val }) => {
      doc.setFontSize(8);
      doc.setFont('helvetica', 'bold');
      doc.setTextColor(90, 98, 110);
      doc.text(label, leftMargin, leftY);
      leftY += 4.5;

      doc.setFontSize(9);
      doc.setFont('helvetica', label === 'REF' ? 'bold' : 'normal');
      doc.setTextColor(20, 20, 20);
      const wrappedMeta = doc.splitTextToSize(
        String(val || 'N/A').toUpperCase(),
        dividerX - leftMargin - 4
      );
      doc.text(wrappedMeta, leftMargin, leftY);
      leftY += wrappedMeta.length * 4.5 + 5;
    });

    // Right Column: Centered Underlined Heading -> Particulars -> Narrative
    let currentY = 22;
    doc.setTextColor(20, 20, 20);
    doc.setFontSize(12);
    doc.setFont('helvetica', 'bold');
    doc.text(dynamicTitle, rightCenterX, currentY, { align: 'center' });
    const titleWidth = doc.getTextWidth(dynamicTitle);
    doc.setDrawColor(20);
    doc.setLineWidth(0.4);
    doc.line(rightCenterX - titleWidth / 2, currentY + 1.5, rightCenterX + titleWidth / 2, currentY + 1.5);
    doc.setLineWidth(0.2);

    currentY += 10;

    const profileHeader = personName.trim().toUpperCase();
    doc.setFontSize(10);
    doc.setFont('helvetica', 'bold');
    const headerLines = doc.splitTextToSize(profileHeader, maxLineWidth);
    headerLines.forEach((line) => {
      doc.text(line, contentLeft, currentY);
      currentY += 5.5;
    });

    currentY += 3;
    doc.setFont('helvetica', 'normal');

    const textLines = doc.splitTextToSize(content, maxLineWidth);
    let pageNum = 1;

    textLines.forEach((line) => {
      if (currentY > pageBottomLimit) {
        doc.addPage();
        pageNum += 1;
        doc.setDrawColor(180);
        doc.line(dividerX, 22, dividerX, 276);

        doc.setFontSize(8.5);
        doc.setFont('helvetica', 'bold');
        doc.setTextColor(20, 20, 20);
        doc.text(formattedRefHeader, leftMargin, 16);
        doc.text(`${dynamicTitle} (CONT. — PAGE ${pageNum})`, contentLeft, 16);

        currentY = 26;
        doc.setFontSize(10);
        doc.setFont('helvetica', 'normal');
      }
      doc.text(line, contentLeft, currentY);
      currentY += 6;
    });

    // Minified Recorded By line
    currentY += 10;
    if (currentY > pageBottomLimit - 6) {
      doc.addPage();
      pageNum += 1;
      currentY = 26;
    }
    doc.setFontSize(8);
    doc.setFont('helvetica', 'bold');
    doc.setTextColor(107, 114, 128);
    const officerSig = `${currentUser?.fnum || ''} ${currentUser?.rank || ''} ${currentUser?.name || ''}`
      .trim()
      .toUpperCase();
    doc.text(`RECORDED BY: ${officerSig}`, contentLeft, currentY);

    // Minified System Footer on all pages
    const totalPdfPages = doc.internal.getNumberOfPages();
    for (let i = 1; i <= totalPdfPages; i++) {
      doc.setPage(i);
      doc.setFontSize(7);
      doc.setFont('helvetica', 'normal');
      doc.setTextColor(120, 126, 138);
      doc.text(`KMP-CSDMS | ${formattedRefHeader} | ${officerSig}`, leftMargin, 288);
      doc.text(`Page ${i} of ${totalPdfPages}`, rightMargin, 288, { align: 'right' });
    }

    const safeName = personName.trim().slice(0, 35).replace(/[^a-zA-Z0-9]/g, '_');
    doc.save(`${meta.sdRef.replace(/[\/:\s]+/g, '_')}_${category}_${safeName || 'STATEMENT'}.pdf`);
  };

  return (
    <div className="fixed inset-0 bg-slate-950/85 z-[99999] flex items-center justify-center p-2 sm:p-4">
      <div className="bg-white dark:bg-slate-900 w-[96vw] max-w-[1280px] h-[92vh] rounded-xl shadow-2xl overflow-hidden flex flex-col border border-slate-300 dark:border-slate-700">
        <div className="bg-slate-900 px-5 py-3 flex flex-wrap justify-between items-center gap-3 text-white shrink-0 border-b border-amber-500">
          <div className="flex items-center gap-3">
            <h3 className="font-black text-sm uppercase tracking-wider flex items-center">
              <FileText className="mr-2 w-4 h-4 text-amber-400" /> Official Statement Recording
            </h3>
            <span className="px-2.5 py-0.5 rounded-full bg-amber-500/20 border border-amber-400/50 text-amber-300 text-[11px] font-black uppercase tracking-wider">
              Page {pagination.totalPages} • {pagination.totalLines} Lines
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex bg-slate-800 p-0.5 rounded-lg border border-slate-700">
              {[
                { id: 'WRITE', label: '✍️ Write' },
                { id: 'DOCX', label: '📄 Upload .docx' },
                { id: 'HANDWRITTEN', label: '✨ Scan Handwritten' },
                { id: 'PREVIEW', label: `A4 Pages (${pagination.totalPages})` },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setViewMode(tab.id)}
                  className={`px-2.5 py-1 rounded-md text-[11px] font-extrabold uppercase transition cursor-pointer ${
                    viewMode === tab.id ? 'bg-amber-600 text-white shadow' : 'text-slate-300 hover:text-white'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <button onClick={onClose} className="hover:bg-slate-700 p-1.5 rounded transition cursor-pointer">
              <X size={18} />
            </button>
          </div>
        </div>

        {statusBanner && (
          <div className="bg-emerald-700 text-white px-5 py-2 text-xs font-extrabold flex items-center justify-between shrink-0">
            <span>{statusBanner}</span>
            <button type="button" onClick={() => setStatusBanner(null)} className="text-white/80 hover:text-white cursor-pointer">
              <X size={14} />
            </button>
          </div>
        )}

        {pageAlert && (
          <div className="bg-blue-600 text-white px-5 py-2 text-xs font-extrabold flex items-center justify-between animate-in fade-in shrink-0">
            <span className="flex items-center">
              <CheckCircle className="w-4 h-4 mr-2 shrink-0" /> {pageAlert}
            </span>
            <button type="button" onClick={() => setViewMode('PREVIEW')} className="underline text-[11px] font-black uppercase cursor-pointer">
              Inspect A4 Pages →
            </button>
          </div>
        )}

        <div className="p-4 sm:p-6 overflow-y-auto flex-1 bg-slate-100 dark:bg-slate-950 custom-scrollbar">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
            <div className="lg:col-span-3 space-y-3 bg-white dark:bg-slate-900 p-4 rounded-xl border border-slate-300 dark:border-slate-700 shadow-sm lg:sticky lg:top-0">
              <div>
                <label className="block text-[10px] font-black text-slate-500 uppercase">Statement Category</label>
                <select
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                  className="w-full mt-1 p-2 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 outline-none bg-white dark:bg-slate-800 focus:border-amber-500 cursor-pointer"
                >
                  <option value="COMPLAINANT">COMPLAINANT</option>
                  <option value="WITNESS">WITNESS</option>
                  <option value="ACCUSED">ACCUSED</option>
                  <option value="SUSPECT">SUSPECT</option>
                  <option value="CHARGE AND CAUTION">CHARGE AND CAUTION</option>
                </select>
              </div>

              <div className="grid grid-cols-2 lg:grid-cols-1 gap-2.5 pt-2 border-t border-slate-200 dark:border-slate-800">
                <div>
                  <label className="block text-[10px] font-black text-slate-500 uppercase">Date</label>
                  <input
                    type="text"
                    value={meta.date}
                    onChange={(e) => setMeta({ ...meta, date: e.target.value.toUpperCase() })}
                    className="w-full mt-0.5 px-2 py-1 font-mono text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-black text-slate-500 uppercase">Time</label>
                  <input
                    type="text"
                    value={meta.time}
                    onChange={(e) => setMeta({ ...meta, time: e.target.value.toUpperCase() })}
                    className="w-full mt-0.5 px-2 py-1 font-mono text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-black text-slate-500 uppercase">Place (Station)</label>
                  <input
                    type="text"
                    value={meta.place}
                    onChange={(e) => setMeta({ ...meta, place: e.target.value.toUpperCase() })}
                    className="w-full mt-0.5 px-2 py-1 text-xs font-bold uppercase rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500"
                  />
                </div>
                <div>
                  <label className="block text-[10px] font-black text-slate-500 uppercase">SD Ref / CRB / CRR No</label>
                  <input
                    type="text"
                    value={meta.sdRef}
                    onChange={(e) => setMeta({ ...meta, sdRef: e.target.value.toUpperCase() })}
                    className="w-full mt-0.5 px-2 py-1 text-xs font-extrabold text-blue-600 dark:text-blue-400 uppercase rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 outline-none focus:border-amber-500"
                  />
                </div>
              </div>

              {category === 'COMPLAINANT' && (
                <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2.5 bg-amber-50/60 dark:bg-amber-950/20 p-2.5 rounded-lg border border-amber-200 dark:border-amber-900/50">
                  <div className="text-[10px] font-black text-amber-800 dark:text-amber-400 uppercase tracking-wider">
                    📲 Case Logging Notifier (Complainant)
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">
                      Complainant Phone (Any Country)
                    </label>
                    <input
                      type="tel"
                      placeholder="+256772... / +254... / +44..."
                      value={clientPhone}
                      onChange={(e) => setClientPhone(stripHtmlTags(e.target.value))}
                      className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">
                      Complainant Email
                    </label>
                    <input
                      type="email"
                      placeholder="complainant@example.com"
                      value={clientEmail}
                      onChange={(e) => setClientEmail(stripHtmlTags(e.target.value))}
                      className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                    />
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">
                      Next Step / Procedural Action
                    </label>
                    <select
                      value={nextStep}
                      onChange={(e) => setNextStep(e.target.value)}
                      className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500 cursor-pointer"
                    >
                      <option value="AWAITING FURTHER POLICE INVESTIGATION">AWAITING FURTHER POLICE INVESTIGATION</option>
                      <option value="FILE AWAITING STATE ATTORNEY / DPP PERUSAL">FILE AWAITING STATE ATTORNEY / DPP PERUSAL</option>
                      <option value="PENDING CLIENT'S FURTHER OPINION / SUBMISSION">PENDING CLIENT&apos;S FURTHER OPINION / SUBMISSION</option>
                      <option value="SUSPECT(S) PENDING COURT PRODUCTION">SUSPECT(S) PENDING COURT PRODUCTION</option>
                      <option value="REFERRED FOR ALTERNATIVE DISPUTE RESOLUTION (ADR)">REFERRED FOR ADR</option>
                    </select>
                  </div>
                  <label className="flex items-start gap-2 pt-1 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={sendClientReceipt}
                      onChange={(e) => setSendClientReceipt(e.target.checked)}
                      className="mt-0.5 accent-amber-600 cursor-pointer"
                    />
                    <span className="text-[10px] font-bold text-slate-700 dark:text-slate-300 leading-tight">
                      Dispatch Case Ref &amp; AES-256 Encrypted Statement PDF to Complainant
                    </span>
                  </label>
                </div>
              )}

              <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2">
                <div className="flex justify-between items-center text-[10px] font-black uppercase text-slate-600 dark:text-slate-300">
                  <span>Active Page {pagination.totalPages}</span>
                  <span>
                    {pagination.currentPageLines} / {pagination.activeCapacity} Lines
                  </span>
                </div>
                <div className="w-full bg-slate-200 dark:bg-slate-800 rounded-full h-2 overflow-hidden">
                  <div
                    className={`h-full transition-all duration-200 ${
                      pagination.fillPercent >= 90
                        ? 'bg-red-600'
                        : pagination.fillPercent >= 70
                        ? 'bg-amber-500'
                        : 'bg-emerald-600'
                    }`}
                    style={{ width: `${pagination.fillPercent}%` }}
                  />
                </div>
                <div className="text-[10px] font-bold text-slate-500 dark:text-slate-400">
                  {pagination.linesRemaining <= 3
                    ? `⚠️ ${pagination.linesRemaining} line(s) left before Page ${pagination.totalPages + 1}.`
                    : `${pagination.linesRemaining} line(s) remaining on Page ${pagination.totalPages}.`}
                </div>
              </div>
            </div>

            <div className="lg:col-span-9 space-y-4">
              {viewMode === 'WRITE' && (
                <div className="bg-white dark:bg-slate-900 p-5 sm:p-7 rounded-xl border border-slate-300 dark:border-slate-700 shadow-md space-y-4">
                  <h2 className="text-center font-black text-lg text-slate-800 dark:text-slate-100 uppercase underline underline-offset-4 decoration-2">
                    {dynamicTitle}
                  </h2>

                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1 text-xs">
                      Name &amp; Full UPF Identity Particulars of {category} *
                    </label>
                    <textarea
                      rows="3"
                      placeholder="E.g. A/2408 AIP AFEDRA VINCENT, MALE ADULT AGED 32, A POLICE OFFICER ATTACHED TO KMP HEADQUARTERS, RESIDENT OF THE SAME ADDRESS, TELEPHONE NUMBER 0779302872"
                      value={personName}
                      onChange={(e) => setPersonName(e.target.value)}
                      className="w-full p-3 border border-slate-300 dark:border-slate-700 rounded-lg outline-none uppercase font-bold text-sm leading-snug bg-slate-50 dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:border-amber-500 focus:bg-white dark:focus:bg-slate-900 resize-y"
                    />
                  </div>

                  <div>
                    <div className="flex justify-between items-center mb-1">
                      <label className="block font-bold text-slate-700 dark:text-slate-300 text-xs">
                        Narrative / Statement Content *
                      </label>
                      <span className="text-[11px] font-extrabold text-amber-700 dark:text-amber-400">
                        {pagination.totalPages > 1
                          ? `Continuing on Page ${pagination.totalPages} of ${pagination.totalPages}`
                          : 'Page 1 of 1'}
                      </span>
                    </div>
                    <textarea
                      rows="20"
                      placeholder="States that; On Monday 31 Mar 25 at about 1500 Hrs..."
                      value={content}
                      onChange={(e) => setContent(e.target.value)}
                      className="w-full p-4 border border-slate-300 dark:border-slate-700 rounded-lg outline-none font-mono text-sm leading-relaxed bg-white dark:bg-slate-950 text-slate-900 dark:text-slate-100 custom-scrollbar focus:border-amber-500 min-h-[460px]"
                    />
                  </div>
                </div>
              )}

              {viewMode === 'DOCX' && (
                <div className="bg-white dark:bg-slate-900 p-6 sm:p-8 rounded-xl border border-slate-300 dark:border-slate-700 shadow-md space-y-5">
                  <div className="border-b border-slate-200 dark:border-slate-800 pb-3">
                    <h2 className="font-black text-base text-slate-800 dark:text-slate-100 uppercase flex items-center">
                      <Upload className="w-4 h-4 mr-2 text-amber-600" /> Upload Typed Microsoft Word Statement (.docx)
                    </h2>
                    <p className="text-xs text-slate-500 mt-1">
                      Text will be extracted directly into the Case Diary timeline while the original unaltered{' '}
                      <code>.docx</code> file is archived in encrypted cloud storage.
                    </p>
                  </div>

                  <div>
                    <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1 text-xs">
                      Name &amp; Full UPF Identity Particulars of {category} *
                    </label>
                    <textarea
                      rows="2"
                      placeholder="E.g. A/2408 AIP AFEDRA VINCENT, M/A AGED 32, POLICE OFFICER..."
                      value={personName}
                      onChange={(e) => setPersonName(e.target.value)}
                      className="w-full p-3 border border-slate-300 dark:border-slate-700 rounded-lg outline-none uppercase font-bold text-xs bg-slate-50 dark:bg-slate-800 text-slate-900 dark:text-slate-100 focus:border-amber-500"
                    />
                  </div>

                  <div className="border-2 border-dashed border-amber-400 dark:border-amber-700 rounded-xl p-8 text-center bg-amber-50/40 dark:bg-amber-950/20 space-y-3">
                    <Upload className="w-10 h-10 mx-auto text-amber-600" />
                    <div className="text-xs font-extrabold text-slate-700 dark:text-slate-200">
                      {docxFile ? `Selected: ${docxFile.name}` : 'Select a typed .docx statement file'}
                    </div>
                    <input
                      type="file"
                      accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                      onChange={(e) => setDocxFile(e.target.files?.[0] || null)}
                      className="text-xs file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-amber-600 file:text-white hover:file:bg-amber-700 cursor-pointer"
                    />
                  </div>

                  <div className="flex justify-end">
                    <button
                      type="button"
                      onClick={handleUploadDocx}
                      disabled={isSaving || !docxFile || !personName.trim()}
                      className="px-6 py-2.5 bg-amber-600 hover:bg-amber-700 disabled:opacity-50 text-white text-xs font-black uppercase rounded-lg shadow flex items-center cursor-pointer"
                    >
                      {isSaving ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Upload className="w-4 h-4 mr-2" />}
                      {isSaving ? 'Extracting & Archiving...' : 'Upload & Commit .docx Statement'}
                    </button>
                  </div>
                </div>
              )}

              {viewMode === 'HANDWRITTEN' && (
                <div className="bg-white dark:bg-slate-900 p-6 sm:p-8 rounded-xl border border-slate-300 dark:border-slate-700 shadow-md space-y-5">
                  <div className="border-b border-slate-200 dark:border-slate-800 pb-3">
                    <h2 className="font-black text-base text-slate-800 dark:text-slate-100 uppercase flex items-center">
                      <Sparkles className="w-4 h-4 mr-2 text-amber-500" /> AI Handwritten Statement Scanner (PDF / Photo)
                    </h2>
                    <p className="text-xs text-slate-500 mt-1">
                      Upload a scanned PDF or clear photo of a handwritten statement. AI will transcribe all pages and
                      pre-fill the editor for your review before saving.
                    </p>
                  </div>

                  <div className="border-2 border-dashed border-blue-400 dark:border-blue-700 rounded-xl p-8 text-center bg-blue-50/40 dark:bg-blue-950/20 space-y-3">
                    <Sparkles className="w-10 h-10 mx-auto text-blue-600" />
                    <div className="text-xs font-extrabold text-slate-700 dark:text-slate-200">
                      {handwrittenFile ? `Selected: ${handwrittenFile.name}` : 'Select Handwritten Statement PDF, JPG, or PNG'}
                    </div>
                    <input
                      type="file"
                      accept=".pdf,image/jpeg,image/png,image/webp"
                      onChange={(e) => setHandwrittenFile(e.target.files?.[0] || null)}
                      className="text-xs file:mr-3 file:py-2 file:px-4 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-blue-700 file:text-white hover:file:bg-blue-800 cursor-pointer"
                    />
                  </div>

                  <div className="flex justify-end">
                    <button
                      type="button"
                      onClick={handleParseHandwritten}
                      disabled={isParsingHandwritten || !handwrittenFile}
                      className="px-6 py-2.5 bg-blue-700 hover:bg-blue-800 disabled:opacity-50 text-white text-xs font-black uppercase rounded-lg shadow flex items-center cursor-pointer"
                    >
                      {isParsingHandwritten ? (
                        <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                      ) : (
                        <Sparkles className="w-4 h-4 mr-2" />
                      )}
                      {isParsingHandwritten ? 'Transcribing Handwriting...' : 'Transcribe & Open in Editor'}
                    </button>
                  </div>
                </div>
              )}

              {viewMode === 'PREVIEW' && (
                <div className="space-y-6">
                  {pagination.pages.map((pageLines, pageIdx) => (
                    <div
                      key={pageIdx}
                      className="bg-white dark:bg-slate-900 p-6 sm:p-8 rounded-xl border-2 border-slate-300 dark:border-slate-700 shadow-lg space-y-4"
                    >
                      <div className="flex justify-between items-center border-b border-slate-200 dark:border-slate-800 pb-2 text-[11px] font-black uppercase text-slate-500">
                        <span>{formattedRefHeader}</span>
                        <span className="text-amber-700 dark:text-amber-400">
                          {pageIdx === 0 ? dynamicTitle : `${dynamicTitle} (CONT.)`}
                        </span>
                        <span>
                          Page {pageIdx + 1} of {pagination.totalPages}
                        </span>
                      </div>

                      {pageIdx === 0 && (
                        <div className="font-bold text-xs uppercase text-slate-900 dark:text-slate-100 leading-relaxed">
                          {(personName || '[PARTICULARS NOT ENTERED]').toUpperCase()} STATES THAT;
                        </div>
                      )}

                      <div className="font-mono text-xs sm:text-sm text-slate-800 dark:text-slate-200 whitespace-pre-wrap leading-relaxed min-h-[380px]">
                        {pageLines.join('\n') || (
                          <span className="text-slate-400 italic">No statement content typed yet...</span>
                        )}
                      </div>

                      <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex justify-between items-center text-[10px] font-bold text-slate-500">
                        <span>
                          Recorded By: {currentUser?.fnum} {currentUser?.rank} {currentUser?.name}
                        </span>
                        <span>
                          Page {pageIdx + 1} of {pagination.totalPages}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="bg-slate-100 dark:bg-slate-800 px-6 py-3.5 flex flex-wrap justify-between items-center gap-3 shrink-0 border-t border-slate-200 dark:border-slate-700">
          <button
            type="button"
            onClick={generatePDF}
            className="px-4 py-2 bg-slate-700 hover:bg-slate-800 text-white text-xs font-bold uppercase rounded-lg shadow flex items-center transition cursor-pointer"
          >
            <Download className="w-4 h-4 mr-2" /> Download PDF Draft ({pagination.totalPages}{' '}
            {pagination.totalPages === 1 ? 'Page' : 'Pages'})
          </button>

          {viewMode !== 'DOCX' && viewMode !== 'HANDWRITTEN' && (
            <button
              type="button"
              onClick={handleSave}
              disabled={isSaving || !content.trim() || !personName.trim()}
              className="px-6 py-2 bg-amber-600 hover:bg-amber-700 disabled:bg-amber-900/50 text-white text-xs font-black uppercase rounded-lg shadow flex items-center transition cursor-pointer"
            >
              <Save className="w-4 h-4 mr-2" /> {isSaving ? 'Saving to Ledger...' : 'Commit Statement to Case File'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

export default StatementRecorder;
