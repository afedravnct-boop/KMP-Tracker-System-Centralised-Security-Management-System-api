// src/components/Admin_Communication.jsx
import React, { useState, useEffect, useCallback } from 'react';
import { Send, Mail, AlertTriangle, CheckCircle, RadioReceiver, Users, Shield, Inbox, Filter, Clock, ArrowLeft, Eye, X, Edit3, UserPlus, Reply, CornerDownRight, Wrench, Search, Loader2 } from 'lucide-react';
import { isStationEquivalent, stripHtmlTags } from './helpers';
import ReactQuill from 'react-quill-new';
import 'react-quill-new/dist/quill.snow.css';

const API_URL = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

const autoCapitalize = (text) => {
  if (!text) return text;
  return text.replace(/(^\s*|>|\.\s+|\n\s*)([a-z])/g, (match, separator, letter) => {
    return separator + letter.toUpperCase();
  });
};

const REGIONAL_HIERARCHY = {
  "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KMP NORTH", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
  "KMP EAST": ["KMP EAST HEADQUARTERS", "KMP EAST", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
  "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "KMP SOUTH", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
  "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "TRAFFIC", "LOGISTICS", "FLYING SQUAD", "CRIME INTELLIGENCE", "PRO"],
  "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
};

// 🟢 Global Client Telemetry Interceptor for Console and Network Errors
let clientConsoleLogs = [];
let clientNetworkErrors = [];

if (typeof window !== 'undefined' && !window._telemetryHooked) {
  const originalError = console.error;
  console.error = (...args) => {
    clientConsoleLogs.push(args.map(a => typeof a === 'object' ? JSON.stringify(a) : String(a)).join(' '));
    if (clientConsoleLogs.length > 25) clientConsoleLogs.shift();
    originalError.apply(console, args);
  };
  
  const originalFetch = window.fetch;
  window.fetch = async (...args) => {
    try {
      const response = await originalFetch(...args);
      if (!response.ok) {
        clientNetworkErrors.push(`HTTP ${response.status} at ${args[0]}`);
        if (clientNetworkErrors.length > 25) clientNetworkErrors.shift();
      }
      return response;
    } catch (err) {
      clientNetworkErrors.push(`Network Exception at ${args[0]}: ${err.message}`);
      if (clientNetworkErrors.length > 25) clientNetworkErrors.shift();
      throw err;
    }
  };
  window._telemetryHooked = true;
}

const autoCapitalizeSentences = (str) => {
  if (!str) return str;
  return str.replace(/(^\s*|[.!?]\s+)([a-z])/g, (match, separator, letter) => {
    return separator + letter.toUpperCase();
  });
};

const adjustTimeOffset = (dateStr) => {
  if (!dateStr || dateStr === "Unknown Time") return dateStr;
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    
    d.setHours(d.getHours() - 3); 
    
    const pad = (n) => n.toString().padStart(2, '0');
    let adjusted = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    
    if (dateStr.split(':').length > 2) {
      adjusted += `:${pad(d.getSeconds())}`;
    }
    
    return adjusted;
  } catch (e) {
    return dateStr;
  }
};

const parseDateString = (dateStr) => {
  if (!dateStr || dateStr === "Unknown Time") return 0;
  return new Date(dateStr.replace(' ', 'T')).getTime() || 0;
};

const buildThreads = (flatMsgs) => {
  const sorted = [...flatMsgs].sort((a, b) => parseDateString(a.created_at) - parseDateString(b.created_at));
  const threads = [];
  const processed = new Set();

  sorted.forEach(msg => {
    if (!msg || processed.has(msg.id)) return;

    const safeSubj = String(msg.subject || '(No Subject)');
    const baseSubj = safeSubj.replace(/^(RE:\s*)+/i, '').trim().toLowerCase();

    const replies = sorted.filter(m => {
      if (!m || m.id === msg.id || processed.has(m.id)) return false;
      const mSubj = String(m.subject || '');
      const mBase = mSubj.replace(/^(RE:\s*)+/i, '').trim().toLowerCase();
      const isRe = /^RE:/i.test(mSubj);
      return mBase === baseSubj && isRe;
    });

    msg.replies = replies;
    threads.push(msg);

    processed.add(msg.id);
    replies.forEach(r => processed.add(r.id));
  });

  return threads.sort((a, b) => {
    const latestA = a.replies.length > 0 ? parseDateString(a.replies[a.replies.length - 1].created_at) : parseDateString(a.created_at);
    const latestB = b.replies.length > 0 ? parseDateString(b.replies[b.replies.length - 1].created_at) : parseDateString(b.created_at);
    return latestB - latestA;
  });
};

const normalizeStationKey = (val) =>
  String(val || '')
    .replace(/<[^>]*>/g, '')
    .trim()
    .toUpperCase()
    .replace(/\b(POLICE POST|POST|PP|OUTPOST|STATION|DIVISION|DIV|HQ)\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

const matchesStationOrSubPost = (msgStation, userStation) => {
  if (!msgStation || !userStation) return false;
  if (typeof isStationEquivalent === 'function' && isStationEquivalent(msgStation, userStation)) {
    return true;
  }

  const a = normalizeStationKey(msgStation);
  const b = normalizeStationKey(userStation);
  if (!a || !b) return false;
  if (a === b) return true;

  const aTokens = a.split(' ').filter(Boolean);
  const bTokens = b.split(' ').filter(Boolean);
  const shorter = aTokens.length <= bTokens.length ? a : b;
  const longer = aTokens.length <= bTokens.length ? b : a;

  return new RegExp(`(^|\\s)${shorter.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(\\s|$)`).test(longer);
};

const extractEventAssignmentTarget = (msg) => {
  if (!msg) return null;
  const routeStr = String(msg.action_route || '');
  const bodyStr = `${msg.subject || ''} ${msg.message || ''}`;

  const routeMatch =
    routeStr.match(/\/events-management\?highlight=([A-Z0-9-]+)/i) ||
    bodyStr.match(/\/events-management\?highlight=([A-Z0-9-]+)/i);

  if (routeMatch && routeMatch[1]) {
    return { highlightAuthNo: routeMatch[1].toUpperCase() };
  }

  const authMatch = bodyStr.match(/\b(KMP-EVT-\d{4}-[A-Z0-9-]+)\b/i);
  if (authMatch && authMatch[1]) {
    return { highlightAuthNo: authMatch[1].toUpperCase() };
  }
  return null;
};


const Admin_Communication = ({ currentUser, users, setCurrentPage, onAcknowledgeComm, initialTab, onMarkAllRead }) => {
  const canBroadcast = ['ADMIN', 'SUPER_ADMIN', 'RPC', 'Deputy Commander', 'DEPUTY COMMANDER'].includes((currentUser?.role || '').toUpperCase()) ||
    (currentUser?.position || '').toUpperCase().includes('COMMANDER');
  
  const isHighCommand = ['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'RPC', 'DEPUTY_RPC', 'DEPUTY COMMANDER'].includes((currentUser?.role || '').toUpperCase()) ||
    (currentUser?.position || '').toUpperCase().includes('RPC') ||
    (currentUser?.position || '').toUpperCase().includes('COMMANDER');

  const isChargeOfficeUser = (u) => {
    const role = (u?.role || '').toUpperCase();
    const pos = (u?.position || '').toUpperCase();
    const fnum = (u?.fnum || '').toUpperCase();
    return ['CHARGE_OFFICE', 'STATION_CHARGE_OFFICE', 'CO_DESK'].includes(role) ||
      pos.includes('CHARGE OFFICE') ||
      fnum.startsWith('CO-') ||
      fnum.startsWith('CO_');
  };

  const isCurrentChargeOffice = isChargeOfficeUser(currentUser);

  const [deskHandoff, setDeskHandoff] = useState(() => {
    try {
      const raw = sessionStorage.getItem('kmp_charge_office_desk_handoff');
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (
        parsed?.from_charge_office &&
        (!parsed.target_page || parsed.target_page === 'Admin_Communication')
      ) {
        return parsed;
      }
    } catch {
      // ignore storage errors
    }
    return null;
  });

  useEffect(() => {
    const handleDeskHandoff = (e) => {
      const detail = e?.detail;
      if (
        detail?.from_charge_office &&
        (!detail.target_page || detail.target_page === 'Admin_Communication')
      ) {
        setDeskHandoff(detail);
      }
    };
    window.addEventListener('kmp:charge-office-desk-handoff', handleDeskHandoff);
    return () => window.removeEventListener('kmp:charge-office-desk-handoff', handleDeskHandoff);
  }, []);

  const activeDeskSignature =
    deskHandoff?.officer_signature ||
    deskHandoff?.created_by_account ||
    currentUser?.charge_office?.officer_signature ||
    '';

  const resolvedSenderName = activeDeskSignature
    ? stripHtmlTags(activeDeskSignature)
    : currentUser?.name;

  const handleReturnDashboard = useCallback(() => {
    let returnTarget = isCurrentChargeOffice ? 'charge_office_handover' : 'home';
    try {
      const raw = sessionStorage.getItem('kmp_charge_office_desk_handoff');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed?.from_charge_office) {
          returnTarget =
            parsed.return_page === 'charge-office'
              ? 'charge_office_handover'
              : (parsed.return_page || 'charge_office_handover');
        }
      }
      sessionStorage.removeItem('kmp_charge_office_desk_handoff');
    } catch {
      // ignore storage errors
    }
    if (typeof setCurrentPage === 'function') {
      setCurrentPage(returnTarget);
    }
  }, [isCurrentChargeOffice, setCurrentPage]);

  const [unreadInboxCount, setUnreadInboxCount] = useState(0);

  const [activeTab, setActiveTab] = useState(
    initialTab ? initialTab.toLowerCase() : (canBroadcast ? 'dispatch' : 'inbox')
  ); 
  const [notification, setNotification] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isInspectingGlitch, setIsInspectingGlitch] = useState(false);
  const [isReplyingTo, setIsReplyingTo] = useState(false);

  const [filteredRecipientsList, setFilteredRecipientsList] = useState([]);
  const [selectedCategoryFilter, setSelectedCategoryFilter] = useState('ALL');
  const [selectedRegionFilter, setSelectedRegionFilter] = useState('ALL');
  
  const [recipientSearchTerm, setRecipientSearchTerm] = useState('');
  const [isTechnicalGlitch, setIsTechnicalGlitch] = useState(false);

  const [glitchCategory, setGlitchCategory] = useState('System showing zeros where data should exist');
  const [glitchPage, setGlitchPage] = useState('');
  const [glitchElement, setGlitchElement] = useState('');

  const [formData, setFormData] = useState({
    targetAudience: canBroadcast ? 'ALL_USERS' : 'SPECIFIC_USER', 
    targetRegion: 'ALL', 
    targetFnum: [], 
    messageType: canBroadcast ? 'GENERAL_INFO' : 'DIRECT_MESSAGE',
    subject: '', 
    message: '', 
    sendEmail: false
  });

  const [inboxMessages, setInboxMessages] = useState([]);
  const [outboxMessages, setOutboxMessages] = useState([]);
  const [isLoadingInbox, setIsLoadingInbox] = useState(false);
  const [dateFilter, setDateFilter] = useState('all'); 
  const [customStartDate, setCustomStartDate] = useState('');
  const [customEndDate, setCustomEndDate] = useState('');
  
  const [activeFilter, setActiveFilter] = useState('all');

  const [viewingReceiptsFor, setViewingReceiptsFor] = useState(null);
  const [receiptsData, setReceiptsData] = useState({ readers: [], pending: [] });
  const [loadingReceipts, setLoadingReceipts] = useState(false);

  const [expandedMsgs, setExpandedMsgs] = useState({});

  useEffect(() => {
    const fetchUnreadInboxCount = async () => {
      try {
        const token = sessionStorage.getItem('kmp_authToken');
        const res = await fetch(`${API_URL}/api/v1/communications/ping-unread`, {
          headers: { 'Authorization': `Bearer ${token}` }
        });
        if (res.ok) {
          const data = await res.json();
          setUnreadInboxCount(data.unread_count || 0);
        }
      } catch (e) {
        console.error("Failed to fetch inbox unread count:", e);
      }
    };
    
    fetchUnreadInboxCount();
    const interval = setInterval(fetchUnreadInboxCount, 30000); 
    return () => clearInterval(interval);
  }, [inboxMessages]);

  useEffect(() => {
    fetchRecipientsList();
  }, []);

  useEffect(() => {
    if (initialTab) setActiveTab(initialTab.toLowerCase());
  }, [initialTab]);

  const handleTabSwitch = (tab) => {
    setActiveTab(tab);
    if (tab !== 'dispatch') {
        setIsReplyingTo(false);
        setFormData({ ...formData, subject: '', message: '' });
    }
  };

  const fetchRecipientsList = async () => {
    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const res = await fetch(`${API_URL}/api/v1/users/recipients-list`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setFilteredRecipientsList(data);
      } else {
        setFilteredRecipientsList(users || []);
      }
    } catch (err) {
      console.error("Failed to load command recipients list:", err);
      setFilteredRecipientsList(users || []);
    }
  };

  const handleToggleTechnicalGlitch = async (isChecked) => {
    setIsTechnicalGlitch(isChecked);
    if (!isChecked) {
      setFormData(prev => ({ ...prev, messageType: canBroadcast ? 'GENERAL_INFO' : 'DIRECT_MESSAGE' }));
      return;
    }

    setIsInspectingGlitch(true);
    setNotification({ type: 'info', text: '🤖 AI Inspector auditing browser console and network tabs...' });

    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const res = await fetch(`${API_URL}/api/v1/communications/diagnose-glitch`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
          console_logs: clientConsoleLogs,
          network_errors: clientNetworkErrors,
          current_page: window.location.pathname
        })
      });

      if (res.ok) {
        const data = await res.json();
        const diag = data.diagnostic || {};
        
        setGlitchCategory(diag.glitch_category || 'System showing zeros where data should exist');
        setGlitchPage(diag.page_name || 'Dashboard / Active Module');
        setGlitchElement(diag.element_point || 'UI Element');
        setFormData(prev => ({
          ...prev,
          targetAudience: 'SPECIFIC_USER',
          messageType: 'TECHNICAL_GLITCH_ALERT',
          message: `<p><strong>AI Diagnostic Audit:</strong> ${diag.description || 'Automated inspection completed.'}</p>`
        }));

        setNotification({ type: 'success', text: '✅ AI Inspector isolated the fault. Send button unlocked.' });
      } else {
        throw new Error("Telemetry analysis service failed.");
      }
    } catch (err) {
      setNotification({ type: 'error', text: '⚠️ Automated inspection completed with fallback defaults. Review and submit.' });
    } finally {
      setIsInspectingGlitch(false);
      setTimeout(() => setNotification(null), 4000);
    }
  };

  const handleInputChange = (e) => {
    const { name, value, type, checked } = e.target;
    if (name === 'targetAudience') {
      setFormData({ 
        ...formData, 
        targetAudience: value, 
        targetRegion: (value === 'SPECIFIC_REGION' || value === 'REGION_CHARGE_OFFICES') ? 'KMP NORTH' : 'ALL',
        targetFnum: [] 
      });
    } else if (name === 'subject') {
      setFormData({ ...formData, subject: autoCapitalize(value) });
    } else {
      setFormData({ ...formData, [name]: type === 'checkbox' ? checked : value });
    }
  };

  const [replyingToDoc, setReplyingToDoc] = useState(null);

  const handleReplyToMessage = (msg) => {
    setActiveTab('dispatch');
    setIsReplyingTo(true);
    setReplyingToDoc(msg);
    
    let newSubject = msg.subject;
    if (!/^RE:/i.test(newSubject)) {
        newSubject = `RE: ${newSubject}`;
    }

    setFormData({
      ...formData,
      targetAudience: 'SPECIFIC_USER',
      targetFnum: [msg.sender_fnum],
      messageType: msg.message_type === 'COMPLAINT_GRIEVANCE' ? 'COMPLAINT_GRIEVANCE' : 'DIRECT_MESSAGE',
      subject: newSubject,
      message: ''
    });
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const finalSelectableRecipients = (filteredRecipientsList.length > 0 ? filteredRecipientsList : (users || [])).filter(user => {
    if (user.fnum === currentUser.fnum) return false;
    const region = (user.region || "").toUpperCase();
    const station = (user.station || "").toUpperCase();
    
    const isTargetCO = isChargeOfficeUser(user);
    if (selectedCategoryFilter === 'CHARGE_OFFICES' && !isTargetCO) return false;
    if (selectedCategoryFilter === 'ADMIN_TIERS' && isTargetCO) return false;
    if (selectedCategoryFilter === 'POLICE_HQ' && !region.includes("POLICE HEADQUARTERS")) return false;
    if (selectedCategoryFilter === 'KMP_HQ' && !region.includes("KMP HEADQUARTERS")) return false;
    if (selectedCategoryFilter === 'FIELD_COMMAND' && (region.includes("HEADQUARTERS") || isTargetCO)) return false;

    if (selectedRegionFilter !== 'ALL') {
      const belongsToTargetRegion = region === selectedRegionFilter || 
                                   (REGIONAL_HIERARCHY[selectedRegionFilter] && REGIONAL_HIERARCHY[selectedRegionFilter].some(s => isStationEquivalent(s, station)));
      if (!belongsToTargetRegion) return false;
    }

    if (recipientSearchTerm.trim()) {
      const term = recipientSearchTerm.trim().toLowerCase();
      const name = (user.name || "").toLowerCase();
      const fnum = (user.fnum || "").toLowerCase();
      const stationStr = station.toLowerCase();
      const rank = (user.rank || "").toLowerCase();
      if (!name.includes(term) && !fnum.includes(term) && !stationStr.includes(term) && !rank.includes(term)) {
        return false;
      }
    }

    return true;
  });

  const handleDispatch = async (e) => {
    e.preventDefault();

    let finalSubject = formData.subject;
    let finalMessage = formData.message;

    if (isTechnicalGlitch) {
      if (!glitchPage.trim() || !glitchElement.trim()) {
        return setNotification({ type: 'error', text: 'Please specify the exact page and element/point where the glitch occurs.' });
      }
      finalSubject = `[TECHNICAL GLITCH ALERT]: ${glitchCategory}`;
      finalMessage = `<p><strong>Glitch Category:</strong> ${glitchCategory}</p><p><strong>Malfunctioning Page:</strong> ${autoCapitalize(glitchPage)}</p><p><strong>Specific Element / Coordinate Point:</strong> ${autoCapitalize(glitchElement)}</p><hr/><p>${autoCapitalize(formData.message || 'No additional notes provided.')}</p>`;
    } else {
      if (!formData.subject || !formData.message) return setNotification({ type: 'error', text: 'Subject and Message body are required.' });
      if (formData.targetAudience === 'SPECIFIC_USER' && (!formData.targetFnum || formData.targetFnum.length === 0)) {
        return setNotification({ type: 'error', text: 'Please select at least one recipient from the list.' });
      }
    }

    setIsSubmitting(true);
    setNotification({ type: 'info', text: 'Transmitting encrypted message...' });

    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const response = await fetch(`${API_URL}/api/v1/communications`, {
        method: "POST", 
        headers: { 
          "Content-Type": "application/json",
          "Authorization": `Bearer ${token}`
        },
        body: JSON.stringify({
          sender_fnum: currentUser.fnum, 
          sender_name: resolvedSenderName, 
          target_audience: isTechnicalGlitch ? 'SPECIFIC_USER' : formData.targetAudience,
          target_region: formData.targetRegion, 
          target_fnum: isTechnicalGlitch ? [] : formData.targetFnum, 
          message_type: isTechnicalGlitch ? 'TECHNICAL_GLITCH_ALERT' : formData.messageType, 
          subject: finalSubject, 
          message: autoCapitalize(finalMessage), 
          send_email: isTechnicalGlitch ? true : formData.sendEmail
        })
      });

      if (!response.ok) {
          const errData = await response.json().catch(() => ({}));
          const errorMsg = Array.isArray(errData.detail) ? errData.detail.map(err => `${err.loc.join(' -> ')}: ${err.msg}`).join(', ') : (errData.detail || "Database rejected the transmission.");
          throw new Error(errorMsg);
      }

      const resData = await response.json().catch(() => ({}));
      const successMessage = resData.absence_advisory 
        ? `✅ Dispatched with Notice: ${resData.absence_advisory}`
        : (isTechnicalGlitch ? '✅ Technical Glitch Report dispatched directly to Super Admins, Asst. Super Admins, & KMP Commanders.' : '✅ Message successfully dispatched securely.');

      setNotification({ type: 'success', text: successMessage });
      setIsReplyingTo(false);
      setReplyingToDoc(null);
      setIsTechnicalGlitch(false);
      setGlitchPage('');
      setGlitchElement('');
      setFormData({ 
        ...formData, subject: '', message: '', sendEmail: false, 
        targetAudience: canBroadcast ? 'ALL_USERS' : 'SPECIFIC_USER', 
        targetRegion: 'ALL', targetFnum: [] 
      });
      if (activeTab === 'outbox') fetchMessages();
      
    } catch (err) {
      let errorMessage = err.message || "An unexpected error occurred during transmission.";
      if (typeof err === 'object' && err.detail) {
        errorMessage = Array.isArray(err.detail) ? err.detail.map(d => `${d.loc.join(' -> ')}: ${d.msg}`).join(', ') : err.detail;
      }
      setNotification({ type: 'error', text: `❌ ${errorMessage}` });
    } finally {
      setIsSubmitting(false);
      setTimeout(() => setNotification(null), 5000);
    }
  };

  const fetchMessages = async () => {
    setIsLoadingInbox(true);
    try {
      const today = new Date();
      let start = ''; let end = '';
      const todayStr = today.toISOString().split('T')[0];

      const getPastDate = (daysCount) => {
        const pastDate = new Date(today);
        pastDate.setDate(today.getDate() - daysCount);
        return pastDate.toISOString().split('T')[0];
      };

      if (dateFilter === 'today') { start = todayStr; end = todayStr; } 
      else if (dateFilter === 'recent' || dateFilter === 'last_7') { start = getPastDate(7); end = todayStr; } 
      else if (dateFilter === 'last_14') { start = getPastDate(14); end = todayStr; }
      else if (dateFilter === 'last_30') { start = getPastDate(30); end = todayStr; }
      else if (dateFilter === 'custom') { start = customStartDate; end = customEndDate; }

      let url = `${API_URL}/api/v1/communications`;
      const params = new URLSearchParams();
      if (start) params.append('start_date', start);
      if (end) params.append('end_date', end);
      if (params.toString()) url += `?${params.toString()}`;

      const token = sessionStorage.getItem('kmp_authToken') || localStorage.getItem('kmp_authToken');
      const response = await fetch(url, { 
        method: 'GET',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` }
      });

      if (!response.ok) {
        const errBody = await response.json().catch(() => ({}));
        setNotification({
          type: 'error',
          text: `❌ Inbox load failed (HTTP ${response.status}): ${errBody.detail || 'Server error'}`
        });
        return;
      }

      const rawData = await response.json();
      const messageArray = Array.isArray(rawData) ? rawData : (rawData.messages || []);
      
      const data = messageArray.map(msg => ({
          ...msg,
          subject: msg.subject || '(No Subject)',
          message_type: msg.message_type || 'GENERAL_INFO',
          target_audience: msg.target_audience || 'ALL_USERS',
          created_at: adjustTimeOffset(msg.created_at)
      }));

      const userFnum = String(currentUser?.fnum || "").trim().toUpperCase();
      const threadedData = buildThreads(data);

      setInboxMessages(threadedData.filter(t =>
        String(t.sender_fnum || "").trim().toUpperCase() !== userFnum ||
        t.replies.some(r => String(r.sender_fnum || "").trim().toUpperCase() !== userFnum)
      ));
      setOutboxMessages(threadedData.filter(t =>
        String(t.sender_fnum || "").trim().toUpperCase() === userFnum ||
        t.replies.some(r => String(r.sender_fnum || "").trim().toUpperCase() === userFnum)
      ));
    } catch (err) { 
      console.error("Network error fetching messages:", err);
      setNotification({ type: 'error', text: `❌ Inbox error: ${err.message}` });
    } finally { 
      setIsLoadingInbox(false); 
    }
  };

  const fetchReceipts = async (msg) => {
    setViewingReceiptsFor(msg.id);
    setLoadingReceipts(true);
    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const res = await fetch(`${API_URL}/api/v1/communications/${msg.id}/readers`, { 
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` }
      });
      
      if (res.ok) {
        const rawData = await res.json();
        let readers = rawData.map(r => ({ ...r, read_at: adjustTimeOffset(r.read_at) }));

        const allSystemUsers = filteredRecipientsList.length > 0 ? filteredRecipientsList : (users || []);
        let targetPool = [];
        const audience = msg.target_audience;
        const region = msg.target_region;

        if (audience === 'ALL_USERS' || audience === 'ALL') targetPool = allSystemUsers;
        else if (audience === 'ADMINS_ONLY') targetPool = allSystemUsers.filter(u => ['ADMIN', 'SUPER_ADMIN'].includes(u.role));
        else if (audience === 'RPC_ONLY') targetPool = allSystemUsers.filter(u => ['RPC', 'ADMIN', 'SUPER_ADMIN'].includes(u.role) || (u.position || '').toUpperCase().includes('RPC'));
        else if (audience === 'SPECIFIC_REGION') {
          targetPool = allSystemUsers.filter(u => {
            const uReg = (u.region || '').toUpperCase();
            const uStn = (u.station || '').toUpperCase();
            return uReg === region || (REGIONAL_HIERARCHY[region] && REGIONAL_HIERARCHY[region].some(s => isStationEquivalent(s, uStn)));
          });
        }
        else if (audience === 'ALL_CHARGE_OFFICES') {
          targetPool = allSystemUsers.filter(u => isChargeOfficeUser(u));
        }
        else if (audience === 'REGION_CHARGE_OFFICES') {
          targetPool = allSystemUsers.filter(u => {
            if (!isChargeOfficeUser(u)) return false;
            const uReg = (u.region || '').toUpperCase();
            const uStn = (u.station || '').toUpperCase();
            return uReg === region || (REGIONAL_HIERARCHY[region] && REGIONAL_HIERARCHY[region].some(s => isStationEquivalent(s, uStn)));
          });
        }
        else if ((audience === 'SPECIFIC_USER' || audience === 'MY_ADMIN_TIERS') && msg.target_fnum) {
            let targetFnumsArray = [];
            if (Array.isArray(msg.target_fnum)) {
                targetFnumsArray = msg.target_fnum;
            } else if (typeof msg.target_fnum === 'string') {
                try {
                    targetFnumsArray = JSON.parse(msg.target_fnum);
                    if (!Array.isArray(targetFnumsArray)) targetFnumsArray = [targetFnumsArray];
                } catch(e) {
                    targetFnumsArray = msg.target_fnum.split(',');
                }
            }
            const cleanTargetFnums = targetFnumsArray.map(f => String(f).replace(/[\[\]"']/g, '').trim().toUpperCase());
            targetPool = allSystemUsers.filter(u => cleanTargetFnums.includes(String(u.fnum).trim().toUpperCase()));
        }

        const validTargetFnums = new Set(targetPool.map(u => u.fnum));
        readers = readers.filter(r => validTargetFnums.has(r.fnum));

        const readerFnums = new Set(readers.map(r => r.fnum));
        const pending = targetPool.filter(u => !readerFnums.has(u.fnum) && u.fnum !== msg.sender_fnum);

        setReceiptsData({ readers, pending });
      }
    } catch(e) { console.error(e); } 
    finally { setLoadingReceipts(false); }
  };

  useEffect(() => {
    if (activeTab === 'inbox' || activeTab === 'outbox') fetchMessages();
  }, [activeTab, dateFilter, customStartDate, customEndDate]);

  const handleOpenMessage = async (msg) => {
    const willExpand = !expandedMsgs[msg.id];
    setExpandedMsgs(prev => ({ ...prev, [msg.id]: willExpand }));

    const isSender = msg.sender_fnum === currentUser?.fnum;

    if (willExpand && !isSender && (isUnreadCheck(msg) || !msg.acknowledged)) {
      try {
        const token = sessionStorage.getItem('kmp_authToken');
        const idsToAcknowledge = [msg.id];
        const collectReplyIds = (repliesList) => {
          if (!repliesList || repliesList.length === 0) return;
          repliesList.forEach(reply => {
            if (!reply.acknowledged && reply.sender_fnum !== currentUser?.fnum) {
              idsToAcknowledge.push(reply.id);
            }
            if (reply.replies && reply.replies.length > 0) {
              collectReplyIds(reply.replies);
            }
          });
        };
        collectReplyIds(msg.replies);

        if (idsToAcknowledge.length > 0) {
          await fetch(`${API_URL}/api/v1/communications/acknowledge-bulk`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
            body: JSON.stringify({ comm_ids: idsToAcknowledge })
          });
        }

        const markAllReadRecursive = (item) => {
          if (idsToAcknowledge.includes(item.id) || item.id === msg.id) {
            return { ...item, acknowledged: true, replies: (item.replies || []).map(markAllReadRecursive) };
          }
          return { ...item, replies: (item.replies || []).map(markAllReadRecursive) };
        };

        setInboxMessages(prev => prev.map(m => m.id === msg.id ? markAllReadRecursive(m) : m));
        setOutboxMessages(prev => prev.map(m => m.id === msg.id ? markAllReadRecursive(m) : m));

        if (typeof onAcknowledgeComm === 'function') {
          idsToAcknowledge.forEach(id => onAcknowledgeComm(id));
        }
      } catch (err) {
        console.error("Automatic thread read-detection error:", err);
      }
    }

    const eventTarget = extractEventAssignmentTarget(msg);
    if (eventTarget && activeTab === 'inbox') {
      try {
        sessionStorage.setItem('kmp_event_highlight_auth_no', eventTarget.highlightAuthNo);
        window.dispatchEvent(
          new CustomEvent('kmp:open-event-assignment', {
            detail: { highlightAuthNo: eventTarget.highlightAuthNo },
          })
        );
      } catch {
        // ignore storage errors
      }
      if (typeof setCurrentPage === 'function') {
        setCurrentPage('events_management');
      }
      return;
    }
  };

  const isUnreadCheck = (msg) => {
    if (!msg.acknowledged && msg.sender_fnum !== currentUser?.fnum) return true;
    if (msg.replies && msg.replies.some(r => !r.acknowledged && r.sender_fnum !== currentUser?.fnum)) return true;
    return false;
  };

const isMessageForCurrentChargeOfficeStation = (msg, user) => {
  if (!msg || !user) return false;
  if (msg.target_fnum && msg.target_fnum === user.fnum) return true;

  const audience = String(msg.target_audience || msg.audience || 'ALL_USERS').trim().toUpperCase();
  const msgStation = msg.target_station || msg.station;
  const region = msg.target_region || msg.region;

  if (audience === 'ALL_USERS' || audience === 'ALL' || audience === 'ALL_CHARGE_OFFICES') {
    return true;
  }
  if (msgStation && matchesStationOrSubPost(msgStation, user.station)) {
    return true;
  }
  if (audience === 'SPECIFIC_REGION' && typeof isStationEquivalent === 'function') {
    return isStationEquivalent(region, user.region);
  }
  return false;
};


  const handleMarkAllAsRead = async () => {
    try {
      const token = sessionStorage.getItem('kmp_authToken');
      setNotification({ type: 'info', text: 'Syncing read receipts with centralized database...' });

      const response = await fetch(`${API_URL}/api/v1/communications/acknowledge-all`, { 
        method: 'POST', 
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` }
      });

      if (!response.ok) throw new Error("Bulk sync rejected by server.");

      const markAllReadRecursive = (item) => ({
        ...item,
        acknowledged: true,
        replies: (item.replies || []).map(markAllReadRecursive)
      });

      setInboxMessages(prev => prev.map(markAllReadRecursive));
      setOutboxMessages(prev => prev.map(markAllReadRecursive));
      
      setNotification({ type: 'success', text: '✅ All command communications securely marked as read.' });

      if (typeof onMarkAllRead === 'function') {
        onMarkAllRead();
      }

      setTimeout(() => setNotification(null), 3000);
    } catch (err) {
      console.error("Bulk acknowledge error:", err);
      setNotification({ type: 'error', text: '❌ Failed to sync read receipts.' });
      setTimeout(() => setNotification(null), 3000);
    }
  };

  const handleManualAcknowledge = async (e, msg) => {
    e.stopPropagation(); 
    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const encodedMsgId = encodeURIComponent(encodeURIComponent(msg.id));
      
      const res = await fetch(`${API_URL}/api/v1/communications/${encodedMsgId}/acknowledge`, { 
        method: 'POST', 
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` }
      });
      
      if (res.ok) {
        setInboxMessages(prev => prev.map(m => m.id === msg.id ? { ...m, acknowledged: true } : m));
        setOutboxMessages(prev => prev.map(m => m.id === msg.id ? { ...m, acknowledged: true } : m));
        
        if (typeof onAcknowledgeComm === 'function') onAcknowledgeComm(msg.id);
        
        setNotification({ type: 'success', text: '✅ Message acknowledged successfully.' });
        setTimeout(() => setNotification(null), 3000);
      } else {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.detail || "Server rejected acknowledgment.");
      }
    } catch (err) {
      setNotification({ type: 'error', text: `❌ ${err.message || 'Failed to acknowledge receipt.'}` });
      setTimeout(() => setNotification(null), 3000);
    }
  };

  const handleToggleCrossRegionAccess = async (targetFnum, currentStatus) => {
    if (!isHighCommand) return alert("Security Restriction: Only High Command / RPC can grant cross-region access.");
    try {
      const token = sessionStorage.getItem('kmp_authToken');
      const res = await fetch(`${API_URL}/api/v1/users/${encodeURIComponent(targetFnum)}/access`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
        body: JSON.stringify({ permissions: { cross_region_communication: !currentStatus } })
      });
      if (res.ok) {
        setNotification({ type: 'success', text: `✅ Cross-region clearance ${!currentStatus ? 'GRANTED' : 'REVOKED'} successfully.` });
        fetchRecipientsList();
        setTimeout(() => setNotification(null), 4000);
      } else {
        throw new Error("Failed to update user access matrix.");
      }
    } catch (err) {
      setNotification({ type: 'error', text: `❌ ${err.message}` });
      setTimeout(() => setNotification(null), 4000);
    }
  };

  const getPriorityStyle = (type) => {
    switch(type) {
      case 'CRITICAL_ALERT': return 'bg-red-100 text-red-800 border-red-300';
      case 'TECHNICAL_GLITCH_ALERT': return 'bg-amber-100 text-amber-900 border-amber-300 font-extrabold animate-pulse';
      case 'COMPLAINT_GRIEVANCE': return 'bg-orange-100 text-orange-800 border-orange-300';
      case 'ASSIGNMENT': return 'bg-yellow-100 text-yellow-800 border-yellow-300';
      case 'DIRECT_MESSAGE': return 'bg-purple-100 text-purple-800 border-purple-300';
      default: return 'bg-blue-100 text-blue-800 border-blue-300';
    }
  };

  const normalizeMessageCategory = (msg) => {
    const rawType = String(msg?.message_type || msg?.category || '').trim().toUpperCase();
    const rawSubj = String(msg?.subject || '').trim().toUpperCase();

    if (
      rawType === 'TECHNICAL_GLITCH_ALERT' ||
      rawType.includes('GLITCH') ||
      rawSubj.includes('TECHNICAL GLITCH') ||
      rawSubj.includes('CRASH DETECTED') ||
      rawSubj.includes('TECHNICAL FAULT')
    ) {
      return 'TECHNICAL_GLITCH_ALERT';
    }
    if (rawType === 'COMPLAINT_GRIEVANCE' || rawType.includes('COMPLAINT')) {
      return 'COMPLAINT_GRIEVANCE';
    }
    if (rawType === 'DIRECT_MESSAGE' || rawType.includes('INQUIRY')) {
      return 'DIRECT_MESSAGE';
    }
    if (rawType === 'ASSIGNMENT' || rawType.includes('APPOINTMENT')) {
      return 'ASSIGNMENT';
    }
    if (rawType === 'CRITICAL_ALERT') {
      return 'CRITICAL_ALERT';
    }
    return 'GENERAL_INFO';
  };

  const CATEGORY_TABS = [
    { key: 'all', label: 'All Types', activeClass: 'bg-slate-900 text-white shadow' },
    { key: 'GENERAL_INFO', label: '💬 Notices', activeClass: 'bg-blue-600 text-white shadow' },
    { key: 'TECHNICAL_GLITCH_ALERT', label: '⚠️ Technical Glitches', activeClass: 'bg-amber-600 text-white shadow' },
    { key: 'COMPLAINT_GRIEVANCE', label: '⚠️ Complaints', activeClass: 'bg-orange-600 text-white shadow' },
    { key: 'DIRECT_MESSAGE', label: '🔍 Inquiries / Direct', activeClass: 'bg-purple-600 text-white shadow' },
    { key: 'ASSIGNMENT', label: '📅 Appointments / Assignments', activeClass: 'bg-emerald-600 text-white shadow' },
    { key: 'CRITICAL_ALERT', label: '🚨 Critical Alerts', activeClass: 'bg-red-600 text-white shadow' },
  ];

  const getUnreadCountForCategory = (catKey) => {
    return inboxMessages.filter((msg) => {
      if (!isUnreadCheck(msg)) return false;
      if (catKey === 'all') return true;
      return normalizeMessageCategory(msg) === catKey;
    }).length;
  };

  return (
    <div className="p-6 w-full max-w-[1920px] mx-auto space-y-6 relative z-10 font-sans">
      
      <style>{`
        .quill-editor-container .ql-editor {
          color: #0f172a !important;
          background-color: #ffffff !important;
        }
        .quill-editor-container .ql-toolbar {
          background-color: #f8fafc !important;
        }
      `}</style>

      {viewingReceiptsFor && (
        <div className="fixed inset-0 z-[200] bg-slate-900/60 backdrop-blur-sm flex justify-center items-center p-4">
            <div className="bg-white rounded-xl shadow-2xl max-w-lg w-full overflow-hidden border border-slate-300">
                <div className="bg-slate-900 text-white p-4 flex justify-between items-center">
                   <h3 className="font-bold flex items-center text-sm"><Eye size={16} className="mr-2 text-blue-400"/> Read Receipts & Group Tracker</h3>
                   <button onClick={() => setViewingReceiptsFor(null)} className="hover:bg-slate-700 p-1 rounded cursor-pointer"><X size={18}/></button>
                </div>
                <div className="p-4 max-h-[65vh] overflow-y-auto custom-scrollbar bg-slate-50 space-y-4">
                   {loadingReceipts ? (
                     <p className="text-xs text-center text-gray-500 font-bold animate-pulse py-4">Fetching ledgers...</p>
                   ) : (
                     <>
                       <div>
                         <h4 className="text-xs font-extrabold text-green-700 uppercase tracking-wider mb-2 flex items-center">
                           <CheckCircle size={14} className="mr-1.5"/> Read & Acknowledged ({receiptsData.readers.length})
                         </h4>
                         {receiptsData.readers.length === 0 ? (
                           <p className="text-xs text-gray-400 italic bg-white p-2.5 rounded border border-slate-200">No officers have acknowledged this message yet.</p>
                         ) : (
                           <div className="space-y-1.5">
                              {receiptsData.readers.map((r, i) => (
                                 <div key={i} className="flex justify-between items-center text-xs p-2.5 bg-white rounded shadow-sm border border-green-100">
                                    <div><span className="font-extrabold text-slate-800 block">{r.name}</span><span className="font-mono text-[9px] text-gray-400">{r.fnum}</span></div>
                                    <span className="text-[11px] text-green-700 font-bold bg-green-50 px-2 py-0.5 rounded border border-green-200">{r.read_at}</span>
                                 </div>
                              ))}
                           </div>
                         )}
                       </div>

                       <div className="pt-2 border-t border-slate-200">
                         <h4 className="text-xs font-extrabold text-amber-700 uppercase tracking-wider mb-2 flex items-center">
                           <Clock size={14} className="mr-1.5"/> Pending Acknowledgment ({receiptsData.pending.length})
                         </h4>
                         {receiptsData.pending.length === 0 ? (
                           <p className="text-xs text-gray-400 italic bg-white p-2.5 rounded border border-slate-200">All targeted users have read this message!</p>
                         ) : (
                           <div className="space-y-1.5 max-h-40 overflow-y-auto custom-scrollbar pr-1">
                              {receiptsData.pending.map((p, i) => (
                                 <div key={i} className="flex justify-between items-center text-xs p-2.5 bg-white rounded shadow-sm border border-amber-100">
                                    <div><span className="font-bold text-slate-700 block">{p.rank} {p.name}</span><span className="font-mono text-[9px] text-gray-400">{p.fnum} • {p.station}</span></div>
                                    <span className="text-[10px] text-amber-700 font-bold bg-amber-50 px-2 py-0.5 rounded border border-amber-200">Unread</span>
                                 </div>
                              ))}
                           </div>
                         )}
                       </div>
                     </>
                   )}
                </div>
            </div>
        </div>
      )}

      <div className="bg-white rounded-xl shadow-lg border border-gray-200 overflow-hidden">
        
        <div className="bg-slate-900 px-6 py-4 flex flex-wrap items-center justify-between gap-3 text-white">
          <div className="flex items-center">
            <RadioReceiver className="w-6 h-6 mr-3 text-green-400 animate-pulse" />
            <div>
              <h2 className="text-xl font-extrabold tracking-wide">Command Comms & Direct Messaging</h2>
              <p className="text-xs text-slate-400 mt-1 uppercase tracking-wider">Secure Directives, Direct Messages & Complaints Channel</p>
            </div>
          </div>

          <div className="flex items-center gap-3 flex-wrap">
            {activeDeskSignature && (
              <span className="bg-emerald-950/80 text-emerald-300 border border-emerald-700 text-[10px] font-black px-2.5 py-1 rounded-full uppercase tracking-wider">
                Active Desk: {activeDeskSignature}
              </span>
            )}

            <button
              type="button"
              onClick={handleReturnDashboard}
              className="flex items-center space-x-2 bg-slate-800 hover:bg-slate-700 text-slate-200 hover:text-white px-4 py-2.5 rounded-lg text-sm font-bold transition-all border border-slate-700 shadow-sm shrink-0 cursor-pointer"
            >
              <ArrowLeft size={16} />
              <span>
                {deskHandoff?.from_charge_office || isCurrentChargeOffice
                  ? 'Charge Office Dashboard'
                  : 'Return to Dashboard'}
              </span>
            </button>
          </div>
        </div>

        <div className="flex border-b border-gray-200 bg-slate-50 overflow-x-auto">
          <button 
            onClick={() => handleTabSwitch('dispatch')} 
            className={`flex-1 py-4 px-4 font-bold flex items-center justify-center transition-all min-w-max cursor-pointer ${activeTab === 'dispatch' ? 'bg-white border-b-2 border-blue-600 text-blue-700 shadow-sm' : 'text-gray-500 hover:bg-gray-100'}`}
          >
            <Edit3 className="w-5 h-5 mr-2" /> {canBroadcast ? 'Dispatch Console' : 'Compose Message / Complaint / Inquiry / Appointment'}
          </button>
          
          <button 
            onClick={() => handleTabSwitch('inbox')} 
            className={`flex-1 py-4 px-4 font-bold flex items-center justify-center transition-all min-w-max cursor-pointer ${activeTab === 'inbox' ? 'bg-white border-b-2 border-blue-600 text-blue-700 shadow-sm' : 'text-gray-500 hover:bg-gray-100'}`}
          >
            <Inbox className="w-5 h-5 mr-2" /> 
            <span>Command Inbox</span>
            {unreadInboxCount > 0 && (
              <span className="ml-2 bg-red-600 text-white text-[11px] font-black px-2 py-0.5 rounded-full shadow-sm animate-pulse">
                {unreadInboxCount} new
              </span>
            )}
          </button>

          <button 
            onClick={() => handleTabSwitch('outbox')} 
            className={`flex-1 py-4 px-4 font-bold flex items-center justify-center transition-all min-w-max cursor-pointer ${activeTab === 'outbox' ? 'bg-white border-b-2 border-blue-600 text-blue-700 shadow-sm' : 'text-gray-500 hover:bg-gray-100'}`}
          >
            <Send className="w-5 h-5 mr-2" /> Outbox (Sent)
          </button>
        </div>

        <div className="p-8">
          
          {activeTab === 'dispatch' && (
            <>
              {notification && (
                <div className={`p-4 rounded-lg mb-6 text-sm font-bold flex items-center shadow-sm ${
                  notification.type === 'error' ? 'bg-red-50 text-red-700 border border-red-200' : 
                  notification.type === 'success' ? 'bg-green-50 text-green-700 border border-green-200' : 
                  'bg-blue-50 text-blue-700 border border-blue-200'
                }`}>
                  {notification.type === 'error' ? <AlertTriangle className="w-5 h-5 mr-2" /> : <CheckCircle className="w-5 h-5 mr-2" />}
                  {notification.text}
                </div>
              )}

              {/* 🟢 TECHNICAL GLITCH ALERT TOGGLE BOX WITH AI INSPECTION */}
              <div className={`p-4 rounded-xl border mb-6 flex items-center justify-between transition-all ${isTechnicalGlitch ? 'bg-amber-50 border-amber-300 ring-2 ring-amber-400/30' : 'bg-slate-50 border-slate-200'}`}>
                <div className="flex items-center space-x-3">
                  <div className={`p-2.5 rounded-lg ${isTechnicalGlitch ? 'bg-amber-600 text-white animate-pulse' : 'bg-slate-200 text-slate-600'}`}>
                    <Wrench size={20} />
                  </div>
                  <div>
                    <h4 className={`text-xs font-black uppercase tracking-wider ${isTechnicalGlitch ? 'text-amber-900' : 'text-slate-800'}`}>
                      Technical Glitch Alert Bypass {isInspectingGlitch && '(AI Inspecting Console & Network...)'}
                    </h4>
                    <p className="text-[11px] text-slate-600 mt-0.5">
                      Toggle this switch to let AI automatically inspect your console/network tabs and route reports directly to Super Admins, Asst. Super Admins, & KMP Commanders.
                    </p>
                  </div>
                </div>
                <label className="relative inline-flex items-center cursor-pointer shrink-0">
                  <input 
                    type="checkbox" 
                    checked={isTechnicalGlitch} 
                    disabled={isInspectingGlitch}
                    onChange={(e) => handleToggleTechnicalGlitch(e.target.checked)} 
                    className="sr-only peer"
                  />
                  <div className="w-11 h-6 bg-slate-300 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-slate-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-amber-600"></div>
                </label>
              </div>

              <form onSubmit={handleDispatch} className="space-y-6">
                {!isTechnicalGlitch && (
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                    <div className="bg-slate-50 p-4 rounded-lg border border-slate-200">
                      <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2 flex items-center"><Users size={14} className="mr-1"/> Target Audience</label>
                      <select name="targetAudience" value={formData.targetAudience} onChange={handleInputChange} className="w-full p-2.5 bg-white border border-slate-300 rounded-md font-bold text-slate-700 outline-none focus:border-blue-500">
                        {canBroadcast && (
                          <>
                            <option value="ALL_USERS">All System Users</option>
                            <option value="ALL_CHARGE_OFFICES">All Charge Offices (KMP-Wide)</option>
                            <option value="REGION_CHARGE_OFFICES">Charge Offices in Specific Region</option>
                            <option value="ADMINS_ONLY">System Admins Only</option>
                            <option value="RPC_ONLY">Regional Commanders (RPCs)</option>
                            <option value="SPECIFIC_REGION">Specific Region</option>
                          </>
                        )}
                        {isCurrentChargeOffice && (
                          <option value="MY_ADMIN_TIERS">My Administration Tiers (Station / Region / HQ)</option>
                        )}
                        <option value="SPECIFIC_USER">Specific Officers / Charge Offices / Admins (Direct)</option>
                      </select>
                    </div>

                    {(formData.targetAudience === 'SPECIFIC_REGION' || formData.targetAudience === 'REGION_CHARGE_OFFICES') && (
                      <div className="bg-slate-50 p-4 rounded-lg border border-slate-200">
                        <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2">Select Region</label>
                        <select name="targetRegion" value={formData.targetRegion} onChange={handleInputChange} className="w-full p-2.5 bg-white border border-slate-300 rounded-md font-bold text-slate-700 outline-none">
                          <option value="KMP NORTH">KMP NORTH</option>
                          <option value="KMP EAST">KMP EAST</option>
                          <option value="KMP SOUTH">KMP SOUTH</option>
                          <option value="KMP HEADQUARTERS">KMP HEADQUARTERS</option>
                          <option value="POLICE HEADQUARTERS">POLICE HEADQUARTERS</option>
                        </select>
                      </div>
                    )}

                    <div className="bg-slate-50 p-4 rounded-lg border border-slate-200">
                      <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2 flex items-center"><Shield size={14} className="mr-1"/> Message Channel</label>
                      <select name="messageType" value={formData.messageType} onChange={handleInputChange} className="w-full p-2.5 bg-white border border-slate-300 rounded-md font-bold text-slate-700 outline-none focus:border-blue-500">
                        {(canBroadcast || isCurrentChargeOffice) && (
                          <>
                            <option value="GENERAL_INFO">Messages / Official Notices (Blue)</option>
                            <option value="CRITICAL_ALERT">Critical Security / Urgent Alert (Red)</option>
                          </>
                        )}
                        {canBroadcast && (
                          <option value="ASSIGNMENT">Appointments / Assignments (Yellow)</option>
                        )}
                        <option value="DIRECT_MESSAGE">Direct Inquiry (Purple)</option>
                        <option value="COMPLAINT_GRIEVANCE">Complaint / Grievance (Orange)</option>
                      </select>
                    </div>
                  </div>
                )}

                {/* 🟢 TECHNICAL GLITCH DIAGNOSTIC MODE */}
                {isTechnicalGlitch && (
                  <div className="bg-amber-50 p-5 rounded-xl border border-amber-300 space-y-4">
                    <h3 className="text-xs font-extrabold text-amber-900 uppercase tracking-wider flex items-center">
                      <Wrench size={16} className="mr-2"/> Technical Glitch Diagnostic Builder {isInspectingGlitch && <Loader2 size={14} className="ml-2 animate-spin text-amber-700"/>}
                    </h3>
                    
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div>
                        <label className="block text-xs font-bold text-amber-900 uppercase mb-1">Glitch Category *</label>
                        <select 
                          value={glitchCategory} 
                          onChange={(e) => setGlitchCategory(e.target.value)}
                          className="w-full p-2.5 bg-white border border-amber-300 rounded-lg text-xs font-bold text-slate-800 outline-none"
                        >
                          <option value="System showing zeros where data should exist">System showing zeros where data should exist</option>
                          <option value="Data synchronization failure">Data synchronization failure</option>
                          <option value="Database timeout / latency error">Database timeout / latency error</option>
                          <option value="UI layout rendering defect">UI layout rendering defect</option>
                          <option value="Authentication / permission mismatch">Authentication / permission mismatch</option>
                        </select>
                      </div>

                      <div>
                        <label className="block text-xs font-bold text-amber-900 uppercase mb-1">Affected Page Name *</label>
                        <input 
                          type="text"
                          value={glitchPage}
                          onChange={(e) => setGlitchPage(e.target.value)}
                          placeholder="e.g., Command Comms, Roster Ledger..."
                          className="w-full p-2.5 bg-white border border-amber-300 rounded-lg text-xs font-bold text-slate-800 outline-none"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="block text-xs font-bold text-amber-900 uppercase mb-1">Specific Element or Coordinate Point *</label>
                      <input 
                        type="text"
                        value={glitchElement}
                        onChange={(e) => setGlitchElement(e.target.value)}
                        placeholder="e.g., Submit button in dispatch form, table pagination header..."
                        className="w-full p-2.5 bg-white border border-amber-300 rounded-lg text-xs font-bold text-slate-800 outline-none"
                      />
                    </div>
                  </div>
                )}

                {formData.targetAudience === 'SPECIFIC_USER' && !isTechnicalGlitch && (
                  <div className="p-4 rounded-lg border bg-blue-50 border-blue-200 space-y-4">
                    {isReplyingTo && replyingToDoc ? (
                      <div className="flex items-center justify-between p-3 bg-white rounded-lg border border-blue-300 text-xs font-bold text-blue-900">
                        <span>🔒 Direct Reply Recipient: {replyingToDoc.sender_name} ({replyingToDoc.sender_fnum})</span>
                        <span className="text-[10px] bg-blue-100 text-blue-800 px-2 py-0.5 rounded uppercase font-mono">Locked Thread</span>
                      </div>
                    ) : (
                      <>
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                          <div>
                            <label className="block text-xs font-bold text-blue-900 uppercase mb-1">Filter by Category</label>
                            <select 
                              value={selectedCategoryFilter} 
                              onChange={(e) => setSelectedCategoryFilter(e.target.value)}
                              className="w-full p-2.5 bg-white border border-blue-300 rounded-lg text-xs font-bold text-slate-800"
                            >
                              <option value="ALL">All Categories</option>
                              <option value="CHARGE_OFFICES">Charge Offices / Station Desks</option>
                              <option value="ADMIN_TIERS">Administration Tiers (Station / Region / HQ)</option>
                              <option value="POLICE_HQ">Police Headquarters</option>
                              <option value="KMP_HQ">KMP Headquarters</option>
                              <option value="FIELD_COMMAND">Field Regions</option>
                            </select>
                          </div>

                          <div>
                            <label className="block text-xs font-bold text-blue-900 uppercase mb-1">Filter by Jurisdiction</label>
                            <select 
                              value={selectedRegionFilter} 
                              onChange={(e) => setSelectedRegionFilter(e.target.value)}
                              className="w-full p-2.5 bg-white border border-blue-300 rounded-lg text-xs font-bold text-slate-800"
                            >
                              <option value="ALL">All Jurisdictions</option>
                              {Array.from(new Set((filteredRecipientsList.length > 0 ? filteredRecipientsList : (users || [])).map(r => r.region))).filter(Boolean).map(reg => (
                                <option key={reg} value={reg}>{reg}</option>
                              ))}
                            </select>
                          </div>

                          <div>
                            <label className="block text-xs font-bold text-blue-900 uppercase mb-1">Search Recipient</label>
                            <div className="relative flex items-center">
                              <Search size={14} className="absolute left-3 text-slate-400" />
                              <input 
                                type="text"
                                value={recipientSearchTerm}
                                onChange={(e) => setRecipientSearchTerm(e.target.value)}
                                placeholder="Name, F/No, Station..."
                                className="w-full pl-9 pr-3 py-2 bg-white border border-blue-300 rounded-lg text-xs font-bold text-slate-800 outline-none"
                              />
                              {recipientSearchTerm && (
                                <button type="button" onClick={() => setRecipientSearchTerm('')} className="absolute right-2 text-slate-400 hover:text-slate-600 text-xs font-bold">×</button>
                              )}
                            </div>
                          </div>
                        </div>

                        <div>
                          <label className="block text-xs font-bold text-slate-800 uppercase tracking-wider mb-2 flex items-center justify-between">
                            <span className="flex items-center"><UserPlus size={14} className="mr-1"/> Select Recipients (Multi-Select)</span>
                            <span className="text-[10px] bg-blue-200 text-blue-900 px-2 py-0.5 rounded font-mono">
                              {formData.targetFnum.length} Selected
                            </span>
                          </label>
                          
                          <div className="max-h-48 overflow-y-auto bg-white border border-blue-300 rounded-md p-2 space-y-1.5 custom-scrollbar">
                            {finalSelectableRecipients.length === 0 ? (
                              <p className="text-xs text-center text-slate-400 py-4 font-bold">No active users match the selected filters or search query.</p>
                            ) : (
                              finalSelectableRecipients.map(u => {
                                const isChecked = formData.targetFnum.includes(u.fnum);
                                const hasCrossRegionPerm = u.permissions?.cross_region_communication === true;

                                return (
                                  <div key={u.fnum} className={`flex items-center justify-between p-2 rounded transition-colors text-xs font-bold ${isChecked ? 'bg-blue-100/70 border border-blue-300 text-blue-900' : 'hover:bg-slate-50 text-slate-700'}`}>
                                    <label className="flex items-center space-x-2 flex-1 cursor-pointer">
                                      <input 
                                        type="checkbox" 
                                        checked={isChecked}
                                        onChange={(e) => {
                                          const currentList = [...formData.targetFnum];
                                          if (e.target.checked) {
                                            currentList.push(u.fnum);
                                          } else {
                                            const index = currentList.indexOf(u.fnum);
                                            if (index > -1) currentList.splice(index, 1);
                                          }
                                          setFormData({ ...formData, targetFnum: currentList });
                                        }}
                                        className="w-4 h-4 text-blue-600 rounded border-gray-300 focus:ring-blue-500 cursor-pointer"
                                      />
                                      <span>{u.fnum}{u.rank ? `, ${u.rank}` : ''}, {u.name} ({u.position || (isChargeOfficeUser(u) ? 'Charge Office Desk' : 'Officer')})</span>
                                    </label>
                                    
                                    <div className="flex items-center space-x-2 shrink-0">
                                      <span className="text-[10px] uppercase font-mono text-slate-500 bg-white px-1.5 py-0.5 rounded border">{u.station} [{u.region}]</span>
                                      
                                      {isHighCommand && (
                                        <button
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            handleToggleCrossRegionAccess(u.fnum, hasCrossRegionPerm);
                                          }}
                                          className={`px-2 py-0.5 text-[10px] font-extrabold rounded border transition-all cursor-pointer ${
                                            hasCrossRegionPerm 
                                              ? 'bg-emerald-600 text-white border-emerald-700' 
                                              : 'bg-slate-200 text-slate-700 border-slate-300 hover:bg-slate-300'
                                          }`}
                                          title="Grant or Revoke Cross-Region Communication Privilege"
                                        >
                                          {hasCrossRegionPerm ? 'Cross-Region: ON' : 'Grant Cross-Region'}
                                        </button>
                                      )}
                                    </div>
                                  </div>
                                );
                              })
                            )}
                          </div>
                        </div>
                      </>
                    )}
                  </div>
                )}

                {!isTechnicalGlitch && (
                  <div>
                    <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">Subject / Title *</label>
                    <input 
                      type="text" 
                      name="subject" 
                      required 
                      value={formData.subject} 
                      onChange={handleInputChange} 
                      disabled={isReplyingTo}
                      className={`w-full p-3 border rounded-lg text-sm font-bold outline-none ${isReplyingTo ? 'bg-slate-100 text-slate-500 border-slate-200 cursor-not-allowed' : 'bg-white border-slate-300 text-slate-800 focus:ring-2 focus:ring-blue-500'}`} 
                      placeholder="e.g., Request for leave / Investigation Update / Equipment missing..." 
                    />
                    {isReplyingTo && <p className="text-[10px] text-amber-600 mt-1 font-bold">Subject is locked to maintain accurate communication threads.</p>}
                  </div>
                )}

                {isReplyingTo && replyingToDoc && (
                  <div className="bg-slate-100 border-l-4 border-indigo-600 p-4 rounded-r-lg space-y-2 mb-4 shadow-sm">
                    <div className="flex justify-between items-center text-xs text-slate-500 font-bold uppercase">
                      <span>Replying to Message From: {replyingToDoc.sender_name}</span>
                      <span className="font-mono">{replyingToDoc.created_at}</span>
                    </div>
                    <div className="text-xs font-bold text-slate-800">{replyingToDoc.subject}</div>
                    <div className="text-xs text-slate-600 bg-white p-3 rounded border border-slate-200 max-h-28 overflow-y-auto" dangerouslySetInnerHTML={{ __html: replyingToDoc.message }} />
                  </div>
                )}

                <div className="pb-12"> 
                  <label className="block text-xs font-bold text-slate-700 uppercase tracking-wider mb-1">
                    {isReplyingTo ? 'Your Response Body *' : (isTechnicalGlitch ? 'Detailed Glitch Description & Notes *' : 'Communication Body *')}
                  </label>
                  <div className="quill-editor-container bg-white rounded-md shadow-sm">
                    <ReactQuill 
                      theme="snow" 
                      value={formData.message} 
                      onChange={(content) => {
                        const capitalized = autoCapitalizeSentences(content);
                        setFormData({ ...formData, message: capitalized });
                      }}
                      style={{ height: '300px', marginBottom: '40px' }}
                      modules={{ toolbar: [['bold', 'italic', 'underline'], [{'list': 'ordered'}, {'list': 'bullet'}], ['clean']] }}
                    />
                  </div>
                </div>

                {!isTechnicalGlitch && (
                  <div className="flex items-center space-x-3 bg-blue-50 p-4 rounded-lg border border-blue-100 mt-8">
                    <input type="checkbox" id="sendEmail" name="sendEmail" checked={formData.sendEmail} onChange={handleInputChange} className="w-5 h-5 text-blue-600 rounded border-gray-300 cursor-pointer" />
                    <label htmlFor="sendEmail" className="text-sm font-bold text-blue-900 cursor-pointer flex items-center">
                      <Mail size={16} className="mr-2"/> Push notification copy to recipient's Email via SMTP
                    </label>
                  </div>
                )}

                <button 
                  type="submit" 
                  disabled={isSubmitting || isInspectingGlitch}
                  className={`w-full font-extrabold py-4 px-6 rounded-xl shadow-md transition-all flex items-center justify-center disabled:opacity-50 disabled:cursor-not-allowed text-lg cursor-pointer ${isTechnicalGlitch ? 'bg-amber-600 hover:bg-amber-700 text-white' : 'bg-slate-900 hover:bg-black text-white'}`}
                >
                  {isInspectingGlitch ? <><Loader2 size={20} className="mr-2 animate-spin"/> AI Inspecting Console & Network...</> : isSubmitting ? 'Transmitting...' : <><Send size={20} className="mr-2"/> {isTechnicalGlitch ? 'Submit Technical Glitch Report' : 'Send Secure Message'}</>}
                </button>
              </form>
            </>
          )}

          {(activeTab === 'inbox' || activeTab === 'outbox') && (
            <div className="space-y-6">
              
              {notification && (
                <div className={`p-4 rounded-lg text-sm font-bold flex items-center shadow-sm ${
                  notification.type === 'error' ? 'bg-red-50 text-red-700 border border-red-200' : 
                  notification.type === 'success' ? 'bg-green-50 text-green-700 border border-green-200' : 
                  'bg-blue-50 text-blue-700 border border-blue-200'
                }`}>
                  {notification.type === 'error' ? <AlertTriangle className="w-5 h-5 mr-2" /> : <CheckCircle className="w-5 h-5 mr-2" />}
                  {notification.text}
                </div>
              )}

              <div className="bg-slate-50 p-4 rounded-lg border border-slate-200 space-y-4">
                <div className="flex flex-col md:flex-row gap-4 items-end justify-between">
                  <div className="flex-1 w-full">
                    <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2 flex items-center"><Filter size={14} className="mr-1"/> Time Filter</label>
                    <select 
                      value={dateFilter} 
                      onChange={(e) => setDateFilter(e.target.value)} 
                      className="w-full p-2.5 bg-white text-slate-700 border border-slate-300 rounded-md font-bold outline-none focus:border-blue-500 cursor-pointer"
                    >
                      <option value="all">All Available Messages</option>
                      <option value="today">Current (Today)</option>
                      <option value="last_7">Recent (Last 7 Days)</option>
                      <option value="last_30">Last 30 Days</option>
                      <option value="custom">Custom Date Range</option>
                    </select>
                  </div>

                  {activeTab === 'inbox' && (
                    <div className="shrink-0">
                      <button 
                        onClick={handleMarkAllAsRead}
                        className="bg-blue-600 hover:bg-blue-700 text-white font-bold py-2.5 px-4 rounded-lg text-xs shadow-sm transition-colors cursor-pointer flex items-center"
                      >
                        <CheckCircle size={14} className="mr-1.5" /> Mark All as Read
                      </button>
                    </div>
                  )}

                  {dateFilter === 'custom' && (
                    <>
                      <div className="flex-1 w-full">
                        <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2">Start Date</label>
                        <input type="date" value={customStartDate} onChange={(e) => setCustomStartDate(e.target.value)} className="w-full p-2.5 bg-white border border-slate-300 rounded-md font-bold text-slate-700 outline-none" />
                      </div>
                      <div className="flex-1 w-full">
                        <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2">End Date</label>
                        <input type="date" value={customEndDate} onChange={(e) => setCustomEndDate(e.target.value)} className="w-full p-2.5 bg-white border border-slate-300 rounded-md font-bold text-slate-700 outline-none" />
                      </div>
                    </>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-200">
                  <span className="text-xs font-bold text-slate-500 uppercase mr-2">Category Filter:</span>

                  {CATEGORY_TABS.map((tab) => {
                    const isActive = activeFilter === tab.key;
                    const unreadCount = activeTab === 'inbox' ? getUnreadCountForCategory(tab.key) : 0;
                    const hasUnreadHighlight = !isActive && unreadCount > 0;

                    return (
                      <button
                        key={tab.key}
                        onClick={() => setActiveFilter(tab.key)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer flex items-center gap-1.5 ${
                          isActive
                            ? tab.activeClass
                            : hasUnreadHighlight
                              ? 'bg-red-50 text-red-800 border-2 border-red-400 shadow-sm hover:bg-red-100'
                              : 'bg-white text-slate-600 border border-slate-300 hover:bg-slate-100'
                        }`}
                      >
                        <span>{tab.label}</span>
                        {unreadCount > 0 && (
                          <span
                            className={`px-1.5 py-0.5 rounded-full text-[10px] font-black leading-none ${
                              isActive
                                ? 'bg-white text-slate-900'
                                : 'bg-red-600 text-white animate-pulse'
                            }`}
                          >
                            {unreadCount}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>

              {isLoadingInbox ? (
                <div className="flex justify-center items-center py-20 text-slate-400 font-bold animate-pulse">
                  <Inbox className="w-6 h-6 mr-2" /> Syncing network...
                </div>
              ) : (activeTab === 'inbox' ? inboxMessages : outboxMessages)
                  .filter(msg => activeFilter === 'all' || normalizeMessageCategory(msg) === activeFilter).length === 0 ? (
                <div className="bg-slate-50 border border-dashed border-slate-300 rounded-xl p-12 text-center">
                  <CheckCircle className="w-12 h-12 text-slate-300 mx-auto mb-3" />
                  <h3 className="text-lg font-bold text-slate-600">Box Clear</h3>
                  <p className="text-sm text-slate-500 mt-1">No communications found matching the selected category and time period.</p>
                </div>
              ) : (
                <div className="space-y-2">
                  {(activeTab === 'inbox' ? inboxMessages : outboxMessages)
                    .filter(msg => activeFilter === 'all' || normalizeMessageCategory(msg) === activeFilter)
                    .map((msg) => {
                      const isExpanded = expandedMsgs[msg.id];
                      const isSender = msg.sender_fnum === currentUser?.fnum;
                      const isUnread = isUnreadCheck(msg);
                      const eventTarget = extractEventAssignmentTarget(msg);

                      return (
                        <div key={msg.id} className={`border rounded-xl transition-all overflow-hidden ${
                          isUnread 
                            ? 'bg-white border-blue-400 shadow-sm ring-1 ring-blue-400' 
                            : 'bg-slate-50/60 border-slate-300 opacity-85 shadow-none'
                        }`}>
                          
                          {/* Single compact horizontal row */}
                          <div 
                            className={`px-4 py-2.5 flex flex-wrap lg:flex-nowrap items-center justify-between gap-3 cursor-pointer hover:bg-slate-50/80 transition-colors ${
                              isExpanded ? 'bg-slate-50 border-b border-slate-200' : ''
                            }`}
                            onClick={() => handleOpenMessage(msg)}
                          >
                            {/* Left: Unread dot + Badges + Subject */}
                            <div className="flex items-center flex-wrap lg:flex-nowrap gap-2 min-w-0 flex-1">
                              {isUnread && (
                                <span className="w-2.5 h-2.5 bg-blue-600 rounded-full animate-pulse shadow-[0_0_5px_#2563eb] shrink-0"></span>
                              )}
                              <span className={`px-2.5 py-0.5 rounded-full text-[10px] uppercase font-extrabold border shrink-0 ${getPriorityStyle(msg.message_type)}`}>
                                {String(msg.message_type || msg.category || 'GENERAL_INFO').replace(/_/g, ' ')}
                              </span>
                              <span className="text-[10px] font-bold text-slate-500 bg-slate-200 px-2 py-0.5 rounded border border-slate-300 shrink-0">
                                TO: {String(msg.target_audience || 'ALL_USERS').replace(/_/g, ' ')}{' '}
                                {msg.target_audience === 'SPECIFIC_REGION' && msg.target_region ? `(${msg.target_region})` : ''}
                                {(msg.target_station || msg.station) ? ` • ${msg.target_station || msg.station}` : ''}
                              </span>
                              <h3 className={`text-sm font-extrabold truncate min-w-0 ${isUnread ? 'text-blue-900' : 'text-slate-800'}`}>
                                {msg.subject}
                              </h3>
                            </div>

                            {/* Right: Action prompt + Timestamp */}
                            <div className="flex items-center gap-4 shrink-0">
                              {!isExpanded && (
                                <span className="text-[11px] text-blue-600 font-bold flex items-center whitespace-nowrap">
                                  <Eye size={13} className="mr-1"/>
                                  {eventTarget && activeTab === 'inbox'
                                    ? `Open Event ${eventTarget.highlightAuthNo} →`
                                    : 'Click to read'}
                                </span>
                              )}
                              <div className="flex items-center text-xs font-bold text-slate-400 whitespace-nowrap">
                                <Clock size={13} className="mr-1"/> {msg.created_at}
                              </div>
                            </div>
                          </div>

                       {/* Expanded body only mounts when clicked */}
                       {isExpanded && (
                         <div className="px-5 pb-5">
                           <div className="prose prose-sm max-w-none text-slate-700 mt-4 pt-4 border-t border-slate-100 animate-in fade-in space-y-4">

                                <div className="p-4 bg-slate-50 rounded-xl border border-slate-200 leading-relaxed" dangerouslySetInnerHTML={{ __html: msg.message }} onClick={(e) => e.stopPropagation()} />
                                
                                {msg.replies && msg.replies.length > 0 && (
                                  <div className="mt-8 pt-6 border-t-2 border-indigo-100 space-y-4">
                                    <h4 className="text-xs font-extrabold text-indigo-900 uppercase tracking-wider flex items-center bg-indigo-50 p-2.5 rounded-lg border border-indigo-200 w-max shadow-sm">
                                      <span className="w-2.5 h-2.5 bg-indigo-600 rounded-full mr-2 shadow-sm animate-pulse"></span>
                                      Threaded Responses ({msg.replies.length})
                                    </h4>
                                    
                                    <div className="space-y-4">
                                      {msg.replies.map((reply, rIdx) => (
                                        <div key={rIdx} className="bg-indigo-50/40 p-5 rounded-xl border-2 border-indigo-200/80 shadow-sm relative overflow-hidden">
                                          <div className="absolute left-0 top-0 bottom-0 w-1.5 bg-indigo-600"></div>

                                          <div className="flex justify-between items-center border-b border-indigo-100 pb-2 mb-3 pl-2">
                                            <span className="font-extrabold text-indigo-950 uppercase text-xs tracking-tight flex items-center">
                                              <CornerDownRight size={14} className="mr-1.5 text-indigo-600" />
                                              Response From: {reply.sender_name} <span className="font-mono text-indigo-700 font-semibold ml-1.5">({reply.sender_fnum})</span>
                                            </span>
                                            <span className="text-[10px] text-slate-600 font-mono font-bold bg-white px-2.5 py-1 rounded border border-indigo-100 shadow-sm">
                                              {reply.created_at}
                                            </span>
                                          </div>
                                          
                                          <div className="text-slate-800 text-xs leading-relaxed bg-white p-4 rounded-lg border border-indigo-100 shadow-inner" dangerouslySetInnerHTML={{ __html: reply.message }} onClick={(e) => e.stopPropagation()} />
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                )}
                              </div>
                            </div>
                          )}

                          {isExpanded && (
                            <div className="bg-slate-50 px-5 py-3 border-t border-slate-100 flex flex-wrap gap-3 items-center justify-between text-xs text-slate-500 animate-in fade-in">

                              <div className="flex flex-col">
                                <div className="mb-1">
                                  <span className="font-bold mr-2">Dispatched By:</span> 
                                  {msg.sender_name}
                                </div>
                                {msg.msg_ref && msg.msg_ref !== 'UPF/UNKNOWN/000' && (
                                  <div className="font-mono text-[10px] text-slate-500 font-bold uppercase tracking-wider flex items-center">
                                    REF: <span className="text-blue-700 bg-blue-50/50 px-2 py-0.5 ml-1 border border-blue-100 rounded">{msg.msg_ref}</span>
                                  </div>
                                )}
                              </div>
                              
                              <div className="flex items-center space-x-2">
                                {!isSender && (
                                  <button 
                                    onClick={(e) => { e.stopPropagation(); handleReplyToMessage(msg); }} 
                                    className="bg-indigo-600 hover:bg-indigo-700 text-white font-bold py-1.5 px-4 rounded transition-colors flex items-center shadow-sm cursor-pointer"
                                  >
                                    <Reply size={14} className="mr-1.5" /> Reply / Respond
                                  </button>
                                )}

                                {!msg.acknowledged && !isSender && (
                                  <button 
                                    onClick={(e) => handleManualAcknowledge(e, msg)} 
                                    className="bg-green-600 hover:bg-green-700 text-white font-bold py-1.5 px-4 rounded transition-colors flex items-center shadow-sm cursor-pointer"
                                  >
                                    <CheckCircle size={14} className="mr-1.5" /> Acknowledge Receipt
                                  </button>
                                )}
                                <button 
                                  onClick={(e) => { e.stopPropagation(); fetchReceipts(msg); }} 
                                  className="bg-blue-100 hover:bg-blue-200 text-blue-700 font-bold py-1.5 px-3 rounded transition-colors flex items-center border border-blue-200 shrink-0 cursor-pointer"
                                >
                                  <Eye size={14} className="mr-1" /> View Read Receipts
                                </button>
                              </div>
                            </div>
                          )}

                        </div>
                      );
                    })}
                </div>
              )}
            </div>
          )}

        </div>
      </div>
    </div>
  );
};

export default Admin_Communication;
