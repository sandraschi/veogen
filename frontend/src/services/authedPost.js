// POST JSON to the backend with the login token; throws with the server's message on failure.
export const authedPost = async (url, payload) => {
  const token = localStorage.getItem('token');
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const { detail } = body;
    throw new Error(typeof detail === 'string' ? detail : detail?.message || `HTTP ${res.status}`);
  }
  return body;
};
