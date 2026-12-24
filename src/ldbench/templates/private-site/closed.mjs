// Takes the place of the private site when it answered without a login (`ldbench publish-private-site`). It has no
// files and refuses every request.
const HEADERS = { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow' };

export default {
  fetch: () => new Response('This site is closed.\n', { status: 403, headers: HEADERS }),
};
