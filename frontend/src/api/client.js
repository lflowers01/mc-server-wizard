export const API_BASE_URL = (
  process.env.REACT_APP_API_URL || 'http://127.0.0.1:8000'
).replace(/\/+$/, '');

export const LATEST_MC_VERSIONS = [
  '26.4',
  '26.3',
  '26.2',
  '26.1.2',
  '26.1',
  '1.21.11',
  '1.21.10',
  '1.21.8',
  '1.21.5',
  '1.21.4',
  '1.21.1',
  '1.20.6',
  '1.20.4',
  '1.20.1',
  '1.19.4',
  '1.18.2',
  '1.17.1',
  '1.16.5',
];

export function getRequiredJavaVersion(mcVersion) {
  const raw = String(mcVersion || '').trim();
  const parts = raw.split('.').map((part) => parseInt(part, 10));
  const major = parts[0];
  const minor = parts[1] || 0;
  const patch = parts[2] || 0;

  if (Number.isNaN(major)) {
    return 25;
  }
  if (major >= 26) {
    return 25;
  }
  if (major === 1) {
    if (minor >= 21) {
      return 21;
    }
    if (minor === 20 && patch >= 5) {
      return 21;
    }
    if (minor >= 18) {
      return 17;
    }
    if (minor === 17) {
      return 16;
    }
    return 8;
  }
  return 21;
}

export function getVersionTrackLabel(mcVersion) {
  const raw = String(mcVersion || '').trim();
  const parts = raw.split('.').map((part) => parseInt(part, 10));
  const major = parts[0];
  const minor = parts[1] || 0;

  if (major >= 26) {
    return '2026 Drop (Java 25 LTS)';
  }
  if (major === 1 && minor === 21) {
    return '1.21 Release (Java 21 LTS)';
  }
  if (major === 1 && minor === 20) {
    return '1.20 Release';
  }
  return 'Legacy Release';
}

function extractErrorMessage(data, status) {
  if (data && typeof data === 'object') {
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail;
    }
    if (Array.isArray(data.detail) && data.detail.length > 0) {
      return data.detail
        .map((item) => {
          if (typeof item === 'string') {
            return item;
          }
          const loc = Array.isArray(item && item.loc)
            ? item.loc.filter((part) => part !== 'body').join('.')
            : '';
          const msg = (item && item.msg) || JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : msg;
        })
        .join('; ');
    }
    if (typeof data.message === 'string' && data.message.trim()) {
      return data.message;
    }
    if (typeof data.error === 'string' && data.error.trim()) {
      return data.error;
    }
  }
  return `Request failed with status ${status}`;
}

function isRouteMissing(err) {
  if (!err) {
    return false;
  }
  if (err.status === 405) {
    return true;
  }
  return Boolean(
    err.status === 404 &&
      err.data &&
      typeof err.data === 'object' &&
      err.data.detail === 'Not Found'
  );
}

async function requestJson(path, options = {}) {
  const { method = 'GET', body, headers = {}, signal } = options;
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const requestHeaders = { Accept: 'application/json', ...headers };
  const fetchInit = { method, headers: requestHeaders };

  if (signal) {
    fetchInit.signal = signal;
  }
  if (body !== undefined) {
    requestHeaders['Content-Type'] = 'application/json';
    fetchInit.body = typeof body === 'string' ? body : JSON.stringify(body);
  }

  const response = await fetch(`${API_BASE_URL}${normalizedPath}`, fetchInit);
  const rawText = await response.text();
  let data = null;

  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      data = { detail: rawText };
    }
  }

  if (!response.ok) {
    const error = new Error(extractErrorMessage(data, response.status));
    error.status = response.status;
    error.data = data;
    error.response = { status: response.status, data };
    throw error;
  }

  return data;
}

async function requestWithRouteFallbacks(attempts) {
  let lastErr = null;
  for (let i = 0; i < attempts.length; i += 1) {
    const [path, options] = attempts[i];
    try {
      return await requestJson(path, options);
    } catch (err) {
      lastErr = err;
      if (i < attempts.length - 1 && isRouteMissing(err)) {
        continue;
      }
      throw err;
    }
  }
  throw lastErr;
}

export async function fetchVersions(jarType) {
  const resolvedType =
    jarType && typeof jarType === 'object'
      ? jarType.jar_type || jarType.jarType
      : jarType;
  const query =
    typeof resolvedType === 'string' && resolvedType.trim()
      ? `?jar_type=${encodeURIComponent(resolvedType.trim())}`
      : '';
  return requestJson(`/api/versions${query}`);
}

export async function getServerStatus() {
  return requestJson('/api/server/status');
}

export async function installServer(
  config,
  jarType = 'Paper',
  memory = 4,
  gui = false,
  eulaAccepted = true
) {
  let payload;
  if (config && typeof config === 'object') {
    payload = { ...config };
    if (payload.jar_type === undefined && payload.jarType !== undefined) {
      payload.jar_type = payload.jarType;
      delete payload.jarType;
    }
    if (payload.gui === undefined && payload.enableGUI !== undefined) {
      payload.gui = Boolean(payload.enableGUI);
      delete payload.enableGUI;
    }
    if (payload.eula_accepted === undefined && payload.eulaAccepted !== undefined) {
      payload.eula_accepted = Boolean(payload.eulaAccepted);
      delete payload.eulaAccepted;
    }
  } else {
    payload = {
      version: String(config || ''),
      jar_type: jarType,
      memory,
      gui: Boolean(gui),
      eula_accepted: Boolean(eulaAccepted),
    };
  }
  return requestJson('/api/server/install', { method: 'POST', body: payload });
}

export async function startServer(options = {}) {
  const body = options && typeof options === 'object' ? options : {};
  return requestJson('/api/server/start', { method: 'POST', body });
}

export async function stopServer(options = {}) {
  const body = options && typeof options === 'object' ? options : {};
  return requestJson('/api/server/stop', { method: 'POST', body });
}

export async function getServerProperties() {
  return requestJson('/api/server/properties');
}

export async function updateServerProperties(properties) {
  const hasWrappedProps =
    properties &&
    typeof properties === 'object' &&
    properties.properties &&
    typeof properties.properties === 'object' &&
    !Array.isArray(properties.properties);
  const unwrapped = hasWrappedProps ? properties.properties : properties || {};
  const wrappedBody = { properties: unwrapped };

  try {
    return await requestWithRouteFallbacks([
      ['/api/server/properties', { method: 'PUT', body: wrappedBody }],
      ['/api/server/properties', { method: 'POST', body: wrappedBody }],
    ]);
  } catch (err) {
    if (
      !hasWrappedProps &&
      err &&
      (err.status === 400 || err.status === 422) &&
      String(err.message).includes("for 'properties'")
    ) {
      return requestWithRouteFallbacks([
        ['/api/server/properties', { method: 'PUT', body: unwrapped }],
        ['/api/server/properties', { method: 'POST', body: unwrapped }],
      ]);
    }
    throw err;
  }
}

export async function acceptEula(accepted = true) {
  const value =
    accepted && typeof accepted === 'object'
      ? Boolean(accepted.accepted)
      : Boolean(accepted);
  return requestWithRouteFallbacks([
    ['/api/server/eula', { method: 'POST', body: { accepted: value } }],
    ['/api/eula', { method: 'POST', body: { accepted: value } }],
  ]);
}

export async function searchPlugins(query) {
  const q =
    query && typeof query === 'object'
      ? String(query.query ?? '')
      : String(query ?? '');
  return requestWithRouteFallbacks([
    ['/api/plugins/search', { method: 'POST', body: { query: q } }],
    [`/api/plugins/search?query=${encodeURIComponent(q)}`, { method: 'GET' }],
  ]);
}

export async function listPlugins() {
  return requestWithRouteFallbacks([
    ['/api/plugins/list', { method: 'GET' }],
    ['/api/plugins', { method: 'GET' }],
  ]);
}

export async function installPlugin(plugin) {
  const body =
    plugin && typeof plugin === 'object'
      ? {
          ...plugin,
          plugin_name: plugin.plugin_name || plugin.name || '',
          plugin_type: plugin.plugin_type || plugin.type || plugin.source || 'spigot',
          version: plugin.version || undefined,
        }
      : { plugin_name: String(plugin ?? ''), plugin_type: 'spigot' };
  return requestJson('/api/plugins/install', { method: 'POST', body });
}

export async function togglePlugin(pluginName, enabled) {
  const isObj = pluginName && typeof pluginName === 'object';
  const name = isObj
    ? pluginName.plugin_name || pluginName.name || pluginName.filename || ''
    : String(pluginName ?? '');
  const enabledVal = isObj ? pluginName.enabled : enabled;
  const body = { plugin_name: name };
  if (enabledVal !== undefined) {
    body.enabled = Boolean(enabledVal);
  }
  return requestWithRouteFallbacks([
    ['/api/plugins/toggle', { method: 'POST', body }],
    [`/api/plugins/${encodeURIComponent(name)}/toggle`, { method: 'POST', body }],
    [`/api/plugins/${encodeURIComponent(name)}`, { method: 'PATCH', body }],
  ]);
}

export async function deletePlugin(pluginName) {
  const name =
    pluginName && typeof pluginName === 'object'
      ? pluginName.plugin_name || pluginName.name || pluginName.filename || ''
      : String(pluginName ?? '');
  return requestWithRouteFallbacks([
    [`/api/plugins/${encodeURIComponent(name)}`, { method: 'DELETE' }],
    ['/api/plugins/delete', { method: 'POST', body: { plugin_name: name } }],
  ]);
}

export async function updatePlugins() {
  return requestJson('/api/plugins/update', { method: 'POST', body: {} });
}

export async function listBackups() {
  return requestWithRouteFallbacks([
    ['/api/backup/list', { method: 'GET' }],
    ['/api/backups', { method: 'GET' }],
    ['/api/backups/list', { method: 'GET' }],
  ]);
}

export async function createBackup(options) {
  let body = {};
  if (typeof options === 'string' && options.trim()) {
    body = { label: options.trim() };
  } else if (options && typeof options === 'object') {
    body = { ...options };
  }
  return requestWithRouteFallbacks([
    ['/api/backup/create', { method: 'POST', body }],
    ['/api/backups', { method: 'POST', body }],
    ['/api/backups/create', { method: 'POST', body }],
  ]);
}

export async function restoreBackup(backupName) {
  const name =
    backupName && typeof backupName === 'object'
      ? backupName.backup_name || backupName.name || ''
      : String(backupName ?? '');
  const body = { backup_name: name, name };
  return requestWithRouteFallbacks([
    ['/api/backup/restore', { method: 'POST', body }],
    [`/api/backups/${encodeURIComponent(name)}/restore`, { method: 'POST', body }],
    ['/api/backups/restore', { method: 'POST', body }],
  ]);
}

export async function deleteBackup(backupName) {
  const name =
    backupName && typeof backupName === 'object'
      ? backupName.backup_name || backupName.name || ''
      : String(backupName ?? '');
  return requestWithRouteFallbacks([
    [`/api/backup/${encodeURIComponent(name)}`, { method: 'DELETE' }],
    [`/api/backups/${encodeURIComponent(name)}`, { method: 'DELETE' }],
    ['/api/backup/delete', { method: 'POST', body: { backup_name: name, name } }],
  ]);
}

const apiClient = {
  API_BASE_URL,
  LATEST_MC_VERSIONS,
  getRequiredJavaVersion,
  getVersionTrackLabel,
  fetchVersions,
  getServerStatus,
  installServer,
  startServer,
  stopServer,
  getServerProperties,
  updateServerProperties,
  acceptEula,
  searchPlugins,
  listPlugins,
  installPlugin,
  togglePlugin,
  deletePlugin,
  updatePlugins,
  listBackups,
  createBackup,
  restoreBackup,
  deleteBackup,
};

export default apiClient;
