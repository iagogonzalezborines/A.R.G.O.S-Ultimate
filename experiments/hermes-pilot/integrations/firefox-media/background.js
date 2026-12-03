/* Narrow native bridge: no arbitrary code or selectors received from the model. */
let port;
let running = null;
let mediaTab = null;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
function check(job) {
  if (job.cancelled || Date.now() >= job.deadline) throw new Error('timeout');
}
async function inspect(tabId, action, expectedSearch) {
  const code = '(' + page.toString() + ')(' + JSON.stringify(action) + ',' + JSON.stringify(expectedSearch ?? null) + ')';
  const results = await browser.tabs.executeScript(tabId, {code, runAt: 'document_start'});
  return results[0];
}
// This function executes only in the tab created for this specific request.
async function page(action, expectedSearch) {
  if (location.hostname !== 'www.youtube.com') return {blocked: true};
  if (action === 'search') {
    // A reused tab can still expose the old document during navigation.
    const current = new URL(location.href);
    if (current.pathname !== '/results' || current.searchParams.get('search_query') !== expectedSearch)
      return {candidates: []};
    const candidates = [], seen = new Set();
    function add(id, title, channel) {
      if (typeof id !== 'string' || !/^[A-Za-z0-9_-]{11}$/.test(id) ||
          typeof title !== 'string' || !title.trim() || seen.has(id)) return;
      seen.add(id); candidates.push({id, title: title.trim().slice(0, 1000),
        channel: typeof channel === 'string' ? channel.trim().slice(0, 200) : ''});
    }
    // Both layouts are in use. A logged-in account need not receive the same
    // experiment as an anonymous browser. Never select thumbnails or playlists.
    const anchors = document.querySelectorAll('ytd-video-renderer a#video-title, yt-lockup-view-model a.ytLockupMetadataViewModelTitle');
    for (const a of [...anchors].slice(0, 60)) {
      let u; try { u = new URL(a.href); } catch (_) { continue; }
      if (u.origin !== 'https://www.youtube.com' || u.pathname !== '/watch') continue;
      if (/^Mix\s*[-–:]/i.test(a.textContent || '')) continue;
      const card = a.closest('ytd-video-renderer, yt-lockup-view-model');
      const channel = card?.querySelector('#channel-name a, .yt-content-metadata-view-model__metadata-row a[href^="/@"]')?.textContent;
      add(u.searchParams.get('v'), a.getAttribute('title') || a.textContent || '', channel);
    }
    // Background tabs can have server results before their cards are rendered.
    // Read bounded JSON only; never evaluate page code or copy account data.
    if (!candidates.length) {
      for (const script of [...document.scripts].slice(0, 100)) {
        const raw = script.textContent || '';
        if (raw.length > 5000000) continue;
        const match = /(?:var\s+)?ytInitialData\s*=\s*\{/.exec(raw);
        if (!match) continue;
        const start = match.index + match[0].length - 1;
        let depth = 0, quoted = false, escaped = false, end = -1;
        for (let i = start; i < raw.length; i++) {
          const c = raw[i];
          if (quoted) { if (escaped) escaped = false; else if (c === '\\') escaped = true; else if (c === '"') quoted = false; continue; }
          if (c === '"') quoted = true;
          else if (c === '{') depth++;
          else if (c === '}' && --depth === 0) { end = i + 1; break; }
        }
        if (end < 0) continue;
        let root; try { root = JSON.parse(raw.slice(start, end)); } catch (_) { continue; }
        const stack = [root]; let visited = 0;
        const ads = new Set(['adSlotRenderer', 'adPlacements', 'playerAds', 'promotedVideoRenderer', 'promotedSparklesWebRenderer', 'inFeedAdLayoutRenderer']);
        while (stack.length && visited++ < 20000 && candidates.length < 20) {
          const node = stack.shift();
          if (!node || typeof node !== 'object') continue;
          const video = node.videoRenderer;
          if (video) add(video.videoId, video.title?.simpleText || video.title?.runs?.map(r => r.text || '').join('') || '',
            video.ownerText?.runs?.[0]?.text || video.longBylineText?.runs?.[0]?.text);
          const lockup = node.lockupViewModel;
          if (lockup && lockup.contentType === 'LOCKUP_CONTENT_TYPE_VIDEO') add(lockup.contentId, lockup.metadata?.lockupMetadataViewModel?.title?.content || '');
          for (const [key, value] of Object.entries(node)) if (!ads.has(key) && value && typeof value === 'object' && stack.length < 20000) stack.push(value);
        }
        if (candidates.length) break;
      }
    }
    const consent = [...document.querySelectorAll('ytd-consent-bump-v2-lightbox, form[action^="https://consent.youtube.com/"]')].some(n => {
      // YouTube retains an empty lightbox element even after consent. Its
      // client-rect list can be nonempty while its height is zero.
      const rect = n.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && getComputedStyle(n).visibility !== 'hidden';
    });
    return {candidates: candidates.slice(0, 20), blocked: consent, count: candidates.length};
  }
  const video = document.querySelector('video.html5-main-video');
  const player = document.querySelector('#movie_player');
  if (!video || !player) return {ready: false};
  const ad = player.classList.contains('ad-showing') || player.classList.contains('ad-interrupting');
  let playError = null;
  if (action === 'play' && !ad && video.paused) {
    // A paused/loading video alone does not prove a permission failure.
    // Bound the wait: play() can remain pending while media is loading.
    let timer;
    try {
      playError = await Promise.race([
        Promise.resolve(video.play()).then(() => null, error =>
          error?.name === 'NotAllowedError' ? 'NotAllowedError' : 'play_failed'),
        new Promise(resolve => { timer = setTimeout(() => resolve(null), 300); })
      ]);
    } catch (error) {
      playError = error?.name === 'NotAllowedError' ? 'NotAllowedError' : 'play_failed';
    } finally { clearTimeout(timer); }
  }
  return {ready: true, id: new URL(location.href).searchParams.get('v'),
    title: (document.querySelector('ytd-watch-metadata h1')?.textContent || '').trim().slice(0, 1000),
    ad, playError, paused: video.paused, muted: video.muted, volume: video.volume,
    ended: video.ended, time: video.currentTime, readyState: video.readyState};
}
function compact(text) { return text.normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g, ''); }
async function play(job) {
  check(job);
  // "by/de" between title and artist is grammar, not a required title word.
  const credit = /^(.+)\s+(?:by|de)\s+(.+)$/i.exec(job.query);
  const literal = credit ? credit[1] + ' ' + credit[2] : job.query;
  const terms = literal.split(/\s+/).map(compact).filter(Boolean);
  const song = credit && credit[1].split(/\s+/).map(compact).filter(Boolean);
  const artist = credit && compact(credit[2]);
  if (!terms.length) return {status: 'no_match'};
  const searchUrl = 'https://www.youtube.com/results?search_query=' + encodeURIComponent(job.query);
  let tab;
  const previousActive=(await browser.tabs.query({active:true,currentWindow:true}))[0];
  if (mediaTab) {
    try {
      const previous = await browser.tabs.get(mediaTab.id);
      // Never take over a tab the user has navigated elsewhere, even on YouTube.
      if (previous.url === mediaTab.url) tab = previous;
    } catch (_) { /* The user closed the tab. */ }
  }
  check(job);
  if (tab) {
    await browser.tabs.update(tab.id, {url: searchUrl});
  } else {
    tab = await browser.tabs.create({url: searchUrl, active: false});
    job.createdTab = true;
  }
  mediaTab = {id: tab.id, url: searchUrl};
  job.tabId = tab.id;
  if (job.cancelled) {
    if (job.createdTab) await browser.tabs.remove(tab.id);
    check(job);
  }
  let selected;
  const searchDeadline = Math.min(job.deadline - 10000, Date.now() + 12000);
  let inspectionFailures = 0, sawCandidates = false;
  while (Date.now() < searchDeadline) {
    check(job);
    let candidates;
    try {
      const result = await inspect(tab.id, 'search', job.query);
      if (result?.blocked) return {status: 'page_blocked'};
      candidates = Array.isArray(result) ? result : result?.candidates;
    } catch (_) { inspectionFailures++; candidates = []; }
    if (Array.isArray(candidates) && candidates.length) {
      sawCandidates = true;
      selected = candidates.find(v => terms.every(t => compact(v.title).includes(t)));
      if (!selected && artist && song.length) {
        selected = candidates.find(v => {
          const channel = compact((v.channel || '').replace(/(?:\s*[-–]\s*Topic|VEVO)$/i, ''));
          return channel === artist && song.every(t => compact(v.title).includes(t));
        });
      }
      if (selected) break;
    }
    await sleep(400);
  }
  if (!selected) return sawCandidates ? {status: 'no_match'} :
    {status: 'search_unavailable', phase: 'search', inspection_failed: inspectionFailures > 0};
  check(job);
  const url = 'https://www.youtube.com/watch?v=' + selected.id;
  await browser.tabs.update(tab.id, {url,active:true});
  mediaTab = {id: tab.id, url};
  let lastTime = null;
  while (Date.now() < job.deadline) {
    check(job);
    let state;
    try { state = await inspect(tab.id, 'play'); } catch (_) { state = {}; }
    check(job);
    if (state.ready && state.id === selected.id && !state.ad) {
      if (state.paused && state.playError === 'NotAllowedError')
        return {status: 'autoplay_blocked'};
      if (!state.paused && !state.ended && !state.muted && state.volume > 0 && state.readyState >= 2) {
        if (lastTime !== null && state.time > lastTime + 0.1)
          {
          if(previousActive&&previousActive.id!==tab.id){const active=(await browser.tabs.query({active:true,windowId:tab.windowId}))[0];if(active?.id===tab.id)await browser.tabs.update(previousActive.id,{active:true}).catch(()=>{});}
          return {status: 'playing', title: state.title || selected.title, url};
        }
        lastTime = state.time;
      } else {
        lastTime = null;
      }
    } else { lastTime = null; }
    await sleep(400);
  }
  return {status: 'timeout'};
}
function connect() {
  port = browser.runtime.connectNative('argos.firefox');
  port.onMessage.addListener(async message => {
    if (message.action === 'cancel') {
      if (running?.id === message.id) {
        running.cancelled = true;
        if (running.createdTab && running.tabId) browser.tabs.remove(running.tabId).catch(() => {});
      }
      return;
    }
    if (message.action !== 'play' || typeof message.query !== 'string' || message.query.length > 300 ||
        !/^[a-f0-9]{32}$/.test(message.id) || !Number.isFinite(message.deadline)) return;
    if (running) { port.postMessage({id: message.id, status: 'busy'}); return; }
    const job = {...message, deadline: Math.min(message.deadline, Date.now() + 45000)};
    const connection = port;
    running = job;
    try {
      const result = await play(job);
      check(job);
      connection.postMessage({id: job.id, ...result});
    } catch (_) {
      try { connection.postMessage({id: job.id, status: 'timeout'}); } catch (_) {}
    } finally { if (running === job) running = null; }
  });
  port.onDisconnect.addListener(() => {
    if (running) {
      running.cancelled = true;
      if (running.createdTab && running.tabId) browser.tabs.remove(running.tabId).catch(() => {});
    }
    setTimeout(connect, 3000);
  });
}
connect();
