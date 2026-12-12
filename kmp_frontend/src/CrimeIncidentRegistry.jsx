// src/CrimeIncidentRegistry.jsx
import React, { useState, useEffect, useMemo, useCallback, useRef, Suspense, lazy } from 'react';
import {  
  Shield, Users, PlusCircle, Edit, Search, X, AlertTriangle, CheckCircle, Lock, Camera, Filter, HardDrive, Save, Sprout, Loader2, Car, Flame, Box, FileText, Download, ArrowUpRight, Upload, Sparkles
} from 'lucide-react';
import ReactQuill from 'react-quill-new';
import 'react-quill-new/dist/quill.snow.css';
import { authFetch, hasValidSession } from './api';
import { jsPDF } from 'jspdf'; 

export const stripHtmlTags = (str) => {
  if (str === null || str === undefined) return '';
  return String(str).replace(/<[^>]*>?/gm, '');
};

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "TRAFFIC", "LOGISTICS", "FLYING SQUAD", "CRIME INTELLIGENCE", "PRO", "KMP CID"],
  "POLICE HEADQUARTERS": ["NAGURU"]
};

const STANDARD_OFFENCES = ["Murder", "Aggravated Robbery", "Theft", "Assault", "Burglary", "Defilement / Rape", "Traffic Accident (Fatal)", "Traffic Accident (Minor)", "Fraud / Forgery", "Drug Offenses"];
const EXHIBIT_CATEGORIES = ['MOTOR VEHICLE', 'MOTORCYCLE', 'ELECTRONICS/COMPUTER', 'FIREARM/AMMUNITION', 'CURRENCY/MONEY', 'NARCOTICS/DRUGS', 'DOCUMENTS/VALUABLES', 'WATERCRAFT/BOAT', 'GENERAL PROPERTY'];

const CASE_STATUS_OPTIONS = [
  "ACTIVE INVESTIGATION",
  "FILE SANCTIONED",
  "FORWARDED TO DPP/RSA",
  "SUSPECT(S) APPEARED",
  "BAIL",
  "ACQUITTED",
  "CLOSED",
  "CONVICTED",
  "COURT RECOMMENDED ADR",
  "PARTIES SOUGHT ADR",
  "FILE PUT AWAY",
  "COMPLAINANT WITHDREW INTEREST"
];

const isStationEquivalent = (statA, statB) => {
  const a = stripHtmlTags(statA || '').trim().toUpperCase();
  const b = stripHtmlTags(statB || '').trim().toUpperCase();
  if (!a || !b) return false;
  if (a === b) return true;

  const cleanA = a.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');
  const cleanB = b.replace(/(\s+HEADQUARTERS|\s+HQ)$/, '');

  return cleanA === cleanB && cleanA.length > 0;
};

const getOfficialRegionForStation = (stationName, dbRegion) => {
  const cleanStation = stripHtmlTags(stationName || '').trim().toUpperCase();
  const cleanDbRegion = stripHtmlTags(dbRegion || '').trim().toUpperCase();

  if (REGIONAL_HIERARCHY[cleanDbRegion] && REGIONAL_HIERARCHY[cleanDbRegion].some(s => isStationEquivalent(s, cleanStation))) {
    return cleanDbRegion;
  }

  for (const [regionName, stationsList] of Object.entries(REGIONAL_HIERARCHY)) {
    if (stationsList.some(s => isStationEquivalent(s, cleanStation))) {
      return regionName;
    }
  }

  return cleanDbRegion || 'KMP GENERAL';
};

const autoCapitalize = (text) => {
  if (!text) return '';
  return stripHtmlTags(text).replace(/(^\s*(?:<[^>]+>\s*)*|[\.\!\?]\s+(?:<[^>]+>\s*)*|<(?:p|br|div|li|h[1-6])[^>]*>\s*)([a-z])/gi, (match, prefix, letter) => {
    return prefix + letter.toUpperCase();
  });
};

const extractPlainText = (htmlString) => {
  if (!htmlString) return '';
  return stripHtmlTags(htmlString);
};

const MetricCard = ({ title, value, colorClass }) => {
  const isKMPMaster = title === 'KMP Master Lock-up' || title === 'KMP Master';
  return (
    <div className={`bg-white dark:bg-slate-800 p-2 rounded-lg border border-slate-200 dark:border-slate-700 shadow-[0_1px_2px_rgba(0,0,0,0.05)] flex flex-col items-center justify-center text-center hover:bg-slate-50 dark:hover:bg-slate-700/50 transition-colors ${isKMPMaster ? 'bg-amber-50/80 dark:bg-amber-950/40 border-amber-300 dark:border-amber-800 ring-1 ring-amber-300 dark:ring-amber-800 shadow-md scale-[1.02]' : ''}`}>
      <h4 className={`text-[8px] font-extrabold mb-0.5 uppercase tracking-wider leading-tight w-full break-words ${isKMPMaster ? 'text-amber-800 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'}`}>
        {stripHtmlTags(title)}
      </h4>
      <div className={`text-sm font-black leading-none flex items-center justify-center ${colorClass}`}>
        {value === "Pending" ? (
          <span className="text-[10px] text-red-600 dark:text-red-400 bg-red-50 dark:bg-red-950 px-1.5 py-0.5 rounded border border-red-200 dark:border-red-900 animate-pulse">Pending</span>
        ) : (
          stripHtmlTags(String(value))
        )}
      </div>
    </div>
  );
};

const ExpandableTableCard = ({ title, children, onToggle }) => {
  const [expanded, setExpanded] = useState(false);
  return (
    <>
      {expanded && <div className="fixed inset-0 bg-slate-950/80 z-[9990] animate-in fade-in" />}
      <div className={expanded ? "fixed inset-4 sm:inset-10 z-[9999] bg-white dark:bg-slate-900 rounded-xl shadow-2xl border border-slate-300 dark:border-slate-700 flex flex-col animate-in zoom-in-95 duration-200 overflow-hidden" : "bg-white dark:bg-slate-800 rounded-xl shadow-sm border border-slate-200 dark:border-slate-700 overflow-hidden flex flex-col"}>
        <div className="bg-slate-900 dark:bg-slate-950 px-3.5 py-2.5 sm:px-5 sm:py-3 border-b border-slate-200 dark:border-slate-800 flex justify-between items-center shrink-0">
          <h3 className="font-extrabold text-white text-xs uppercase tracking-wider">{stripHtmlTags(title)}</h3>
          <button onClick={(e) => { e.stopPropagation(); const nextState = !expanded; setExpanded(nextState); if (onToggle) onToggle(nextState); }} className="text-[11px] text-blue-400 hover:text-white font-bold transition flex items-center bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded-md border border-slate-700 shadow-inner cursor-pointer">
            {expanded ? 'Collapse View ↙' : 'Expand View ↗'}
          </button>
        </div>
        <div className={`w-full ${expanded ? 'flex-1 overflow-hidden [&>div]:max-h-full [&>div]:h-full' : ''}`}>
          {children}
        </div>
      </div>
    </>
  );
};

// 🟢 EMBEDDED COMPONENT: Statement Recorder (Type | Upload .docx | Scan Handwritten + Live A4 Multi-Page)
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
        sdRef: stripHtmlTags(report?.sdRef || report?.sd_ref || 'UNKNOWN REF')
    });

    useEffect(() => {
        const now = new Date();
        const dateStr = now.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit' }).replace(/ /g, ' ').toUpperCase();
        const timeStr = now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'C';
        setMeta(prev => ({ ...prev, date: dateStr, time: timeStr }));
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

        return { pages, totalPages, totalLines: allLines.length, currentPageLines, activeCapacity, linesRemaining, fillPercent };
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
            next_step: category === 'COMPLAINANT' ? nextStep : null
        };

        try {
            const reportId = report.sn || report.id;
            const res = await authFetch(`/api/v1/reports/${reportId}/statements`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (!res.ok) {
                const errData = await res.json().catch(() => ({}));
                throw new Error(errData.detail || "Failed to save statement.");
            }
            alert("Statement securely attached to case file.");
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
        if (!docxFile) return alert("Please select a .docx file first.");
        if (!personName.trim()) return alert("Please enter the Name & Particulars of the statement maker.");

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
                body: fd
            });

            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || "Failed to upload .docx statement.");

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
        if (!handwrittenFile) return alert("Please select a PDF or photo of the handwritten statement.");

        setIsParsingHandwritten(true);
        setStatusBanner(null);
        try {
            const reportId = report.sn || report.id;
            const fd = new FormData();
            fd.append('file', handwrittenFile);

            const res = await authFetch(`/api/v1/reports/${reportId}/statements/parse-handwritten`, {
                method: 'POST',
                body: fd
            });

            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.detail || "Handwritten parsing failed.");

            const parsed = data.parsed || {};
            if (parsed.statement_category) {
                const cat = parsed.statement_category.toUpperCase();
                if (['COMPLAINANT', 'WITNESS', 'ACCUSED', 'SUSPECT', 'CHARGE AND CAUTION'].includes(cat)) {
                    setCategory(cat);
                }
            }
            if (parsed.person_name) setPersonName(parsed.person_name);
            if (parsed.content) setContent(parsed.content);
            setMeta(prev => ({
                date: parsed.date_recorded || prev.date,
                time: parsed.time_recorded || prev.time,
                place: parsed.place_recorded || prev.place,
                sdRef: parsed.sd_ref || prev.sdRef
            }));

            setStatusBanner("✅ Handwritten statement transcribed! Please review and correct any names or dates below before committing.");
            setViewMode('WRITE');
        } catch (err) {
            alert(`Handwriting Parse Error: ${err.message}`);
        } finally {
            setIsParsingHandwritten(false);
        }
    };

        const generatePDF = () => {
        const doc = new jsPDF();
        doc.setFont("helvetica");

        const leftMargin = 14;
        const dividerX = 52;
        const contentLeft = 57;
        const rightMargin = 196;
        const maxLineWidth = rightMargin - contentLeft;
        const rightCenterX = contentLeft + (maxLineWidth / 2);
        const pageBottomLimit = 272;

        // Vertical margin divider on Page 1
        doc.setDrawColor(180);
        doc.line(dividerX, 16, dividerX, 276);

        // Left Margin: ONLY Date, Time, Place, Ref (starting at top, no Category or Dispatch text)
        let leftY = 22;
        const leftMeta = [
            { label: "DATE", val: meta.date },
            { label: "TIME", val: meta.time },
            { label: "PLACE", val: meta.place },
            { label: "REF", val: formattedRefHeader }
        ];
        leftMeta.forEach(({ label, val }) => {
            doc.setFontSize(8);
            doc.setFont("helvetica", "bold");
            doc.setTextColor(90, 98, 110);
            doc.text(label, leftMargin, leftY);
            leftY += 4.5;

            doc.setFontSize(9);
            doc.setFont("helvetica", label === "REF" ? "bold" : "normal");
            doc.setTextColor(20, 20, 20);
            const wrappedMeta = doc.splitTextToSize(String(val || "N/A").toUpperCase(), dividerX - leftMargin - 4);
            doc.text(wrappedMeta, leftMargin, leftY);
            leftY += (wrappedMeta.length * 4.5) + 5;
        });

        // Right Column: Centered Underlined Heading -> Particulars -> Narrative
        let currentY = 22;
        doc.setTextColor(20, 20, 20);
        doc.setFontSize(12);
        doc.setFont("helvetica", "bold");
        doc.text(dynamicTitle, rightCenterX, currentY, { align: "center" });
        const titleWidth = doc.getTextWidth(dynamicTitle);
        doc.setDrawColor(20);
        doc.setLineWidth(0.4);
        doc.line(rightCenterX - (titleWidth / 2), currentY + 1.5, rightCenterX + (titleWidth / 2), currentY + 1.5);
        doc.setLineWidth(0.2);

        currentY += 10;

        const profileHeader = personName.trim().toUpperCase();
        doc.setFontSize(10);
        doc.setFont("helvetica", "bold");
        const headerLines = doc.splitTextToSize(profileHeader, maxLineWidth);
        headerLines.forEach(line => {
            doc.text(line, contentLeft, currentY);
            currentY += 5.5;
        });

        currentY += 3;
        doc.setFont("helvetica", "normal");

        const textLines = doc.splitTextToSize(content, maxLineWidth);
        let pageNum = 1;

        textLines.forEach(line => {
            if (currentY > pageBottomLimit) {
                doc.addPage();
                pageNum += 1;
                doc.setDrawColor(180);
                doc.line(dividerX, 22, dividerX, 276);

                doc.setFontSize(8.5);
                doc.setFont("helvetica", "bold");
                doc.setTextColor(20, 20, 20);
                doc.text(formattedRefHeader, leftMargin, 16);
                doc.text(`${dynamicTitle} (CONT. — PAGE ${pageNum})`, contentLeft, 16);

                currentY = 26;
                doc.setFontSize(10);
                doc.setFont("helvetica", "normal");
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
        doc.setFont("helvetica", "bold");
        doc.setTextColor(107, 114, 128);
        const officerSig = `${currentUser?.fnum || ''} ${currentUser?.rank || ''} ${currentUser?.name || ''}`.trim().toUpperCase();
        doc.text(`RECORDED BY: ${officerSig}`, contentLeft, currentY);

        // Minified System Footer on all pages
        const totalPdfPages = doc.internal.getNumberOfPages();
        for (let i = 1; i <= totalPdfPages; i++) {
            doc.setPage(i);
            doc.setFontSize(7);
            doc.setFont("helvetica", "normal");
            doc.setTextColor(120, 126, 138);
            doc.text(`KMP-CSDMS | ${formattedRefHeader} | ${officerSig}`, leftMargin, 288);
            doc.text(`Page ${i} of ${totalPdfPages}`, rightMargin, 288, { align: "right" });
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
                                { id: 'PREVIEW', label: `A4 Pages (${pagination.totalPages})` }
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
                        <button onClick={onClose} className="hover:bg-slate-700 p-1.5 rounded transition cursor-pointer"><X size={18} /></button>
                    </div>
                </div>

                {statusBanner && (
                    <div className="bg-emerald-700 text-white px-5 py-2 text-xs font-extrabold flex items-center justify-between shrink-0">
                        <span>{statusBanner}</span>
                        <button type="button" onClick={() => setStatusBanner(null)} className="text-white/80 hover:text-white cursor-pointer"><X size={14} /></button>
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
                                <select value={category} onChange={e => setCategory(e.target.value)} className="w-full mt-1 p-2 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 outline-none bg-white dark:bg-slate-800 focus:border-amber-500 cursor-pointer">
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
                                    <input type="text" value={meta.date} onChange={e => setMeta({ ...meta, date: e.target.value.toUpperCase() })} className="w-full mt-0.5 px-2 py-1 font-mono text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500" />
                                </div>
                                <div>
                                    <label className="block text-[10px] font-black text-slate-500 uppercase">Time</label>
                                    <input type="text" value={meta.time} onChange={e => setMeta({ ...meta, time: e.target.value.toUpperCase() })} className="w-full mt-0.5 px-2 py-1 font-mono text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500" />
                                </div>
                                <div>
                                    <label className="block text-[10px] font-black text-slate-500 uppercase">Place (Station)</label>
                                    <input type="text" value={meta.place} onChange={e => setMeta({ ...meta, place: e.target.value.toUpperCase() })} className="w-full mt-0.5 px-2 py-1 text-xs font-bold uppercase rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 outline-none focus:border-amber-500" />
                                </div>
                                <div>
                                    <label className="block text-[10px] font-black text-slate-500 uppercase">SD Ref / CRB / CRR No</label>
                                    <input type="text" value={meta.sdRef} onChange={e => setMeta({ ...meta, sdRef: e.target.value.toUpperCase() })} className="w-full mt-0.5 px-2 py-1 text-xs font-extrabold text-blue-600 dark:text-blue-400 uppercase rounded border border-slate-300 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 outline-none focus:border-amber-500" />
                                </div>
                            </div>

                            {category === 'COMPLAINANT' && (
                                <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2.5 bg-amber-50/60 dark:bg-amber-950/20 p-2.5 rounded-lg border border-amber-200 dark:border-amber-900/50">
                                    <div className="text-[10px] font-black text-amber-800 dark:text-amber-400 uppercase tracking-wider">
                                        📲 Case Logging Notifier (Complainant)
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">Complainant Phone (Any Country)</label>
                                        <input
                                            type="tel"
                                            placeholder="+256772... / +254... / +44..."
                                            value={clientPhone}
                                            onChange={e => setClientPhone(stripHtmlTags(e.target.value))}
                                            className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                                        />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">Complainant Email</label>
                                        <input
                                            type="email"
                                            placeholder="complainant@example.com"
                                            value={clientEmail}
                                            onChange={e => setClientEmail(stripHtmlTags(e.target.value))}
                                            className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                                        />
                                    </div>
                                    <div>
                                        <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase">Next Step / Procedural Action</label>
                                        <select
                                            value={nextStep}
                                            onChange={e => setNextStep(e.target.value)}
                                            className="w-full mt-0.5 px-2 py-1 text-xs font-bold rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500 cursor-pointer"
                                        >
                                            <option value="AWAITING FURTHER POLICE INVESTIGATION">AWAITING FURTHER POLICE INVESTIGATION</option>
                                            <option value="FILE AWAITING STATE ATTORNEY / DPP PERUSAL">FILE AWAITING STATE ATTORNEY / DPP PERUSAL</option>
                                            <option value="PENDING CLIENT'S FURTHER OPINION / SUBMISSION">PENDING CLIENT'S FURTHER OPINION / SUBMISSION</option>
                                            <option value="SUSPECT(S) PENDING COURT PRODUCTION">SUSPECT(S) PENDING COURT PRODUCTION</option>
                                            <option value="REFERRED FOR ALTERNATIVE DISPUTE RESOLUTION (ADR)">REFERRED FOR ADR</option>
                                        </select>
                                    </div>
                                    <label className="flex items-start gap-2 pt-1 cursor-pointer select-none">
                                        <input
                                            type="checkbox"
                                            checked={sendClientReceipt}
                                            onChange={e => setSendClientReceipt(e.target.checked)}
                                            className="mt-0.5 accent-amber-600 cursor-pointer"
                                        />
                                        <span className="text-[10px] font-bold text-slate-700 dark:text-slate-300 leading-tight">
                                            Dispatch Case Ref & AES-256 Encrypted Statement PDF to Complainant
                                        </span>
                                    </label>
                                </div>
                            )}

                            <div className="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2">
                                <div className="flex justify-between items-center text-[10px] font-black uppercase text-slate-600 dark:text-slate-300">
                                    <span>Active Page {pagination.totalPages}</span>
                                    <span>{pagination.currentPageLines} / {pagination.activeCapacity} Lines</span>
                                </div>
                                <div className="w-full bg-slate-200 dark:bg-slate-800 rounded-full h-2 overflow-hidden">
                                    <div
                                        className={`h-full transition-all duration-200 ${
                                            pagination.fillPercent >= 90 ? 'bg-red-600' : pagination.fillPercent >= 70 ? 'bg-amber-500' : 'bg-emerald-600'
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
                                            Name & Full UPF Identity Particulars of {category} *
                                        </label>
                                        <textarea
                                            rows="3"
                                            placeholder="E.g. A/2408 AIP AFEDRA VINCENT, MALE ADULT AGED 32, A POLICE OFFICER ATTACHED TO KMP HEADQUARTERS, RESIDENT OF THE SAME ADDRESS, TELEPHONE NUMBER 0779302872"
                                            value={personName}
                                            onChange={e => setPersonName(e.target.value)}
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
                                            onChange={e => setContent(e.target.value)}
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
                                            Text will be extracted directly into the Case Diary timeline while the original unaltered <code>.docx</code> file is archived in encrypted cloud storage.
                                        </p>
                                    </div>

                                    <div>
                                        <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1 text-xs">
                                            Name & Full UPF Identity Particulars of {category} *
                                        </label>
                                        <textarea
                                            rows="2"
                                            placeholder="E.g. A/2408 AIP AFEDRA VINCENT, M/A AGED 32, POLICE OFFICER..."
                                            value={personName}
                                            onChange={e => setPersonName(e.target.value)}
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
                                            Upload a scanned PDF or clear photo of a handwritten statement. AI will transcribe all pages and pre-fill the editor for your review before saving.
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
                                            {isParsingHandwritten ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Sparkles className="w-4 h-4 mr-2" />}
                                            {isParsingHandwritten ? 'Transcribing Handwriting...' : 'Transcribe & Open in Editor'}
                                        </button>
                                    </div>
                                </div>
                            )}

                            {viewMode === 'PREVIEW' && (
                                <div className="space-y-6">
                                    {pagination.pages.map((pageLines, pageIdx) => (
                                        <div key={pageIdx} className="bg-white dark:bg-slate-900 p-6 sm:p-8 rounded-xl border-2 border-slate-300 dark:border-slate-700 shadow-lg space-y-4">
                                            <div className="flex justify-between items-center border-b border-slate-200 dark:border-slate-800 pb-2 text-[11px] font-black uppercase text-slate-500">
                                                <span>{formattedRefHeader}</span>
                                                <span className="text-amber-700 dark:text-amber-400">
                                                    {pageIdx === 0 ? dynamicTitle : `${dynamicTitle} (CONT.)`}
                                                </span>
                                                <span>Page {pageIdx + 1} of {pagination.totalPages}</span>
                                            </div>

                                            {pageIdx === 0 && (
                                                <div className="font-bold text-xs uppercase text-slate-900 dark:text-slate-100 leading-relaxed">
                                                    {(personName || '[PARTICULARS NOT ENTERED]').toUpperCase()} STATES THAT;
                                                </div>
                                            )}

                                            <div className="font-mono text-xs sm:text-sm text-slate-800 dark:text-slate-200 whitespace-pre-wrap leading-relaxed min-h-[380px]">
                                                {pageLines.join('\n') || <span className="text-slate-400 italic">No statement content typed yet...</span>}
                                            </div>

                                            <div className="pt-3 border-t border-slate-200 dark:border-slate-800 flex justify-between items-center text-[10px] font-bold text-slate-500">
                                                <span>Recorded By: {currentUser?.fnum} {currentUser?.rank} {currentUser?.name}</span>
                                                <span>Page {pageIdx + 1} of {pagination.totalPages}</span>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>

                    </div>
                </div>

                <div className="bg-slate-100 dark:bg-slate-800 px-6 py-3.5 flex flex-wrap justify-between items-center gap-3 shrink-0 border-t border-slate-200 dark:border-slate-700">
                    <button type="button" onClick={generatePDF} className="px-4 py-2 bg-slate-700 hover:bg-slate-800 text-white text-xs font-bold uppercase rounded-lg shadow flex items-center transition cursor-pointer">
                        <Download className="w-4 h-4 mr-2" /> Download PDF Draft ({pagination.totalPages} {pagination.totalPages === 1 ? 'Page' : 'Pages'})
                    </button>

                    {viewMode !== 'DOCX' && viewMode !== 'HANDWRITTEN' && (
                        <button type="button" onClick={handleSave} disabled={isSaving || !content.trim() || !personName.trim()} className="px-6 py-2 bg-amber-600 hover:bg-amber-700 disabled:bg-amber-900/50 text-white text-xs font-black uppercase rounded-lg shadow flex items-center transition cursor-pointer">
                            <Save className="w-4 h-4 mr-2" /> {isSaving ? 'Saving to Ledger...' : 'Commit Statement to Case File'}
                        </button>
                    )}
                </div>

            </div>
        </div>
    );
};

// 🟢 EMBEDDED COMPONENT: Reference Escalator
const ReferenceEscalator = ({ report, onClose, onEscalationComplete }) => {
    const [refType, setRefType] = useState('CRB:');
    const [refNumber, setRefNumber] = useState('');
    const [reason, setReason] = useState('');
    const [isSaving, setIsSaving] = useState(false);

    const oldRef = stripHtmlTags(report?.sdRef || report?.sd_ref || 'UNKNOWN');

    const handleSave = async (e) => {
        e.preventDefault();

        const cleanRefNumber = refNumber.trim().toUpperCase();
        const finalRef = `${refType} ${cleanRefNumber}`.trim();
        
        const caseRegex = /^\d{1,4}\/\d{4}$/;
        if (!caseRegex.test(cleanRefNumber)) {
            return alert(`Invalid ${refType} format! Must follow the format 001/2026 (Incident Number / Year).`);
        }

        setIsSaving(true);
        const now = new Date();

        const payload = {
            new_reference: finalRef,
            reason: reason.trim().toUpperCase(),
            date_recorded: now.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit' }).replace(/ /g, ' ').toUpperCase(),
            time_recorded: now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'C'
        };

        try {
            const reportId = report.sn || report.id;
            const res = await authFetch(`/api/v1/reports/${reportId}/upgrade-reference`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (!res.ok) {
                const errData = await res.json();
                throw new Error(errData.detail || "Database rejected escalation.");
            }
            alert(`✅ Case successfully escalated to ${finalRef}.`);
            if (onEscalationComplete) onEscalationComplete();
            onClose();
        } catch (err) {
            alert(`Error: ${err.message}`);
        } finally {
            setIsSaving(false);
        }
    };

    return (
        <div className="fixed inset-0 bg-slate-900/80 z-[99999] flex items-center justify-center p-4">
            <div className="bg-white dark:bg-slate-900 w-full max-w-lg rounded-xl shadow-2xl overflow-hidden border border-blue-400">
                <div className="bg-blue-700 text-white px-5 py-3 flex justify-between items-center shrink-0">
                    <h3 className="font-extrabold flex items-center text-xs tracking-wider uppercase"><ArrowUpRight size={16} className="mr-2"/> Escalate / Transition Case Reference</h3>
                    <button onClick={onClose} className="hover:bg-blue-800 p-1 rounded transition"><X size={16}/></button>
                </div>
                <div className="p-6 bg-slate-50 dark:bg-slate-900 space-y-4">
                    <div className="bg-slate-200 dark:bg-slate-800 p-3 rounded text-center">
                        <div className="text-[10px] font-bold text-slate-500 uppercase tracking-widest">Current Reference</div>
                        <div className="font-black text-lg text-slate-800 dark:text-slate-200">{oldRef}</div>
                    </div>

                    <div>
                        <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-1">New Upgraded Reference Prefix & Number *</label>
                        <div className="flex shadow-sm rounded w-full">
                            <select value={refType} onChange={e => setRefType(e.target.value)} className="bg-blue-100 dark:bg-blue-900 border border-blue-300 dark:border-blue-700 text-blue-900 dark:text-blue-200 text-xs rounded-l px-3 py-2 font-bold focus:ring-blue-500 outline-none cursor-pointer">
                                <option value="CRB:">CRB:</option><option value="CRR:">CRR:</option><option value="DEF:">DEF:</option><option value="GEF:">GEF:</option><option value="CID:">CID:</option>
                            </select>
                            <input type="text" value={refNumber} onChange={e => setRefNumber(e.target.value)} required className="flex-1 text-xs border-blue-300 dark:border-blue-700 border-y border-r rounded-r p-2 font-bold text-blue-700 dark:text-blue-400 uppercase outline-none bg-white dark:bg-slate-950 text-slate-800 dark:text-slate-100" placeholder="e.g. 001/2026" />
                        </div>
                    </div>

                    <div>
                        <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1 text-xs">Reason for Transition / Escalation *</label>
                        <textarea 
                            rows="3"
                            placeholder="e.g. Investigations revealed malice, upgrading to CRB..."
                            value={reason}
                            onChange={e => setReason(e.target.value)}
                            required
                            className="w-full p-2 border border-slate-300 dark:border-slate-700 rounded outline-none uppercase font-bold text-xs bg-white dark:bg-slate-950 custom-scrollbar"
                        />
                    </div>
                </div>
                <div className="bg-slate-100 dark:bg-slate-800 p-3 border-t dark:border-slate-700 flex justify-end space-x-2">
                    <button onClick={onClose} className="px-3 py-1.5 bg-slate-300 hover:bg-slate-400 text-slate-800 rounded font-bold text-xs cursor-pointer">Cancel</button>
                    <button onClick={handleSave} disabled={isSaving || !refNumber || !reason} className="px-4 py-1.5 bg-blue-700 hover:bg-blue-800 disabled:bg-blue-900 text-white rounded font-bold text-xs uppercase shadow cursor-pointer flex items-center">
                        {isSaving ? <Loader2 size={14} className="mr-2 animate-spin"/> : <Save size={14} className="mr-2"/>} Commit Transition
                    </button>
                </div>
            </div>
        </div>
    );
};

// 🟢 EMBEDDED COMPONENT: Direct Statements Directory (Browse & Fetch without Case Ref)
const StatementsDirectoryModal = ({ filterRegion, filterStation, onClose }) => {
    const [statements, setStatements] = useState([]);
    const [loading, setLoading] = useState(true);
    const [searchTerm, setSearchTerm] = useState('');
    const [categoryFilter, setCategoryFilter] = useState('ALL');
    const [activeStmt, setActiveStmt] = useState(null);
    const [downloadingId, setDownloadingId] = useState(null);

    const fetchStatements = useCallback(async () => {
        setLoading(true);
        try {
            const params = new URLSearchParams();
            if (filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
            if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
            if (categoryFilter && categoryFilter !== 'ALL') params.append('category', categoryFilter);
            if (searchTerm.trim()) params.append('search', searchTerm.trim());
            params.append('limit', '150');

            const res = await authFetch(`/api/v1/reports/statements?${params.toString()}`);
            if (res.ok) {
                const data = await res.json();
                setStatements(Array.isArray(data) ? data : []);
            }
        } catch (err) {
            console.error('Failed to load statements directory:', err);
        } finally {
            setLoading(false);
        }
    }, [filterRegion, filterStation, categoryFilter, searchTerm]);

    useEffect(() => {
        const timer = setTimeout(() => {
            fetchStatements();
        }, 300);
        return () => clearTimeout(timer);
    }, [fetchStatements]);

    const handleDownloadSheet = async (stmt) => {
        setDownloadingId(stmt.id);
        try {
            const response = await authFetch(`/api/v1/reports/statements/${stmt.id}/export`);
            if (!response.ok) {
                const errData = await response.json().catch(() => ({}));
                throw new Error(errData.detail || 'Failed to export statement.');
            }
            const blob = await response.blob();
            const url = URL.createObjectURL(blob);
            const disposition = response.headers.get('Content-Disposition');
            let filename = `SECURE_STATEMENT_${String(stmt.sd_ref || stmt.id).replace(/[^A-Za-z0-9]+/g, '_')}.zip`;
            if (disposition && disposition.indexOf('filename=') !== -1) {
                filename = disposition.split('filename=')[1].replace(/["']/g, '').trim();
            }
            const link = document.createElement('a');
            link.href = url;
            link.setAttribute('download', filename);
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            URL.revokeObjectURL(url);
        } catch (err) {
            alert(`Download Failed: ${err.message}`);
        } finally {
            setDownloadingId(null);
        }
    };

    return (
        <div className="fixed inset-0 bg-slate-950/85 z-[99990] flex items-center justify-center p-2 sm:p-4 animate-in fade-in">
            <div className="bg-white dark:bg-slate-900 w-[96vw] max-w-[1250px] h-[90vh] rounded-xl shadow-2xl border border-amber-500/60 overflow-hidden flex flex-col">
                <div className="bg-slate-900 px-5 py-3 flex justify-between items-center text-white border-b border-amber-500 shrink-0">
                    <div className="flex items-center gap-2.5">
                        <FileText className="w-4 h-4 text-amber-400" />
                        <h3 className="font-black text-xs sm:text-sm uppercase tracking-wider">
                            Statements Repository ({statements.length})
                        </h3>
                    </div>
                    <button onClick={onClose} className="hover:bg-slate-700 p-1.5 rounded transition cursor-pointer">
                        <X size={18} />
                    </button>
                </div>

                {/* Search & Category Filter Bar */}
                <div className="p-3 bg-slate-100 dark:bg-slate-950 border-b border-slate-200 dark:border-slate-800 flex flex-wrap gap-2.5 items-center shrink-0">
                    <div className="relative flex-1 min-w-[220px]">
                        <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400 w-3.5 h-3.5" />
                        <input
                            type="text"
                            placeholder="Search by person name, station, content, or ref..."
                            value={searchTerm}
                            onChange={(e) => setSearchTerm(stripHtmlTags(e.target.value))}
                            className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500"
                        />
                    </div>
                    <select
                        value={categoryFilter}
                        onChange={(e) => setCategoryFilter(e.target.value)}
                        className="px-3 py-1.5 text-xs font-bold rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 outline-none focus:border-amber-500 cursor-pointer"
                    >
                        <option value="ALL">ALL CATEGORIES</option>
                        <option value="COMPLAINANT">COMPLAINANT</option>
                        <option value="WITNESS">WITNESS</option>
                        <option value="SUSPECT">SUSPECT</option>
                        <option value="ACCUSED">ACCUSED</option>
                        <option value="CHARGE AND CAUTION">CHARGE AND CAUTION</option>
                    </select>
                </div>

                {/* Split Pane: List on Left | Statement Sheet Preview on Right */}
                <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
                    <div className="lg:col-span-5 border-r border-slate-200 dark:border-slate-800 overflow-y-auto custom-scrollbar bg-slate-50 dark:bg-slate-950/60 divide-y divide-slate-200 dark:divide-slate-800">
                        {loading ? (
                            <div className="p-8 text-center text-xs text-slate-500">
                                <Loader2 className="w-5 h-5 mx-auto animate-spin mb-2 text-amber-500" />
                                Loading statements...
                            </div>
                        ) : statements.length === 0 ? (
                            <div className="p-8 text-center text-xs text-slate-500 font-medium">
                                No recorded statements found for this filter.
                            </div>
                        ) : (
                            statements.map((stmt) => {
                                const isSelected = activeStmt?.id === stmt.id;
                                return (
                                    <div
                                        key={stmt.id}
                                        onClick={() => setActiveStmt(stmt)}
                                        className={`p-3.5 cursor-pointer transition-colors ${
                                            isSelected
                                                ? 'bg-amber-50 dark:bg-amber-950/40 border-l-4 border-l-amber-600'
                                                : 'hover:bg-white dark:hover:bg-slate-900'
                                        }`}
                                    >
                                        <div className="flex justify-between items-start gap-2">
                                            <span className="px-2 py-0.5 rounded bg-amber-100 dark:bg-amber-900/50 text-amber-800 dark:text-amber-300 text-[9px] font-black uppercase">
                                                {stmt.statement_category}
                                            </span>
                                            <span className="text-[10px] font-mono font-bold text-slate-500">
                                                {stmt.date_recorded} • {stmt.time_recorded}
                                            </span>
                                        </div>
                                        <div className="mt-1.5 text-xs font-extrabold text-slate-900 dark:text-slate-100 uppercase line-clamp-2">
                                            {stmt.person_name}
                                        </div>
                                        <div className="mt-1 flex justify-between items-center text-[10px] text-slate-500 font-bold">
                                            <span className="text-blue-700 dark:text-blue-400">{stmt.sd_ref}</span>
                                            <span>{stmt.station || stmt.place_recorded}</span>
                                        </div>
                                    </div>
                                );
                            })
                        )}
                    </div>

                    <div className="lg:col-span-7 overflow-y-auto custom-scrollbar p-5 sm:p-6 bg-white dark:bg-slate-900">
                        {!activeStmt ? (
                            <div className="h-full flex flex-col items-center justify-center text-slate-400 text-xs space-y-2">
                                <FileText className="w-10 h-10 opacity-40" />
                                <p className="font-bold">Select any statement on the left to inspect or fetch its sheet.</p>
                            </div>
                        ) : (
                            <div className="space-y-4">
                                <div className="flex justify-end">
                                    <button
                                        type="button"
                                        onClick={() => handleDownloadSheet(activeStmt)}
                                        disabled={downloadingId === activeStmt.id}
                                        className="px-3.5 py-1.5 bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white rounded-lg text-xs font-black uppercase shadow flex items-center cursor-pointer"
                                    >
                                        {downloadingId === activeStmt.id ? (
                                            <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" />
                                        ) : (
                                            <Download className="w-3.5 h-3.5 mr-1.5" />
                                        )}
                                        Fetch Sheet (.zip)
                                    </button>
                                </div>

                                                                {/* Mirror of Official Statement Sheet Layout */}
                                <div className="border border-slate-300 dark:border-slate-700 rounded-xl p-5 grid grid-cols-12 gap-4 bg-slate-50/40 dark:bg-slate-950/40">
                                    <div className="col-span-4 sm:col-span-3 border-r border-slate-300 dark:border-slate-700 pr-3 space-y-3 text-[11px]">
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Date</div>
                                            <div className="font-mono font-bold text-slate-800 dark:text-slate-200">{activeStmt.date_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Time</div>
                                            <div className="font-mono font-bold text-slate-800 dark:text-slate-200">{activeStmt.time_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Place</div>
                                            <div className="font-bold text-slate-800 dark:text-slate-200 uppercase">{activeStmt.place_recorded}</div>
                                        </div>
                                        <div>
                                            <div className="text-[9px] font-black text-slate-400 uppercase">Ref</div>
                                            <div className="font-extrabold text-blue-700 dark:text-blue-400 uppercase break-words">{activeStmt.sd_ref}</div>
                                        </div>
                                    </div>

                                    <div className="col-span-8 sm:col-span-9 pl-1 space-y-3">
                                        <h4 className="text-center font-black text-sm uppercase underline underline-offset-4 text-slate-900 dark:text-slate-100">
                                            STATEMENT OF {activeStmt.statement_category}
                                        </h4>
                                        <div className="font-bold text-xs uppercase text-slate-900 dark:text-slate-100 leading-snug text-justify">
                                            {activeStmt.person_name}
                                        </div>
                                        <div className="text-xs text-slate-800 dark:text-slate-200 whitespace-pre-wrap leading-relaxed font-medium text-justify">
                                            {activeStmt.content}
                                        </div>
                                        <div className="pt-4 border-t border-slate-200 dark:border-slate-800 text-[9px] text-slate-400 font-bold uppercase flex justify-between">
                                            <span>Recorded By: {activeStmt.recorded_by}</span>
                                            <span>KMP-CSDMS</span>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            </div>
        </div>
    );
};


export function CrimeIncidentRegistry({ currentUser, canViewGlobal = false, setReports, setSidebarOpen, isReadOnlyObserver }) {
  const [serverReports, setServerReports] = useState([]);
  const [isFetchingReports, setIsFetchingReports] = useState(false);
    
  const [lockupData, setLockupData] = useState([]);
  const [showAgriculturalOnly, setShowAgriculturalOnly] = useState(false);
  const [showAccidentsOnly, setShowAccidentsOnly] = useState(false);
  const [showFiresOnly, setShowFiresOnly] = useState(false);

  const userRoleClean = stripHtmlTags(currentUser?.role || '').toUpperCase();
  const userPosClean = stripHtmlTags(currentUser?.position || '').toUpperCase();
  const userRegClean = stripHtmlTags(currentUser?.region || '').toUpperCase();

  const isGlobalTier = ['SUPER_ADMIN', 'ADMIN', 'ASSISTANT_SUPER_ADMIN'].includes(userRoleClean) ||  
    ['KMP COMMANDER', 'DEPUTY KMP COMMANDER', 'KMP ADMIN OFFICER'].includes(userPosClean) ||  
    currentUser?.permissions?.view_global_roster === true;

  const isKmpSystemManager = userRoleClean === 'SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');
  const isKmpSpecialist = userRoleClean === 'ASSISTANT_SYSTEM_MANAGER' && ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS'].includes(userRegClean) && userPosClean.includes('KMP');

  const canViewGlobalLevel = canViewGlobal || isGlobalTier || isKmpSystemManager || isKmpSpecialist;
  const canViewGlobalActive = canViewGlobalLevel;
    
  const isRegionalCommand = ['RPC', 'DEPUTY_RPC', 'SYSTEM_MANAGER', 'ASSISTANT_SYSTEM_MANAGER', 'REGIONAL_ADMIN', 'ASSISTANT_REGIONAL_ADMIN'].includes(userRoleClean) && !canViewGlobalLevel;


  const isChargeOfficeDesk =
    ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(userRoleClean) ||
    userPosClean.includes('CHARGE OFFICE') ||
    stripHtmlTags(currentUser?.fnum || '').toUpperCase().startsWith('CO-');

  const [refMode, setRefMode] = useState('AUTO'); // 'AUTO' | 'MANUAL'
  const [isLoadingNextRef, setIsLoadingNextRef] = useState(false);


  const [filterRegion, setFilterRegion] = useState(canViewGlobalActive ? 'ALL REGIONS' : userRegClean);
  const [filterStation, setFilterStation] = useState((canViewGlobalActive || isRegionalCommand) ? 'ALL STATIONS' : stripHtmlTags(currentUser?.station || '').toUpperCase());

  const isFilterInitialized = useRef(false);
  useEffect(() => {
    if (!isFilterInitialized.current && currentUser?.station) {
      if (canViewGlobalActive) {
        setFilterRegion('ALL REGIONS');
        setFilterStation('ALL STATIONS');
      } else if (isRegionalCommand) {
        setFilterRegion(userRegClean);
        setFilterStation('ALL STATIONS');
      } else {
        setFilterRegion(userRegClean);
        setFilterStation(stripHtmlTags(currentUser?.station || '').toUpperCase());
      }
      isFilterInitialized.current = true;
    }
  }, [canViewGlobalActive, isRegionalCommand, userRegClean, currentUser?.station]);

  const [operation, setOperation] = useState('new');
  const [notification, setNotification] = useState(null);
  const [selectedCase, setSelectedCase] = useState(null);
  const selectedCaseRef = useRef(null);
  selectedCaseRef.current = selectedCase;
  const setReportsRef = useRef(setReports);
  setReportsRef.current = setReports;
  const reportsFetchInFlightRef = useRef(false);
  
  const [showStatementRecorder, setShowStatementRecorder] = useState(false);
  const [showReferenceEscalator, setShowReferenceEscalator] = useState(false);
  const [showStatementsDirectory, setShowStatementsDirectory] = useState(false);
    
  const [showHqGrandModal, setShowHqGrandModal] = useState(false);
  const [hqGrandTotalInput, setHqGrandTotalInput] = useState('');
  const [showLockupMatrixModal, setShowLockupMatrixModal] = useState(false);  

  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
    
  const [dateFilter, setDateFilter] = useState('ALL TIME');
  const [updateSearch, setUpdateSearch] = useState('');
  
  const [filterOffence, setFilterOffence] = useState('ALL OFFENCES');
  const [uniqueOffences, setUniqueOffences] = useState([]);

  const [showLockup, setShowLockup] = useState(false);
  const [newSuspect, setNewSuspect] = useState({ name: '', sex: 'MALE', age: '', tribe: '', nationality: '', residence: '', contact: '', mental_health_status: 'NORMAL', photo_url: '' });
  const [editingSuspectId, setEditingSuspectId] = useState(null);

  const [showExhibitModal, setShowExhibitModal] = useState(false);
  const [currentExhibitSuspectId, setCurrentExhibitSuspectId] = useState(null);
  const [newExhibit, setNewExhibit] = useState({
    category: 'GENERAL PROPERTY', type_make: '', colour: '', assorted_items: 'NIL', reason: '', status: 'UNDER INVESTIGATION', photo_url: ''
  });

  const getTodayString = () => new Date().toLocaleDateString('en-CA', { timeZone: 'Africa/Nairobi' }).split(',')[0].replace(/\//g, '-');

  const getDateRangeParams = (filterOption) => {
    if (filterOption === 'ALL TIME') return { start: null, end: null };
    
    const end = new Date();
    const start = new Date();
    
    if (filterOption === 'TODAY') { /* start and end both today */ }
    else if (filterOption === 'LAST 7 DAYS') { start.setDate(start.getDate() - 7); }
    else if (filterOption === 'LAST 14 DAYS') { start.setDate(start.getDate() - 14); }
    else if (filterOption === 'LAST 21 DAYS') { start.setDate(start.getDate() - 21); }
    else if (filterOption === 'LAST 30 DAYS') { start.setDate(start.getDate() - 30); }
    else if (filterOption === 'LAST 60 DAYS') { start.setDate(start.getDate() - 60); }
    else if (filterOption === 'LAST 90 DAYS') { start.setDate(start.getDate() - 90); }
    else if (filterOption === 'LAST 120 DAYS') { start.setDate(start.getDate() - 120); }
    else if (filterOption === 'LAST 180 DAYS') { start.setDate(start.getDate() - 180); }
    
    const pad = (n) => n.toString().padStart(2, '0');
    const format = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    
    return { start: format(start), end: format(end) };
  };

  const handleSelectSuspectToEdit = (suspect) => {
    setNewSuspect({
      name: suspect.name || '',
      sex: suspect.sex || 'MALE',
      age: suspect.age !== null && suspect.age !== undefined ? String(suspect.age) : '',
      tribe: suspect.tribe || '',
      nationality: suspect.nationality || '',
      residence: suspect.residence || '',
      contact: suspect.contact || '',
      mental_health_status: suspect.mental_health_status || 'NORMAL',
      photo_url: suspect.photo_url || ''
    });
    setEditingSuspectId(suspect.id);
  };

  const [formData, setFormData] = useState({
    sn: null, sd_ref: '', ref_type: 'SD Ref:', ref_number: '',
    region: userRegClean, station: stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || ''),
    date: getTodayString(), time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
    offence: '', customOffence: '', category: '', narrative: '', status: 'ACTIVE INVESTIGATION', suspectDetails: [], exhibitDetails: [], updateText: '',
    complainant_name: '', client_phone: '', client_email: '', send_client_receipt: true, notify_complainant_on_update: true
  });

  const handleToggleAgric = () => {
    const next = !showAgriculturalOnly;
    setShowAgriculturalOnly(next);
    setShowAccidentsOnly(false);
    setShowFiresOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'AGRIC_CRIME' : '' }));
  };

  const handleToggleAccidents = () => {
    const next = !showAccidentsOnly;
    setShowAccidentsOnly(next);
    setShowAgriculturalOnly(false);
    setShowFiresOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'ACCIDENT' : '' }));
  };

  const handleToggleFires = () => {
    const next = !showFiresOnly;
    setShowFiresOnly(next);
    setShowAgriculturalOnly(false);
    setShowAccidentsOnly(false);
    setFormData(prev => ({ ...prev, category: next ? 'FIRE INCIDENTS' : '' }));
  };

  useEffect(() => {
    const fetchLockupData = async () => {
      if (!hasValidSession()) return;
      try {
        const response = await authFetch('/api/v1/lockup-matrix');
        if (response.ok) {
          const data = await response.json();
          setLockupData(data);
        }
      } catch (err) {
        console.error("Failed to load lockup matrix:", err);
      }
    };
    fetchLockupData();
  }, []);

  useEffect(() => {
    const handler = setTimeout(() => {
      setDebouncedSearch(searchQuery);
    }, 500);
    return () => clearTimeout(handler);
  }, [searchQuery]);

  const fetchUniqueOffences = useCallback(async () => {
    if (!hasValidSession()) return;
    try {
      const params = new URLSearchParams();
      if (!canViewGlobalActive && filterRegion && filterRegion !== 'ALL REGIONS') {
        params.append('region', filterRegion);
      }
      if (filterStation && filterStation !== 'ALL STATIONS') {
        params.append('station', filterStation);
      }
      const response = await authFetch(`/api/v1/reports/offences?${params.toString()}`);
      if (response.ok) {
        const data = await response.json();
        setUniqueOffences(data);
      }
    } catch (err) {
      console.error("Failed to fetch unique offences:", err);
    }
  }, [filterRegion, filterStation, canViewGlobalActive]);

  useEffect(() => {
    fetchUniqueOffences();
  }, [fetchUniqueOffences]);

  const fetchFilteredDatabaseReports = useCallback(async () => {
    if (!hasValidSession() || reportsFetchInFlightRef.current) return;
    reportsFetchInFlightRef.current = true;
    setIsFetchingReports(true);
    try {
      const params = new URLSearchParams();
      if (!canViewGlobalActive && filterRegion && filterRegion !== 'ALL REGIONS') {
        params.append('region', filterRegion);
      }
      if (filterStation && filterStation !== 'ALL STATIONS') {
        params.append('station', filterStation);
      }
      if (filterOffence && filterOffence !== 'ALL OFFENCES') {
        params.append('offence', filterOffence);
      }
      if (showAgriculturalOnly) {
        params.append('agri_only', 'true');
      }
      if (showAccidentsOnly) {
        params.append('accidents_only', 'true');
      }
      if (showFiresOnly) {
        params.append('fires_only', 'true');
      }
      if (debouncedSearch) {
        params.append('search', debouncedSearch);
      }

      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);
      
      params.append('limit', '300');

      const response = await authFetch(`/api/v1/reports?${params.toString()}`);
      if (response.ok) {
        const data = await response.json();
        setServerReports(data);
        if (setReportsRef.current) setReportsRef.current(data);
        
        const activeCase = selectedCaseRef.current;
        if (activeCase) {
            const updatedCase = data.find(r => (r.id || r.sn) === (activeCase.id || activeCase.sn));
            if (updatedCase && JSON.stringify(updatedCase) !== JSON.stringify(activeCase)) {
                setSelectedCase(updatedCase);
            }
        }
      }
    } catch (err) {
      console.error("Failed to execute SQL fetch:", err);
    } finally {
      reportsFetchInFlightRef.current = false;
      setIsFetchingReports(false);
    }
  }, [filterRegion, filterStation, filterOffence, showAgriculturalOnly, showAccidentsOnly, showFiresOnly, dateFilter, debouncedSearch, canViewGlobalActive]);

  useEffect(() => {
    fetchFilteredDatabaseReports();
  }, [fetchFilteredDatabaseReports]);

  const fetchAutoNextReference = useCallback(async () => {
    if (!hasValidSession() || operation !== 'new' || refMode !== 'AUTO') return;
    const targetStn = stripHtmlTags(formData.station || currentUser?.station || '').trim();
    if (!targetStn) return;

    setIsLoadingNextRef(true);
    try {
      const params = new URLSearchParams({
        station: targetStn,
        ref_type: formData.ref_type || 'SD Ref:',
        date: formData.date || getTodayString(),
      });
      const res = await authFetch(`/api/v1/reports/next-reference?${params.toString()}`);
      if (res.ok) {
        const data = await res.json();
        if (data?.ref_number) {
          setFormData((prev) => ({
            ...prev,
            ref_number: data.ref_number,
            sd_ref: data.full_ref,
          }));
        }
      }
    } catch (err) {
      console.error('Failed to fetch next auto reference:', err);
    } finally {
      setIsLoadingNextRef(false);
    }
  }, [operation, refMode, formData.station, formData.ref_type, formData.date, currentUser?.station]);

  useEffect(() => {
    fetchAutoNextReference();
  }, [fetchAutoNextReference]);
     
  const resetFormToBlank = () => {
    const nextRegion = canViewGlobalActive ? (formData.region || 'KMP NORTH') : userRegClean;
    const nextStation = canViewGlobalActive
      ? (formData.station || REGIONAL_HIERARCHY[nextRegion]?.[0] || '')
      : stripHtmlTags(currentUser?.station || REGIONAL_HIERARCHY[currentUser?.region]?.[0] || '');


    setRefMode('AUTO');
    setFormData({
      sn: null, sd_ref: '', ref_type: 'SD Ref:', ref_number: '',
      region: nextRegion, station: nextStation,
      date: getTodayString(), time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
      offence: '', customOffence: '', category: '', narrative: '', status: 'ACTIVE INVESTIGATION', suspectDetails: [], exhibitDetails: [], updateText: '',
      complainant_name: '', client_phone: '', client_email: '', send_client_receipt: true, notify_complainant_on_update: true
    });
    setUpdateSearch('');
  };

  const handleOperationToggle = (mode) => {
    setOperation(mode);
    setNotification(null);
    if (mode === 'new') resetFormToBlank();
  };

  const populateUpdateCrimeForm = (caseData) => {
    setFormData({ 
      ...caseData, 
      sn: caseData.sn || caseData.id, 
      sd_ref: stripHtmlTags(caseData.sdRef || caseData.sd_ref), 
      offence: stripHtmlTags(caseData.offence || 'Other'),
      category: caseData.category || '',
      customOffence: '',
      court_hearing_date: stripHtmlTags(caseData.court_hearing_date || ''),
      notify_complainant_on_update: true,
      suspectDetails: caseData.suspectDetails || [], 
      exhibitDetails: [],
      updateText: '' 
    });
  };

  const finalFilteredReports = useMemo(() => {
    if (!Array.isArray(serverReports)) return [];
    return serverReports.filter(report => {
      const repStn = stripHtmlTags(report.station || '').trim().toUpperCase();
      const repReg = getOfficialRegionForStation(repStn, report.region);

      if (filterRegion && filterRegion !== 'ALL REGIONS') {
        if (repReg !== filterRegion.toUpperCase()) return false;
      }

      if (filterStation && filterStation !== 'ALL STATIONS') {
        if (!isStationEquivalent(repStn, filterStation)) return false;
      }

      return true;
    }).sort((a, b) => (b.sn || b.id || 0) - (a.sn || a.id || 0));
  }, [serverReports, filterRegion, filterStation]);

  const availableUpdateCases = useMemo(() => {
    return finalFilteredReports.filter(r => {
      const stn = stripHtmlTags(r.station || '').trim().toUpperCase();
      const reg = getOfficialRegionForStation(stn, r.region);

      if (!canViewGlobalActive) {
        const belongsToRegion = reg === userRegClean ||  
                            (REGIONAL_HIERARCHY[userRegClean] && REGIONAL_HIERARCHY[userRegClean].some(s => isStationEquivalent(s, stn)));
        if (!belongsToRegion) return false;
      }

      if (updateSearch) {
        const query = stripHtmlTags(updateSearch).toLowerCase();
        return stripHtmlTags(r.sdRef || r.sd_ref || '').toLowerCase().includes(query) || (r.id || r.sn || '').toString().includes(query) || extractPlainText(r.narrative).toLowerCase().includes(query);
      }
      return true;
    });
  }, [finalFilteredReports, updateSearch, canViewGlobalActive, userRegClean]);

  const metrics = useMemo(() => {
    const todayStr = getTodayString(); 
    const todaysLockupEntries = lockupData.filter(l => l.date === todayStr);

    const masterLog = todaysLockupEntries.find(row => {
        const stn = stripHtmlTags(row.station || '').trim().toUpperCase();
        return stn === 'HEADQUARTERS GENERAL TOTAL' || stn === 'KMP HEADQUARTERS';
    });
    const kmpGeneralTotal = masterLog ? Number(masterLog.suspects || 0) : 'Pending';

    let localJurisdictionTotal = 0;
    const computedEntries = todaysLockupEntries.filter(row => {
        const stn = stripHtmlTags(row.station || '').trim().toUpperCase();
        return stn !== 'HEADQUARTERS GENERAL TOTAL' && stn !== 'KMP HEADQUARTERS';
    });

    if (filterStation && filterStation !== 'ALL STATIONS') {
      localJurisdictionTotal = computedEntries
        .filter(stn => isStationEquivalent(stn.station, filterStation))
        .reduce((sum, stn) => sum + Number(stn.suspects || 0), 0);
    } else if (filterRegion && filterRegion !== 'ALL REGIONS') {
      const regionStations = REGIONAL_HIERARCHY[filterRegion] || [];
      localJurisdictionTotal = computedEntries
        .filter(stn => regionStations.some(rs => isStationEquivalent(stn.station, rs)))
        .reduce((sum, stat) => sum + Number(stat.suspects || 0), 0);
    } else {
      localJurisdictionTotal = computedEntries.reduce((sum, pop) => sum + Number(pop.suspects || 0), 0);
    }

    const totalCaseSuspects = finalFilteredReports.reduce((sum, r) => sum + (r.suspectDetails || r.suspect_details || []).length, 0);

    return {
      localLockup: localJurisdictionTotal > 0 ? localJurisdictionTotal : "0",
      kmpGeneralLockup: kmpGeneralTotal,
      newCases: finalFilteredReports.length,
      active: finalFilteredReports.filter(r => stripHtmlTags(r.status) === 'ACTIVE INVESTIGATION').length,
      sanctioned: finalFilteredReports.filter(r => ['FORWARDED TO DPP/RSA', 'FILE SANCTIONED', 'SUSPECT(S) APPEARED'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      closed: finalFilteredReports.filter(r => ['CLOSED', 'CONVICTED', 'FILE PUT AWAY', 'COMPLAINANT WITHDREW INTEREST', 'ACQUITTED'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      adr: finalFilteredReports.filter(r => ['ADR', 'PARTIES SOUGHT ADR'].includes(stripHtmlTags(r.status).toUpperCase())).length,
      totalSuspects: totalCaseSuspects
    };
  }, [finalFilteredReports, lockupData, filterRegion, filterStation]);

  const handleInputChange = (e) => {
    const { name, value, type } = e.target;
    const cleanValue = stripHtmlTags(value);
    
    if (name === 'region') {
      setFormData(prev => ({ ...prev, region: cleanValue, station: REGIONAL_HIERARCHY[cleanValue]?.[0] || '' }));
    } else if (name === 'category') {
      const val = cleanValue.toUpperCase();
      if (val === 'AGRIC_CRIME') {
        setShowAgriculturalOnly(true);
        setShowAccidentsOnly(false);
        setShowFiresOnly(false);
      } else if (val === 'ACCIDENT') {
        setShowAccidentsOnly(true);
        setShowAgriculturalOnly(false);
        setShowFiresOnly(false);
      } else if (val === 'FIRE INCIDENTS' || val === 'FIRE') {
        setShowFiresOnly(true);
        setShowAgriculturalOnly(false);
        setShowAccidentsOnly(false);
      } else {
        setShowAgriculturalOnly(false);
        setShowAccidentsOnly(false);
        setShowFiresOnly(false);
      }
      setFormData(prev => ({ ...prev, category: val }));
    } else if (['customOffence'].includes(name)) {
      setFormData(prev => ({ ...prev, [name]: cleanValue.toUpperCase() }));
    } else {
      setFormData(prev => ({ ...prev, [name]: type === 'number' ? parseInt(cleanValue) || 0 : cleanValue }));
    }
  };

  const handleAddSuspect = () => {
    if (!newSuspect.name.trim()) return alert("Suspect name is required.");
    const sanitizedSuspect = {
      ...newSuspect,
      name: stripHtmlTags(newSuspect.name),
      tribe: stripHtmlTags(newSuspect.tribe),
      nationality: stripHtmlTags(newSuspect.nationality),
      residence: stripHtmlTags(newSuspect.residence),
      contact: stripHtmlTags(newSuspect.contact),
      id: editingSuspectId || Date.now()
    };

    if (editingSuspectId !== null) {
      setFormData({
        ...formData,
        suspectDetails: formData.suspectDetails.map(s => s.id === editingSuspectId ? sanitizedSuspect : s)
      });
      setEditingSuspectId(null);
    } else {
      setFormData({
        ...formData,
        suspectDetails: [...formData.suspectDetails, sanitizedSuspect]
      });
    }

    setNewSuspect({ name: '', sex: 'MALE', age: '', tribe: '', nationality: '', residence: '', contact: '', mental_health_status: 'NORMAL', photo_url: '' }); 
  };

  const handleRemoveSuspect = (id) => {
    setFormData({ ...formData, suspectDetails: formData.suspectDetails.filter(s => s.id !== id) });
    if (editingSuspectId === id) setEditingSuspectId(null);
  };

  const handleSuspectPhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification("⏳ Uploading suspect mugshot...");
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("category", "suspect_mugshot");
      uploadData.append("case_id", stripHtmlTags(formData.sd_ref || "NEW_CASE"));

      try {
        const token = localStorage.getItem('kmp_authToken') || sessionStorage.getItem('kmp_authToken');
        const API_URL = import.meta.env?.VITE_API_URL || "https://kmp-tracker-system-centralised-security.onrender.com";
          
        const response = await fetch(`${API_URL}/api/v1/investigation/upload`, { 
            method: "POST", 
            headers: { "Authorization": `Bearer ${token}` }, 
            body: uploadData 
        });
          
        if (!response.ok) throw new Error("Upload failed");
          
        const data = await response.json();
          
        if (data.full_s3_url || data.cloud_storage_path || data.url) {
          setNewSuspect({ 
              ...newSuspect, 
              photo_url: stripHtmlTags(data.url || data.full_s3_url || `https://kmp-tracker-system-tu-16-06-26.s3.eu-central-1.amazonaws.com/${data.cloud_storage_path}`) 
          });
          setNotification("✅ Mugshot uploaded securely!");
        } else {
            throw new Error("Invalid response");
        }
      } catch (error) {
        console.error("Upload error:", error);
        setNewSuspect({ ...newSuspect, photo_url: URL.createObjectURL(file) });
        setNotification("⚠️ API unreachable. Using temporary local preview.");
      }
    }
  };

  const handleExhibitPhotoUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setNotification("⏳ Uploading exhibit photo...");
      const uploadData = new FormData();
      uploadData.append("file", file);
      uploadData.append("category", "exhibit_photo");
      uploadData.append("case_id", stripHtmlTags(formData.ref_number || "NEW_EXHIBIT"));

      try {
        const token = localStorage.getItem('kmp_authToken') || sessionStorage.getItem('kmp_authToken');
        const API_URL = import.meta.env?.VITE_API_URL || "https://kmp-tracker-system-centralised-security.onrender.com";
        const response = await fetch(`${API_URL}/api/v1/investigation/upload`, { 
            method: "POST", headers: { "Authorization": `Bearer ${token}` }, body: uploadData 
        });
        if (!response.ok) throw new Error("Upload failed");
        const data = await response.json();
        
        if (data.full_s3_url || data.cloud_storage_path || data.url) {
          setNewExhibit({ ...newExhibit, photo_url: stripHtmlTags(data.url || data.full_s3_url || `https://kmp-tracker-system-tu-16-06-26.s3.eu-central-1.amazonaws.com/${data.cloud_storage_path}`) });
          setNotification("✅ Exhibit photo securely uploaded!");
        }
      } catch (error) {
        setNewExhibit({ ...newExhibit, photo_url: URL.createObjectURL(file) });
        setNotification("⚠️ API unreachable. Using local preview.");
      }
    }
  };

  const handleAddExhibit = () => {
    if (!newExhibit.type_make.trim() || !newExhibit.reason.trim()) return alert("Item Description and Reason are required.");
    
    setFormData(prev => ({
      ...prev,
      exhibitDetails: [...(prev.exhibitDetails || []), { ...newExhibit, linked_suspect_id: currentExhibitSuspectId, id: Date.now() }]
    }));
    
    setNewExhibit({ category: 'GENERAL PROPERTY', type_make: '', colour: '', assorted_items: 'NIL', reason: '', status: 'UNDER INVESTIGATION', photo_url: '' });
    setShowExhibitModal(false);
  };

  const handleRemoveExhibit = (id) => {
    setFormData(prev => ({
      ...prev,
      exhibitDetails: prev.exhibitDetails.filter(e => e.id !== id)
    }));
  };

  const handleHqGrandTotalSubmit = async (e) => {
    e.preventDefault();
    if (!hqGrandTotalInput && hqGrandTotalInput !== 0) return alert("Please enter a valid Grand Total.");
          
    setNotification("⏳ Submitting HQ General Grand Total to Independent Matrix...");
    const hqRef = `HQ-GRAND-${Date.now().toString().slice(-6)}`;

    const apiPayload = {
      sd_ref: hqRef, 
      region: "KMP HEADQUARTERS", 
      station: "HEADQUARTERS GENERAL TOTAL",
      date: getTodayString(),
      time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }).replace(':', '') + 'Hrs',
      suspects: parseInt(hqGrandTotalInput) || 0,
      male_count: 0,
      male_juvenile_count: 0,
      female_count: 0,
      female_juvenile_count: 0,
      detention_1day: 0,
      detention_2days: 0,
      detention_3days_over: 0,
      last_updated_by: `${stripHtmlTags(currentUser?.name)} (${stripHtmlTags(currentUser?.fnum)})`
    };

    try {
      const response = await authFetch(`/api/v1/lockup-matrix`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(apiPayload)
      });
      const resData = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Database rejected HQ total.");

      const newLockup = resData;
      setLockupData([newLockup, ...lockupData]);
      setNotification(`✅ HQ General Total (${hqGrandTotalInput}) successfully posted!`);
      setShowHqGrandModal(false);
      setHqGrandTotalInput('');
      setTimeout(() => setNotification(null), 5000);
    } catch (err) {
      setNotification(`❌ Action Failed: ${stripHtmlTags(err.message)}`);
    }
  };

  const handleFormSubmit = async (e) => {
    e.preventDefault();
          
    if (!formData.category || formData.category.trim() === "") {
      return setNotification("⚠️ Error: Operation Category selection is mandatory. Please select a valid category.");
    }

    let formattedTime = stripHtmlTags(formData.time || '');
    if (formattedTime && !/hrs$/i.test(formattedTime.trim())) formattedTime = `${formattedTime.trim()}Hrs`;

    const plainNarrative = formData.narrative;
    const plainTextForDuplicate = extractPlainText(formData.narrative);

    if (operation === 'new') {
      const cleanRefType = stripHtmlTags(formData.ref_type);
      const cleanRefNumber = stripHtmlTags(formData.ref_number).toUpperCase().trim();
      const final_reference = `${cleanRefType} ${cleanRefNumber}`.trim();
          
      if (cleanRefType === 'SD Ref:') {
        const sdRegex = /^\d{1,3}\/\d{2}\/\d{2}\/\d{4}$/;
        if (!sdRegex.test(cleanRefNumber)) {
          return setNotification("⚠️ Invalid SD Ref format! Must follow the format 01/01/01/2026 (Serial Number / Day / Month / Year).");
        }
      } else if (['CRB:', 'CRR:', 'DEF:', 'GEF:', 'CID:'].includes(cleanRefType)) {
        const caseRegex = /^\d{1,4}\/\d{4}$/;
        if (!caseRegex.test(cleanRefNumber)) {
          return setNotification(`⚠️ Invalid ${cleanRefType} format! Must follow the format 001/2026 (Incident Number / Year).`);
        }
      } else if (cleanRefType === 'TAR:') {
        const tarRegex = /^(\d{1,4}\/\d{4}|\d{1,3}\/\d{2}\/\d{2}\/\d{4})$/;
        if (!tarRegex.test(cleanRefNumber)) {
          return setNotification("⚠️ Invalid TAR format! Must follow either 001/2026 or 01/01/01/2026.");
        }
      }

      if (formData.status === 'FILE SANCTIONED' && !String(formData.court_hearing_date || '').trim()) {
        return setNotification("⚠️ Error: Please select the Date of First Court Hearing when marking a file as FILE SANCTIONED.");
      }

      const isDuplicate = serverReports.some(r => stripHtmlTags(r.station) === stripHtmlTags(formData.station) && ((stripHtmlTags(r.sdRef || r.sd_ref || '')).trim().toLowerCase() === final_reference.toLowerCase() || extractPlainText(r.narrative || '').trim().toLowerCase() === plainTextForDuplicate.toLowerCase()));
      if (isDuplicate) return setNotification(`Error: This specific ${cleanRefType} entry or identical narrative already exists.`);

      const activeSubmissionRegion = canViewGlobalActive
        ? getOfficialRegionForStation(formData.station, filterRegion !== 'ALL REGIONS' ? filterRegion : formData.region)
        : getOfficialRegionForStation(formData.station, formData.region);

      const apiPayload = {
        sd_ref: final_reference,
        ref_mode: isChargeOfficeDesk ? 'AUTO' : refMode,
        ref_type: cleanRefType,
        region: activeSubmissionRegion,
        station: stripHtmlTags(formData.station),
        date: stripHtmlTags(formData.date),
        time: formattedTime,
        offence: formData.offence === 'Other' ? stripHtmlTags(formData.customOffence).toUpperCase() : stripHtmlTags(formData.offence),
        category: formData.category,
        narrative: plainNarrative,
        status: stripHtmlTags(formData.status),
        suspects: formData.suspectDetails.length,
        last_updated_by: `${stripHtmlTags(currentUser?.name)} (${stripHtmlTags(currentUser?.fnum)})`,
        suspectDetails: formData.suspectDetails,
        exhibitDetails: formData.exhibitDetails,
        daily_lock_up: 0,
        complainant_name: stripHtmlTags(formData.complainant_name || '').trim() || 'COMPLAINANT',
        client_phone: stripHtmlTags(formData.client_phone || '').trim() || null,
        client_email: stripHtmlTags(formData.client_email || '').trim() || null,
        send_client_receipt: Boolean(formData.send_client_receipt)
      };
              
      try {
        const response = await authFetch(`/api/v1/reports`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(apiPayload) });
        const resData = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Database rejected the entry.");
              
        fetchFilteredDatabaseReports();
        setNotification(`✅ Case SN ${resData.sn} (Ref: ${resData.sd_ref || apiPayload.sd_ref}) & Exhibits successfully registered!`);
        resetFormToBlank();
        fetchAutoNextReference();
        setTimeout(() => setNotification(null), 5000);
      } catch (err) { 
        setNotification(`❌ Action Failed: ${stripHtmlTags(err.message || "Could not register the case.")}`); 
      }

    } else if (operation === 'update') {
      if (!formData.sn) return setNotification("Error: Please select a case first.");

      if (formData.status === 'FILE SANCTIONED' && !String(formData.court_hearing_date || '').trim()) {
        return setNotification("⚠️ Error: Please select the Date of First Court Hearing when marking a file as FILE SANCTIONED.");
      }

      const plainUpdateText = extractPlainText(formData.updateText || '').trim();
      let updatedNarrative = formData.narrative;
      if (plainUpdateText) {
        updatedNarrative = `${formData.narrative}<p><br></p><p><strong style="color: #2563eb;">[UPDATE ${new Date().toLocaleString()}]:</strong></p>${formData.updateText}`;
      }

      const finalOffenceValue = formData.offence === 'Other' ? stripHtmlTags(formData.customOffence).toUpperCase() : stripHtmlTags(formData.offence);

      const updatedRecord = {
        ...formData,
        region: getOfficialRegionForStation(formData.station, formData.region),
        time: formattedTime,
        narrative: updatedNarrative,
        offence: finalOffenceValue,
        category: formData.category,
        status: formData.status,
        court_hearing_date: formData.status === 'FILE SANCTIONED' ? stripHtmlTags(formData.court_hearing_date || '').trim() : null,
        client_phone: stripHtmlTags(formData.client_phone || '').trim() || null,
        client_email: stripHtmlTags(formData.client_email || '').trim() || null,
        notify_complainant_on_update: Boolean(formData.notify_complainant_on_update),
        suspects: formData.suspectDetails.length,
        last_updated_by: `${stripHtmlTags(currentUser?.name)} (${stripHtmlTags(currentUser?.fnum)})`,
        daily_lock_up: 0
      };

      delete updatedRecord.updateText;
      delete updatedRecord.ref_type;
      delete updatedRecord.ref_number;
      delete updatedRecord.customOffence;

      try {
        const response = await authFetch(`/api/v1/reports/${formData.sn}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(updatedRecord) });
        const resData = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(stripHtmlTags(resData.detail) || "Failed to update record in database.");

        fetchFilteredDatabaseReports();
        setNotification(`✅ Case SN ${formData.sn} successfully updated!`);
        handleOperationToggle('new');
        setTimeout(() => setNotification(null), 5000);
      } catch (err) {
        setNotification(`❌ Action Failed: ${stripHtmlTags(err.message || "Could not update the record.")}`);
      }
    }
  };

  const handleExportFilteredData = async () => {
    if (!serverReports.length) {
      alert("No records available to export for the selected filters.");
      return;
    }
    
    setNotification("⏳ Generating AES-256 secure encrypted spreadsheet archive. Please wait...");
    
    try {
      const params = new URLSearchParams();
      if (!canViewGlobalActive && filterRegion && filterRegion !== 'ALL REGIONS') params.append('region', filterRegion);
      if (filterStation && filterStation !== 'ALL STATIONS') params.append('station', filterStation);
      if (filterOffence && filterOffence !== 'ALL OFFENCES') params.append('offence', filterOffence);
      if (showAgriculturalOnly) params.append('agri_only', 'true');
      if (showAccidentsOnly) params.append('accidents_only', 'true');
      if (showFiresOnly) params.append('fires_only', 'true');
      if (debouncedSearch) params.append('search', debouncedSearch);
      
      const { start, end } = getDateRangeParams(dateFilter);
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);

      const response = await authFetch(`/api/v1/reports/export?${params.toString()}`);
      if (!response.ok) throw new Error("Secure export failed on server.");
      
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      
      const disposition = response.headers.get('Content-Disposition');
      let filename = 'KMP_REGISTRY_SECURE_EXPORT.zip';
      if (disposition && disposition.indexOf('filename=') !== -1) {
          filename = disposition.split('filename=')[1].replace(/["']/g, '');
      } else {
          const timestamp = new Date().toISOString().split('T')[0];
          filename = `KMP_REGISTRY_SECURE_EXPORT_${timestamp}.zip`;
      }

      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      setNotification("✅ Secure AES-256 archive downloaded successfully! Use your Force Number to unlock.");
      setTimeout(() => setNotification(null), 6000);
    } catch (err) {
      console.error("Export error:", err);
      setNotification("❌ Failed to generate secure export archive.");
    }
  };
   
  return (
    <div className="p-4 max-w-[1600px] mx-auto space-y-4 relative z-10 font-sans">
        
      {/* ========================================== */}
      {/* 🟢 MODAL REGISTRY */}
      {/* ========================================== */}

      {showHqGrandModal && (
        <div className="fixed inset-0 bg-slate-950/80 z-[150] flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-xl max-w-md w-full overflow-hidden border border-amber-300 dark:border-amber-800 animate-in zoom-in-95">
            <div className="bg-amber-600 dark:bg-amber-700 text-white px-4 py-3 flex justify-between items-center">
              <h3 className="font-extrabold uppercase text-xs tracking-wider flex items-center"><Shield className="mr-1.5" size={16} /> Command Fallback: General Grand Total</h3>
              <button onClick={() => setShowHqGrandModal(false)} className="hover:bg-amber-700 dark:hover:bg-amber-800 p-1 rounded transition"><X size={16}/></button>
            </div>
            <div className="p-5 space-y-3">
              <p className="text-[11px] text-slate-600 dark:text-slate-300 leading-relaxed font-medium">Use this to log the combined national/regional general grand total if stations fail to submit their cell populations before the deadline.</p>
              <div>
                <label className="block text-[11px] font-bold text-slate-700 dark:text-slate-300 mb-1">Enter Master Grand Total Suspects *</label>
                <input type="number" min="0" value={hqGrandTotalInput} onChange={(e) => setHqGrandTotalInput(stripHtmlTags(e.target.value))} placeholder="e.g. 450" className="w-full text-base font-black text-slate-900 dark:text-slate-100 bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700 rounded-lg p-2.5 outline-none focus:border-amber-600" />
              </div>
              <div className="flex justify-end space-x-2 pt-1">
                <button type="button" onClick={() => setShowHqGrandModal(false)} className="px-3 py-1.5 bg-slate-200 dark:bg-slate-700 hover:bg-slate-300 dark:hover:bg-slate-600 text-slate-800 dark:text-slate-200 rounded-lg font-bold text-[11px]">Cancel</button>
                <button type="button" onClick={handleHqGrandTotalSubmit} className="px-4 py-1.5 bg-amber-600 hover:bg-amber-700 text-white rounded-lg font-bold text-[11px] uppercase shadow">Post Grand Total</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showExhibitModal && (
        <div className="fixed inset-0 bg-slate-900/90 z-[200] flex justify-center items-center p-4 animate-in fade-in">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl w-full max-w-lg border border-amber-500 overflow-hidden">
            <div className="bg-amber-600 dark:bg-amber-700 text-white px-5 py-3 flex justify-between items-center">
              <h3 className="font-extrabold flex items-center text-xs tracking-wider uppercase"><Camera size={16} className="mr-2"/> Log Recovered Exhibit</h3>
              <button onClick={() => setShowExhibitModal(false)} className="hover:bg-amber-800 p-1 rounded transition"><X size={16}/></button>
            </div>
            
            <div className="p-5 space-y-3 bg-slate-50 dark:bg-slate-800">
              <div className="grid grid-cols-2 gap-3">
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Exhibit Category</label>
                  <select value={newExhibit.category} onChange={e => setNewExhibit({...newExhibit, category: e.target.value})} className="w-full text-xs border rounded p-1.5 font-bold text-amber-700 bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-amber-400">
                    {EXHIBIT_CATEGORIES.map(c => <option key={c} value={c}>{c}</option>)}
                  </select>
                </div>
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Description (Make/Type) *</label>
                  <input type="text" value={newExhibit.type_make} onChange={e => setNewExhibit({...newExhibit, type_make: e.target.value.toUpperCase()})} placeholder="e.g. DELL LAPTOP / 50K NOTES" className="w-full text-xs border rounded p-1.5 uppercase font-bold bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div>
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Colour / Features</label>
                  <input type="text" value={newExhibit.colour} onChange={e => setNewExhibit({...newExhibit, colour: e.target.value.toUpperCase()})} placeholder="e.g. SILVER / RED" className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div>
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Assorted Items</label>
                  <input type="text" value={newExhibit.assorted_items} onChange={e => setNewExhibit({...newExhibit, assorted_items: e.target.value.toUpperCase()})} placeholder="e.g. CHARGER" className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
                <div className="col-span-2">
                  <label className="block text-[10px] font-bold text-slate-700 dark:text-slate-300 mb-0.5">Reason / Offence Context *</label>
                  <input type="text" value={newExhibit.reason} onChange={e => setNewExhibit({...newExhibit, reason: e.target.value.toUpperCase()})} placeholder="e.g. ROBBERY EVIDENCE" className="w-full text-xs border rounded p-1.5 uppercase font-bold bg-white dark:bg-slate-900 dark:border-slate-700 dark:text-slate-100" />
                </div>
              </div>

              <div className="bg-amber-50 dark:bg-slate-900/60 p-3 rounded-lg border border-amber-200 dark:border-amber-900/50 flex items-center space-x-3 mt-2">
                {newExhibit.photo_url ? ( <img src={newExhibit.photo_url} alt="Exhibit" className="w-12 h-12 rounded object-cover border-2 border-amber-400 shadow-sm" /> ) : ( <div className="w-12 h-12 rounded bg-amber-100 dark:bg-amber-950 flex flex-col items-center justify-center text-amber-500 border border-dashed border-amber-300 text-center p-1 text-[8px] uppercase font-bold"><Camera size={14}/>No Photo</div> )}
                <div className="flex-1">
                  <label className="block text-[10px] font-bold text-amber-700 dark:text-amber-500 mb-1">Upload Photo (Optional)</label>
                  <input type="file" accept="image/*" onChange={handleExhibitPhotoUpload} className="text-[10px] file:mr-2 file:py-1 file:px-2 file:rounded file:border-0 file:text-[10px] file:font-bold file:bg-amber-600 file:text-white hover:file:bg-amber-700 w-full cursor-pointer dark:text-slate-300" />
                </div>
              </div>
            </div>

            <div className="bg-white dark:bg-slate-900 p-3 border-t dark:border-slate-700 flex justify-end space-x-2">
              <button onClick={() => setShowExhibitModal(false)} className="px-3 py-1.5 bg-slate-200 hover:bg-slate-300 text-slate-800 rounded font-bold text-xs cursor-pointer">Cancel</button>
              <button onClick={handleAddExhibit} className="px-4 py-1.5 bg-amber-600 hover:bg-amber-700 text-white rounded font-bold text-xs uppercase shadow cursor-pointer">Attach Exhibit</button>
            </div>
          </div>
        </div>
      )}

      {showLockup && (
        <div className="fixed inset-0 bg-slate-900/80 z-[100] flex justify-center items-center p-4 animate-in fade-in">
          <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl w-full max-w-2xl overflow-hidden flex flex-col max-h-[85vh] border border-red-200 dark:border-red-900">
            <div className="bg-red-700 dark:bg-red-800 text-white px-5 py-3 flex justify-between items-center shrink-0">
              <h3 className="font-extrabold flex items-center text-xs tracking-wider"><Users className="mr-2" size={16}/> SUSPECT LOCKUP REGISTER</h3>
              <button onClick={() => setShowLockup(false)} className="hover:bg-red-600 dark:hover:bg-red-700 p-1 rounded transition"><X size={16}/></button>
            </div>
            <div className="p-5 overflow-y-auto bg-slate-50 dark:bg-slate-800 space-y-4 flex-1 custom-scrollbar">
              <div className="bg-white dark:bg-slate-900 p-3.5 rounded-lg shadow-sm border border-gray-200 dark:border-slate-700">
                <div className="flex justify-between items-center mb-2">
                  <h4 className="text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase">
                    {editingSuspectId !== null ? '✏️ Editing Selected Suspect' : 'Add Suspect Details'}
                  </h4>
                  {editingSuspectId !== null && (
                    <button type="button" onClick={() => { setEditingSuspectId(null); setNewSuspect({ name: '', sex: 'MALE', age: '', tribe: '', nationality: '', residence: '', contact: '', mental_health_status: 'NORMAL', photo_url: '' }); }} className="text-[10px] text-blue-600 font-bold hover:underline">Cancel Edit</button>
                  )}
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-2.5">
                  <div className="md:col-span-2">
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Full Name *</label>
                    <input type="text" value={newSuspect.name} onChange={e => setNewSuspect({...newSuspect, name: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. OPIO JOHN"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Sex</label>
                    <select value={newSuspect.sex} onChange={e => setNewSuspect({...newSuspect, sex: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100">
                      <option>MALE</option><option>FEMALE</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Age</label>
                    <input type="number" value={newSuspect.age} onChange={e => setNewSuspect({...newSuspect, age: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. 24"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Tribe</label>
                    <input type="text" value={newSuspect.tribe} onChange={e => setNewSuspect({...newSuspect, tribe: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. ACHOLI"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Nationality</label>
                    <input type="text" value={newSuspect.nationality} onChange={e => setNewSuspect({...newSuspect, nationality: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. UGANDAN"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Contact/Phone</label>
                    <input type="text" value={newSuspect.contact} onChange={e => setNewSuspect({...newSuspect, contact: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"/>
                  </div>
                  <div className="md:col-span-2">
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Residence/Location</label>
                    <input type="text" value={newSuspect.residence} onChange={e => setNewSuspect({...newSuspect, residence: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100" placeholder="e.g. Bwaise Zone 2"/>
                  </div>
                  <div>
                    <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Mental Health Status</label>
                    <select value={newSuspect.mental_health_status} onChange={e => setNewSuspect({...newSuspect, mental_health_status: stripHtmlTags(e.target.value)})} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 font-bold text-slate-800 dark:text-slate-100">
                      <option value="NORMAL">NORMAL</option><option value="SUSPECTED PSYCHOLOGICAL CONDITION">SUSPECTED PSYCHOLOGICAL CONDITION</option><option value="UNSTABLE">UNSTABLE</option><option value="UNDER OBSERVATION">UNDER OBSERVATION</option>
                    </select>
                  </div>
                </div>
                <div className="md:col-span-3 bg-red-50 dark:bg-red-950/40 p-2.5 rounded-lg border border-red-100 dark:border-red-900 mt-2">
                  <label className="block text-[10px] font-bold text-red-800 dark:text-red-400 mb-1.5 flex items-center"><Camera size={12} className="mr-1"/> Suspect Mugshot (Optional)</label>
                  <div className="flex items-center space-x-3">
                    {newSuspect.photo_url ? ( <img src={newSuspect.photo_url} alt="Mugshot" className="w-10 h-10 rounded object-cover border-2 border-red-300 dark:border-red-800 shadow-sm" /> ) : ( <div className="w-10 h-10 rounded bg-red-100 dark:bg-red-950 flex items-center justify-center text-red-300 border border-dashed border-red-200 dark:border-red-900 text-center p-1 text-[9px]">No Photo</div> )}
                    <input type="file" accept="image/*" onChange={handleSuspectPhotoUpload} className="text-[11px] file:mr-3 file:py-1 file:px-3 file:rounded file:border-0 file:text-[11px] file:font-bold file:bg-red-600 file:text-white hover:file:bg-red-700 w-full cursor-pointer text-slate-700 dark:text-slate-300" />
                  </div>
                </div>
                <div className="flex justify-end mt-3">
                  <button type="button" onClick={handleAddSuspect} className={`font-bold py-1.5 px-3 rounded text-xs transition-colors flex items-center cursor-pointer ${editingSuspectId !== null ? 'bg-blue-600 hover:bg-blue-700 text-white' : 'bg-red-600 hover:bg-red-700 text-white'}`}>
                    <PlusCircle size={14} className="mr-1"/> {editingSuspectId !== null ? 'Update Suspect Details' : 'Add to Register'}
                  </button>
                </div>
              </div>
              <div>
                <h4 className="text-xs font-bold text-slate-700 dark:text-slate-300 mb-2 border-b dark:border-slate-700 pb-1.5 flex justify-between items-center">
                  <span>Currently Logged Suspects ({formData.suspectDetails.length})</span>
                  <span className="text-[10px] text-blue-600 dark:text-blue-400 font-medium">💡 Click any entry to edit</span>
                </h4>
                {formData.suspectDetails.length === 0 ? (
                  <div className="text-center p-4 bg-white dark:bg-slate-900 border border-dashed border-gray-300 dark:border-slate-700 rounded-lg text-gray-400 dark:text-slate-500 text-xs font-medium">No suspects added to this report yet.</div>
                ) : (
                  <div className="space-y-2">
                    {formData.suspectDetails.map((suspect, index) => (
                      <div 
                        key={suspect.id} 
                        onClick={() => handleSelectSuspectToEdit(suspect)}
                        className={`bg-white dark:bg-slate-900 border rounded-lg p-3 flex flex-col gap-2 shadow-sm cursor-pointer transition-all ${
                          editingSuspectId === suspect.id ? 'border-blue-600 ring-2 ring-blue-500/20 bg-blue-50/50 dark:bg-slate-800' : 'border-red-100 dark:border-red-950 hover:border-blue-400'
                        }`}
                      >
                        <div className="flex justify-between items-center">
                          <div>
                            <div className="font-bold text-slate-800 dark:text-slate-100 text-xs uppercase flex items-center">
                              {index + 1}. {stripHtmlTags(suspect.name)}
                              {editingSuspectId === suspect.id && <span className="ml-2 text-[9px] bg-blue-600 text-white px-1.5 py-0.5 rounded font-black">Editing</span>}
                            </div>
                            <div className="text-[11px] text-slate-500 dark:text-slate-400 font-medium mt-0.5">
                              {stripHtmlTags(suspect.sex)} • {suspect.age ? `${stripHtmlTags(String(suspect.age))}yrs` : 'Age Unknown'} • Tribe: {stripHtmlTags(suspect.tribe || 'N/A')} • Nat: {stripHtmlTags(suspect.nationality || 'N/A')} | Res: {stripHtmlTags(suspect.residence || 'N/A')} | Tel: {stripHtmlTags(suspect.contact || 'N/A')}
                            </div>
                          </div>
                          <button 
                            type="button" 
                            onClick={(e) => { e.stopPropagation(); handleRemoveSuspect(suspect.id); }} 
                            className="text-red-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-950/50 p-1.5 rounded transition cursor-pointer"
                          >
                            <X size={16}/>
                          </button>
                        </div>

                        {formData.exhibitDetails && formData.exhibitDetails.filter(e => e.linked_suspect_id === suspect.id).length > 0 && (
                          <div className="flex flex-wrap gap-1 mt-1 pt-2 border-t dark:border-slate-800">
                            {formData.exhibitDetails.filter(e => e.linked_suspect_id === suspect.id).map(ex => (
                              <div key={ex.id} className="text-[9px] bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-400 px-2 py-0.5 rounded border border-amber-200 dark:border-amber-900 inline-flex items-center font-bold">
                                📦 {ex.category} - {ex.type_make}
                                <button type="button" onClick={(e) => { e.stopPropagation(); handleRemoveExhibit(ex.id); }} className="ml-1 text-amber-500 hover:text-red-600">×</button>
                              </div>
                            ))}
                          </div>
                        )}

                        <div className="mt-1">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setCurrentExhibitSuspectId(suspect.id);
                              setShowExhibitModal(true);
                            }}
                            className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-1 px-2.5 rounded text-[9px] uppercase shadow-sm transition cursor-pointer"
                          >
                            <Camera size={10} className="mr-1" /> Add Exhibit
                          </button>
                        </div>

                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
            <div className="bg-white dark:bg-slate-900 p-3 border-t border-gray-200 dark:border-slate-800 flex justify-end shrink-0">
              <button type="button" onClick={() => setShowLockup(false)} className="bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 dark:hover:bg-slate-700 text-white font-bold py-1.5 px-4 rounded text-xs transition cursor-pointer">Confirm & Return to Report</button>
            </div>
          </div>
        </div>
      )}

      {showLockupMatrixModal && (
        <Suspense fallback={null}>
          <LockupMatrixLedger 
            lockupEntries={lockupData} 
            allTimeLockupTotal={null} 
            onClose={() => setShowLockupMatrixModal(false)} 
            selectedRegion={filterRegion}
            selectedStation={filterStation}
          />
        </Suspense>
      )}

      {/* 🟢 MODAL: OFFICIAL CRIME DOSSIER */}
      {selectedCase && (
        <div className="fixed inset-0 bg-slate-950/80 z-[9999] flex items-center justify-center p-4 sm:p-6 animate-in fade-in zoom-in-95 duration-200">
          <div className="bg-white dark:bg-slate-900 shadow-2xl max-w-3xl w-full flex flex-col max-h-[90vh] rounded-xl overflow-hidden border border-slate-300 dark:border-slate-700">
            <div className="bg-slate-900 dark:bg-slate-950 text-white px-5 py-3 flex justify-between items-center shrink-0 shadow-md z-10">
              <h3 className="font-bold flex items-center text-xs uppercase tracking-wider"><Shield className="text-blue-400 mr-2" size={16} /> OFFICIAL CRIME DOSSIER — REF: {stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref)}</h3>
              <button onClick={() => setSelectedCase(null)} className="text-slate-400 hover:text-white hover:bg-slate-700 p-1 rounded transition-colors cursor-pointer"><X size={18} /></button>
            </div>
            
            <div className="p-6 overflow-y-auto space-y-6 flex-1 custom-scrollbar bg-slate-50 dark:bg-slate-900 text-xs" style={{ backgroundImage: 'radial-gradient(#e5e7eb 1px, transparent 1px)', backgroundSize: '20px 20px' }}>
              <div className="flex flex-col items-center justify-center text-center border-b-2 border-slate-800 dark:border-slate-700 pb-4">
                  <img src="/upf_badge.png" alt="UPF Logo" className="w-12 h-12 mb-1.5 object-contain grayscale contrast-200 brightness-50" onError={(e) => { e.target.style.display = 'none'; }} />
                  <h2 className="text-base font-extrabold text-slate-900 dark:text-slate-100 tracking-widest uppercase">Uganda Police Force</h2>
                  <h3 className="text-xs font-bold text-slate-600 dark:text-slate-400 uppercase mt-0.5 tracking-wider">Crime Incident Matrix Profile</h3>
                 </div>
              
              {/* 🟢 ACTION BAR: Statement Recorder & Escalation Tool */}
              <div className="flex justify-end gap-2 mb-[-10px] flex-wrap">
                  <button 
                      onClick={() => { populateUpdateCrimeForm(selectedCase); setSelectedCase(null); setOperation('update'); setUpdateSearch(stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref || '')); }} 
                      className="inline-flex items-center justify-center bg-blue-600 hover:bg-blue-700 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <Edit size={12} className="mr-1.5" /> Modify Ledger
                  </button>
                  <button 
                      onClick={() => setShowStatementRecorder(true)} 
                      className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <FileText size={12} className="mr-1.5" /> Record Statement
                  </button>
                  <button 
                      onClick={() => setShowReferenceEscalator(true)} 
                      className="inline-flex items-center justify-center bg-slate-700 hover:bg-slate-800 text-white font-bold py-1.5 px-3 rounded shadow text-[10px] uppercase transition cursor-pointer"
                  >
                      <ArrowUpRight size={12} className="mr-1.5" /> Escalate Reference
                  </button>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 bg-white dark:bg-slate-800 p-4 border border-slate-200 dark:border-slate-700 shadow-sm rounded-lg">
                <div className="border-l-4 border-blue-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Database SN (ID)</div><div className="text-xs font-black text-slate-900 dark:text-slate-100">{selectedCase.id || selectedCase.sn}</div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Time & Date Logged</div><div className="text-xs font-bold text-slate-900 dark:text-slate-100">{stripHtmlTags(selectedCase.date)} <span className="text-slate-500 dark:text-slate-400 font-medium">@ {stripHtmlTags(selectedCase.time)}</span></div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Command Jurisdiction</div><div className="text-xs font-bold text-slate-900 dark:text-slate-100">{stripHtmlTags(selectedCase.station)}</div><div className="text-[11px] text-slate-500 dark:text-slate-400 font-medium">{getOfficialRegionForStation(selectedCase.station, selectedCase.region)}</div></div>
                <div className="border-l-4 border-slate-600 pl-2.5"><div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest mb-0.5">Investigation Status</div><div className="text-xs font-extrabold text-blue-700 dark:text-blue-400 uppercase">{stripHtmlTags(selectedCase.status)}</div></div>
              </div>
              
              <div className="bg-white dark:bg-slate-800 p-5 border border-slate-200 dark:border-slate-700 shadow-sm rounded-lg">
                <div className="mb-4">
                  <div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest border-b border-slate-100 dark:border-slate-700 pb-1.5 mb-2">Primary Offence Matrix</div>
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="text-sm font-black text-red-600 dark:text-red-400 uppercase">{stripHtmlTags(selectedCase.offence || 'UNSPECIFIED OFFENCE')}</div>
                    <div className="text-xs font-bold text-slate-700 dark:text-slate-200 bg-slate-100 dark:bg-slate-900 px-2.5 py-1 rounded border border-slate-200 dark:border-slate-700 shadow-sm">REF: {stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref)}</div>
                  </div>
                </div>
                <div>
                  <div className="text-[9px] font-extrabold text-slate-400 uppercase tracking-widest border-b border-slate-100 dark:border-slate-700 pb-1.5 mb-2">Official Incident Narrative</div>
                  <div className="text-xs text-slate-800 dark:text-slate-200 leading-normal ql-editor !whitespace-normal [word-break:normal] [overflow-wrap:break-word] text-justify w-full max-w-full p-0 min-h-[100px]" dangerouslySetInnerHTML={{ __html: String(selectedCase.narrative || '').replace(/&nbsp;|\u00A0/g, ' ') }} />
                </div>
              </div>

              {/* 🟢 UI BLOCK: Rendering Chronological Case History (Statements & Escalations) */}
              {selectedCase.caseHistory && selectedCase.caseHistory.length > 0 && (
                <div className="bg-amber-50/50 dark:bg-slate-800/50 p-4 border border-amber-200 dark:border-slate-700 shadow-sm rounded-lg mt-4">
                  <div className="text-[10px] font-extrabold text-amber-800 dark:text-amber-500 uppercase tracking-widest border-b border-amber-200 dark:border-slate-700 pb-2 mb-4 flex items-center">
                    <FileText size={14} className="mr-1.5"/> Case Diary: Associated Statements & File Activity ({selectedCase.caseHistory.length})
                  </div>
                  
                  <div className="space-y-4">
                      {selectedCase.caseHistory.map((historyItem, idx) => {
                          const isUpgrade = historyItem.statement_category === 'REFERENCE_UPGRADE';
                          return (
                              <div key={idx} className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 p-4 rounded-lg shadow-sm">
                                  <div className="flex justify-between items-start border-b border-slate-100 dark:border-slate-800 pb-2 mb-3">
                                      <div>
                                          <div className={`text-[10px] font-black tracking-widest ${isUpgrade ? 'text-blue-600' : 'text-slate-800 dark:text-slate-200'}`}>
                                              {isUpgrade ? historyItem.content.split('\n')[0] : `STATEMENT OF ${historyItem.statement_category}: ${historyItem.person_name}`}
                                          </div>
                                          <div className="text-[9px] text-slate-500 font-bold mt-1">Logged on: {historyItem.date_recorded} @ {historyItem.time_recorded}</div>
                                      </div>
                                      {!isUpgrade && (
    <button
      type="button"
      onClick={async (e) => {
        e.stopPropagation();
        try {
          const response = await authFetch(`/api/v1/reports/statements/${historyItem.id}/export`);
          if (!response.ok) {
            const errData = await response.json().catch(() => ({}));
            throw new Error(errData.detail || "Failed to download statement.");
          }
          const blob = await response.blob();
          const url = URL.createObjectURL(blob);
          const disposition = response.headers.get('Content-Disposition');
          let filename = `SECURE_STATEMENT_${String(historyItem.sd_ref || historyItem.id).replace(/[^A-Za-z0-9]+/g, '_')}.zip`;
          if (disposition && disposition.indexOf('filename=') !== -1) {
            filename = disposition.split('filename=')[1].replace(/["']/g, '').trim();
          }
          const link = document.createElement('a');
          link.href = url;
          link.setAttribute('download', filename);
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
          URL.revokeObjectURL(url);
        } catch (err) {
          alert(`Download Failed: ${err.message}`);
        }
      }}
      className="bg-amber-100 text-amber-800 hover:bg-amber-200 border border-amber-300 px-2 py-1 rounded text-[9px] font-bold uppercase transition flex items-center shadow-sm cursor-pointer"
      title="Download Encrypted Statement Archive"
    >
        <Download size={12} className="mr-1"/> Fetch Sheet
    </button>
)}
                                  </div>
                                  <div className="text-xs text-slate-700 dark:text-slate-300 leading-relaxed font-medium whitespace-pre-wrap">
                                      {isUpgrade ? historyItem.content.replace(historyItem.content.split('\n')[0] + '\n', '') : historyItem.content}
                                  </div>
                                  <div className="mt-3 pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-between items-center">
                                      <div className="text-[9px] text-slate-400 font-bold">Ref Locked: {historyItem.sd_ref}</div>
                                      <div className="text-[9px] text-slate-500 uppercase tracking-widest font-black">Officer: {historyItem.recorded_by}</div>
                                  </div>
                              </div>
                          );
                      })}
                  </div>
                </div>
              )}

              {selectedCase.suspectDetails && selectedCase.suspectDetails.length > 0 && (
                <div className="bg-white dark:bg-slate-800 p-4 border border-red-200 dark:border-red-900 shadow-sm rounded-lg">
                  <div className="text-[10px] font-extrabold text-red-800 dark:text-red-400 uppercase tracking-widest border-b border-red-100 dark:border-red-900 pb-2 mb-3 flex items-center">
                    <Lock size={14} className="mr-1.5"/> Suspects Registered in Custody ({selectedCase.suspectDetails.length})
                  </div>
                    
                  <div className="flex flex-col gap-4 w-full">
                    {selectedCase.suspectDetails.map((s, idx) => {
                      const isValidPhoto = s.photo_url && !s.photo_url.startsWith('blob:');

                      return (
                        <div key={idx} className="bg-red-50 dark:bg-red-950/40 p-4 rounded-xl border border-red-200 dark:border-red-900 flex flex-row items-start gap-5 shadow-sm w-full">
                            
                          <div className="shrink-0">
                            {isValidPhoto ? ( 
                              <img src={s.photo_url} alt={s.name} className="w-28 h-28 rounded-lg object-cover border-4 border-red-300 dark:border-red-800 shadow-md bg-white" onError={(e) => { e.target.style.display = 'none'; }} /> 
                            ) : ( 
                              <div className="w-28 h-28 rounded-lg bg-red-100 dark:bg-red-900 text-red-400 dark:text-red-300 flex flex-col items-center justify-center font-bold text-[10px] border-2 border-dashed border-red-300 dark:border-red-800 text-center p-2 uppercase leading-tight shadow-inner">
                                <Camera size={24} className="mb-2 opacity-60"/>
                                No Photo
                              </div> 
                            )}
                          </div>
                            
                          <div className="flex-1 min-w-0 py-1">
                            <div className="font-extrabold uppercase text-slate-900 dark:text-slate-100 text-sm mb-1">{idx + 1}. {stripHtmlTags(s.name)}</div>
                            <div className="text-xs text-red-900 dark:text-red-300 font-bold mb-1.5">{stripHtmlTags(s.sex)} • {s.age ? `${stripHtmlTags(String(s.age))} Yrs` : 'Age Unk'} • Tribe: {stripHtmlTags(s.tribe || 'N/A')} • Nat: {stripHtmlTags(s.nationality || 'N/A')}</div>
                            <div className="text-xs text-slate-700 dark:text-slate-300 mb-2"><span className="font-black text-slate-900 dark:text-slate-100">Res:</span> {stripHtmlTags(s.residence || 'N/A')} &nbsp;|&nbsp; <span className="font-black text-slate-900 dark:text-slate-100">Tel:</span> {stripHtmlTags(s.contact || 'N/A')}</div>
                                
                            {s.mental_health_status && s.mental_health_status !== 'NORMAL' && ( 
                              <div className="inline-flex mt-1 text-[10px] bg-amber-100 dark:bg-amber-950 text-amber-800 dark:text-amber-300 border border-amber-300 dark:border-amber-800 font-black px-2.5 py-1 rounded shadow-sm uppercase tracking-wider w-max">
                                Status: {stripHtmlTags(s.mental_health_status)}
                              </div> 
                            )}
                          </div>
                          
                          <div className="mt-3 w-full sm:w-auto shrink-0 self-end sm:self-center">
                            <a 
                              href={`/exhibits?incident_ref=${encodeURIComponent(stripHtmlTags(selectedCase.sdRef || selectedCase.sd_ref))}&suspect_id=${encodeURIComponent(s.id)}`}
                              className="inline-flex items-center justify-center bg-amber-600 hover:bg-amber-700 text-white font-bold py-2 px-3 rounded-lg shadow border border-amber-500 text-[10px] uppercase transition cursor-pointer w-full"
                            >
                              <Camera size={14} className="mr-1.5" />
                              Log Exhibit
                            </a>
                            </div>

                          </div>
                        );
                      })}
                  </div>
                </div>
              )}
              <div className="text-center pt-4 opacity-40"><p className="text-[9px] font-bold uppercase tracking-widest text-slate-500 dark:text-slate-400">End of Official Record Extract</p><p className="text-[8px] text-slate-400 dark:text-slate-500 mt-0.5">System Audit ID: {selectedCase.id || selectedCase.sn} • Printed: {new Date().toLocaleString()}</p></div>
            </div>
            
            <div className="bg-slate-100 dark:bg-slate-950 p-3 border-t border-slate-300 dark:border-slate-800 flex justify-end shrink-0 shadow-inner z-10">
              <button onClick={() => setSelectedCase(null)} className="bg-slate-900 dark:bg-slate-800 hover:bg-slate-800 dark:hover:bg-slate-700 text-white font-bold py-2 px-4 rounded-lg text-xs transition-all shadow border border-slate-950 flex items-center cursor-pointer"><X size={14} className="mr-1.5"/> Close Dossier</button>
            </div>
            
          </div>
        </div>
      )}

      {/* 🟢 MODAL: STATEMENT RECORDER */}
      {showStatementRecorder && selectedCase && (
         <StatementRecorder 
             report={selectedCase} 
             currentUser={currentUser} 
             onClose={() => setShowStatementRecorder(false)} 
             onStatementSaved={() => {
                 fetchFilteredDatabaseReports();
                 setShowStatementRecorder(false);
             }}
         />
      )}

      {/* 🟢 MODAL: REFERENCE ESCALATOR */}
      {showReferenceEscalator && selectedCase && (
         <ReferenceEscalator 
             report={selectedCase} 
             onClose={() => setShowReferenceEscalator(false)} 
             onEscalationComplete={() => {
                 fetchFilteredDatabaseReports();
                 setShowReferenceEscalator(false);
             }}
         />
      )}


            {/* 🟢 MODAL: DIRECT STATEMENTS REPOSITORY */}
      {showStatementsDirectory && (
         <StatementsDirectoryModal
             filterRegion={filterRegion}
             filterStation={filterStation}
             onClose={() => setShowStatementsDirectory(false)}
         />
      )}


      {/* --- MAIN UI SECTION --- */}
      <div className="text-center mb-3 flex flex-col items-center">
        <img src="/upf_badge.png" alt="UPF Logo" className="w-10 h-10 mb-1 object-contain contrast-200 brightness-75 drop-shadow-sm" onError={(e) => { e.target.style.display = 'none'; }} />
        <h1 className="text-xl text-red-500 mt-0.5 font-bold">Crime/Incident Registry</h1>
        <h2 className="text-[11px] text-red-300 mt-0.5 font-medium uppercase tracking-wider">Centralised Crime/Incident Compilation</h2>
     </div>

     <div className="bg-white/80 dark:bg-slate-800/80 p-3.5 rounded-xl border border-slate-200 dark:border-slate-700 shadow-sm relative">
        <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center mb-3 gap-2">
          <h4 className="text-[11px] font-extrabold text-slate-400 dark:text-slate-400 uppercase tracking-wider">
            📋 {filterRegion === 'ALL REGIONS' && filterStation === 'ALL STATIONS' ? 'Global Command Metrics' : filterStation === 'ALL STATIONS' ? `${filterRegion} Lock-up` : `${filterStation} Metrics`}
          </h4>
          <select 
              value={dateFilter} 
              onChange={(e) => setDateFilter(e.target.value)} 
              className="border border-blue-500 dark:border-blue-600 text-blue-700 dark:text-blue-400 font-bold rounded-lg px-2.5 py-1 text-xs shadow-sm bg-white dark:bg-slate-800 outline-none w-full sm:w-auto cursor-pointer"
            >
              <option value="ALL TIME">ALL TIME</option>
              <option value="TODAY">TODAY ONLY</option>
              <option value="LAST 7 DAYS">LAST 7 DAYS</option>
              <option value="LAST 14 DAYS">LAST 14 DAYS</option>
              <option value="LAST 21 DAYS">LAST 21 DAYS</option>
              <option value="LAST 30 DAYS">LAST 30 DAYS</option>
              <option value="LAST 60 DAYS">LAST 60 DAYS</option>
              <option value="LAST 90 DAYS">LAST 90 DAYS</option>
              <option value="LAST 120 DAYS">LAST 120 DAYS</option>
              <option value="LAST 180 DAYS">LAST 180 DAYS</option>
            </select>
        </div>
          
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-2">
          <MetricCard title={filterRegion === 'ALL REGIONS' && filterStation === 'ALL STATIONS' ? "Computed Sum (All)" : filterStation === 'ALL STATIONS' ? `${filterRegion} Lock-up` : `${filterStation} Lock-up`} value={metrics.localLockup} colorClass="text-slate-800 dark:text-slate-100" />
          <MetricCard title="KMP Master Lock-up" value={metrics.kmpGeneralLockup} colorClass="text-amber-600 dark:text-amber-400" />
          <MetricCard title="Total Cases" value={metrics.newCases} colorClass="text-blue-700 dark:text-blue-400" />
          <MetricCard title="Suspects (Arrested in Case)" value={metrics.totalSuspects} colorClass="text-red-600 dark:text-red-400" />
          <MetricCard title="Active" value={metrics.active} colorClass="text-yellow-600 dark:text-yellow-400" />
          <MetricCard title="Sanctioned" value={metrics.sanctioned} colorClass="text-purple-600 dark:text-purple-400" />
          <MetricCard title="Closed" value={metrics.closed} colorClass="text-green-600 dark:text-green-400" />
          <MetricCard title="ADR Cases" value={metrics.adr} colorClass="text-orange-600 dark:text-orange-400" />
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 space-y-4">
          <div className="bg-white dark:bg-slate-800 rounded-xl shadow-sm border border-gray-200 dark:border-slate-700 overflow-hidden">
            <div className="bg-slate-900 dark:bg-slate-950 px-3.5 py-2.5 border-b border-gray-200 dark:border-slate-800 flex justify-between items-center">
              <h3 className="text-white font-semibold text-xs flex items-center"><Shield className="w-4 h-4 mr-1.5 text-blue-400" /> ⚙️ File Controls</h3>
            </div>
              
            <div className="p-4 space-y-4">
              <div className="flex space-x-1.5 bg-gray-100 dark:bg-slate-900 p-0.5 rounded-lg">
                <button type="button" onClick={() => handleOperationToggle('new')} className={`flex-1 py-1.5 text-xs font-medium rounded transition-all cursor-pointer ${operation === 'new' ? 'bg-white dark:bg-slate-800 shadow text-blue-700 dark:text-blue-400 font-bold' : 'text-gray-600 dark:text-slate-400 hover:text-gray-900 dark:hover:text-slate-200'}`}><PlusCircle className="w-3.5 h-3.5 inline mr-1" /> Register New</button>
                <button type="button" onClick={() => handleOperationToggle('update')} className={`flex-1 py-1.5 text-xs font-medium rounded transition-all cursor-pointer ${operation === 'update' ? 'bg-white dark:bg-slate-800 shadow text-blue-700 dark:text-blue-400 font-bold' : 'text-gray-600 dark:text-slate-400 hover:text-gray-900 dark:hover:text-slate-200'}`}><Edit className="w-3.5 h-3.5 inline mr-1" /> Update Existing</button>
              </div>

              {notification && (
                <div className={`border px-3 py-2 rounded-lg flex items-center mb-3 text-xs ${notification.includes('Error') || notification.includes('❌') ? 'bg-red-50 border-red-200 text-red-800' : 'bg-green-50 border-green-200 text-green-800'}`}>
                  {notification.includes('Error') || notification.includes('❌') ? <AlertTriangle className="w-4 h-4 mr-2 text-red-500 shrink-0" /> : <CheckCircle className="w-4 h-4 mr-2 text-green-500 shrink-0" />}
                  <span className="font-medium">{stripHtmlTags(notification)}</span>
                </div>
              )}

              {operation === 'update' && (
                <div className="bg-blue-50 dark:bg-slate-900 border border-blue-200 dark:border-slate-700 rounded-lg p-2.5">
                  <label className="block text-[11px] font-bold text-blue-800 dark:text-blue-400 mb-1.5">🔍 Search & Select Case to Update</label>
                  <input type="text" placeholder="Search by Reference, SN, or Narrative..." value={updateSearch} onChange={e => setUpdateSearch(stripHtmlTags(e.target.value))} className="w-full text-xs p-1.5 mb-2 border border-blue-200 dark:border-slate-700 rounded outline-none focus:ring-1 focus:ring-blue-400 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  <div className="max-h-36 overflow-y-auto bg-white dark:bg-slate-800 border border-blue-100 dark:border-slate-700 rounded custom-scrollbar">
                    {availableUpdateCases.length === 0 ? (
                      <div className="p-2.5 text-[11px] text-gray-500 dark:text-slate-400 text-center">No cases found matching your search.</div>
                    ) : (
                      availableUpdateCases.map(c => (
                        <div key={c.id || c.sn} onClick={() => { populateUpdateCrimeForm(c); setUpdateSearch(stripHtmlTags(c.sdRef || c.sd_ref || '')); }} className={`p-1.5 text-[11px] border-b dark:border-slate-700 cursor-pointer transition-colors ${formData.sn === (c.id || c.sn) ? 'bg-blue-600 text-white font-bold' : 'hover:bg-blue-50 dark:hover:bg-slate-700 text-gray-700 dark:text-slate-200'}`}>
                          <span className={formData.sn === (c.id || c.sn) ? 'text-blue-200' : 'text-gray-400 dark:text-slate-400'}>DB-ID: {c.id || c.sn}</span> | <span className={formData.sn === (c.id || c.sn) ? 'text-white' : 'font-bold text-blue-700 dark:text-blue-400'}>{stripHtmlTags(c.sdRef || c.sd_ref)}</span> | {stripHtmlTags(c.station)}
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}

              <form onSubmit={handleFormSubmit} className="space-y-3 text-xs">
                {operation === 'update' && formData.sn && <div className="bg-slate-800 text-white text-[11px] font-bold px-2.5 py-1.5 rounded">Currently Editing DB-ID: {formData.sn}</div>}
                 
                <div>
                  <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-1">Operation Category / Focus *</label>
                  <select name="category" value={formData.category} onChange={handleInputChange} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded-md shadow-sm bg-white dark:bg-slate-800 dark:text-slate-100 border p-2 cursor-pointer font-bold text-amber-600 dark:text-amber-400">
                    <option value="" disabled>-- Select Mandatory Category --</option>
                    <option value="GENERAL CRIMES">GENERAL CRIMES</option>
                    <option value="AGRIC_CRIME">🌾 AGRICULTURAL CRIMES / LIVESTOCK & FARM SECURITY</option>
                    <option value="ACCIDENT">🚗 TRAFFIC ACCIDENTS / CRASHES</option>
                    <option value="FIRE INCIDENTS">🔥 FIRE & RESCUE INCIDENTS</option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="col-span-2 space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300">
                        File Reference Prefix & Number *
                      </label>

                      {operation === 'new' && !isChargeOfficeDesk && (
                        <div className="inline-flex rounded-md bg-slate-100 dark:bg-slate-900 p-0.5 border border-slate-300 dark:border-slate-700">
                          <button
                            type="button"
                            onClick={() => setRefMode('AUTO')}
                            className={`px-2 py-0.5 text-[10px] font-extrabold uppercase rounded transition cursor-pointer ${
                              refMode === 'AUTO'
                                ? 'bg-blue-600 text-white shadow-xs'
                                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900'
                            }`}
                          >
                            Auto
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setRefMode('MANUAL');
                              setFormData((prev) => ({ ...prev, ref_number: '' }));
                            }}
                            className={`px-2 py-0.5 text-[10px] font-extrabold uppercase rounded transition cursor-pointer ${
                              refMode === 'MANUAL'
                                ? 'bg-amber-600 text-white shadow-xs'
                                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900'
                            }`}
                          >
                            Manual
                          </button>
                        </div>
                      )}
                    </div>

                    {operation === 'update' ? (
                      <input type="text" name="sd_ref" value={stripHtmlTags(formData.sd_ref)} disabled required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 font-bold text-blue-700 dark:text-blue-400 bg-gray-100 dark:bg-slate-900 disabled:text-gray-500" />
                    ) : (
                      <>
                        <div className="flex shadow-sm rounded w-full">
                          <select name="ref_type" value={formData.ref_type || 'SD Ref:'} onChange={handleInputChange} className="bg-gray-100 dark:bg-slate-900 border border-gray-300 dark:border-slate-700 text-gray-800 dark:text-slate-200 text-xs rounded-l px-2.5 py-1.5 font-bold focus:ring-blue-500 outline-none cursor-pointer">
                            <option value="SD Ref:">SD Ref:</option><option value="CRB:">CRB:</option><option value="CRR:">CRR:</option><option value="DEF:">DEF:</option>
                            <option value="GEF:">GEF:</option><option value="TAR:">TAR:</option><option value="CID:">CID:</option>
                          </select>
                          <input
                            type="text"
                            name="ref_number"
                            value={isLoadingNextRef && refMode === 'AUTO' ? 'SYNCING...' : stripHtmlTags(formData.ref_number || '')}
                            onChange={handleInputChange}
                            readOnly={refMode === 'AUTO' || isChargeOfficeDesk}
                            required
                            className={`flex-1 text-xs border-gray-300 dark:border-slate-700 border-y border-r rounded-r p-1.5 font-bold uppercase outline-none ${
                              refMode === 'AUTO' || isChargeOfficeDesk
                                ? 'bg-blue-50/70 dark:bg-slate-900 text-blue-800 dark:text-blue-300 cursor-not-allowed'
                                : 'bg-white dark:bg-slate-800 text-blue-700 dark:text-blue-400 focus:ring-blue-500'
                            }`}
                            placeholder={refMode === 'AUTO' ? 'Auto-synced with station sequence' : 'e.g. 01/01/01/2026 or 001/2026'}
                          />
                        </div>
                        <div className="text-[10px] font-semibold text-slate-500 dark:text-slate-400">
                          {refMode === 'AUTO' || isChargeOfficeDesk
                            ? `Auto-continuing ${formData.station || 'station'} sequence in sync with Charge Office.`
                            : 'Manual entry active — enter historical/backlog reference number and date.'}
                        </div>
                      </>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Select Region *</label>
                    <select name="region" value={formData.region} onChange={handleInputChange} disabled={!canViewGlobalActive || operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                      {canViewGlobalActive ? Object.keys(REGIONAL_HIERARCHY).map(reg => <option key={reg} value={reg}>{reg}</option>) : <option value={userRegClean}>{stripHtmlTags(userRegClean)}</option>}
                    </select>
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Station *</label>
                    <select name="station" value={formData.station} onChange={handleInputChange} disabled={!(canViewGlobalActive || isRegionalCommand) || operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                      {operation === 'update' ? <option value={formData.station}>{stripHtmlTags(formData.station)}</option> : (canViewGlobalActive || isRegionalCommand) ? (REGIONAL_HIERARCHY[formData.region] || []).map(stat => <option key={stat} value={stat}>{stat}</option>) : <option value={currentUser?.station}>{stripHtmlTags(currentUser?.station)}</option>}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Date Recorded</label>
                    <input type="date" name="date" value={formData.date} onChange={handleInputChange} disabled={operation === 'update'} required className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  </div>
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Time of Record</label>
                    <input type="text" name="time" value={formData.time} onChange={handleInputChange} disabled={operation === 'update'} placeholder="0830Hrs" className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm border p-1.5 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
                  </div>
                </div>

                <div>
                  <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Offence / Incident Type *</label>
                  <select name="offence" value={formData.offence} onChange={handleInputChange} required disabled={operation === 'update'} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 focus:ring-blue-500 disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 cursor-pointer">
                    <option value="" disabled>-- Select Official Offence Category --</option>
                    {STANDARD_OFFENCES.map(off => (
                      <option key={off} value={off}>{off}</option>
                    ))}
                      
                    {formData.offence && formData.offence !== 'Other' && !STANDARD_OFFENCES.some(o => o.toUpperCase() === formData.offence.toUpperCase()) && (
                      <option value={formData.offence}>{formData.offence}</option>
                    )}
                      
                    <option value="Other">Other (Specify Below)</option>
                  </select>
                    
                  {formData.offence === 'Other' && operation === 'new' && (
                    <input type="text" name="customOffence" required value={stripHtmlTags(formData.customOffence || '')} onChange={handleInputChange} placeholder="Type the specific offence here..." className="mt-1.5 w-full text-xs border-blue-400 dark:border-slate-700 rounded shadow-sm border p-1.5 focus:ring-blue-500 bg-blue-50 dark:bg-slate-900 text-slate-800 dark:text-slate-100 uppercase" />
                  )}
                </div>

                {operation === 'new' ? (
                  <div className="pb-5"> 
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">
                      Incident Narrative *
                    </label>
                    <ReactQuill 
                      theme="snow" 
                      value={formData.narrative} 
                      onChange={(content) => setFormData(prev => ({ ...prev, narrative: content }))} 
                      onBlur={(prevSelection, source, editor) => setFormData(prev => ({ ...prev, narrative: autoCapitalize(editor.getHTML()) }))}
                      className="bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 rounded [&_.ql-editor]:min-h-[80px]"
                      modules={{ toolbar: [['bold', 'italic', 'underline'], [{ 'list': 'ordered'}, { 'list': 'bullet' }], ['clean']] }} 
                    />
                  </div>
                ) : (
                  <div className="pb-5"> 
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">
                      Original Incident Narrative (Read-Only)
                    </label>
                    <div 
                      className="bg-gray-100 dark:bg-slate-900/50 text-slate-700 dark:text-slate-300 p-3 rounded border border-gray-300 dark:border-slate-700 ql-editor min-h-[80px] max-h-[150px] overflow-y-auto cursor-not-allowed text-xs"
                      dangerouslySetInnerHTML={{ __html: formData.narrative }} 
                    />
                  </div>
                )}

                {operation === 'update' && (
                  <div className="pb-5 mt-2"> 
                    <label className="block text-[11px] font-bold text-blue-700 dark:text-blue-400 mb-0.5">Append New Update / Action Taken *</label>
                    <ReactQuill 
                      theme="snow" 
                      value={formData.updateText || ''} 
                      onChange={(content) => setFormData(prev => ({ ...prev, updateText: content }))} 
                      onBlur={(prevSelection, source, editor) => setFormData(prev => ({ ...prev, updateText: autoCapitalize(editor.getHTML()) }))}
                      className="bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100 rounded [&_.ql-editor]:min-h-[80px] ring-1 ring-blue-200 dark:ring-blue-900"
                      modules={{ toolbar: [['bold', 'italic', 'underline'], [{ 'list': 'ordered'}, { 'list': 'bullet' }], ['clean']] }} 
                    />
                  </div>
                )}

                {operation === 'new' && (
                  <div className="bg-amber-50/70 dark:bg-slate-900/80 border border-amber-200 dark:border-amber-900/60 rounded-lg p-3 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-extrabold text-amber-800 dark:text-amber-400 uppercase tracking-wider">
                        📲 Complainant Reference Notification (Optional)
                      </span>
                      <label className="inline-flex items-center gap-1.5 text-[10px] font-bold text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={Boolean(formData.send_client_receipt)}
                          onChange={(e) => setFormData(prev => ({ ...prev, send_client_receipt: e.target.checked }))}
                          className="accent-amber-600 cursor-pointer"
                        />
                        Auto-Send Ref
                      </label>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Complainant Name</label>
                        <input
                          type="text"
                          name="complainant_name"
                          value={formData.complainant_name || ''}
                          onChange={handleInputChange}
                          placeholder="e.g. NAMUKASA JANE"
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 uppercase bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Phone (Local / Intl)</label>
                        <input
                          type="tel"
                          name="client_phone"
                          value={formData.client_phone || ''}
                          onChange={handleInputChange}
                          placeholder="+25677... / +254..."
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                      <div>
                        <label className="block text-[10px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Complainant Email</label>
                        <input
                          type="email"
                          name="client_email"
                          value={formData.client_email || ''}
                          onChange={handleInputChange}
                          placeholder="client@email.com"
                          className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                        />
                      </div>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-[11px] font-bold text-gray-700 dark:text-slate-300 mb-0.5">Status *</label>
                    <select name="status" value={formData.status} onChange={handleInputChange} className="w-full text-xs border-gray-300 dark:border-slate-700 rounded shadow-sm bg-gray-50 dark:bg-slate-800 text-slate-800 dark:text-slate-100 border p-1.5 cursor-pointer font-bold">
                      <option value="ACTIVE INVESTIGATION">ACTIVE INVESTIGATION</option>
                      <option value="FILE SANCTIONED">FILE SANCTIONED</option>
                      <option value="FORWARDED TO DPP/RSA">FORWARDED TO DPP/RSA</option>
                      <option value="SUSPECT(S) APPEARED">SUSPECT(S) APPEARED</option>
                      <option value="BAIL">BAIL</option>
                      <option value="ACQUITTED">ACQUITTED</option>
                      <option value="CLOSED">CLOSED</option>
                      <option value="CONVICTED">CONVICTED</option>
                      <option value="COURT RECOMMENDED ADR">COURT RECOMMENDED ADR</option>
                      <option value="PARTIES SOUGHT ADR">PARTIES SOUGHT ADR</option>
                      <option value="FILE PUT AWAY">FILE PUT AWAY</option>
                      <option value="COMPLAINANT WITHDREW INTEREST">COMPLAINANT WITHDREW INTEREST</option>
                    </select>
                  </div>
                  <div>
                    <div className="block text-[11px] font-bold text-red-600 dark:text-red-400 mb-0.5 flex items-center">
                      <Lock size={10} className="mr-1"/> Suspects in Custody
                    </div>
                    <div className="flex space-x-1.5">
                      <div className="w-10 bg-red-100 dark:bg-red-950 border border-red-200 dark:border-red-900 text-red-800 dark:text-red-200 font-extrabold rounded flex items-center justify-center text-xs shadow-inner">
                        {operation === 'update' ? formData.suspects : formData.suspectDetails.length}
                      </div>
                      <button type="button" onClick={() => setShowLockup(true)} className="flex-1 bg-red-600 hover:bg-red-700 text-white font-bold py-1.5 px-2 rounded shadow text-[11px] transition flex items-center justify-center cursor-pointer">
                        <Users size={12} className="mr-1"/> Add Suspects
                      </button>
                    </div>
                  </div>
                </div>

                {formData.status === 'FILE SANCTIONED' && (
                  <div className="bg-purple-50 dark:bg-purple-950/30 border border-purple-300 dark:border-purple-800 rounded-lg p-3 space-y-1.5">
                    <label className="block text-[11px] font-extrabold text-purple-900 dark:text-purple-300 uppercase">
                      ⚖️ Date of First Court Hearing (Sent to Complainant via SMS) *
                    </label>
                    <input
                      type="date"
                      name="court_hearing_date"
                      value={formData.court_hearing_date || ''}
                      onChange={handleInputChange}
                      required
                      className="w-full text-xs border border-purple-300 dark:border-purple-700 rounded p-1.5 font-bold bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100"
                    />
                  </div>
                )}

                {operation === 'update' && (
                  <div className="bg-blue-50/70 dark:bg-slate-900/80 border border-blue-200 dark:border-blue-900/60 rounded-lg p-2.5 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[10px] font-extrabold text-blue-800 dark:text-blue-400 uppercase tracking-wider">
                        📲 Complainant Status Notification
                      </span>
                      <label className="inline-flex items-center gap-1.5 text-[10px] font-bold text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={formData.notify_complainant_on_update !== false}
                          onChange={(e) => setFormData(prev => ({ ...prev, notify_complainant_on_update: e.target.checked }))}
                          className="accent-blue-600 cursor-pointer"
                        />
                        Notify Reporter via SMS/Email
                      </label>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="tel"
                        name="client_phone"
                        value={formData.client_phone || ''}
                        onChange={handleInputChange}
                        placeholder="Complainant Phone (+256...)"
                        className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                      />
                      <input
                        type="email"
                        name="client_email"
                        value={formData.client_email || ''}
                        onChange={handleInputChange}
                        placeholder="Complainant Email"
                        className="w-full text-xs border-gray-300 dark:border-slate-700 rounded border p-1.5 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100"
                      />
                    </div>
                  </div>
                )}

                <button type="submit" className="w-full bg-blue-700 hover:bg-blue-800 text-white font-bold py-2.5 px-3 rounded-lg shadow transition-colors flex justify-center items-center mt-3 text-xs cursor-pointer">
                  {operation === 'new' ? '🚨 Submit New Case / Report' : '💾 Save Case Updates'}
                </button>
              </form>
            </div>
          </div>
        </div>

        <div className="lg:col-span-7 space-y-4">
          <div className="flex flex-col sm:flex-row gap-2.5 items-center flex-wrap">
             <div className="relative flex-1 w-full min-w-[250px]"> 
               <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400 w-3.5 h-3.5" />
               <input type="text" placeholder="Search Reference, narrative, station or offence..." value={searchQuery} onChange={(e) => setSearchQuery(stripHtmlTags(e.target.value))} className="w-full pl-8 pr-3 py-1.5 border dark:border-slate-700 rounded-lg text-xs shadow-sm outline-none focus:border-blue-500 bg-white dark:bg-slate-800 text-slate-800 dark:text-slate-100" />
             </div>

             <button
               type="button"
               onClick={handleToggleAgric}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showAgriculturalOnly 
                   ? 'bg-emerald-700 text-white border-emerald-800 ring-2 ring-emerald-500/20' 
                   : 'bg-white dark:bg-slate-800 text-emerald-800 dark:text-emerald-300 border-emerald-300 dark:border-slate-700 hover:bg-emerald-50 dark:hover:bg-slate-700'
               }`}
             >
               <Sprout className="w-3.5 h-3.5 mr-1" />
               {showAgriculturalOnly ? 'Agri-Crimes: ON' : 'Filter Agri-Crimes'}
             </button>

             <button
               type="button"
               onClick={handleToggleAccidents}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showAccidentsOnly 
                   ? 'bg-red-700 text-white border-red-800 ring-2 ring-red-500/20' 
                   : 'bg-white dark:bg-slate-800 text-red-800 dark:text-red-300 border-red-300 dark:border-slate-700 hover:bg-red-50 dark:hover:bg-slate-700'
               }`}
             >
               <Car className="w-3.5 h-3.5 mr-1" />
               {showAccidentsOnly ? 'Accidents: ON' : 'Filter Accidents'}
             </button>

             <button
               type="button"
               onClick={handleToggleFires}
               className={`px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer ${
                 showFiresOnly 
                   ? 'bg-amber-600 text-white border-amber-700 ring-2 ring-amber-500/20' 
                   : 'bg-white dark:bg-slate-800 text-amber-700 dark:text-amber-300 border-amber-300 dark:border-slate-700 hover:bg-amber-50 dark:hover:bg-slate-700'
               }`}
             >
               <Flame className="w-3.5 h-3.5 mr-1" />
               {showFiresOnly ? 'Fires: ON' : 'Filter Fires'}
             </button>

            <select 
              value={filterRegion} 
              onChange={(e) => { 
                setFilterRegion(stripHtmlTags(e.target.value)); 
                setFilterStation('ALL STATIONS'); 
              }} 
              disabled={!canViewGlobalActive} 
              className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer"
            >
              {canViewGlobalActive ? (
                <>
                  <option value="ALL REGIONS">ALL REGIONS</option>
                  {Object.keys(REGIONAL_HIERARCHY).map(reg => (
                    <option key={reg} value={reg}>{reg}</option>
                  ))}
                </>
              ) : (
                <option value={userRegClean}>{stripHtmlTags(userRegClean)}</option>
              )}
            </select>
              
            <select 
              value={filterStation} 
              onChange={(e) => setFilterStation(stripHtmlTags(e.target.value))} 
              disabled={!(canViewGlobalActive || isRegionalCommand)} 
              className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold disabled:bg-gray-100 dark:disabled:bg-slate-900 disabled:text-gray-500 w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer"
            >
              {(canViewGlobalActive || isRegionalCommand) ? (
                <>
                  <option value="ALL STATIONS">ALL STATIONS</option>
                  {filterRegion === 'ALL REGIONS' 
                    ? Object.values(REGIONAL_HIERARCHY).flat().map(stat => (
                        <option key={stat} value={stat}>{stat}</option>
                      ))
                    : (REGIONAL_HIERARCHY[filterRegion] || []).map(stat => (
                        <option key={stat} value={stat}>{stat}</option>
                      ))
                  }
                </>
              ) : (
                <option value={currentUser?.station}>{stripHtmlTags(currentUser?.station)}</option>
              )}
            </select>

            <select value={filterOffence} onChange={(e) => setFilterOffence(e.target.value)} className="border dark:border-slate-700 rounded-lg px-2.5 py-1.5 text-xs shadow-sm bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 font-bold w-full sm:w-auto outline-none focus:border-blue-500 cursor-pointer max-w-[200px] truncate">
              <option value="ALL OFFENCES">ALL OFFENCES</option>
              {uniqueOffences.map((off, idx) => (
                <option key={idx} value={off}>{off}</option>
              ))}
            </select>

            <button type="button" onClick={handleExportFilteredData} className="px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer bg-emerald-700 text-white border-emerald-800 hover:bg-emerald-800 ring-2 ring-emerald-500/20">
              <HardDrive className="w-3.5 h-3.5 mr-1" />
              Export Secure Excel (.zip)
            </button>

            <button
              type="button"
              onClick={() => setShowStatementsDirectory(true)}
              className="px-3 py-1.5 text-xs font-black rounded-lg border transition-all flex items-center whitespace-nowrap shadow-sm cursor-pointer bg-amber-600 text-white border-amber-700 hover:bg-amber-700 ring-2 ring-amber-500/20"
            >
              <FileText className="w-3.5 h-3.5 mr-1" />
              View Statements
            </button>
          </div>

          <ExpandableTableCard title="Crime/Incident Registry Ledger" onToggle={(expanded) => { if (typeof setSidebarOpen === 'function') setSidebarOpen(!expanded); }}>
            <div className="overflow-x-auto overflow-y-auto w-full max-h-[65vh] custom-scrollbar">
              <table className="min-w-[1100px] w-full divide-y divide-gray-200 dark:divide-slate-700">
                <thead className="bg-gray-50 dark:bg-slate-900 sticky top-0 z-10 shadow-sm">
                  <tr>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-16">SN</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-40">REFERENCE</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-32">Date & Time</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Region/Post</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider min-w-[320px]">Incident Narrative</th>
                    <th className="px-3.5 py-2.5 text-center text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-24">Suspects</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-40">Status</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Complainant</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-36">Client Phone</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider w-44">Client Email</th>
                    <th className="px-3.5 py-2.5 text-left text-[11px] font-bold text-gray-500 dark:text-slate-400 uppercase tracking-wider min-w-[260px]">Initial Notification Sent</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-slate-800 divide-y divide-gray-200 dark:divide-slate-700 text-xs">
                  {isFetchingReports ? (
                    <tr><td colSpan="11" className="text-center py-6 text-gray-500 dark:text-slate-400 font-medium text-xs border-b-0"><Loader2 className="w-5 h-5 mx-auto animate-spin mb-2" /> Syncing database records...</td></tr>
                  ) : finalFilteredReports.map((report, index) => {
                    const rRegion = getOfficialRegionForStation(report.station, report.region);
                    const isAgriMatch = (report.category || '').toUpperCase() === 'AGRIC_CRIME';
                    const isAccidentMatch = ['ACCIDENT', 'ACCIDENTS', 'ACCIDENT_REPORT'].includes((report.category || '').toUpperCase());
                    const isFireMatch = ['FIRE_INCIDENT', 'FIRE INCIDENTS', 'FIRE'].includes((report.category || '').toUpperCase());
                    const statusClean = stripHtmlTags(report.status || '');

                    return (
                      <tr key={report.id || report.sn || index} className="even:bg-slate-50 dark:even:bg-slate-900/50 hover:bg-blue-50 dark:hover:bg-slate-700 transition-colors cursor-pointer group" onClick={() => { if (operation === 'update') { populateUpdateCrimeForm(report); } else { setSelectedCase(report); } }}>
                        <td className="px-3.5 py-3 whitespace-nowrap text-xs font-black text-gray-900 dark:text-slate-100 align-top group-hover:text-blue-700 dark:group-hover:text-blue-400 transition-colors">
                          {finalFilteredReports.length - index}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-extrabold text-blue-700 dark:text-blue-400 align-top break-words">{stripHtmlTags(report.sdRef || report.sd_ref)}</td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-gray-500 dark:text-slate-400 align-top">{stripHtmlTags(report.date)}<br/><span className="text-[9px] text-gray-400 dark:text-slate-500">{stripHtmlTags(report.time)}</span></td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-gray-700 dark:text-slate-300 align-top font-bold">{stripHtmlTags(report.station)} <br/><span className="text-[9px] text-gray-400 dark:text-slate-500 font-medium">{rRegion}</span></td>
                        <td className="px-3.5 py-3 text-[11px] text-gray-700 dark:text-slate-300 align-top whitespace-normal break-words overflow-wrap-anywhere">
                          <div className="flex items-center space-x-2 mb-0.5 flex-wrap gap-y-1">
                            {report.offence && <div className="font-extrabold text-red-600 dark:text-red-400 uppercase">{stripHtmlTags(report.offence)}</div>}
                            {isAgriMatch && (
                              <span className="bg-emerald-100 dark:bg-emerald-950/80 text-emerald-800 dark:text-emerald-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-emerald-300 dark:border-emerald-800">🌾 AGRI-CRIME</span>
                            )}
                            {isAccidentMatch && (
                              <span className="bg-red-100 dark:bg-red-950/80 text-red-800 dark:text-red-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-red-300 dark:border-red-800">🚗 ACCIDENT</span>
                            )}
                            {isFireMatch && (
                              <span className="bg-amber-100 dark:bg-amber-950/80 text-amber-800 dark:text-amber-300 font-black text-[9px] px-1.5 py-0.5 rounded border border-amber-300 dark:border-amber-800">🔥 FIRE INCIDENT</span>
                            )}
                          </div>
                          <div className="ql-editor p-0 line-clamp-3 text-slate-600 dark:text-slate-300 [&_*]:!text-[11px] [&_*]:!bg-transparent whitespace-normal break-words" dangerouslySetInnerHTML={{ __html: report.narrative }} />
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-extrabold text-red-600 dark:text-red-400 text-center align-top">{(report.suspectDetails || report.suspect_details || []).length}</td>
                        <td className="px-3.5 py-3 whitespace-normal break-words align-top">
                          <span className={`px-2 py-0.5 inline-flex text-[9px] font-bold rounded-full ${
                            statusClean.includes('ACTIVE') ? 'bg-yellow-100 text-yellow-800 dark:bg-yellow-950 dark:text-yellow-300 border border-yellow-200 dark:border-yellow-900' : ''
                          } ${
                            (statusClean.includes('COURT') || statusClean.includes('SANCTIONED') || statusClean.includes('APPEARED')) ? 'bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300 border border-purple-200 dark:border-purple-900' : ''
                          } ${
                            statusClean.includes('BAIL') ? 'bg-cyan-100 text-cyan-800 dark:bg-cyan-950 dark:text-cyan-300 border border-cyan-200 dark:border-cyan-900' : ''
                          } ${
                            statusClean.includes('ACQUITTED') ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800' : ''
                          } ${
                            (statusClean.includes('CLOSED') || statusClean.includes('PUT AWAY') || statusClean.includes('WITHDREW')) ? 'bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-300 border border-green-200 dark:border-green-900' : ''
                          } ${
                            statusClean.includes('ADR') ? 'bg-orange-100 text-orange-800 dark:bg-orange-950 dark:text-orange-300 border border-orange-200 dark:border-orange-900' : ''
                          }`}>{statusClean}</span>
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-bold text-slate-800 dark:text-slate-200 align-top uppercase">
                          {stripHtmlTags(report.complainant_name || '—')}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] font-mono text-slate-700 dark:text-slate-300 align-top">
                          {stripHtmlTags(report.client_phone || '—')}
                        </td>
                        <td className="px-3.5 py-3 whitespace-nowrap text-[11px] text-blue-700 dark:text-blue-400 align-top">
                          {stripHtmlTags(report.client_email || '—')}
                        </td>
                        <td className="px-3.5 py-3 text-[10px] text-slate-600 dark:text-slate-300 align-top whitespace-pre-line max-w-[280px]">
                          {report.initial_notification_text ? (
                            <div className="line-clamp-3 bg-amber-50/70 dark:bg-slate-900/70 border border-amber-200 dark:border-slate-700 rounded p-1.5 font-mono text-[9.5px]" title={report.initial_notification_text}>
                              {report.initial_notification_text}
                            </div>
                          ) : (
                            <span className="text-slate-400 italic">Not dispatched</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {finalFilteredReports.length === 0 && !isFetchingReports && <tr><td colSpan="11" className="text-center py-6 text-gray-500 dark:text-slate-400 font-medium text-xs border-b-0">No records found for this jurisdiction.</td></tr>}
                </tbody>
              </table>
            </div>
          </ExpandableTableCard>
        </div>
      </div>

    </div>  
  );
}

export default CrimeIncidentRegistry;