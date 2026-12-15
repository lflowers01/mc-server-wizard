import React from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import 'bootstrap/dist/css/bootstrap.min.css';
import './styles/App.css';
import Header from './components/Header';
import ServerDashboard from './pages/ServerDashboard';
import PluginManager from './pages/PluginManager';
import BackupManager from './pages/BackupManager';
import ServerInstallation from './pages/ServerInstallation';

function App() {
  return (
    <Router>
      <div className="App mc-shell">
        <Header />
        <main id="main-content" tabIndex={-1} className="container-xl py-4">
          <Routes>
            <Route path="/" element={<ServerDashboard />} />
            <Route path="/dashboard" element={<ServerDashboard />} />
            <Route path="/install" element={<ServerInstallation />} />
            <Route path="/plugins" element={<PluginManager />} />
            <Route path="/backups" element={<BackupManager />} />
            <Route path="*" element={<ServerDashboard />} />
          </Routes>
        </main>
        <footer className="mc-footer">
          <div className="container-xl mc-footer-inner">
            <div className="mc-footer-meta">
              <span>Minecraft 1.16.5 to 26.4</span>
              <span>Java 8 to 25 LTS</span>
            </div>
            <div>
              <kbd className="mc-kbd">Esc</kbd> closes dialogs
            </div>
          </div>
        </footer>
      </div>
    </Router>
  );
}

export default App;
