const API_BASE = "http://127.0.0.1:8000/api";

export function getToken() {
  return localStorage.getItem("taskforge_token");
}

export function setToken(token) {
  if (token) {
    localStorage.setItem("taskforge_token", token);
  } else {
    localStorage.removeItem("taskforge_token");
  }
}

async function request(path, options = {}) {
  const token = getToken();
  const headers = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Token ${token}` } : {}),
    ...options.headers,
  };

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (response.status === 204) return null;

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message =
      data.detail ||
      Object.values(data).flat().join(" ") ||
      `Request failed (${response.status})`;
    throw new Error(message);
  }
  return data;
}

export const api = {
  login: (username, password) =>
    request("/auth/login/", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  register: (username, email, password) =>
    request("/auth/register/", {
      method: "POST",
      body: JSON.stringify({ username, email, password }),
    }),
  me: () => request("/auth/me/"),
  logout: () => request("/auth/logout/", { method: "POST" }),

  listJobs: ({ status = "", job_type = "" } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (job_type) params.set("job_type", job_type);
    const qs = params.toString();
    return request(`/jobs/${qs ? `?${qs}` : ""}`);
  },
  getJob: (id) => request(`/jobs/${id}/`),
  createJob: (payload) =>
    request("/jobs/", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelJob: (id) => request(`/jobs/${id}/cancel/`, { method: "POST" }),
  retryJob: (id) => request(`/jobs/${id}/retry/`, { method: "POST" }),
};
