// Where to go after signing in: the challenge link a signed-out visitor opened (pages/invite.js).
// Kept in sessionStorage, so it belongs to this tab only and is forgotten with it.

const RETURN_KEY = 'chesslab.return';
const RETURN_TTL = 30 * 60 * 1000;   // a sign-in later than this goes to the home page as usual
const ALLOWED = /^#\/c\/[\w-]+$/;    // only challenge links: nothing else can be planted here

export function rememberReturn(hash) {
  try { sessionStorage.setItem(RETURN_KEY, JSON.stringify({ hash, at: Date.now() })); } catch { /* private mode */ }
}

export function takeReturn() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(RETURN_KEY) || 'null');
    sessionStorage.removeItem(RETURN_KEY);
    if (saved && Date.now() - saved.at < RETURN_TTL && ALLOWED.test(saved.hash)) return saved.hash;
  } catch { /* nothing saved */ }
  return null;
}
