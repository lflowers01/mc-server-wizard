import React, { useState, useEffect, useMemo } from 'react';
import {
  Card,
  Button,
  Form,
  Container,
  Row,
  Col,
  ProgressBar,
} from 'react-bootstrap';
import { FaCogs, FaDownload, FaServer, FaTerminal } from 'react-icons/fa';
import {
  fetchVersions,
  installServer,
  LATEST_MC_VERSIONS,
  getRequiredJavaVersion,
  getVersionTrackLabel,
} from '../api/client';

const FALLBACK_VERSIONS = LATEST_MC_VERSIONS;
const FALLBACK_JAR_TYPES = ['Paper', 'Purpur', 'Pufferfish', 'Spigot', 'CraftBukkit', 'Vanilla'];
const MEMORY_PRESETS = [2, 4, 8, 16, 32, 64];
const formatJavaLabel = (ver) => ([8, 17, 21, 25].includes(Number(ver)) ? `Java ${ver} LTS` : `Java ${ver}`);

const VERSION_TRACKS = [
  { id: 'all', label: 'All Versions' },
  { id: '26x', label: '2026 Drops (26.x)' },
  { id: '1.21', label: '1.21 Series' },
  { id: 'legacy', label: '1.20 & Older' },
];

const ENGINE_CATALOG = {
  Paper: {
    summary: 'Recommended for 26.4 and plugins with async chunk performance.',
    compatibility: 'Supports Bukkit/Spigot plugins across 1.16.5 through 26.4.',
  },
  Purpur: {
    summary: 'Paper fork with expanded gameplay and entity configuration.',
    compatibility: 'Requires Minecraft 1.14 or newer; recommended for 26.4 and plugins.',
  },
  Pufferfish: {
    summary: 'High-throughput Paper fork tuned for large player counts.',
    compatibility: 'Supported on Minecraft 1.17 through 1.21.11 (select Paper or Purpur for 26.x).',
  },
  Spigot: {
    summary: 'Classic Bukkit plugin API server for custom server plugins.',
    compatibility: 'Wide plugin compatibility across legacy and current releases.',
  },
  CraftBukkit: {
    summary: 'Reference Bukkit server implementation without Spigot patches.',
    compatibility: 'Best reserved for legacy Bukkit compatibility testing.',
  },
  Craftbukkit: {
    summary: 'Reference Bukkit server implementation without Spigot patches.',
    compatibility: 'Best reserved for legacy Bukkit compatibility testing.',
  },
  Vanilla: {
    summary: 'Official Mojang server JAR with unmodified gameplay.',
    compatibility: 'Runs without Bukkit or Spigot plugins.',
  },
};

const matchesVersionTrack = (version, trackId) => {
  const parts = String(version || '').trim().split('.').map((part) => parseInt(part, 10));
  const major = parts[0];
  const minor = parts[1] || 0;
  if (trackId === 'all') return true;
  if (trackId === '26x') return major >= 26;
  if (trackId === '1.21') return major === 1 && minor === 21;
  if (trackId === 'legacy') return major === 1 && minor <= 20;
  return true;
};

const isVersionAtLeast = (version, targetMajor, targetMinor, targetPatch = 0) => {
  const parts = String(version || '').trim().split('.').map((part) => parseInt(part, 10));
  const major = parts[0] || 0;
  const minor = parts[1] || 0;
  const patch = parts[2] || 0;
  if (major !== targetMajor) return major > targetMajor;
  if (minor !== targetMinor) return minor > targetMinor;
  return patch >= targetPatch;
};

const getEngineCompatibilityError = (engine, version) => {
  if (engine === 'Pufferfish' && isVersionAtLeast(version, 26, 0, 0)) {
    return 'Pufferfish is supported on Minecraft 1.17 through 1.21.11. Select Paper or Purpur for 26.x.';
  }
  if (engine === 'Pufferfish' && isVersionAtLeast(version, 1, 21, 12)) {
    return 'Pufferfish is supported on Minecraft 1.17 through 1.21.11.';
  }
  if (engine === 'Pufferfish' && !isVersionAtLeast(version, 1, 17, 0)) {
    return 'Pufferfish requires Minecraft 1.17 or newer.';
  }
  if (engine === 'Purpur' && !isVersionAtLeast(version, 1, 14, 0)) {
    return 'Purpur requires Minecraft 1.14 or newer.';
  }
  return '';
};

const getErrorMessage = (err, fallback) =>
  err?.response?.data?.detail || err?.response?.data?.message || err?.message || fallback;

const ServerInstallation = () => {
  const [versions, setVersions] = useState(FALLBACK_VERSIONS);
  const [jarTypes, setJarTypes] = useState(FALLBACK_JAR_TYPES);
  const [versionTrack, setVersionTrack] = useState('all');
  const [selectedVersion, setSelectedVersion] = useState(FALLBACK_VERSIONS[0]);
  const [jarType, setJarType] = useState('Paper');
  const [memory, setMemory] = useState(4);
  const [serverPort, setServerPort] = useState('25565');
  const [levelName, setLevelName] = useState('world');
  const [motd, setMotd] = useState('MC Server Wizard');
  const [enableGUI, setEnableGUI] = useState(false);
  const [acceptEula, setAcceptEula] = useState(false);
  const [isInstalling, setIsInstalling] = useState(false);
  const [installProgress, setInstallProgress] = useState(0);
  const [installMessage, setInstallMessage] = useState('');
  const [installError, setInstallError] = useState('');

  useEffect(() => {
    let active = true;
    const loadVersions = async () => {
      try {
        const res = await fetchVersions();
        if (!active) return;
        const data = res?.data && typeof res.data === 'object' ? res.data : res;
        const list = Array.isArray(data)
          ? data
          : Array.isArray(data?.versions)
            ? data.versions
            : FALLBACK_VERSIONS;
        const types = Array.isArray(data?.jar_types) && data.jar_types.length > 0
          ? data.jar_types
          : FALLBACK_JAR_TYPES;
        if (list.length > 0) {
          setVersions(list);
          setSelectedVersion(list[0]);
        }
        setJarTypes(types);
      } catch (err) {
        if (!active) return;
        setVersions(FALLBACK_VERSIONS);
        setSelectedVersion(FALLBACK_VERSIONS[0]);
      }
    };
    loadVersions();
    return () => {
      active = false;
    };
  }, []);

  const filteredVersions = useMemo(() => {
    const matches = versions.filter((ver) => matchesVersionTrack(ver, versionTrack));
    return matches.length > 0 ? matches : versions;
  }, [versions, versionTrack]);

  const handleTrackChange = (trackId) => {
    setVersionTrack(trackId);
    const matches = versions.filter((ver) => matchesVersionTrack(ver, trackId));
    if (matches.length > 0 && !matches.includes(selectedVersion)) {
      setSelectedVersion(matches[0]);
    }
  };

  const validatePortInput = (rawPort) => {
    const trimmed = String(rawPort).trim();
    if (!/^\d+$/.test(trimmed)) {
      return 'Server port must be a valid integer between 1024 and 65535.';
    }
    const parsed = Number(trimmed);
    if (parsed === 4321) {
      return 'Port 4321 is reserved and cannot be used for the Minecraft server.';
    }
    if (parsed < 1024 || parsed > 65535) {
      return 'Server port must be between 1024 and 65535.';
    }
    return '';
  };

  const handleInstall = async (e) => {
    e.preventDefault();
    setInstallError('');
    setInstallMessage('');

    if (!acceptEula) {
      setInstallError('You must explicitly accept the Minecraft EULA before installing.');
      return;
    }

    const portError = validatePortInput(serverPort);
    if (portError) {
      setInstallError(portError);
      return;
    }

    const engineError = getEngineCompatibilityError(jarType, selectedVersion);
    if (engineError) {
      setInstallError(engineError);
      return;
    }

    const parsedPort = Number(String(serverPort).trim());
    const cleanLevel = levelName.trim() || 'world';
    const cleanMotd = motd.trim() || `MC Server Wizard (${jarType} ${selectedVersion})`;

    setIsInstalling(true);
    setInstallProgress(20);
    setInstallMessage('Validating configuration and provisioning server...');

    try {
      const payload = {
        version: selectedVersion,
        jar_type: jarType,
        memory: Number(memory),
        port: parsedPort,
        eula_accepted: true,
        gui: Boolean(enableGUI),
        server_properties: {
          'server-port': parsedPort,
          'level-name': cleanLevel,
          motd: cleanMotd,
        },
      };
      setInstallProgress(60);
      const res = await installServer(payload);
      setInstallProgress(100);
      setInstallError('');
      const msg = res?.message || `Installation complete for ${jarType} ${selectedVersion}.`;
      setInstallMessage(msg);
    } catch (error) {
      setInstallProgress(0);
      setInstallMessage('');
      setInstallError(getErrorMessage(error, 'Installation failed. Please check settings and try again.'));
    } finally {
      setIsInstalling(false);
    }
  };

  const portValidationError = serverPort ? validatePortInput(serverPort) : '';
  const requiredJava = getRequiredJavaVersion(selectedVersion);
  const versionTrackLabel = getVersionTrackLabel(selectedVersion);
  const launchCommand = `java -Xms${memory}G -Xmx${memory}G -jar server.jar${enableGUI ? '' : ' nogui'}`;
  const cleanWorldPreview = levelName.trim() || 'world';
  const activeEngineWarning = getEngineCompatibilityError(jarType, selectedVersion);

  return (
    <Container fluid className="py-2">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-4">
        <div>
          <h1 className="h2 mb-1">Provision & Upgrade Server</h1>
          <p className="mb-0">Select a Minecraft release track, server engine, and JVM heap allocation.</p>
        </div>
        <div className="d-flex flex-wrap gap-2">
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
            {versionTrackLabel}
          </span>
        </div>
      </div>

      <div role="status" aria-live="polite" className="mb-3">
        {installMessage && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid #065f46' }}
          >
            {installMessage}
          </div>
        )}
      </div>

      <div role="alert" aria-live="assertive" className="mb-3">
        {installError && (
          <div
            className="alert mb-0"
            style={{ backgroundColor: '#fef2f2', color: '#991b1b', border: '1px solid #991b1b' }}
          >
            {installError}
          </div>
        )}
      </div>

      <Card className="mb-4">
        <Card.Header className="d-flex align-items-center">
          <FaCogs className="me-2" aria-hidden="true" />
          <h2 className="h5 mb-0">Server Configuration</h2>
        </Card.Header>
        <Card.Body>
          <Form onSubmit={handleInstall} noValidate>
            <div className="mb-3">
              <div className="small fw-semibold mb-2">Release Track Filter</div>
              <div className="d-flex flex-wrap gap-2">
                {VERSION_TRACKS.map((track) => {
                  const isActive = versionTrack === track.id;
                  return (
                    <Button
                      key={track.id}
                      type="button"
                      className={isActive ? 'btn-mc-primary btn-sm' : 'btn-mc-outline btn-sm'}
                      onClick={() => handleTrackChange(track.id)}
                      disabled={isInstalling}
                      aria-pressed={isActive}
                    >
                      {track.label}
                    </Button>
                  );
                })}
              </div>
            </div>

            <Row>
              <Col md={6}>
                <Form.Group className="mb-3">
                  <div className="d-flex justify-content-between align-items-center mb-1">
                    <Form.Label htmlFor="mc-version-select" className="mb-0">
                      Minecraft Version
                    </Form.Label>
                    <span
                      className="badge"
                      style={{ backgroundColor: '#eff6ff', color: '#1e3a8a', border: '1px solid currentColor' }}
                    >
                      {formatJavaLabel(requiredJava)}
                    </span>
                  </div>
                  <Form.Select
                    id="mc-version-select"
                    value={selectedVersion}
                    onChange={(e) => setSelectedVersion(e.target.value)}
                    disabled={isInstalling}
                  >
                    {filteredVersions.map((version) => (
                      <option key={version} value={version}>
                        {version} ({formatJavaLabel(getRequiredJavaVersion(version))})
                      </option>
                    ))}
                  </Form.Select>
                </Form.Group>

                <Form.Group className="mb-3">
                  <Form.Label htmlFor="server-type-select">Server Type</Form.Label>
                  <Form.Select
                    id="server-type-select"
                    value={jarType}
                    onChange={(e) => setJarType(e.target.value)}
                    disabled={isInstalling}
                  >
                    {jarTypes.map((type) => (
                      <option key={type} value={type}>
                        {type}
                      </option>
                    ))}
                  </Form.Select>
                </Form.Group>

                <Form.Group className="mb-3">
                  <Form.Label htmlFor="server-port-input">Server Port (1024-65535, 4321 reserved)</Form.Label>
                  <Form.Control
                    id="server-port-input"
                    type="number"
                    min={1024}
                    max={65535}
                    value={serverPort}
                    onChange={(e) => setServerPort(e.target.value)}
                    isInvalid={Boolean(portValidationError)}
                    disabled={isInstalling}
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
                <Form.Group className="mb-3">
                  <div className="d-flex justify-content-between align-items-center mb-1">
                    <Form.Label htmlFor="memory-range-input" className="mb-0">
                      Memory Allocation (GB)
                    </Form.Label>
                    <strong>{memory} GB</strong>
                  </div>
                  <Form.Range
                    id="memory-range-input"
                    min={1}
                    max={64}
                    value={memory}
                    aria-valuetext={`${memory} gigabytes`}
                    onChange={(e) => setMemory(parseInt(e.target.value, 10))}
                    disabled={isInstalling}
                  />
                  <div className="d-flex flex-wrap gap-2 mt-2">
                    {MEMORY_PRESETS.map((gb) => {
                      const active = memory === gb;
                      return (
                        <Button
                          key={gb}
                          type="button"
                          className={active ? 'btn-mc-primary btn-sm' : 'btn-mc-outline btn-sm'}
                          onClick={() => setMemory(gb)}
                          disabled={isInstalling}
                          aria-pressed={active}
                        >
                          {gb} GB
                        </Button>
                      );
                    })}
                  </div>
                </Form.Group>

                <Form.Group className="mb-3">
                  <Form.Label htmlFor="level-name-input">World Level Name</Form.Label>
                  <Form.Control
                    id="level-name-input"
                    type="text"
                    value={levelName}
                    onChange={(e) => setLevelName(e.target.value)}
                    maxLength={64}
                    disabled={isInstalling}
                  />
                </Form.Group>

                <Form.Group className="mb-3">
                  <Form.Label htmlFor="motd-input">Message of the Day (MOTD)</Form.Label>
                  <Form.Control
                    id="motd-input"
                    type="text"
                    value={motd}
                    onChange={(e) => setMotd(e.target.value)}
                    maxLength={128}
                    disabled={isInstalling}
                  />
                </Form.Group>
              </Col>
            </Row>

            {activeEngineWarning && (
              <div className="alert alert-warning mb-3 small fw-semibold">
                {activeEngineWarning}
              </div>
            )}

            <Row className="mt-2">
              <Col md={6} className="mb-2">
                <Form.Check
                  type="switch"
                  id="enable-gui"
                  label="Enable GUI (for older versions)"
                  checked={enableGUI}
                  onChange={(e) => setEnableGUI(e.target.checked)}
                  disabled={isInstalling}
                />
              </Col>
              <Col md={6} className="mb-2">
                <Form.Check
                  type="checkbox"
                  id="accept-eula"
                  label="I accept the Minecraft End User License Agreement (EULA)"
                  checked={acceptEula}
                  onChange={(e) => setAcceptEula(e.target.checked)}
                  disabled={isInstalling}
                  required
                />
              </Col>
            </Row>

            <div
              className="mc-cmd-preview mc-console p-3 rounded mt-3"
            >
              <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                <span className="fw-semibold d-inline-flex align-items-center gap-2">
                  <FaTerminal aria-hidden="true" />
                  Deployment Summary & Command Preview
                </span>
                <span className="small">
                  {jarType} {selectedVersion} | {formatJavaLabel(requiredJava)}
                </span>
              </div>
              <code className="d-block p-2 rounded mb-2">
                {launchCommand}
              </code>
              <div className="d-flex flex-wrap gap-4 small">
                <span>Target Port: {serverPort || '25565'}</span>
                <span>World: {cleanWorldPreview}</span>
                <span>EULA: {acceptEula ? 'Accepted' : 'Pending'}</span>
              </div>
            </div>

            <div className="d-grid">
              <Button
                type="submit"
                disabled={isInstalling}
                className="btn-mc-primary mt-3"
              >
                {isInstalling ? (
                  <>
                    <span
                      className="spinner-border spinner-border-sm me-2"
                      aria-hidden="true"
                    />
                    Installing...
                  </>
                ) : (
                  <>
                    <FaDownload className="me-2" aria-hidden="true" />
                    Install Server
                  </>
                )}
              </Button>
            </div>
          </Form>
        </Card.Body>
      </Card>

      {isInstalling && (
        <Card className="mb-4">
          <Card.Header>Installation Progress</Card.Header>
          <Card.Body>
            <ProgressBar
              now={installProgress}
              label={`${Math.round(installProgress)}%`}
              className="mb-2"
            />
            <p className="mb-0">Provisioning server files...</p>
          </Card.Body>
        </Card>
      )}

      <Card>
        <Card.Header className="d-flex align-items-center justify-content-between">
          <div className="d-flex align-items-center">
            <FaServer className="me-2" aria-hidden="true" />
            <h2 className="h5 mb-0">Server Engines</h2>
          </div>
          <span className="small">Click a card to select the server engine</span>
        </Card.Header>
        <Card.Body>
          <Row className="g-3">
            {jarTypes.map((type) => {
              const isActive = jarType === type;
              const details = ENGINE_CATALOG[type] || {
                summary: `${type} Minecraft server engine`,
                compatibility: 'Select to configure this server jar type.',
              };
              return (
                <Col md={4} key={type}>
                  <button
                    type="button"
                    onClick={() => setJarType(type)}
                    disabled={isInstalling}
                    aria-pressed={isActive}
                    className={`w-100 h-100 text-start p-3 rounded mc-engine-card ${isActive ? 'mc-engine-card-active' : ''}`}
                    style={
                      !isActive
                        ? { backgroundColor: '#ffffff', color: '#0f172a', border: '1px solid currentColor' }
                        : { backgroundColor: '#eff6ff', color: '#1e3a8a', border: '2px solid currentColor' }
                    }
                  >
                    <div className="d-flex justify-content-between align-items-center mb-1">
                      <h3 className="h5 mb-0">{type}</h3>
                      {isActive && (
                        <span className="badge badge-info">
                          Selected
                        </span>
                      )}
                    </div>
                    <p className="small mb-1 fw-semibold">{details.summary}</p>
                    <p className="small mb-0">{details.compatibility}</p>
                  </button>
                </Col>
              );
            })}
          </Row>
        </Card.Body>
      </Card>
    </Container>
  );
};

export default ServerInstallation;
