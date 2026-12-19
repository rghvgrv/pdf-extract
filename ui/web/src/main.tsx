import React, { useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Link, NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api";
import { useInterval } from "./components";
import NewRun from "./pages/NewRun";
import History from "./pages/History";
import Run from "./pages/Run";
import Results from "./pages/Results";
import Quality from "./pages/Quality";
import "./styles.css";

function Free() {
  const [gb, setGb] = useState<number | null>(null);
  const load = () => api.memory().then((m) => setGb(m.available_gb)).catch(() => setGb(null));
  useEffect(() => { load(); }, []);
  useInterval(load, 15_000);
  return gb == null ? null : <span className="free"><i aria-hidden />{gb} GB free</span>;
}

function App() {
  return (
    <>
      <header className="topbar">
        <Link to="/" className="brand">
          <svg width="26" height="26" viewBox="0 0 28 28" aria-hidden><circle cx="5" cy="14" r="3" fill="none"
            stroke="currentColor" strokeWidth="2" /><circle cx="23" cy="14" r="3" className="brand-dot" />
            <path d="M8 14h4M16 14h4" stroke="currentColor" strokeWidth="2" /><rect x="12" y="10" width="4" height="8"
            rx="1" fill="currentColor" /></svg>
          PDF Extract
        </Link>
        <nav>
          <NavLink to="/" end>New run</NavLink>
          <NavLink to="/jobs" end>History</NavLink>
        </nav>
        <span className="topbar-right"><Free /><span>local only · 127.0.0.1</span></span>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<NewRun />} />
          <Route path="/jobs" element={<History />} />
          <Route path="/jobs/:id" element={<Run />} />
          <Route path="/jobs/:id/results" element={<Results />} />
          <Route path="/jobs/:id/quality" element={<Quality />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
