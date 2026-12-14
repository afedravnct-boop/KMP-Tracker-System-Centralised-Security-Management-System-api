import React from 'react';
import { Box, X, Save, Printer } from 'lucide-react';
import { printAppReceipt } from '../../utils/printAppReceipt';

const stripHtml = (str) => {
  if (str === null || str === undefined) return '';
  return String(str).replace(/<[^>]*>?/gm, '');
};

export const APP_PROPERTY_TAGS = [
  'CASH',
  'SMARTPHONE',
  'BUTTON PHONE',
  'SHOES',
  'WATCH',
  'BELT',
  'WALLET',
  'NATIONAL ID',
  'KEYS',
  'JEWELRY / RING',
  'BAG / BACKPACK',
];

const PrisonerPropertyAppModal = ({
  isOpen,
  onClose,
  appDraft,
  setAppDraft,
  appCustomTag,
  setAppCustomTag,
  onToggleTag,
  onAddCustomTag,
  onSave,
  isSaving = false,
  defaultOfficerSig = '',
  station = '',
  region = '',
}) => {
  if (!isOpen || !appDraft) return null;

  const selectedTags = Array.isArray(appDraft.property_tags) ? appDraft.property_tags : [];
  const customTags = selectedTags.filter((t) => !APP_PROPERTY_TAGS.includes(t));

  return (
    <div className="fixed inset-0 bg-slate-950/90 z-[99999] flex justify-center items-center p-4 animate-in fade-in">
      <div className="bg-white dark:bg-slate-900 rounded-xl shadow-2xl w-full max-w-2xl max-h-[90vh] flex flex-col border border-indigo-500 overflow-hidden">
        {/* Header */}
        <div className="bg-indigo-700 dark:bg-indigo-800 text-white px-5 py-3 flex justify-between items-center shrink-0">
          <h3 className="font-extrabold flex items-center text-xs tracking-wider uppercase">
            <Box size={16} className="mr-2" />
            APP — Acknowledgement of Prisoner&apos;s Property {appDraft.sn ? `(SN #${appDraft.sn})` : ''}
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="hover:bg-indigo-900 p-1 rounded transition cursor-pointer"
          >
            <X size={16} />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 overflow-y-auto bg-slate-50 dark:bg-slate-800 space-y-4 flex-1 custom-scrollbar text-xs">
          {/* Suspect Bio + Autofilled SD Ref */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 bg-white dark:bg-slate-900 p-3.5 rounded-lg border border-slate-200 dark:border-slate-700">
            <div>
              <label className="block text-[10px] font-bold text-slate-500 uppercase mb-0.5">
                SD Reference (Autofilled)
              </label>
              <input
                type="text"
                value={appDraft.sd_ref || ''}
                readOnly
                className="w-full text-xs border rounded p-1.5 font-extrabold text-blue-700 dark:text-blue-400 bg-slate-100 dark:bg-slate-800 border-slate-300 dark:border-slate-700 cursor-not-allowed"
              />
            </div>

            <div className="sm:col-span-2">
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Suspect&apos;s Name *
              </label>
              <input
                type="text"
                value={appDraft.suspect_name || ''}
                onChange={(e) =>
                  setAppDraft({ ...appDraft, suspect_name: stripHtml(e.target.value).toUpperCase() })
                }
                className="w-full text-xs border rounded p-1.5 font-bold uppercase bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
                placeholder="SUSPECT FULL NAME"
              />
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Sex
              </label>
              <select
                value={appDraft.sex || 'MALE'}
                onChange={(e) => setAppDraft({ ...appDraft, sex: e.target.value })}
                className="w-full text-xs border rounded p-1.5 bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
              >
                <option value="MALE">MALE</option>
                <option value="FEMALE">FEMALE</option>
              </select>
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Age
              </label>
              <input
                type="number"
                value={appDraft.age || ''}
                onChange={(e) => setAppDraft({ ...appDraft, age: stripHtml(e.target.value) })}
                className="w-full text-xs border rounded p-1.5 bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
                placeholder="e.g. 26"
              />
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Nationality
              </label>
              <input
                type="text"
                value={appDraft.nationality || ''}
                onChange={(e) =>
                  setAppDraft({ ...appDraft, nationality: stripHtml(e.target.value).toUpperCase() })
                }
                className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
                placeholder="e.g. UGANDAN"
              />
            </div>

            <div className="sm:col-span-3">
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Residence
              </label>
              <input
                type="text"
                value={appDraft.residence || ''}
                onChange={(e) =>
                  setAppDraft({ ...appDraft, residence: stripHtml(e.target.value).toUpperCase() })
                }
                className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
                placeholder="e.g. SEETA, MUKONO"
              />
            </div>
          </div>

          {/* Property Filter Chips + Custom Item Input */}
          <div className="bg-white dark:bg-slate-900 p-3.5 rounded-lg border border-indigo-200 dark:border-indigo-900 space-y-2.5">
            <label className="block text-[10px] font-extrabold text-indigo-700 dark:text-indigo-400 uppercase tracking-wider">
              Property Items (Select All That Apply)
            </label>

            <div className="flex flex-wrap gap-1">
              {APP_PROPERTY_TAGS.map((tag) => {
                const active = selectedTags.includes(tag);
                return (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => onToggleTag(tag)}
                    className={`px-1.5 py-0.5 rounded text-[9px] font-extrabold uppercase tracking-tight leading-tight border transition cursor-pointer ${
                      active
                        ? 'bg-indigo-600 text-white border-indigo-700 shadow-2xs'
                        : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 border-slate-300 dark:border-slate-700 hover:border-indigo-400'
                    }`}
                  >
                    {active ? '✓ ' : '+ '}
                    {tag}
                  </button>
                );
              })}

              {customTags.map((custom) => (
                <span
                  key={custom}
                  className="px-1.5 py-0.5 rounded text-[9px] font-extrabold uppercase tracking-tight leading-tight bg-amber-600 text-white inline-flex items-center gap-1"
                >
                  {custom}
                  <button
                    type="button"
                    onClick={() => onToggleTag(custom)}
                    className="cursor-pointer leading-none"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>

            <div className="flex gap-2 pt-1">
              <input
                type="text"
                value={appCustomTag || ''}
                onChange={(e) => setAppCustomTag(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    onAddCustomTag();
                  }
                }}
                placeholder="Custom item (e.g. ATM CARD, DRIVER PERMIT, POWERBANK)..."
                className="flex-1 text-xs border rounded p-1.5 uppercase bg-slate-50 dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
              />
              <button
                type="button"
                onClick={onAddCustomTag}
                className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-white text-[11px] font-bold cursor-pointer"
              >
                + Add Item
              </button>
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-1">
                Property Details (Exact Cash Amount, Phone Model/Colour, Shoe/Watch Details, ID No.) *
              </label>
              <textarea
                rows={3}
                value={appDraft.property_details || ''}
                onChange={(e) => setAppDraft({ ...appDraft, property_details: e.target.value })}
                placeholder="e.g. Cash UGX 45,000; 1 Tecno Spark 10 (Black); 1 black leather belt; 1 pair brown shoes; National ID"
                className="w-full text-xs border rounded p-2 bg-white dark:bg-slate-950 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
              />
            </div>
          </div>

          {/* Signatures, Status & Audit Stamp */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 bg-white dark:bg-slate-900 p-3.5 rounded-lg border border-slate-200 dark:border-slate-700">
            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Prisoner Sign / Thumbprint
              </label>
              <input
                type="text"
                value={appDraft.suspect_sign || ''}
                onChange={(e) =>
                  setAppDraft({ ...appDraft, suspect_sign: stripHtml(e.target.value).toUpperCase() })
                }
                placeholder="Initials / Thumbprinted"
                className="w-full text-xs border rounded p-1.5 uppercase bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
              />
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Receiving Officer Sign
              </label>
              <input
                type="text"
                value={appDraft.officer_sign || ''}
                onChange={(e) =>
                  setAppDraft({ ...appDraft, officer_sign: stripHtml(e.target.value).toUpperCase() })
                }
                className="w-full text-xs border rounded p-1.5 uppercase bg-slate-50 dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100 font-bold"
              />
            </div>

            <div>
              <label className="block text-[10px] font-bold text-slate-600 dark:text-slate-300 uppercase mb-0.5">
                Custody Status
              </label>
              <select
                value={appDraft.release_status || 'IN CUSTODY'}
                onChange={(e) => setAppDraft({ ...appDraft, release_status: e.target.value })}
                className="w-full text-xs border rounded p-1.5 font-bold bg-white dark:bg-slate-800 border-slate-300 dark:border-slate-700 text-slate-900 dark:text-slate-100"
              >
                <option value="IN CUSTODY">IN CUSTODY</option>
                <option value="RETURNED TO PRISONER">RETURNED TO PRISONER</option>
                <option value="HANDED TO NEXT OF KIN">HANDED TO NEXT OF KIN</option>
              </select>
            </div>

            <div className="sm:col-span-3 flex flex-wrap justify-between items-center text-[10px] text-slate-500 pt-1 border-t border-slate-100 dark:border-slate-800">
              <span>
                <strong>Entered By:</strong> {appDraft.entered_by || defaultOfficerSig}
              </span>
              <span>
                <strong>Created At:</strong> {appDraft.created_at}
              </span>
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="bg-white dark:bg-slate-900 p-3 border-t dark:border-slate-700 flex flex-wrap justify-between items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => printAppReceipt(appDraft, station, region)}
            className="px-3.5 py-1.5 bg-slate-900 hover:bg-slate-800 text-white rounded-lg font-bold text-xs uppercase flex items-center gap-1.5 cursor-pointer shadow"
          >
            <Printer size={14} /> Print Tiny Receipt
          </button>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1.5 bg-slate-200 hover:bg-slate-300 text-slate-800 rounded font-bold text-xs cursor-pointer"
            >
              Close
            </button>
            <button
              type="button"
              disabled={isSaving}
              onClick={onSave}
              className="px-4 py-1.5 bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white rounded font-bold text-xs uppercase shadow cursor-pointer flex items-center gap-1.5"
            >
              <Save size={14} /> {isSaving ? 'Saving...' : 'Save APP'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default PrisonerPropertyAppModal;
