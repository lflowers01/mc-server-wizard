import React from 'react';
import { Navbar, Nav, Container } from 'react-bootstrap';
import { NavLink, Link } from 'react-router-dom';

const Header = () => {
  return (
    <header className="mc-header">
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>
      <Navbar
        variant="dark"
        data-bs-theme="dark"
        expand="lg"
        className="mc-navbar navbar-dark"
        aria-label="Primary navigation"
      >
        <Container fluid="xl">
          <Navbar.Brand as={Link} to="/" className="mc-navbar-brand fw-bold">
            <svg
              className="mc-brand-icon"
              viewBox="0 0 24 24"
              width="22"
              height="22"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.85"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              focusable="false"
            >
              <path d="M12 2.75L20 7.25V16.75L12 21.25L4 16.75V7.25L12 2.75Z" />
              <path d="M4 7.25L12 11.75L20 7.25" />
              <path d="M12 11.75V21.25" />
            </svg>
            <span>MC Server Wizard</span>
          </Navbar.Brand>
          <Navbar.Toggle
            aria-controls="primary-navbar-nav"
            aria-label="Toggle navigation menu"
            className="mc-navbar-toggle"
          />
          <Navbar.Collapse id="primary-navbar-nav">
            <Nav className="me-auto gap-1">
              <Nav.Link as={NavLink} to="/dashboard" className="mc-nav-link fw-semibold">
                Dashboard
              </Nav.Link>
              <Nav.Link as={NavLink} to="/install" className="mc-nav-link fw-semibold">
                Install Server
              </Nav.Link>
              <Nav.Link as={NavLink} to="/plugins" className="mc-nav-link fw-semibold">
                Plugins
              </Nav.Link>
              <Nav.Link as={NavLink} to="/backups" className="mc-nav-link fw-semibold">
                Backups
              </Nav.Link>
            </Nav>
            <div className="d-flex align-items-center mt-2 mt-lg-0">
              <span className="mc-version-pill">MC 26.4 / Java 25 Ready</span>
            </div>
          </Navbar.Collapse>
        </Container>
      </Navbar>
    </header>
  );
};

export default Header;
