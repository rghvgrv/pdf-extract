import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import NewRun from "./pages/NewRun";
import History from "./pages/History";
import Run from "./pages/Run";
import Results from "./pages/Results";
import Compare from "./pages/Compare";
import Quality from "./pages/Quality";
import "./styles.css";

function App() {
  return (
    <>
      <header className="topbar">
        <span className="brand">PDF Extract</span>
        <nav>
          <NavLink to="/" end>New run</NavLink>
          <NavLink to="/jobs" end>History</NavLink>
        </nav>
        <span className="muted small">local only · 127.0.0.1</span>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<NewRun />} />
          <Route path="/jobs" element={<History />} />
          <Route path="/jobs/:id" element={<Run />} />
          <Route path="/jobs/:id/results" element={<Results />} />
          <Route path="/jobs/:id/compare" element={<Compare />} />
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
