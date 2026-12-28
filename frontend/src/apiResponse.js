export async function readApiResponse(response, fallback = 'Request failed') {
  let data;
  try {
    data = await response.json();
  } catch {
    if (response.status === 504) {
      throw new Error('The gateway timed out while the request was running. Please try again.');
    }
    if (!response.ok) {
      throw new Error(`${fallback} (HTTP ${response.status}).`);
    }
    throw new Error('The server returned an invalid response. Please try again.');
  }

  if (!response.ok) {
    const detail = typeof data?.detail === 'string'
      ? data.detail
      : Array.isArray(data?.detail)
        ? data.detail.map(item => item.msg).filter(Boolean).join(' ')
        : '';
    throw new Error(detail || `${fallback} (HTTP ${response.status}).`);
  }
  return data;
}
