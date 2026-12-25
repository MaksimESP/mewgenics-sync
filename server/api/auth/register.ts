import { issueUserToken, jsonResponse } from '../../lib/auth.js';

export async function POST(): Promise<Response> {
  try {
    const { userId, token } = issueUserToken();
    return jsonResponse({ userId, token }, 200);
  } catch (err) {
    return jsonResponse(
      { error: 'server_misconfigured', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}
