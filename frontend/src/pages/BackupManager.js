import React, { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import {
  FaDatabase,
  FaPlus,
  FaSync,
  FaUndo,
  FaTrash,
  FaCopy,
  FaCheck,
  FaShieldAlt,
  FaHdd,
  FaFingerprint,
  FaExclamationTriangle,
} from 'react-icons/fa';
import {
  listBackups,
  createBackup,
  restoreBackup,
  deleteBackup,
} from '../api/client';

const QUICK_LABELS = ['pre-26.4-upgrade', 'pre-plugin-change', 'world-checkpoint'];

const extractBackups = (payload) => {
  if (Array.isArray(payload)) return payload;
  if (!payload || typeof payload !== 'object') return [];
  if (Array.isArray(payload.backups)) return payload.backups;
  if (Array.isArray(payload.items)) return payload.items;
  if (Array.isArray(payload.data)) return payload.data;
  if (payload.data && Array.isArray(payload.data.backups)) return payload.data.backups;
  return [];
};

const normalizeBackup = (item, idx) => ({
  name: item?.name || item?.filename || `backup-${idx + 1}.zip`,
  sizeBytes: typeof item?.size_bytes === 'number' ? item.size_bytes : Number(item?.size ?? 0),
  sha256: typeof item?.sha256 === 'string' ? item.sha256 : '',
  createdAt: item?.created_at || item?.timestamp || '',
});

const formatBytes = (bytes) => {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
};

const formatTimestamp = (value) => {
  if (!value) return 'Unknown';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString();
};

const formatShaPrefix = (sha256) => (sha256 ? sha256.slice(0, 12) : 'N/A');

const isOfflineError = (err) => {
  if (!err) return false;
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return true;
  if (err.code === 'ERR_NETWORK' || err.code === 'ECONNABORTED') return true;
  if (!err.response && /network|fetch|failed|unreachable|offline|connect/i.test(String(err.message || ''))) {
    return true;
  }
  return false;
};

const getErrorMessage = (err, fallback) =>
  err?.response?.data?.detail || err?.response?.data?.message || err?.message || fallback;

const BackupManager = () => {
  const [backups, setBackups] = useState([]);
  const [label, setLabel] = useState('');
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [pendingConfirm, setPendingConfirm] = useState(null);
  const [copiedBackup, setCopiedBackup] = useState('');
  const [statusMessage, setStatusMessage] = useState('');
  const [errorMessage, setErrorMessage] = useState('');
  const [offline, setOffline] = useState(false);
  const cancelBtnRef = useRef(null);
  const confirmTriggerRef = useRef(null);
  const confirmDialogRef = useRef(null);
  const labelInputRef = useRef(null);
  const refreshBtnRef = useRef(null);
  const tableSectionRef = useRef(null);
  const pendingFocusRestoreRef = useRef(null);
  const knownShasRef = useRef({});

  const loadBackups = useCallback(async () => {
    setLoading(true);
    setErrorMessage('');
    try {
      const res = await listBackups();
      const raw = extractBackups(res);
      setBackups(
        raw.map((item, idx) => {
          const norm = normalizeBackup(item, idx);
          if (norm.sha256) {
            knownShasRef.current[norm.name] = norm.sha256;
          } else if (knownShasRef.current[norm.name]) {
            norm.sha256 = knownShasRef.current[norm.name];
          }
          return norm;
        })
      );
      setOffline(false);
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Unable to load server backups.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBackups();
  }, [loadBackups]);

  const closeConfirmDialog = useCallback((message) => {
    setPendingConfirm((prev) => {
      pendingFocusRestoreRef.current = {
        actionType: 'cancel',
        triggerType: prev?.type,
        backupName: prev?.backup?.name || '',
      };
      return null;
    });
    if (message) {
      setStatusMessage(message);
    }
  }, []);

  useEffect(() => {
    if (pendingConfirm || busyAction || loading || !pendingFocusRestoreRef.current) return;
    const { actionType, triggerType, backupName } = pendingFocusRestoreRef.current;
    pendingFocusRestoreRef.current = null;
    const triggerEl = confirmTriggerRef.current;
    confirmTriggerRef.current = null;
    if (
      triggerEl &&
      typeof triggerEl.focus === 'function' &&
      !triggerEl.disabled &&
      document.body.contains(triggerEl)
    ) {
      triggerEl.focus();
      return;
    }
    if (tableSectionRef.current && backupName) {
      const buttons = Array.from(tableSectionRef.current.querySelectorAll('button:not([disabled])'));
      const preferredVerb =
        triggerType === 'delete' || (triggerType === undefined && actionType === 'error')
          ? 'Delete'
          : 'Restore';
      const preferredLabel = `${preferredVerb} ${backupName}`;
      const exactMatch =
        buttons.find((btn) => btn.getAttribute('aria-label') === preferredLabel) ||
        buttons.find((btn) => btn.getAttribute('aria-label') === `Restore ${backupName}`) ||
        buttons.find((btn) => btn.getAttribute('aria-label') === `Delete ${backupName}`);
      if (exactMatch) {
        exactMatch.focus();
        return;
      }
    }
    if (tableSectionRef.current) {
      const firstTableBtn = tableSectionRef.current.querySelector('tbody button:not([disabled])');
      if (firstTableBtn) {
        firstTableBtn.focus();
        return;
      }
    }
    if (labelInputRef.current && !labelInputRef.current.disabled) {
      labelInputRef.current.focus();
    } else if (refreshBtnRef.current && !refreshBtnRef.current.disabled) {
      refreshBtnRef.current.focus();
    }
  }, [pendingConfirm, busyAction, loading, backups]);

  useEffect(() => {
    if (!pendingConfirm) return;
    if (cancelBtnRef.current && !cancelBtnRef.current.disabled) {
      cancelBtnRef.current.focus();
    } else if (confirmDialogRef.current) {
      confirmDialogRef.current.focus();
    }
  }, [pendingConfirm]);

  useEffect(() => {
    if (!pendingConfirm) return undefined;
    const focusInsideDialog = (dialogEl) => {
      if (!dialogEl) return;
      if (!busyAction && cancelBtnRef.current && !cancelBtnRef.current.disabled) {
        cancelBtnRef.current.focus();
        return;
      }
      const firstFocusable = dialogEl.querySelector(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      );
      if (firstFocusable) {
        firstFocusable.focus();
      } else {
        dialogEl.focus();
      }
    };
    const inertApplied = [];
    if (confirmDialogRef.current && typeof document !== 'undefined') {
      let cursor = confirmDialogRef.current;
      while (cursor && cursor !== document.body && cursor.parentElement) {
        const parent = cursor.parentElement;
        for (const sibling of Array.from(parent.children)) {
          if (
            sibling === cursor ||
            sibling.tagName === 'SCRIPT' ||
            sibling.tagName === 'STYLE' ||
            sibling.getAttribute('role') === 'status' ||
            sibling.getAttribute('role') === 'alert' ||
            sibling.hasAttribute('aria-live')
          ) {
            continue;
          }
          if (!sibling.hasAttribute('inert')) {
            sibling.setAttribute('inert', '');
            sibling.setAttribute('data-mc-modal-inert', 'true');
            sibling.inert = true;
            inertApplied.push(sibling);
          }
        }
        cursor = parent;
      }
    }
    if (confirmDialogRef.current && !confirmDialogRef.current.contains(document.activeElement)) {
      focusInsideDialog(confirmDialogRef.current);
    }
    const handleFocusIn = (event) => {
      const dialogEl = confirmDialogRef.current;
      if (!dialogEl) return;
      if (event.target instanceof Node && !dialogEl.contains(event.target)) {
        focusInsideDialog(dialogEl);
      }
    };
    const handleOutsideInteract = (event) => {
      const dialogEl = confirmDialogRef.current;
      if (!dialogEl) return;
      if (event.target instanceof Node && !dialogEl.contains(event.target)) {
        event.preventDefault();
        event.stopPropagation();
        focusInsideDialog(dialogEl);
      }
    };
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!busyAction) {
          closeConfirmDialog('Action cancelled.');
        }
        return;
      }
      if (event.key === 'Tab' && confirmDialogRef.current) {
        const dialogEl = confirmDialogRef.current;
        const focusables = Array.from(
          dialogEl.querySelectorAll(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        );
        if (focusables.length === 0) {
          event.preventDefault();
          dialogEl.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (!dialogEl.contains(document.activeElement) || document.activeElement === dialogEl) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    document.addEventListener('focusin', handleFocusIn, true);
    document.addEventListener('mousedown', handleOutsideInteract, true);
    document.addEventListener('click', handleOutsideInteract, true);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('focusin', handleFocusIn, true);
      document.removeEventListener('mousedown', handleOutsideInteract, true);
      document.removeEventListener('click', handleOutsideInteract, true);
      inertApplied.forEach((el) => {
        el.removeAttribute('inert');
        el.removeAttribute('data-mc-modal-inert');
        el.inert = false;
      });
    };
  }, [pendingConfirm, busyAction, closeConfirmDialog]);

  const handleQuickLabel = (presetLabel) => {
    if (pendingConfirm) return;
    setLabel(presetLabel);
    if (labelInputRef.current) {
      labelInputRef.current.focus();
    }
  };

  const handleCopySha = async (backup) => {
    if (!backup.sha256) return;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(backup.sha256);
      }
      setCopiedBackup(backup.name);
      setErrorMessage('');
      setStatusMessage(`Copied SHA-256 checksum for ${backup.name}.`);
    } catch (err) {
      setErrorMessage(`Unable to copy checksum for ${backup.name}.`);
    }
  };

  const handleCreateBackup = async (e) => {
    e.preventDefault();
    const trimmed = label.trim();
    setCreating(true);
    setErrorMessage('');
    setStatusMessage('');
    try {
      const created = await createBackup(trimmed || undefined);
      setLabel('');
      setOffline(false);
      const createdObj = created?.backup || created || {};
      const createdName = createdObj?.name || 'new backup';
      if (createdName && typeof createdObj?.sha256 === 'string' && createdObj.sha256) {
        knownShasRef.current[createdName] = createdObj.sha256;
      }
      setStatusMessage(`Backup created: ${createdName}.`);
      await loadBackups();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Failed to create backup.'));
    } finally {
      setCreating(false);
    }
  };

  const openConfirm = (type, backup, event) => {
    confirmTriggerRef.current = event?.currentTarget || null;
    pendingFocusRestoreRef.current = null;
    setPendingConfirm({ type, backup });
  };

  const handleConfirmAction = async () => {
    if (!pendingConfirm) return;
    const { type, backup } = pendingConfirm;
    setBusyAction(true);
    setErrorMessage('');
    setStatusMessage('');
    try {
      if (type === 'restore') {
        await restoreBackup(backup.name);
        setStatusMessage(`Restored backup ${backup.name} using atomic staging swap.`);
      } else if (type === 'delete') {
        await deleteBackup(backup.name);
        setBackups((prev) => prev.filter((item) => item.name !== backup.name));
        setStatusMessage(`Deleted backup ${backup.name}.`);
      }
      setOffline(false);
      pendingFocusRestoreRef.current = { actionType: type, triggerType: type, backupName: backup.name };
      setPendingConfirm(null);
      if (type === 'restore') {
        await loadBackups();
      }
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(
        getErrorMessage(
          err,
          type === 'restore'
            ? `Failed to restore ${backup.name}.`
            : `Failed to delete ${backup.name}.`
        )
      );
      pendingFocusRestoreRef.current = { actionType: 'error', triggerType: type, backupName: backup.name };
      setPendingConfirm(null);
    } finally {
      setBusyAction(false);
    }
  };

  const totalArchiveBytes = useMemo(
    () => backups.reduce((sum, item) => sum + (Number.isFinite(item.sizeBytes) ? item.sizeBytes : 0), 0),
    [backups]
  );
  const latestChecksum = backups.length > 0 ? formatShaPrefix(backups[0].sha256) : 'None';

  return (
    <div className="container-fluid py-2">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-4">
        <div>
          <h1 className="h2 mb-1 d-flex align-items-center gap-2">
            <FaDatabase aria-hidden="true" />
            <span>Atomic Snapshot Vault</span>
          </h1>
          <p className="mb-0" style={{ backgroundColor: '#f8fafc', color: '#0f172a' }}>
            Create verified SHA-256 archives before Minecraft 26.4 (Java 25) or 1.21.11 (Java 21) changes.
          </p>
        </div>
        <button
          ref={refreshBtnRef}
          type="button"
          className="btn btn-mc-outline"
          onClick={loadBackups}
          disabled={loading}
          aria-label={loading ? 'Refreshing... backups' : 'Refresh backups'}
        >
          <FaSync className="me-2" aria-hidden="true" />
          {loading ? 'Refreshing...' : 'Refresh'}
        </button>
      </div>

      <section aria-label="Snapshot vault summary" className="row g-3 mb-4">
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#0f172a', color: '#f8fafc', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#0f172a', color: '#f8fafc' }}>
                Snapshots Stored
              </div>
              <div
                className="fs-3 fw-bold"
                style={{ backgroundColor: '#0f172a', color: '#f8fafc', fontVariantNumeric: 'tabular-nums' }}
              >
                {backups.length}
              </div>
            </div>
            <FaShieldAlt size={22} aria-hidden="true" />
          </div>
        </div>
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#ecfdf5', color: '#065f46' }}>
                Total Archive Size
              </div>
              <div
                className="fs-3 fw-bold"
                style={{ backgroundColor: '#ecfdf5', color: '#065f46', fontVariantNumeric: 'tabular-nums' }}
              >
                {formatBytes(totalArchiveBytes)}
              </div>
            </div>
            <FaHdd size={22} aria-hidden="true" />
          </div>
        </div>
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#ffffff', color: '#334155', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
                Latest Checksum
              </div>
              <div className="mt-1">
                <code style={{ backgroundColor: '#0f172a', color: '#f8fafc' }}>{latestChecksum}</code>
              </div>
            </div>
            <FaFingerprint size={22} aria-hidden="true" />
          </div>
        </div>
      </section>

      <div role="status" aria-live="polite" className="mb-3">
        {statusMessage && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid currentColor' }}
          >
            {statusMessage}
          </div>
        )}
      </div>

      <div role="alert" aria-live="assertive" className="mb-3">
        {errorMessage && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#fef2f2', color: '#991b1b', border: '1px solid currentColor' }}
          >
            {errorMessage}
          </div>
        )}
      </div>

      {offline && (
        <section
          aria-label="Offline fallback notice"
          className="card mc-warning-card mb-4"
          style={{ backgroundColor: '#fffbeb', color: '#78350f', border: '1px solid currentColor' }}
        >
          <div className="card-body d-flex flex-wrap justify-content-between align-items-center gap-3">
            <div>
              <h2 className="h5 mb-1">Backend API Unreachable (Offline Mode)</h2>
              <p className="mb-0">
                Could not connect to the MC Server Wizard API. Start the backend server and retry to manage backups.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-mc-outline"
              onClick={loadBackups}
              disabled={loading}
              aria-label="Retry Connection to backup backend"
            >
              Retry Connection
            </button>
          </div>
        </section>
      )}

      <section className="card mb-4" aria-labelledby="create-backup-heading">
        <div className="card-header">
          <h2 id="create-backup-heading" className="h5 mb-0">
            Create Backup Snapshot
          </h2>
        </div>
        <div className="card-body">
          <form onSubmit={handleCreateBackup} className="row g-2 align-items-end">
            <div className="col-md-9">
              <label htmlFor="backup-label-input" className="form-label fw-semibold">
                Backup Label (optional)
              </label>
              <input
                ref={labelInputRef}
                id="backup-label-input"
                type="text"
                className="form-control"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="e.g. pre-26.4-upgrade, world-checkpoint"
                maxLength={64}
                autoComplete="off"
              />
            </div>
            <div className="col-md-3 d-grid">
              <button
                type="submit"
                className="btn btn-mc-success"
                disabled={creating}
                aria-label={creating ? 'Creating... backup' : 'Create Backup'}
              >
                <FaPlus className="me-2" aria-hidden="true" />
                {creating ? 'Creating...' : 'Create Backup'}
              </button>
            </div>
          </form>
          <div className="d-flex flex-wrap align-items-center gap-2 mt-3" role="group" aria-label="Quick backup labels">
            <span className="fw-semibold small" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
              Quick Labels:
            </span>
            {QUICK_LABELS.map((presetLabel) => (
              <button
                key={presetLabel}
                type="button"
                className="btn btn-outline-secondary btn-sm"
                onClick={() => handleQuickLabel(presetLabel)}
                disabled={creating}
              >
                {presetLabel}
              </button>
            ))}
          </div>
        </div>
      </section>

      {pendingConfirm && (
        <div
          ref={confirmDialogRef}
          role="dialog"
          aria-modal="true"
          aria-busy={busyAction}
          aria-labelledby="backup-confirm-title"
          tabIndex={-1}
          className="card mb-4"
          style={{
            backgroundColor: '#ffffff',
            color: '#0f172a',
            border: '2px solid currentColor',
            overscrollBehavior: 'contain',
          }}
        >
          <div className="card-body">
            <h2 id="backup-confirm-title" className="h5 d-flex align-items-center gap-2 mb-2">
              <FaExclamationTriangle aria-hidden="true" style={{ backgroundColor: '#ffffff', color: '#991b1b' }} />
              <span>
                {pendingConfirm.type === 'restore' ? 'Confirm Atomic Snapshot Restore' : 'Confirm Backup Deletion'}
              </span>
            </h2>
            {pendingConfirm.type === 'restore' ? (
              <div className="mb-3">
                <p className="mb-2">
                  Restore server files from <strong>{pendingConfirm.backup.name}</strong>?
                </p>
                <div
                  className="p-3 rounded-2"
                  style={{ backgroundColor: '#f8fafc', color: '#0f172a', border: '1px solid currentColor' }}
                >
                  <p className="mb-1">
                    <strong>Atomic staging swap:</strong> Archive contents are unpacked into a staging directory first and swapped into place.
                  </p>
                  <p className="mb-1">
                    <strong>Automatic .rollback recovery:</strong> If any file operation fails mid-swap, the previous workspace state is restored from .rollback automatically.
                  </p>
                  <p className="mb-0">
                    <strong>Preserved directories:</strong> Existing <code>backups/</code> archives and managed <code>jdk*</code> runtimes are never overwritten.
                  </p>
                </div>
              </div>
            ) : (
              <p className="mb-3">
                Permanently delete <strong>{pendingConfirm.backup.name}</strong>? This action cannot be undone.
              </p>
            )}
            <div className="d-flex flex-wrap gap-2">
              <button
                ref={cancelBtnRef}
                type="button"
                className="btn btn-mc-outline"
                onClick={() => closeConfirmDialog('Action cancelled.')}
                disabled={busyAction}
                aria-label="Cancel (Esc) confirmation"
              >
                Cancel (Esc)
              </button>
              <button
                type="button"
                className={`btn ${pendingConfirm.type === 'restore' ? 'btn-mc-success' : 'btn-mc-danger'}`}
                onClick={handleConfirmAction}
                disabled={busyAction}
                aria-label={
                  busyAction
                    ? `Working... on ${pendingConfirm.backup.name}`
                    : pendingConfirm.type === 'restore'
                      ? `Confirm Restore ${pendingConfirm.backup.name}`
                      : `Confirm Delete ${pendingConfirm.backup.name}`
                }
              >
                {busyAction
                  ? 'Working...'
                  : pendingConfirm.type === 'restore'
                    ? 'Confirm Restore'
                    : 'Confirm Delete'}
              </button>
            </div>
          </div>
        </div>
      )}

      <section ref={tableSectionRef} className="card" aria-labelledby="backup-list-heading">
        <div className="card-header d-flex justify-content-between align-items-center">
          <h2 id="backup-list-heading" className="h5 mb-0">
            Stored Snapshots
          </h2>
          <span
            className="badge badge-running"
            aria-label={`${backups.length} backups available`}
            style={{ backgroundColor: '#065f46', color: '#ffffff', fontVariantNumeric: 'tabular-nums' }}
          >
            {backups.length} total
          </span>
        </div>
        <div className="card-body">
          {loading ? (
            <p className="mb-0">Loading backups...</p>
          ) : backups.length === 0 ? (
            <p className="mb-0" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
              {offline
                ? 'Backups are unavailable while offline.'
                : 'No backups found yet. Create a snapshot above to get started.'}
            </p>
          ) : (
            <div className="table-responsive">
              <table className="table table-hover align-middle mb-0" aria-label="Server backups">
                <thead>
                  <tr>
                    <th scope="col">Backup Name</th>
                    <th scope="col">Size</th>
                    <th scope="col">SHA-256 Checksum</th>
                    <th scope="col">Created</th>
                    <th scope="col" className="text-end">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {backups.map((b) => {
                    const isCopied = copiedBackup === b.name;
                    return (
                      <tr key={b.name}>
                        <td className="fw-semibold">{b.name}</td>
                        <td style={{ backgroundColor: '#ffffff', color: '#0f172a', fontVariantNumeric: 'tabular-nums' }}>
                          {formatBytes(b.sizeBytes)}
                        </td>
                        <td>
                          <div className="d-inline-flex align-items-center gap-2">
                            <code style={{ backgroundColor: '#0f172a', color: '#f8fafc' }}>
                              {formatShaPrefix(b.sha256)}
                            </code>
                            {b.sha256 && (
                              <button
                                type="button"
                                className="btn btn-outline-secondary btn-sm"
                                onClick={() => handleCopySha(b)}
                                aria-label={isCopied ? `Copied SHA-256 for ${b.name}` : `Copy SHA-256 for ${b.name}`}
                              >
                                {isCopied ? (
                                  <>
                                    <FaCheck className="me-1" aria-hidden="true" />
                                    Copied
                                  </>
                                ) : (
                                  <>
                                    <FaCopy className="me-1" aria-hidden="true" />
                                    Copy SHA-256
                                  </>
                                )}
                              </button>
                            )}
                          </div>
                        </td>
                        <td style={{ backgroundColor: '#ffffff', color: '#334155', fontVariantNumeric: 'tabular-nums' }}>
                          {formatTimestamp(b.createdAt)}
                        </td>
                        <td className="text-end">
                          <div className="d-inline-flex flex-wrap justify-content-end gap-2">
                            <button
                              type="button"
                              className="btn btn-mc-success btn-sm"
                              onClick={(event) => openConfirm('restore', b, event)}
                              disabled={busyAction}
                              aria-label={`Restore ${b.name}`}
                            >
                              <FaUndo className="me-1" aria-hidden="true" />
                              Restore
                            </button>
                            <button
                              type="button"
                              className="btn btn-mc-danger btn-sm"
                              onClick={(event) => openConfirm('delete', b, event)}
                              disabled={busyAction}
                              aria-label={`Delete ${b.name}`}
                            >
                              <FaTrash className="me-1" aria-hidden="true" />
                              Delete
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </div>
  );
};

export default BackupManager;
