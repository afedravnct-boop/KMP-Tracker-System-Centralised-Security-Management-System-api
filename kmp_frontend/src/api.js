// src/api.js
const BASE_URL = import.meta.env.VITE_API_URL || 'https://kmp-ops-data.onrender.com';

let inMemoryToken = typeof window !== 'undefined' ? sessionStorage.getItem('kmp_authToken') : null;
let inMemoryUserFNum = typeof window !== 'undefined' ? sessionStorage.getItem('kmp_currentUser_fnum') : null;

// Global Session AbortController to cancel all pending fetches on logout
let activeSessionController = new AbortController();

// Global Telemetry Buffer Store for Live Error Interception
window.__kmp_global_telemetry = window.__kmp_global_telemetry || { console: [], network: [] };

const crashReportGuard = { lastSent: 0, count: 0, inFlight: false };

function shouldSendCrashReport(statusCode) {
  if (statusCode < 500 || statusCode === 502 || statusCode === 503) return false;
  const now = Date.now();
  if (crashReportGuard.inFlight) return false;
  if (crashReportGuard.count >= 5) return false;
  if (now - crashReportGuard.lastSent < 60000) return false;
  return true;
}

// Concurrent request management & atomic revocation guard
let isRefreshing = false;
let failedQueue = [];

const processQueue = (error, token = null) => {
  failedQueue.forEach(prom => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve(token);
    }
  });
  failedQueue = [];
};

export const abortAllActiveRequests = () => {
  try {
    activeSessionController.abort();
  } catch (e) {}
  activeSessionController = new AbortController();
  isRefreshing = false;
  processQueue(new Error('Session terminated'));
};

export const setAuthSession = (token, fnum) => {
  inMemoryToken = token;
  inMemoryUserFNum = fnum;
  if (token) {
    sessionStorage.setItem('kmp_authToken', token);
  } else {
    sessionStorage.removeItem('kmp_authToken');
  }
  if (fnum) {
    sessionStorage.setItem('kmp_currentUser_fnum', fnum);
  } else {
    sessionStorage.removeItem('kmp_currentUser_fnum');
  }
};

export const clearAuthSession = () => {
  abortAllActiveRequests();
  inMemoryToken = null;
  inMemoryUserFNum = null;
  sessionStorage.removeItem('kmp_authToken');
  sessionStorage.removeItem('kmp_currentUser_fnum');
  sessionStorage.removeItem('kmp_currentUser');
  sessionStorage.removeItem('kmp_currentPage');
  localStorage.removeItem('kmp_authToken');
  localStorage.removeItem('kmp_currentUser');
};

export const getAuthToken = () => inMemoryToken || sessionStorage.getItem('kmp_authToken');
export const getAuthUserFNum = () => inMemoryUserFNum || sessionStorage.getItem('kmp_currentUser_fnum');
export const hasValidSession = () => Boolean(getAuthToken());

export async function authFetch(endpoint, options = {}, retries = 1) {
  const url = (endpoint.startsWith('http://') || endpoint.startsWith('https://'))
    ? endpoint
    : `${BASE_URL}${endpoint.startsWith('/') ? '' : '/'}${endpoint}`;

  const isLogoutReq = url.includes('/log-logout');
  const isTimeoutReq = url.includes('/log-timeout');
  const isHeartbeatReq = url.includes('/heartbeat');
  const isTelemetryReq =
    url.includes('/system/log-session') ||
    url.includes('/activity-logs') ||
    url.includes('/report-crash') ||
    isTimeoutReq ||
    isLogoutReq ||
    isHeartbeatReq;

  const currentFNum = getAuthUserFNum();
  const currentToken = getAuthToken();

  if (!currentToken && !url.includes('/login') && !url.includes('/signup') && !url.includes('/auth/')) {
    return new Response(JSON.stringify({ detail: "No session token" }), { status: 401 });
  }

  const headers = { ...options.headers };
  if (currentFNum) {
    headers['X-User-FNum'] = currentFNum;
  }

  if (url.includes('/api/auth/login') && typeof options.body === 'string') {
    try {
      const parsedBody = JSON.parse(options.body);
      const formData = new URLSearchParams();
      formData.append("username", parsedBody.username || parsedBody.email || parsedBody.fnum || "");
      formData.append("password", parsedBody.password || "");
      options.body = formData;
    } catch (e) {}
  }

  if (options.body) {
    if (options.body instanceof URLSearchParams) {
      headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=utf-8';
    } else if (!(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json; charset=utf-8';
    }
  }

  if (currentToken) {
    headers['Authorization'] = `Bearer ${currentToken}`;
  }

  if (isLogoutReq) {
    abortAllActiveRequests();
  }

  let response;
  try {
    response = await fetch(url, {
      ...options,
      headers,
      credentials: 'include',
      ...(isLogoutReq ? { keepalive: true } : { signal: options.signal || activeSessionController.signal })
    });

    if (response && !response.ok) {
      const errorMsg = `[HTTP_${response.status}] Failed request to ${url}`;
      window.__kmp_global_telemetry.network.push(errorMsg);
      if (window.__kmp_global_telemetry.network.length > 30) {
        window.__kmp_global_telemetry.network.shift();
      }

      if (
        !isTelemetryReq &&
        response.status !== 401 &&
        shouldSendCrashReport(response.status)
      ) {
        crashReportGuard.inFlight = true;
        crashReportGuard.lastSent = Date.now();
        crashReportGuard.count += 1;

        fetch(`${BASE_URL}/api/v1/ai/report-crash`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            ...(currentToken ? { 'Authorization': `Bearer ${currentToken}` } : {})
          },
          body: JSON.stringify({
            glitch_category: `HTTP_${response.status}_ERROR`,
            page_name: window.location.pathname,
            element_point: `API Endpoint: ${url}`,
            description: `Automatic background telemetry capture for HTTP ${response.status}`,
            console_logs: [errorMsg],
            network_errors: [errorMsg]
          })
        })
          .catch(() => {})
          .finally(() => {
            crashReportGuard.inFlight = false;
          });
      }
    }
  } catch (networkError) {
    if (networkError.name === 'AbortError') {
      return new Response(JSON.stringify({ detail: "Request aborted by user navigation" }), { status: 499 });
    }

    const dropMsg = `[NET_DROP] ${url} - ${networkError.message}`;
    window.__kmp_global_telemetry.network.push(dropMsg);

    console.warn("Network congestion or temporary blip intercepted. Holding execution:", networkError);
    if (retries > 0 && !isLogoutReq && !isHeartbeatReq && !isTelemetryReq) {
      await new Promise(resolve => setTimeout(resolve, 1500));
      return authFetch(endpoint, options, retries - 1);
    }
    return new Response(JSON.stringify({ detail: "Network connectivity interrupted" }), { status: 503 });
  }

  if (response && typeof response.clone === 'function') {
    const originalClone = response.clone.bind(response);
    response.clone = () => {
      try {
        if (response.bodyUsed) {
          return new Response(null, { status: response.status, statusText: response.statusText, headers: response.headers });
        }
        return originalClone();
      } catch (e) {
        return new Response(null, { status: response.status, statusText: response.statusText, headers: response.headers });
      }
    };

    const originalJson = response.json.bind(response);
    response.json = async () => {
      try {
        if (response.bodyUsed) {
          return {};
        }
        return await originalJson();
      } catch (e) {
        return {};
      }
    };
  }

  if (
    response.status === 401 &&
    !url.includes('/api/auth/login') &&
    !url.includes('/charge-office/login') &&
    !isHeartbeatReq &&
    !isLogoutReq &&
    !isTimeoutReq
  ) {
    if (isRefreshing) {
      return new Promise((resolve, reject) => {
        failedQueue.push({ resolve, reject });
      }).then(token => {
        headers['Authorization'] = `Bearer ${token}`;
        return fetch(url, { ...options, headers, credentials: 'include', signal: options.signal || activeSessionController.signal });
      }).catch(() => {
        return response;
      });
    }

    if (retries > 0 && currentToken) {
      isRefreshing = true;
      try {
        const hbCheck = await fetch(`${BASE_URL}/api/v1/users/heartbeat`, {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${currentToken}`,
            'Content-Type': 'application/json; charset=utf-8'
          },
          body: JSON.stringify({
            fnum: currentFNum,
            user_active: true
          }),
          credentials: 'include',
          signal: activeSessionController.signal
        });

        if (hbCheck.status === 401) {
          isRefreshing = false;
          processQueue(new Error("Session expired"));
          console.warn("Session expired. Routing to secure login.");
          clearAuthSession();
          window.dispatchEvent(new CustomEvent('industrial-auth-expired', { detail: { endpoint: url, reason: 'EXPIRED' } }));
          return response;
        }

        if (hbCheck.status === 403) {
          const hbErr = await hbCheck.json().catch(() => ({}));
          const hbDetail = String(hbErr?.detail || "").toUpperCase();
          isRefreshing = false;
          if (hbDetail.includes("REVOKED") || hbDetail.includes("BLOCKED")) {
            processQueue(new Error("Revoked"));
            console.warn("Hard Revocation Detected: User access has been terminated by command.");
            clearAuthSession();
            window.dispatchEvent(new CustomEvent('industrial-auth-expired', { detail: { endpoint: url, reason: 'REVOKED' } }));
          } else {
            processQueue(new Error("Access restricted"));
          }
          return response;
        }

        if (hbCheck.ok) {
          const hbData = await hbCheck.json().catch(() => ({}));
          const activeToken = hbData.new_token || hbData.access_token || currentToken;
          if (hbData.new_token || hbData.access_token) {
            setAuthSession(activeToken, currentFNum);
          }
          isRefreshing = false;
          processQueue(null, activeToken);
          headers['Authorization'] = `Bearer ${activeToken}`;
          return fetch(url, { ...options, headers, credentials: 'include', signal: options.signal || activeSessionController.signal });
        }

        // Non-401 server hiccup (e.g. 502/503/504) — do NOT wipe the session
        isRefreshing = false;
        processQueue(new Error("Heartbeat unavailable"));
        return response;
      } catch (e) {
        // Network drop / tab sleep — do NOT wipe the session
        isRefreshing = false;
        processQueue(e);
        return new Response(JSON.stringify({ detail: "Network interrupted" }), { status: 503 });
      }
    }

    return response;
  }

  if (response.status === 403) {
    try {
      const errData = await response.clone().json();
      const detailStr = (errData.detail || "").toUpperCase();

      if (detailStr.includes("LOCKDOWN")) {
        console.error("LOCKDOWN TRIGGERED. Initiating grace period for active sessions...");

        const officerFNum = getAuthUserFNum() || "CLASSIFIED";
        clearAuthSession();

        const overlay = document.createElement('div');
        overlay.style.cssText = `
          position: fixed; inset: 0; background: rgba(2, 6, 23, 0.95); z-index: 9999999;
          display: flex; align-items: center; justify-content: center; padding: 20px;
          font-family: ui-sans-serif, system-ui, sans-serif; animation: fadeIn 0.2s ease-out;
        `;

        let secondsLeft = 60;

        overlay.innerHTML = `
          <div style="background: #0f172a; border: 2px solid #ef4444; border-radius: 16px; max-width: 550px; width: 100%; padding: 28px; color: #f8fafc; box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.7);">
            <div style="display: flex; align-items: center; gap: 12px; border-bottom: 1px solid #1e293b; padding-bottom: 14px; margin-bottom: 16px;">
              <span style="font-size: 24px;">🚨</span>
              <div>
                <h3 style="font-size: 14px; font-weight: 900; text-transform: uppercase; color: #ef4444; letter-spacing: 0.05em;">UGANDA POLICE FORCE - EMERGENCY DIRECTIVE</h3>
                <p style="font-size: 11px; color: #94a3b8; font-weight: bold;">OFFICER REF: ${officerFNum}</p>
              </div>
            </div>

            <div style="font-size: 12px; line-height: 1.6; color: #cbd5e1; margin-bottom: 20px;">
              <p style="font-weight: bold; color: #f1f5f9; margin-bottom: 8px;">${errData.detail}</p>
              <p>Command has initiated a maintenance or regional security lockdown. <strong>You have been granted a 60-second grace period</strong> to conclude your current typing, save active records, and exit safely.</p>
            </div>

            <div style="background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 12px; text-align: center; margin-bottom: 20px;">
              <span style="font-size: 11px; text-transform: uppercase; font-weight: bold; color: #94a3b8; display: block;">Session Forced Termination In:</span>
              <span id="lockdown-timer" style="font-size: 28px; font-weight: 900; font-family: monospace; color: #f87171;">00:60</span>
            </div>

            <div style="display: flex; justify-content: flex-end;">
              <button id="immediate-logout-btn" style="background: #dc2626; color: white; border: none; padding: 10px 20px; border-radius: 8px; font-size: 11px; font-weight: bold; cursor: pointer; text-transform: uppercase;">
                Conclude & Exit Now
              </button>
            </div>
          </div>
        `;

        document.body.appendChild(overlay);

        const timerDisplay = overlay.querySelector('#lockdown-timer');
        const exitBtn = overlay.querySelector('#immediate-logout-btn');

        const executeShutdown = () => {
          document.body.removeChild(overlay);
          window.location.replace('/');
        };

        exitBtn.onclick = executeShutdown;

        const interval = setInterval(() => {
          secondsLeft--;
          if (secondsLeft <= 0) {
            clearInterval(interval);
            executeShutdown();
          } else {
            const formatted = secondsLeft < 10 ? `00:0${secondsLeft}` : `00:${secondsLeft}`;
            timerDisplay.textContent = formatted;
          }
        }, 1000);

        return new Promise(() => {});
      }
    } catch (e) {
      // Fallback if parsing fails
    }
  }

  return response;
}
