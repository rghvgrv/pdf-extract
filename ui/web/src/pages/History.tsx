import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, clock, Job, presetName, title } from "../api";
import { Confirm, useInterval } from "../components";

function took(j: Job) {
  if (!j.started_at) return "-";
  const end = j.finished_at ? Date.parse(j.finished_at) : Date.now();
  return clock((end - Date.parse(j.started_at)) / 1000);
}

export default function History() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [removing, setRemoving] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const load = () => api.jobs().then(setJobs).catch((e) => setError(String(e)));
  useEffect(() => { load(); }, []);
  useInterval(load, 3000);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Every run on this computer</p>
          <h1>History</h1>
        </div>
        <Link className="button primary" to="/">New run</Link>
      </div>
      {error && <p className="error">{error}</p>}
      {jobs && !jobs.length && <p className="muted">No runs yet. <Link to="/">Start one</Link>.</p>}
      {jobs && jobs.length > 0 && (
        <div className="table-card">
          <table className="grid history">
            <thead><tr><th>File</th><th>Status</th><th>Kind</th><th className="r">Pages</th><th className="r">Time</th>
              <th>Created</th><th /></tr></thead>
            <tbody>
              {jobs.map((j) => {
                const busy = j.status === "running" || j.status === "cancelling";
                return (
                  <Fragment key={j.id}>
                    <tr>
                      <td><Link className="file" to={`/jobs/${j.id}`}>{j.filename}</Link></td>
                      <td><span className={`status ${j.status}`}>{title(j.status)}</span></td>
                      <td>{presetName(j.preset)}</td>
                      <td className="r num">{j.pages ?? "-"}</td>
                      <td className="r num">{took(j)}</td>
                      <td className="muted">{new Date(j.created_at).toLocaleString()}</td>
                      <td className="r">
                        {j.status === "done" && <Link className="small-btn button" to={`/jobs/${j.id}/results`}>Results</Link>}{" "}
                        {busy ? <span className="muted small">cancel it to delete</span>
                          : <button type="button" className="small-btn" disabled={removing?.id === j.id}
                            onClick={() => setRemoving(j)}>Delete</button>}
                      </td>
                    </tr>
                    {removing?.id === j.id && (
                      <tr className="confirm-row"><td colSpan={7}>
                        <Confirm testid="confirm-delete" yes="Delete" onNo={() => setRemoving(null)} onYes={async () => {
                          try { await api.remove(j.id); } catch (e) { setError(String(e)); }
                          setRemoving(null);
                          load();
                        }}>
                          <strong>Delete this run?</strong> {j.filename}: the upload, its output folder, events and
                          diagnostics are removed.
                        </Confirm>
                      </td></tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
