// src/utils/printAppReceipt.js
export const printAppReceipt = (appRecord, fallbackStation = '', fallbackRegion = '') => {
  if (!appRecord) return;

  const esc = (val) =>
    String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');

  const station = esc((appRecord.station || fallbackStation || 'POLICE STATION').toUpperCase());
  const region = esc((appRecord.region || fallbackRegion || 'KMP').toUpperCase());
  const sn = esc(appRecord.sn || appRecord.id || 'PENDING');
  const sdRef = esc((appRecord.sd_ref || 'N/A').toUpperCase());
  const createdAt = esc(appRecord.created_at || new Date().toLocaleString('en-GB'));
  const suspectName = esc((appRecord.suspect_name || 'UNKNOWN').toUpperCase());
  const sexAge = [appRecord.sex, appRecord.age ? `${appRecord.age} YRS` : '']
    .filter(Boolean)
    .join(' / ')
    .toUpperCase();
  const nationality = esc((appRecord.nationality || 'N/A').toUpperCase());
  const residence = esc((appRecord.residence || 'N/A').toUpperCase());
  const tags = Array.isArray(appRecord.property_tags)
    ? appRecord.property_tags.map((t) => esc(String(t).toUpperCase())).join(', ')
    : '';
  const details = esc(appRecord.property_details || 'NIL').replace(/\n/g, '<br/>');
  const status = esc((appRecord.release_status || 'IN CUSTODY').toUpperCase());
  const enteredBy = esc((appRecord.entered_by || appRecord.officer_sign || 'DESK OFFICER').toUpperCase());
  const suspectSign = esc(appRecord.suspect_sign || '');
  const releaseSign = esc(appRecord.release_sign || '');

  const receiptHtml = `<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <title>APP Receipt - ${sdRef}</title>
  <style>
    @page {
      size: 80mm auto;
      margin: 2mm;
    }
    * {
      box-sizing: border-box;
    }
    body {
      width: 76mm;
      margin: 0 auto;
      padding: 4px 2px;
      font-family: "Courier New", Courier, monospace;
      font-size: 11px;
      line-height: 1.3;
      color: #000;
      background: #fff;
    }
    .center { text-align: center; }
    .bold { font-weight: bold; }
    .title { font-size: 13px; font-weight: bold; letter-spacing: 0.5px; }
    .subtitle { font-size: 10px; }
    .divider {
      border-top: 1px dashed #000;
      margin: 6px 0;
    }
    .row {
      display: flex;
      justify-content: space-between;
      gap: 6px;
      margin: 2px 0;
    }
    .label { font-weight: bold; }
    .box {
      border: 1px solid #000;
      padding: 4px;
      margin: 4px 0;
      word-wrap: break-word;
    }
    .sig-block {
      margin-top: 10px;
    }
    .sig-line {
      border-bottom: 1px dotted #000;
      height: 18px;
      margin-top: 2px;
      font-size: 10px;
      display: flex;
      align-items: flex-end;
    }
    .footer {
      margin-top: 8px;
      font-size: 9px;
      text-align: center;
    }
  </style>
</head>
<body>
  <div class="center">
    <div class="title">UGANDA POLICE FORCE</div>
    <div class="bold">${station}</div>
    <div class="subtitle">${region}</div>
    <div class="divider"></div>
    <div class="bold">PRISONER'S PROPERTY RECEIPT (APP)</div>
  </div>

  <div class="divider"></div>

  <div class="row"><span class="label">APP SN:</span><span>#${sn}</span></div>
  <div class="row"><span class="label">SD REF:</span><span>${sdRef}</span></div>
  <div class="row"><span class="label">DATE:</span><span>${createdAt}</span></div>
  <div class="row"><span class="label">STATUS:</span><span class="bold">${status}</span></div>

  <div class="divider"></div>

  <div><span class="label">PRISONER:</span> ${suspectName}</div>
  ${sexAge ? `<div><span class="label">SEX/AGE:</span> ${esc(sexAge)}</div>` : ''}
  <div><span class="label">NATIONALITY:</span> ${nationality}</div>
  <div><span class="label">RESIDENCE:</span> ${residence}</div>

  <div class="divider"></div>

  <div class="label">PROPERTY RECEIVED:</div>
  ${tags ? `<div style="font-size:10px;margin:2px 0;">[${tags}]</div>` : ''}
  <div class="box">${details}</div>

  <div class="sig-block">
    <div class="label">PRISONER SIGN / THUMBPRINT:</div>
    <div class="sig-line">${suspectSign}</div>
  </div>

  <div class="sig-block">
    <div class="label">RECEIVING OFFICER:</div>
    <div style="font-size:10px;">${enteredBy}</div>
    <div class="sig-line"></div>
  </div>

  <div class="sig-block">
    <div class="label">RELEASE SIGN (ON RETURN):</div>
    <div class="sig-line">${releaseSign}</div>
  </div>

  <div class="divider"></div>
  <div class="footer">
    KMP-CSDMS • PRISONER'S PROPERTY RECEIPT<br/>
    Retain this slip for property collection.
  </div>

  <script>
    window.onload = function () {
      window.focus();
      window.print();
      window.onafterprint = function () { window.close(); };
    };
  </script>
</body>
</html>`;

  const printWin = window.open('', '_blank', 'width=360,height=640');
  if (!printWin) {
    alert('Popup blocked. Please allow popups for this site to print the APP receipt.');
    return;
  }
  printWin.document.open();
  printWin.document.write(receiptHtml);
  printWin.document.close();
};
