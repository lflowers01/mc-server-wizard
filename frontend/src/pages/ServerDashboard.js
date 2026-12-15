import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, Button, ListGroup, Container, Row, Col, Form } from 'react-bootstrap';
import {
  FaServer,
  FaPlay,
  FaStop,
  FaCog,
  FaDatabase,
  FaRedo,
  FaSync,
  FaTimes,
  FaSave,
  FaPlusCircle,
  FaCheckCircle,
  FaExclamationTriangle,
  FaTrash,
} from 'react-icons/fa';
import {
  getServerStatus,
  startServer,
  stopServer,
  createBackup,
  getServerProperties,
  updateServerProperties,
  acceptEula,
  getRequiredJavaVersion,
  getVersionTrackLabel,
} from '../api/client';

const formatJavaLabel = (ver) => ([8, 17, 21, 25].includes(Number(ver)) ? `Java ${ver} LTS` : `Java ${ver}`);

const DEFAULT_PROPERTIES = {
  'server-port': '25565',
  'max-players': '20',
  'view-distance': '10',
  'simulation-distance': '10',
  gamemode: 'survival',
  difficulty: 'normal',
  motd: 'MC Server Wizard',
  'online-mode': 'true',
};

const PROPERTY_PRESETS = [
  {
    name: 'Survival Standard',
    values: {
      gamemode: 'survival',
      difficulty: 'normal',
      'max-players': '20',
      'view-distance': '10',
      'simulation-distance': '10',
      'online-mode': 'true',
    },
  },
  {
    name: 'Paper Low-Latency',
    values: {
      gamemode: 'survival',
      difficulty: 'normal',
      'max-players': '25',
      'view-distance': '8',
      'simulation-distance': '6',
      'online-mode': 'true',
    },
  },
  {
    name: 'Creative Sandbox',
    values: {
      gamemode: 'creative',
      difficulty: 'peaceful',
      'max-players': '10',
      'view-distance': '12',
      'simulation-distance': '8',
      'online-mode': 'true',
    },
  },
];

const getErrorMessage = (err, fallback) =>
  err?.response?.data?.detail || err?.response?.data?.message || err?.message || fallback;

const isOfflineError = (err) => {
  if (!err) return false;
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return true;
  if (err.code === 'ERR_NETWORK' || err.code === 'ECONNABORTED') return true;
  if (!err.response && /network|fetch|failed|unreachable|offline|connect/i.test(String(err.message || ''))) {
    return true;
  }
  return false;
};

const extractProperties = (payload) => {
  if (!payload || typeof payload !== 'object') return {};
  if (payload.properties && typeof payload.properties === 'object') return payload.properties;
  if (payload.data?.properties && typeof payload.data.properties === 'object') return payload.data.properties;
  return payload;
};

const validatePortValue = (rawPort) => {
  const trimmed = String(rawPort ?? '').trim();
  if (!/^\d+$/.test(trimmed)) {
    return 'Server port must be an integer between 1024 and 65535.';
  }
  const parsed = Number(trimmed);
  if (parsed === 4321) {
    return 'Port 4321 is reserved and blocked for the Minecraft server.';
  }
  if (parsed < 1024 || parsed > 65535) {
    return 'Server port must be between 1024 and 65535.';
  }
  return '';
};

const ServerDashboard = () => {
  const navigate = useNavigate();
  const [serverStatus, setServerStatus] = useState('stopped');
  const [serverInfo, setServerInfo] = useState({
    version: 'Not installed',
    jarType: 'Paper',
    memory: '2 GB',
    port: 25565,
    plugins: 0,
    world: 'world',
    eulaAccepted: false,
    jarInstalled: false,
  });
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  const [offline, setOffline] = useState(false);
  const [statusMessage, setStatusMessage] = useState('');
  const [errorMessage, setErrorMessage] = useState('');
  const [activityLog, setActivityLog] = useState([
    {
      id: 'init-1',
      timestamp: new Date().toLocaleTimeString(),
      action: 'Console Ready',
      detail: 'Fetch server status to inspect active runtime and workspace configuration.',
      level: 'info',
    },
  ]);

  const [showSettings, setShowSettings] = useState(false);
  const [loadingProps, setLoadingProps] = useState(false);
  const [savingProps, setSavingProps] = useState(false);
  const [properties, setProperties] = useState(DEFAULT_PROPERTIES);
  const settingsFirstInputRef = useRef(null);
  const settingsTriggerRef = useRef(null);
  const settingsDialogRef = useRef(null);

  const pushActivity = useCallback((action, detail, level = 'info') => {
    const timestamp = new Date().toLocaleTimeString();
    setActivityLog((prev) => [
      {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        timestamp,
        action,
        detail,
        level,
      },
      ...prev,
    ].slice(0, 15));
  }, []);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    setErrorMessage('');
    try {
      const raw = await getServerStatus();
      const data = raw?.data && typeof raw.data === 'object' ? raw.data : raw || {};
      const running = Boolean(data.is_running ?? data.running ?? data.status === 'running');
      setServerStatus(running ? 'running' : 'stopped');
      const memGb = data.memory_gb ?? data.memory;
      setServerInfo({
        version: data.version || 'Not installed',
        jarType: data.jar_type || 'Unknown',
        memory: typeof memGb === 'number' ? `${memGb} GB` : memGb || '2 GB',
        port: data.port ?? 25565,
        plugins: Number(data.plugins_count ?? data.plugins ?? 0),
        world: data.world || 'world',
        eulaAccepted: Boolean(data.eula_accepted),
        jarInstalled: Boolean(data.jar_installed),
      });
      setOffline(false);
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Unable to load server status.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadStatus();
  }, [loadStatus]);

  const closeSettings = useCallback(() => {
    if (settingsDialogRef.current) {
      settingsDialogRef.current.setAttribute('data-closing', 'true');
    }
    if (typeof document !== 'undefined') {
      document.querySelectorAll('[data-mc-modal-inert]').forEach((el) => {
        el.removeAttribute('inert');
        el.removeAttribute('data-mc-modal-inert');
        el.inert = false;
      });
    }
    setShowSettings(false);
    const triggerEl = settingsTriggerRef.current;
    settingsTriggerRef.current = null;
    if (
      triggerEl &&
      typeof triggerEl.focus === 'function' &&
      !triggerEl.disabled &&
      document.body.contains(triggerEl)
    ) {
      triggerEl.focus();
      return;
    }
    if (typeof document !== 'undefined') {
      const fallbackEl =
        document.querySelector('#open-server-settings-btn:not([disabled])') ||
        document.querySelector('button[aria-controls="server-properties-panel"]:not([disabled])') ||
        document.querySelector('#main-content button:not([disabled])') ||
        document.getElementById('main-content');
      if (fallbackEl && typeof fallbackEl.focus === 'function') {
        fallbackEl.focus();
      }
    }
  }, []);

  useEffect(() => {
    if (!showSettings || !settingsDialogRef.current) return undefined;
    const dialogEl = settingsDialogRef.current;
    dialogEl.removeAttribute('data-closing');
    const inertApplied = [];
    if (typeof document !== 'undefined') {
      let cursor = dialogEl;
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
    const focusInsideSettings = (targetDialog) => {
      if (!targetDialog || targetDialog.getAttribute('data-closing') === 'true') return;
      if (!loadingProps && !savingProps && settingsFirstInputRef.current && !settingsFirstInputRef.current.disabled) {
        settingsFirstInputRef.current.focus();
        return;
      }
      const firstFocusable = targetDialog.querySelector(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      );
      if (firstFocusable) {
        firstFocusable.focus();
      } else {
        targetDialog.focus();
      }
    };
    if (!loadingProps && !savingProps && settingsFirstInputRef.current) {
      if (
        !dialogEl.contains(document.activeElement) ||
        document.activeElement === dialogEl ||
        document.activeElement.getAttribute('aria-label') === 'Close (Esc) settings'
      ) {
        settingsFirstInputRef.current.focus();
      }
    } else if (!dialogEl.contains(document.activeElement)) {
      focusInsideSettings(dialogEl);
    }
    const handleFocusIn = (event) => {
      const currentDialog = settingsDialogRef.current;
      if (!currentDialog || currentDialog.getAttribute('data-closing') === 'true') return;
      if (event.target instanceof Node && !currentDialog.contains(event.target)) {
        focusInsideSettings(currentDialog);
      }
    };
    const handleOutsideInteract = (event) => {
      const currentDialog = settingsDialogRef.current;
      if (!currentDialog || currentDialog.getAttribute('data-closing') === 'true') return;
      if (event.target instanceof Node && !currentDialog.contains(event.target)) {
        event.preventDefault();
        event.stopPropagation();
        focusInsideSettings(currentDialog);
      }
    };
    const handleKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!savingProps) {
          closeSettings();
        }
        return;
      }
      if (event.key === 'Tab' && settingsDialogRef.current) {
        const currentDialog = settingsDialogRef.current;
        const focusables = Array.from(
          currentDialog.querySelectorAll(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        );
        if (focusables.length === 0) {
          event.preventDefault();
          currentDialog.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (!currentDialog.contains(document.activeElement) || document.activeElement === currentDialog) {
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
  }, [showSettings, loadingProps, savingProps, closeSettings]);

  const handleStartServer = async () => {
    setBusyAction('start');
    setErrorMessage('');
    setStatusMessage('');
    try {
      const res = await startServer();
      setServerStatus('running');
      setOffline(false);
      const msg = res?.message || 'Server started successfully.';
      setStatusMessage(msg);
      pushActivity('Start Server', msg, 'success');
      await loadStatus();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to start server.');
      setErrorMessage(errMsg);
      pushActivity('Start Failed', errMsg, 'error');
    } finally {
      setBusyAction('');
    }
  };

  const handleStopServer = async () => {
    setBusyAction('stop');
    setErrorMessage('');
    setStatusMessage('');
    try {
      const res = await stopServer();
      setServerStatus('stopped');
      setOffline(false);
      const msg = res?.message || 'Server stopped successfully.';
      setStatusMessage(msg);
      pushActivity('Stop Server', msg, 'success');
      await loadStatus();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to stop server.');
      setErrorMessage(errMsg);
      pushActivity('Stop Failed', errMsg, 'error');
    } finally {
      setBusyAction('');
    }
  };

  const handleRestartServer = async () => {
    setBusyAction('restart');
    setErrorMessage('');
    setStatusMessage('');
    try {
      await stopServer();
      await startServer();
      setServerStatus('running');
      setOffline(false);
      setStatusMessage('Server restarted successfully.');
      pushActivity('Restart Server', 'Server restarted cleanly.', 'success');
      await loadStatus();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to restart server.');
      setErrorMessage(errMsg);
      pushActivity('Restart Failed', errMsg, 'error');
    } finally {
      setBusyAction('');
    }
  };

  const handleCreateBackup = async () => {
    setBusyAction('backup');
    setErrorMessage('');
    setStatusMessage('');
    try {
      const res = await createBackup();
      setOffline(false);
      const backupName = res?.backup?.name || res?.name || 'snapshot';
      const msg = `Backup created: ${backupName}.`;
      setStatusMessage(msg);
      pushActivity('Create Backup', msg, 'success');
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to create backup.');
      setErrorMessage(errMsg);
      pushActivity('Backup Failed', errMsg, 'error');
    } finally {
      setBusyAction('');
    }
  };

  const handleAcceptEula = async () => {
    setBusyAction('eula');
    setErrorMessage('');
    setStatusMessage('');
    try {
      await acceptEula(true);
      setOffline(false);
      setStatusMessage('Minecraft EULA accepted (eula=true).');
      pushActivity('Accept EULA', 'Recorded eula=true in server workspace.', 'success');
      await loadStatus();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to accept Minecraft EULA.');
      setErrorMessage(errMsg);
      pushActivity('EULA Failed', errMsg, 'error');
    } finally {
      setBusyAction('');
    }
  };

  const handleOpenSettings = async () => {
    setShowSettings(true);
    setLoadingProps(true);
    setErrorMessage('');
    try {
      const res = await getServerProperties();
      const fetched = extractProperties(res);
      setProperties({
        'server-port': String(fetched['server-port'] ?? serverInfo.port ?? '25565'),
        'max-players': String(fetched['max-players'] ?? '20'),
        'view-distance': String(fetched['view-distance'] ?? '10'),
        'simulation-distance': String(fetched['simulation-distance'] ?? '10'),
        gamemode: String(fetched.gamemode ?? 'survival'),
        difficulty: String(fetched.difficulty ?? 'normal'),
        motd: String(fetched.motd ?? 'MC Server Wizard'),
        'online-mode': String(fetched['online-mode'] ?? 'true'),
      });
      setOffline(false);
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Unable to load server.properties.'));
    } finally {
      setLoadingProps(false);
    }
  };

  const handlePropertyChange = (key, value) => {
    setProperties((prev) => ({ ...prev, [key]: value }));
  };

  const handleApplyPreset = (preset) => {
    setProperties((prev) => ({ ...prev, ...preset.values }));
    pushActivity('Applied Preset', `Loaded ${preset.name} values into server.properties editor.`, 'info');
  };

  const portValidationError = validatePortValue(properties['server-port']);

  const handleSaveSettings = async (event) => {
    event.preventDefault();
    if (portValidationError) {
      setErrorMessage(portValidationError);
      return;
    }
    const parsedPort = Number(String(properties['server-port']).trim());
    setSavingProps(true);
    setErrorMessage('');
    setStatusMessage('');
    try {
      const parseIntField = (rawVal) => {
        const trimmed = String(rawVal ?? '').trim();
        return /^-?[0-9]+$/.test(trimmed) ? Number(trimmed) : rawVal;
      };
      const payload = {
        'server-port': parsedPort,
        'max-players': parseIntField(properties['max-players']),
        'view-distance': parseIntField(properties['view-distance']),
        'simulation-distance': parseIntField(properties['simulation-distance']),
        gamemode: properties.gamemode,
        difficulty: properties.difficulty,
        motd: properties.motd,
        'online-mode': properties['online-mode'] === 'true',
      };
      await updateServerProperties(payload);
      setOffline(false);
      setStatusMessage('Saved server.properties successfully.');
      pushActivity('Save Properties', `Updated server.properties on port ${parsedPort}.`, 'success');
      closeSettings();
      await loadStatus();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      const errMsg = getErrorMessage(err, 'Failed to update server.properties.');
      setErrorMessage(errMsg);
      pushActivity('Save Failed', errMsg, 'error');
    } finally {
      setSavingProps(false);
    }
  };

  const isRunning = serverStatus === 'running';
  const isBusy = Boolean(busyAction);
  const hasInstalledVersion = Boolean(serverInfo.version && serverInfo.version !== 'Not installed');
  const requiredJava = getRequiredJavaVersion(hasInstalledVersion ? serverInfo.version : '26.4');
  const trackLabel = getVersionTrackLabel(hasInstalledVersion ? serverInfo.version : '26.4');
  const portGuardClear = Number(serverInfo.port) !== 4321;

  return (
    <Container fluid className="py-2">
      <div
        className="p-3 mb-4 rounded"
        style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }}
      >
        <div className="d-flex flex-wrap justify-content-between align-items-center gap-3">
          <div className="d-flex flex-wrap align-items-center gap-3">
            <h1 className="h2 mb-0 d-flex align-items-center gap-2">
              <FaServer aria-hidden="true" />
              <span>Server Control Center</span>
            </h1>
            <span className={`badge ${isRunning ? 'badge-running' : 'badge-stopped'}`}>
              {isRunning ? 'Running' : 'Stopped'}
            </span>
          </div>

          <div className="d-flex flex-wrap align-items-center gap-2">
            {isRunning ? (
              <Button
                type="button"
                className="btn-mc-danger"
                onClick={handleStopServer}
                disabled={isBusy}
              >
                <FaStop className="me-1" aria-hidden="true" />
                {busyAction === 'stop' ? 'Stopping...' : 'Stop'}
              </Button>
            ) : (
              <Button
                type="button"
                className="btn-mc-success"
                onClick={handleStartServer}
                disabled={isBusy}
              >
                <FaPlay className="me-1" aria-hidden="true" />
                {busyAction === 'start' ? 'Starting...' : 'Start'}
              </Button>
            )}
            <Button
              type="button"
              className="btn-mc-outline"
              onClick={handleRestartServer}
              disabled={isBusy}
            >
              <FaRedo className="me-1" aria-hidden="true" />
              {busyAction === 'restart' ? 'Restarting...' : 'Restart'}
            </Button>
            <Button
              type="button"
              className="btn-mc-outline"
              onClick={handleCreateBackup}
              disabled={isBusy}
            >
              <FaDatabase className="me-1" aria-hidden="true" />
              {busyAction === 'backup' ? 'Backing up...' : 'Create Backup'}
            </Button>
            <Button
              type="button"
              className="btn-mc-outline"
              onClick={() => navigate('/plugins')}
            >
              Manage Plugins
            </Button>
            <Button
              id="open-server-settings-btn"
              ref={settingsTriggerRef}
              type="button"
              className="btn-mc-primary"
              onClick={handleOpenSettings}
              disabled={isBusy}
              aria-expanded={showSettings}
              aria-controls={showSettings ? 'server-properties-panel' : undefined}
            >
              <FaCog className="me-1" aria-hidden="true" />
              Settings
            </Button>
            <Button
              type="button"
              className="btn-mc-outline"
              onClick={loadStatus}
              disabled={loading || isBusy}
              aria-label={loading ? 'Refreshing... server status' : 'Refresh server status'}
            >
              <FaSync className="me-1" aria-hidden="true" />
              {loading ? 'Refreshing...' : 'Refresh'}
            </Button>
            <Button
              type="button"
              className="btn-mc-secondary"
              onClick={() => navigate('/install')}
            >
              <FaPlusCircle className="me-1" aria-hidden="true" />
              Provision or Upgrade Server
            </Button>
          </div>
        </div>
      </div>

      <div role="status" aria-live="polite" className="mb-3">
        {statusMessage && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }}
          >
            {statusMessage}
          </div>
        )}
      </div>

      <div role="alert" aria-live="assertive" className="mb-3">
        {errorMessage && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#fef2f2', color: '#991b1b', border: '1px solid #991b1b' }}
          >
            {errorMessage}
          </div>
        )}
      </div>

      {offline && (
        <Card
          className="mc-warning-card mb-4"
          style={{ backgroundColor: '#fffbeb', color: '#78350f', border: '1px solid #78350f' }}
        >
          <Card.Body className="d-flex flex-wrap justify-content-between align-items-center gap-2">
            <div>
              <h2 className="h5 mb-1">Backend API Unreachable</h2>
              <p className="mb-0">Start the MC Server Wizard API and refresh to manage your server.</p>
            </div>
            <Button type="button" className="btn-mc-outline" onClick={loadStatus} disabled={loading}>
              Retry Connection
            </Button>
          </Card.Body>
        </Card>
      )}

      <Row className="g-3 mb-4">
        <Col sm={6} lg={3}>
          <Card
            className="mc-stat-tile h-100"
            style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }}
          >
            <Card.Body>
              <div className="small fw-semibold text-uppercase mb-1">Active Build</div>
              <div className="h4 mb-1">
                {serverInfo.version} ({serverInfo.jarType})
              </div>
              <div className="d-flex flex-wrap gap-2 mt-2">
                <span
                  className="badge"
                  style={{ backgroundColor: '#eff6ff', color: '#1e3a8a', border: '1px solid currentColor' }}
                >
                  {formatJavaLabel(requiredJava)}
                </span>
                <span
                  className="badge"
                  style={{ backgroundColor: '#f1f5f9', color: '#334155', border: '1px solid currentColor' }}
                >
                  {trackLabel}
                </span>
              </div>
            </Card.Body>
          </Card>
        </Col>

        <Col sm={6} lg={3}>
          <Card
            className="mc-stat-tile h-100"
            style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }}
          >
            <Card.Body>
              <div className="small fw-semibold text-uppercase mb-1">Heap Allocation</div>
              <div className="h4 mb-1">{serverInfo.memory}</div>
              <div className="small">JVM Xms/Xmx target</div>
            </Card.Body>
          </Card>
        </Col>

        <Col sm={6} lg={3}>
          <Card
            className="mc-stat-tile h-100"
            style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }}
          >
            <Card.Body>
              <div className="small fw-semibold text-uppercase mb-1">Network Port</div>
              <div className="h4 mb-1">{serverInfo.port}</div>
              <div className="small">Port 4321 reserved for console</div>
            </Card.Body>
          </Card>
        </Col>

        <Col sm={6} lg={3}>
          <Card
            className="mc-stat-tile h-100"
            style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }}
          >
            <Card.Body>
              <div className="small fw-semibold text-uppercase mb-1">Plugins & World</div>
              <div className="h4 mb-1">{serverInfo.plugins} plugins</div>
              <div className="small">World: {serverInfo.world}</div>
            </Card.Body>
          </Card>
        </Col>
      </Row>

      <Card className="mb-4">
        <Card.Header>
          <h2 className="h5 mb-0">Readiness Checklist</h2>
        </Card.Header>
        <Card.Body>
          <Row className="g-3">
            <Col sm={6} lg={3}>
              <div
                className="p-2 rounded d-flex align-items-center justify-content-between"
                style={
                  serverInfo.jarInstalled
                    ? { backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }
                    : { backgroundColor: '#fffbeb', color: '#78350f', border: '1px solid #78350f' }
                }
              >
                <span className="fw-semibold">
                  {serverInfo.jarInstalled ? (
                    <FaCheckCircle className="me-2" aria-hidden="true" />
                  ) : (
                    <FaExclamationTriangle className="me-2" aria-hidden="true" />
                  )}
                  JAR Installed
                </span>
                <span>{serverInfo.jarInstalled ? 'Ready' : 'Missing'}</span>
              </div>
            </Col>
            <Col sm={6} lg={3}>
              <div
                className="p-2 rounded d-flex align-items-center justify-content-between"
                style={
                  serverInfo.eulaAccepted
                    ? { backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }
                    : { backgroundColor: '#fffbeb', color: '#78350f', border: '1px solid #78350f' }
                }
              >
                <span className="fw-semibold">
                  {serverInfo.eulaAccepted ? (
                    <FaCheckCircle className="me-2" aria-hidden="true" />
                  ) : (
                    <FaExclamationTriangle className="me-2" aria-hidden="true" />
                  )}
                  EULA Accepted
                </span>
                {serverInfo.eulaAccepted ? (
                  <span>Accepted</span>
                ) : (
                  <Button
                    type="button"
                    className="btn-mc-primary btn-sm"
                    onClick={handleAcceptEula}
                    disabled={isBusy}
                    aria-label={busyAction === 'eula' ? 'Saving... Minecraft EULA' : 'Accept EULA for Minecraft server'}
                  >
                    {busyAction === 'eula' ? 'Saving...' : 'Accept EULA'}
                  </Button>
                )}
              </div>
            </Col>
            <Col sm={6} lg={3}>
              <div
                className="p-2 rounded d-flex align-items-center justify-content-between"
                style={{ backgroundColor: '#eff6ff', color: '#1e3a8a', border: '1px solid currentColor' }}
              >
                <span className="fw-semibold">Required Java</span>
                <span>{formatJavaLabel(requiredJava)}</span>
              </div>
            </Col>
            <Col sm={6} lg={3}>
              <div
                className="p-2 rounded d-flex align-items-center justify-content-between"
                style={
                  portGuardClear
                    ? { backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }
                    : { backgroundColor: '#fef2f2', color: '#991b1b', border: '1px solid #991b1b' }
                }
              >
                <span className="fw-semibold">Port Guard</span>
                <span>{portGuardClear ? '4321 blocked' : 'Port 4321 conflict'}</span>
              </div>
            </Col>
          </Row>
        </Card.Body>
      </Card>

      {showSettings && (
        <Card
          ref={settingsDialogRef}
          id="server-properties-panel"
          role="dialog"
          aria-modal="true"
          aria-busy={loadingProps || savingProps}
          aria-labelledby="server-properties-title"
          tabIndex={-1}
          className="mb-4"
          style={{ backgroundColor: '#ffffff', color: '#0f172a', border: '2px solid currentColor' }}
        >
          <Card.Header className="d-flex flex-wrap justify-content-between align-items-center gap-2">
            <h2 id="server-properties-title" className="h5 mb-0">
              Server Properties Editor (server.properties)
            </h2>
            <Button
              type="button"
              className="btn-mc-outline btn-sm"
              onClick={closeSettings}
              disabled={savingProps}
              aria-label="Close (Esc) settings"
            >
              <FaTimes className="me-1" aria-hidden="true" />
              Close (Esc)
            </Button>
          </Card.Header>
          <Card.Body>
            {loadingProps ? (
              <p className="mb-0">Loading server.properties...</p>
            ) : (
              <Form onSubmit={handleSaveSettings}>
                <div className="mb-4">
                  <div className="small fw-semibold mb-2">Quick Presets</div>
                  <div className="d-flex flex-wrap gap-2">
                    {PROPERTY_PRESETS.map((preset) => (
                      <Button
                        key={preset.name}
                        type="button"
                        className="btn-mc-outline btn-sm"
                        onClick={() => handleApplyPreset(preset)}
                        disabled={savingProps}
                      >
                        {preset.name}
                      </Button>
                    ))}
                  </div>
                </div>

                <h3 className="h6 fw-bold mb-3">Network & Access</h3>
                <Row className="g-3 mb-4">
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-server-port">Server Port (server-port)</Form.Label>
                      <Form.Control
                        ref={settingsFirstInputRef}
                        id="prop-server-port"
                        type="number"
                        min={1024}
                        max={65535}
                        value={properties['server-port']}
                        onChange={(e) => handlePropertyChange('server-port', e.target.value)}
                        isInvalid={Boolean(portValidationError)}
                        required
                      />
                      {portValidationError && (
                        <div
                          className="mt-2 small fw-semibold"
                          style={{
                            backgroundColor: '#fef2f2',
                            color: '#991b1b',
                            border: '1px solid #991b1b',
                            borderRadius: '0.375rem',
                            padding: '0.375rem 0.625rem',
                          }}
                        >
                          {portValidationError}
                        </div>
                      )}
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-max-players">Max Players (max-players)</Form.Label>
                      <Form.Control
                        id="prop-max-players"
                        type="number"
                        min={1}
                        max={100000}
                        value={properties['max-players']}
                        onChange={(e) => handlePropertyChange('max-players', e.target.value)}
                        required
                      />
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-online-mode">Online Mode (online-mode)</Form.Label>
                      <Form.Select
                        id="prop-online-mode"
                        value={properties['online-mode']}
                        onChange={(e) => handlePropertyChange('online-mode', e.target.value)}
                      >
                        <option value="true">true</option>
                        <option value="false">false</option>
                      </Form.Select>
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-motd">Message of the Day (motd)</Form.Label>
                      <Form.Control
                        id="prop-motd"
                        type="text"
                        maxLength={512}
                        value={properties.motd}
                        onChange={(e) => handlePropertyChange('motd', e.target.value)}
                      />
                    </Form.Group>
                  </Col>
                </Row>

                <h3 className="h6 fw-bold mb-3">World & Simulation</h3>
                <Row className="g-3">
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-gamemode">Gamemode (gamemode)</Form.Label>
                      <Form.Select
                        id="prop-gamemode"
                        value={properties.gamemode}
                        onChange={(e) => handlePropertyChange('gamemode', e.target.value)}
                      >
                        <option value="survival">survival</option>
                        <option value="creative">creative</option>
                        <option value="adventure">adventure</option>
                        <option value="spectator">spectator</option>
                      </Form.Select>
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-difficulty">Difficulty (difficulty)</Form.Label>
                      <Form.Select
                        id="prop-difficulty"
                        value={properties.difficulty}
                        onChange={(e) => handlePropertyChange('difficulty', e.target.value)}
                      >
                        <option value="peaceful">peaceful</option>
                        <option value="easy">easy</option>
                        <option value="normal">normal</option>
                        <option value="hard">hard</option>
                      </Form.Select>
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-view-distance">View Distance (view-distance)</Form.Label>
                      <Form.Control
                        id="prop-view-distance"
                        type="number"
                        min={2}
                        max={32}
                        value={properties['view-distance']}
                        onChange={(e) => handlePropertyChange('view-distance', e.target.value)}
                        required
                      />
                    </Form.Group>
                  </Col>
                  <Col md={6}>
                    <Form.Group>
                      <Form.Label htmlFor="prop-simulation-distance">
                        Simulation Distance (simulation-distance)
                      </Form.Label>
                      <Form.Control
                        id="prop-simulation-distance"
                        type="number"
                        min={2}
                        max={32}
                        value={properties['simulation-distance']}
                        onChange={(e) => handlePropertyChange('simulation-distance', e.target.value)}
                        required
                      />
                    </Form.Group>
                  </Col>
                </Row>
                <div className="d-flex justify-content-end gap-2 mt-4">
                  <Button type="button" className="btn-mc-outline" onClick={closeSettings} disabled={savingProps}>
                    Cancel
                  </Button>
                  <Button type="submit" className="btn-mc-primary" disabled={savingProps || Boolean(portValidationError)}>
                    <FaSave className="me-2" aria-hidden="true" />
                    {savingProps ? 'Saving...' : 'Save Properties'}
                  </Button>
                </div>
              </Form>
            )}
          </Card.Body>
        </Card>
      )}

      <Row>
        <Col>
          <Card>
            <Card.Header className="d-flex justify-content-between align-items-center">
              <h2 className="h5 mb-0">Recent Activity</h2>
              <Button
                type="button"
                className="btn-mc-outline btn-sm"
                onClick={() => setActivityLog([])}
                disabled={activityLog.length === 0}
              >
                <FaTrash className="me-1" aria-hidden="true" />
                Clear Log
              </Button>
            </Card.Header>
            <Card.Body>
              {activityLog.length === 0 ? (
                <p className="mb-0">No recent activity recorded.</p>
              ) : (
                <ListGroup variant="flush">
                  {activityLog.map((item) => (
                    <ListGroup.Item
                      key={item.id}
                      className="d-flex flex-wrap justify-content-between align-items-center gap-2"
                    >
                      <div>
                        <span className="fw-semibold me-2">[{item.timestamp}]</span>
                        <span className="fw-semibold me-2">{item.action}:</span>
                        <span>{item.detail}</span>
                      </div>
                      <span
                        className="badge"
                        style={
                          item.level === 'error'
                            ? { backgroundColor: '#fef2f2', color: '#991b1b', border: '1px solid #991b1b' }
                            : item.level === 'success'
                              ? { backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }
                              : { backgroundColor: '#f1f5f9', color: '#334155', border: '1px solid #cbd5e1' }
                        }
                      >
                        {item.level}
                      </span>
                    </ListGroup.Item>
                  ))}
                </ListGroup>
              )}
            </Card.Body>
          </Card>
        </Col>
      </Row>
    </Container>
  );
};

export default ServerDashboard;
