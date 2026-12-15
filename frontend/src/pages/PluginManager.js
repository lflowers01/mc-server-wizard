import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  FaPlug,
  FaSearch,
  FaSync,
  FaDownload,
  FaPowerOff,
  FaTrash,
  FaCheckCircle,
  FaPauseCircle,
  FaLayerGroup,
} from 'react-icons/fa';
import {
  searchPlugins,
  listPlugins,
  installPlugin,
  togglePlugin,
  deletePlugin,
  updatePlugins,
} from '../api/client';

const QUICK_PRESETS = ['WorldEdit', 'LuckPerms', 'Vault', 'EssentialsX', 'CoreProtect'];
const SOURCE_FILTERS = ['All', 'Spigot', 'Bukkit'];
const STATUS_FILTERS = ['All', 'Enabled', 'Disabled'];

const extractList = (payload, keys) => {
  if (Array.isArray(payload)) return payload;
  if (!payload || typeof payload !== 'object') return [];
  for (const key of keys) {
    if (Array.isArray(payload[key])) return payload[key];
  }
  if (payload.data && typeof payload.data === 'object') {
    for (const key of keys) {
      if (Array.isArray(payload.data[key])) return payload.data[key];
    }
    if (Array.isArray(payload.data)) return payload.data;
  }
  return [];
};

const formatBytes = (bytes) => {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes <= 0) return 'N/A';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

const normalizePlugin = (item, idx) => {
  if (typeof item === 'string') {
    const isDisabled = item.endsWith('.disabled');
    const rawStem = item.replace(/\.disabled$/i, '').replace(/\.jar$/i, '');
    const cleanName = rawStem.split('~')[0];
    return {
      id: `${rawStem || cleanName}-${idx}`,
      name: cleanName,
      filename: item,
      actionId: rawStem || cleanName,
      version: 'installed',
      type: 'spigot',
      slug: null,
      sizeBytes: 0,
      enabled: !isDisabled,
    };
  }
  const filename = String(item?.filename || item?.file || '');
  const fileStem = filename ? filename.replace(/\.disabled$/i, '').replace(/\.jar$/i, '') : '';
  const enabled =
    typeof item?.enabled === 'boolean'
      ? item.enabled
      : item?.status
        ? String(item.status).toLowerCase() !== 'disabled'
        : !filename.endsWith('.disabled');
  const name = item?.name || item?.plugin_name || fileStem.split('~')[0] || `Plugin-${idx + 1}`;
  const actionId = fileStem || item?.plugin_name || name;
  const rawSize = item?.size_bytes ?? item?.file_size ?? item?.size ?? 0;
  return {
    id: item?.id ?? `${fileStem || name}-${idx}`,
    name,
    filename,
    actionId,
    version: item?.version || item?.version_id || 'latest',
    type: item?.type || item?.source || 'spigot',
    slug: item?.slug || null,
    sizeBytes: typeof rawSize === 'number' ? rawSize : Number(rawSize) || 0,
    enabled,
  };
};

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

const matchesSourceFilter = (plugin, filter) => {
  if (filter === 'All') return true;
  const rawType = String(plugin?.type || '').toLowerCase();
  if (filter === 'Bukkit') return rawType === 'bukkit' || rawType === 'craftbukkit';
  return rawType === filter.toLowerCase();
};

const PluginManager = () => {
  const [plugins, setPlugins] = useState([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [searchResults, setSearchResults] = useState([]);
  const [hasSearched, setHasSearched] = useState(false);
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [busyKey, setBusyKey] = useState('');
  const [statusMessage, setStatusMessage] = useState('');
  const [errorMessage, setErrorMessage] = useState('');
  const [offline, setOffline] = useState(false);

  const loadInstalledPlugins = useCallback(async () => {
    setLoading(true);
    setErrorMessage('');
    try {
      const res = await listPlugins();
      const raw = extractList(res, ['plugins', 'items', 'data']);
      setPlugins(raw.map(normalizePlugin));
      setOffline(false);
    } catch (err) {
      const offlineDetected = isOfflineError(err);
      setOffline(offlineDetected || !err?.response);
      setErrorMessage(getErrorMessage(err, 'Unable to load installed plugins.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadInstalledPlugins();
  }, [loadInstalledPlugins]);

  const runCatalogSearch = useCallback(async (rawQuery) => {
    const trimmed = String(rawQuery || '').trim();
    if (!trimmed) {
      setErrorMessage('Enter a plugin name to search.');
      setStatusMessage('');
      return;
    }
    setSearching(true);
    setErrorMessage('');
    setStatusMessage('');
    try {
      const res = await searchPlugins(trimmed);
      const raw = extractList(res, ['results', 'plugins', 'items', 'data']);
      const normalized = raw.map(normalizePlugin);
      setSearchResults(normalized);
      setHasSearched(true);
      setOffline(false);
      setStatusMessage(
        normalized.length > 0
          ? `Found ${normalized.length} plugin(s) matching "${trimmed}".`
          : `No plugins found matching "${trimmed}".`
      );
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Plugin search failed.'));
    } finally {
      setSearching(false);
    }
  }, []);

  const handleSearch = async (e) => {
    e.preventDefault();
    await runCatalogSearch(searchQuery);
  };

  const handlePresetClick = async (presetName) => {
    setSearchQuery(presetName);
    await runCatalogSearch(presetName);
  };

  const handleInstall = async (plugin) => {
    setBusyKey(`install:${plugin.name}`);
    setErrorMessage('');
    setStatusMessage('');
    try {
      await installPlugin({
        plugin_name: plugin.name,
        name: plugin.name,
        id: plugin.id,
        type: plugin.type,
        plugin_type: plugin.type,
        version: plugin.version,
        slug: plugin.slug,
      });
      setOffline(false);
      setStatusMessage(`Installed ${plugin.name}.`);
      await loadInstalledPlugins();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, `Failed to install ${plugin.name}.`));
    } finally {
      setBusyKey('');
    }
  };

  const handleToggle = async (plugin) => {
    const targetId = plugin.actionId || plugin.name;
    setBusyKey(`toggle:${targetId}`);
    setErrorMessage('');
    setStatusMessage('');
    try {
      await togglePlugin(targetId);
      const nextEnabled = !plugin.enabled;
      setPlugins((prev) =>
        prev.map((item) =>
          (item.actionId || item.name) === targetId ? { ...item, enabled: nextEnabled } : item
        )
      );
      setOffline(false);
      setStatusMessage(`${nextEnabled ? 'Enabled' : 'Disabled'} ${plugin.name}.`);
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, `Failed to toggle ${plugin.name}.`));
    } finally {
      setBusyKey('');
    }
  };

  const handleDelete = async (plugin) => {
    const targetId = plugin.actionId || plugin.name;
    setBusyKey(`delete:${targetId}`);
    setErrorMessage('');
    setStatusMessage('');
    try {
      await deletePlugin(targetId);
      setPlugins((prev) => prev.filter((item) => (item.actionId || item.name) !== targetId));
      setOffline(false);
      setStatusMessage(`Deleted ${plugin.name}.`);
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, `Failed to delete ${plugin.name}.`));
    } finally {
      setBusyKey('');
    }
  };

  const handleUpdateAll = async () => {
    setBusyKey('update-all');
    setErrorMessage('');
    setStatusMessage('');
    try {
      const res = await updatePlugins();
      setOffline(false);
      setStatusMessage(res?.message || 'Checked and updated installed plugins.');
      await loadInstalledPlugins();
    } catch (err) {
      if (isOfflineError(err) || !err?.response) setOffline(true);
      setErrorMessage(getErrorMessage(err, 'Failed to update plugins.'));
    } finally {
      setBusyKey('');
    }
  };

  const enabledCount = useMemo(() => plugins.filter((p) => p.enabled).length, [plugins]);
  const disabledCount = plugins.length - enabledCount;

  const filteredSearchResults = useMemo(
    () => searchResults.filter((item) => matchesSourceFilter(item, sourceFilter)),
    [searchResults, sourceFilter]
  );

  const filteredInstalledPlugins = useMemo(
    () =>
      plugins.filter((item) => {
        if (!matchesSourceFilter(item, sourceFilter)) return false;
        if (statusFilter === 'Enabled') return Boolean(item.enabled);
        if (statusFilter === 'Disabled') return !item.enabled;
        return true;
      }),
    [plugins, sourceFilter, statusFilter]
  );

  return (
    <div className="container-fluid py-2">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-4">
        <div>
          <h1 className="h2 mb-1 d-flex align-items-center gap-2">
            <FaPlug aria-hidden="true" />
            <span>Plugin Manager</span>
          </h1>
          <p className="mb-0" style={{ backgroundColor: '#f8fafc', color: '#0f172a' }}>
            Search, install, and toggle workspace JAR plugins for Minecraft 26.4 (Java 25) and 1.21.11 (Java 21).
          </p>
        </div>
        <div className="d-flex flex-wrap gap-2">
          <button
            type="button"
            className="btn btn-mc-outline"
            onClick={loadInstalledPlugins}
            disabled={loading}
            aria-label={loading ? 'Refreshing... installed plugins' : 'Refresh installed plugins'}
          >
            <FaSync className="me-2" aria-hidden="true" />
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
          <button
            type="button"
            className="btn btn-mc-success"
            onClick={handleUpdateAll}
            disabled={busyKey === 'update-all'}
            aria-label={busyKey === 'update-all' ? 'Updating... all plugins' : 'Update All plugins'}
          >
            <FaSync className="me-2" aria-hidden="true" />
            {busyKey === 'update-all' ? 'Updating...' : 'Update All'}
          </button>
        </div>
      </div>

      <section aria-label="Plugin summary telemetry" className="row g-3 mb-4">
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#0f172a', color: '#f8fafc', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#0f172a', color: '#f8fafc' }}>
                Installed Total
              </div>
              <div
                className="fs-3 fw-bold"
                style={{ backgroundColor: '#0f172a', color: '#f8fafc', fontVariantNumeric: 'tabular-nums' }}
              >
                {plugins.length}
              </div>
            </div>
            <FaLayerGroup size={22} aria-hidden="true" />
          </div>
        </div>
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#ecfdf5', color: '#065f46', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#ecfdf5', color: '#065f46' }}>
                Active Enabled
              </div>
              <div
                className="fs-3 fw-bold"
                style={{ backgroundColor: '#ecfdf5', color: '#065f46', fontVariantNumeric: 'tabular-nums' }}
              >
                {enabledCount}
              </div>
            </div>
            <FaCheckCircle size={22} aria-hidden="true" />
          </div>
        </div>
        <div className="col-md-4">
          <div
            className="p-3 rounded-3 h-100 d-flex justify-content-between align-items-center"
            style={{ backgroundColor: '#ffffff', color: '#334155', border: '1px solid currentColor' }}
          >
            <div>
              <div className="small fw-semibold" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
                Disabled
              </div>
              <div
                className="fs-3 fw-bold"
                style={{ backgroundColor: '#ffffff', color: '#0f172a', fontVariantNumeric: 'tabular-nums' }}
              >
                {disabledCount}
              </div>
            </div>
            <FaPauseCircle size={22} aria-hidden="true" />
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
                Could not connect to the MC Server Wizard API. Start the backend server and retry to manage plugins.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-mc-outline"
              onClick={loadInstalledPlugins}
              disabled={loading}
              aria-label="Retry Connection to plugin backend"
            >
              Retry Connection
            </button>
          </div>
        </section>
      )}

      <div className="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-4">
        <div className="d-flex flex-wrap align-items-center gap-2" role="group" aria-label="Quick search presets">
          <span className="fw-semibold small" style={{ backgroundColor: '#f8fafc', color: '#334155' }}>
            Quick Search:
          </span>
          {QUICK_PRESETS.map((preset) => (
            <button
              key={preset}
              type="button"
              className="btn btn-outline-secondary btn-sm"
              onClick={() => handlePresetClick(preset)}
              disabled={searching}
              aria-label={`Quick search ${preset}`}
            >
              {preset}
            </button>
          ))}
        </div>

        <div className="d-flex flex-wrap align-items-center gap-3">
          <div className="d-flex flex-wrap align-items-center gap-2" role="group" aria-label="Filter plugins by source">
            <span className="fw-semibold small" style={{ backgroundColor: '#f8fafc', color: '#334155' }}>
              Source:
            </span>
            {SOURCE_FILTERS.map((source) => {
              const active = sourceFilter === source;
              return (
                <button
                  key={source}
                  type="button"
                  className={`btn btn-sm ${active ? 'btn-mc-primary' : 'btn-mc-outline'}`}
                  onClick={() => setSourceFilter(source)}
                  aria-pressed={active}
                >
                  {source}
                </button>
              );
            })}
          </div>
          <div className="d-flex flex-wrap align-items-center gap-2" role="group" aria-label="Filter plugins by state">
            <span className="fw-semibold small" style={{ backgroundColor: '#f8fafc', color: '#334155' }}>
              State:
            </span>
            {STATUS_FILTERS.map((st) => {
              const active = statusFilter === st;
              return (
                <button
                  key={st}
                  type="button"
                  className={`btn btn-sm ${active ? 'btn-mc-primary' : 'btn-mc-outline'}`}
                  onClick={() => setStatusFilter(st)}
                  aria-pressed={active}
                >
                  {st}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      <div className="row g-4 align-items-start">
        <div className="col-xl-5">
          <section className="card" aria-labelledby="plugin-search-heading">
            <div className="card-header d-flex justify-content-between align-items-center">
              <h2 id="plugin-search-heading" className="h5 mb-0">
                Catalog Search Results
              </h2>
              <span
                className="badge"
                style={{ backgroundColor: '#0f172a', color: '#f8fafc', fontVariantNumeric: 'tabular-nums' }}
              >
                {filteredSearchResults.length} shown
              </span>
            </div>
            <div className="card-body">
              <form onSubmit={handleSearch} className="row g-2 align-items-end">
                <div className="col-sm-8">
                  <label htmlFor="plugin-search-input" className="form-label fw-semibold">
                    Plugin Name
                  </label>
                  <input
                    id="plugin-search-input"
                    type="search"
                    className="form-control"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="e.g. WorldEdit, LuckPerms, Vault"
                    autoComplete="off"
                  />
                </div>
                <div className="col-sm-4 d-grid">
                  <button
                    type="submit"
                    className="btn btn-mc-primary"
                    disabled={searching}
                    aria-label={searching ? 'Searching... plugins' : 'Search plugins'}
                  >
                    <FaSearch className="me-2" aria-hidden="true" />
                    {searching ? 'Searching...' : 'Search'}
                  </button>
                </div>
              </form>

              <div className="mt-4">
                {!hasSearched ? (
                  <p className="mb-0" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
                    Enter a plugin name or select a quick-search preset to query the catalog.
                  </p>
                ) : filteredSearchResults.length === 0 ? (
                  <p className="mb-0" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
                    No matching plugins found for source filter {sourceFilter}.
                  </p>
                ) : (
                  <div className="table-responsive">
                    <table className="table table-hover align-middle mb-0" aria-label="Plugin search results">
                      <thead>
                        <tr>
                          <th scope="col">Plugin</th>
                          <th scope="col">Type</th>
                          <th scope="col">Version</th>
                          <th scope="col" className="text-end">Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filteredSearchResults.map((result) => (
                          <tr key={`${result.type}-${result.id}-${result.name}`}>
                            <td className="fw-semibold">{result.name}</td>
                            <td>{result.type}</td>
                            <td style={{ backgroundColor: '#ffffff', color: '#0f172a', fontVariantNumeric: 'tabular-nums' }}>
                              {result.version}
                            </td>
                            <td className="text-end">
                              <button
                                type="button"
                                className="btn btn-mc-success btn-sm"
                                onClick={() => handleInstall(result)}
                                disabled={busyKey === `install:${result.name}`}
                                aria-label={busyKey === `install:${result.name}` ? `Installing... ${result.name}` : `Install ${result.name}`}
                              >
                                <FaDownload className="me-1" aria-hidden="true" />
                                {busyKey === `install:${result.name}` ? 'Installing...' : 'Install'}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          </section>
        </div>

        <div className="col-xl-7">
          <section className="card" aria-labelledby="installed-plugins-heading">
            <div className="card-header d-flex justify-content-between align-items-center">
              <h2 id="installed-plugins-heading" className="h5 mb-0">
                Installed Workspace Plugins
              </h2>
              <span
                className="badge badge-running"
                aria-label={`${filteredInstalledPlugins.length} installed plugins shown`}
                style={{ backgroundColor: '#065f46', color: '#ffffff', fontVariantNumeric: 'tabular-nums' }}
              >
                {filteredInstalledPlugins.length} of {plugins.length}
              </span>
            </div>
            <div className="card-body">
              {loading ? (
                <p className="mb-0">Loading installed plugins...</p>
              ) : filteredInstalledPlugins.length === 0 ? (
                <p className="mb-0" style={{ backgroundColor: '#ffffff', color: '#334155' }}>
                  {plugins.length > 0
                    ? `No installed plugins match the selected filters (source: ${sourceFilter}, state: ${statusFilter}).`
                    : offline
                      ? 'Installed plugins are unavailable while offline.'
                      : 'No plugins installed yet. Search the catalog on the left to install one.'}
                </p>
              ) : (
                <div className="table-responsive">
                  <table className="table table-hover align-middle mb-0" aria-label="Installed plugins">
                    <thead>
                      <tr>
                        <th scope="col">Name</th>
                        <th scope="col">Version</th>
                        <th scope="col">Type</th>
                        <th scope="col">Size</th>
                        <th scope="col">Status</th>
                        <th scope="col" className="text-end">Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredInstalledPlugins.map((p) => (
                        <tr key={`${p.id}-${p.actionId || p.name}`}>
                          <td className="fw-semibold">{p.name}</td>
                          <td style={{ backgroundColor: '#ffffff', color: '#0f172a', fontVariantNumeric: 'tabular-nums' }}>
                            {p.version}
                          </td>
                          <td>{p.type}</td>
                          <td style={{ backgroundColor: '#ffffff', color: '#334155', fontVariantNumeric: 'tabular-nums' }}>
                            {formatBytes(p.sizeBytes)}
                          </td>
                          <td>
                            <span className={`badge ${p.enabled ? 'badge-running' : 'badge-stopped'}`}>
                              {p.enabled ? 'Enabled' : 'Disabled'}
                            </span>
                          </td>
                          <td className="text-end">
                            <div className="d-inline-flex flex-wrap justify-content-end gap-2">
                              <button
                                type="button"
                                className="btn btn-mc-outline btn-sm"
                                onClick={() => handleToggle(p)}
                                disabled={busyKey === `toggle:${p.actionId || p.name}`}
                                aria-label={`${p.enabled ? 'Disable' : 'Enable'} ${p.name}`}
                              >
                                <FaPowerOff className="me-1" aria-hidden="true" />
                                {p.enabled ? 'Disable' : 'Enable'}
                              </button>
                              <button
                                type="button"
                                className="btn btn-mc-danger btn-sm"
                                onClick={() => handleDelete(p)}
                                disabled={busyKey === `delete:${p.actionId || p.name}`}
                                aria-label={`Delete ${p.name}`}
                              >
                                <FaTrash className="me-1" aria-hidden="true" />
                                Delete
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
};

export default PluginManager;
