import { useEffect, useState } from "react";
import { api, getToken, setToken } from "./api";
import "./App.css";

const PAYLOAD_PRESETS = {
  send_email: '{\n  "email": "user@example.com",\n  "subject": "TaskForge Alert"\n}',
  generate_pdf: '{\n  "title": "Monthly Report",\n  "pages": 5\n}',
  process_csv: '{\n  "file_path": "/tmp/metrics.csv",\n  "rows": 250\n}',
  generate_thumbnail: '{\n  "image_url": "https://example.com/banner.png",\n  "width": 320\n}',
};

function toLocalDateTimeInputValue(date) {
  const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return localDate.toISOString().slice(0, 16);
}

function formatScheduledTime(value) {
  return new Date(value).toLocaleString();
}

export default function App() {
  const [user, setUser] = useState(null);
  const [authMode, setAuthMode] = useState("login");
  const [authForm, setAuthForm] = useState({ username: "", email: "", password: "" });
  const [error, setError] = useState("");

  const [jobs, setJobs] = useState([]);
  const [selectedJob, setSelectedJob] = useState(null);
  const [filters, setFilters] = useState({ status: "", job_type: "" });

  const [jobType, setJobType] = useState("send_email");
  const [priority, setPriority] = useState(5);
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [scheduledFor, setScheduledFor] = useState("");
  const [payloadText, setPayloadText] = useState(PAYLOAD_PRESETS.send_email);

  useEffect(() => {
    if (!getToken()) return;
    api.me().then(setUser).catch(() => setToken(null));
  }, []);

  async function refreshJobs() {
    if (!user) return;
    try {
      const data = await api.listJobs(filters);
      setJobs(data.results || data);
      if (selectedJob) {
        const updated = await api.getJob(selectedJob.id);
        setSelectedJob(updated);
      }
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => {
    if (!user) return;
    refreshJobs();
    const timer = setInterval(refreshJobs, 3000);
    return () => clearInterval(timer);
  }, [user, filters, selectedJob?.id]);

  async function handleAuth(e) {
    e.preventDefault();
    setError("");
    try {
      const res =
        authMode === "login"
          ? await api.login(authForm.username, authForm.password)
          : await api.register(authForm.username, authForm.email, authForm.password);
      setToken(res.token);
      setUser(res.user);
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleLogout() {
    await api.logout().catch(() => {});
    setToken(null);
    setUser(null);
    setJobs([]);
    setSelectedJob(null);
  }

  async function handleCreateJob(e) {
    e.preventDefault();
    setError("");
    try {
      const parsedPayload = JSON.parse(payloadText);
      const scheduledDate = scheduledFor ? new Date(scheduledFor) : null;
      if (scheduledDate && Number.isNaN(scheduledDate.getTime())) {
        throw new Error("Choose a valid schedule date and time.");
      }
      if (scheduledDate && scheduledDate <= new Date()) {
        throw new Error("Schedule time must be in the future.");
      }

      const created = await api.createJob({
        job_type: jobType,
        payload: parsedPayload,
        priority: Number(priority),
        ...(idempotencyKey.trim() ? { idempotency_key: idempotencyKey.trim() } : {}),
        ...(scheduledDate ? { scheduled_for: scheduledDate.toISOString() } : {}),
      });
      setSelectedJob(created);
      setScheduledFor("");
      refreshJobs();
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleAction(actionFn, id) {
    setError("");
    try {
      const updated = await actionFn(id);
      setSelectedJob(updated);
      refreshJobs();
    } catch (err) {
      setError(err.message);
    }
  }

  if (!user) {
    return (
      <div className="container" style={{ maxWidth: 420, marginTop: "6rem" }}>
        <div className="card">
          <h2 style={{ marginTop: 0 }}>TaskForge</h2>
          <p style={{ color: "var(--muted)", fontSize: "0.9rem" }}>
            Distributed Job Queue & Worker Monitor
          </p>
          {error && <p style={{ color: "#f87171" }}>{error}</p>}
          <form onSubmit={handleAuth}>
            <label>Username</label>
            <input
              required
              value={authForm.username}
              onChange={(e) => setAuthForm({ ...authForm, username: e.target.value })}
            />
            {authMode === "register" && (
              <>
                <label>Email</label>
                <input
                  type="email"
                  value={authForm.email}
                  onChange={(e) => setAuthForm({ ...authForm, email: e.target.value })}
                />
              </>
            )}
            <label>Password</label>
            <input
              type="password"
              required
              value={authForm.password}
              onChange={(e) => setAuthForm({ ...authForm, password: e.target.value })}
            />
            <button className="btn btn-primary" style={{ width: "100%" }} type="submit">
              {authMode === "login" ? "Sign In" : "Create Account"}
            </button>
          </form>
          <button
            className="btn"
            style={{ width: "100%", marginTop: "0.75rem" }}
            onClick={() => setAuthMode(authMode === "login" ? "register" : "login")}
          >
            {authMode === "login" ? "Need an account? Register" : "Already have an account? Sign In"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <>
      <nav className="navbar">
        <strong>TaskForge Dashboard</strong>
        <div style={{ display: "flex", gap: "1rem", alignItems: "center" }}>
          <span style={{ color: "var(--muted)" }}>@{user.username}</span>
          <button className="btn" onClick={handleLogout}>Logout</button>
        </div>
      </nav>

      <main className="container">
        {error && (
          <div className="card" style={{ borderColor: "#f87171", color: "#fca5a5" }}>
            {error}
          </div>
        )}

        <div className="grid-2">
          {/* Enqueue Form */}
          <section className="card">
            <h3 style={{ marginTop: 0 }}>Submit Job</h3>
            <form onSubmit={handleCreateJob}>
              <label>Job Type</label>
              <select
                value={jobType}
                onChange={(e) => {
                  setJobType(e.target.value);
                  setPayloadText(PAYLOAD_PRESETS[e.target.value] || "{}");
                }}
              >
                <option value="send_email">send_email</option>
                <option value="generate_pdf">generate_pdf</option>
                <option value="process_csv">process_csv</option>
                <option value="generate_thumbnail">generate_thumbnail</option>
              </select>

              <label>Priority</label>
              <select value={priority} onChange={(e) => setPriority(e.target.value)}>
                <option value={9}>High (9)</option>
                <option value={5}>Medium (5)</option>
                <option value={1}>Low (1)</option>
              </select>

              <label>Idempotency Key (optional)</label>
              <input
                placeholder="e.g. invoice-2026-11"
                value={idempotencyKey}
                onChange={(e) => setIdempotencyKey(e.target.value)}
              />

              <label>Schedule For (optional)</label>
              <input
                type="datetime-local"
                min={toLocalDateTimeInputValue(new Date(Date.now() + 60_000))}
                value={scheduledFor}
                onChange={(e) => setScheduledFor(e.target.value)}
              />

              <label>JSON Payload</label>
              <textarea
                rows={5}
                value={payloadText}
                onChange={(e) => setPayloadText(e.target.value)}
              />

              <button className="btn btn-primary" style={{ width: "100%" }} type="submit">
                Enqueue Job
              </button>
            </form>
          </section>

          {/* Job Queue + Inspector */}
          <section style={{ display: "grid", gap: "1.5rem" }}>
            <div className="card">
              <div style={{ display: "flex", gap: "0.75rem", marginBottom: "1rem" }}>
                <select
                  style={{ margin: 0 }}
                  value={filters.status}
                  onChange={(e) => setFilters({ ...filters, status: e.target.value })}
                >
                  <option value="">All Statuses</option>
                  <option value="PENDING">PENDING</option>
                  <option value="RUNNING">RUNNING</option>
                  <option value="SUCCEEDED">SUCCEEDED</option>
                  <option value="FAILED">FAILED</option>
                  <option value="CANCELLED">CANCELLED</option>
                </select>
                <select
                  style={{ margin: 0 }}
                  value={filters.job_type}
                  onChange={(e) => setFilters({ ...filters, job_type: e.target.value })}
                >
                  <option value="">All Types</option>
                  <option value="send_email">send_email</option>
                  <option value="generate_pdf">generate_pdf</option>
                  <option value="process_csv">process_csv</option>
                  <option value="generate_thumbnail">generate_thumbnail</option>
                </select>
              </div>

              {jobs.length === 0 ? (
                <p style={{ color: "var(--muted)" }}>No jobs match the current filters.</p>
              ) : (
                jobs.map((job) => (
                  <div
                    key={job.id}
                    className="job-row"
                    onClick={async () => setSelectedJob(await api.getJob(job.id))}
                  >
                    <div>
                      <strong>{job.job_type}</strong>
                      <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                        {job.id} · priority {job.priority}
                      </div>
                      {job.scheduled_for && (
                        <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                          Scheduled: {formatScheduledTime(job.scheduled_for)}
                        </div>
                      )}
                    </div>
                    <span className={`badge badge-${job.status}`}>{job.status}</span>
                  </div>
                ))
              )}
            </div>

            {selectedJob && (
              <div className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h3 style={{ margin: 0 }}>Job Inspector</h3>
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    {selectedJob.status === "PENDING" && (
                      <button
                        className="btn btn-danger"
                        onClick={() => handleAction(api.cancelJob, selectedJob.id)}
                      >
                        Cancel
                      </button>
                    )}
                    {selectedJob.status === "FAILED" && (
                      <button
                        className="btn btn-primary"
                        onClick={() => handleAction(api.retryJob, selectedJob.id)}
                      >
                        Retry
                      </button>
                    )}
                  </div>
                </div>

                <p style={{ color: "var(--muted)", fontSize: "0.85rem" }}>
                  ID: {selectedJob.id} · Retries: {selectedJob.retry_count}/{selectedJob.max_retries}
                </p>
                {selectedJob.scheduled_for && (
                  <p style={{ color: "var(--muted)", fontSize: "0.85rem" }}>
                    Scheduled for {formatScheduledTime(selectedJob.scheduled_for)}
                  </p>
                )}

                <strong>Payload & Result</strong>
                <pre>{JSON.stringify({ payload: selectedJob.payload, result: selectedJob.result }, null, 2)}</pre>

                <strong>Attempts ({selectedJob.attempts?.length || 0})</strong>
                <pre>{JSON.stringify(selectedJob.attempts, null, 2)}</pre>

                <strong>Logs ({selectedJob.logs?.length || 0})</strong>
                <pre>{JSON.stringify(selectedJob.logs, null, 2)}</pre>
              </div>
            )}
          </section>
        </div>
      </main>
    </>
  );
}
