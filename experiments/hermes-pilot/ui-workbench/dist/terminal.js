export const TERMINAL_TAB = 'terminal';
const MAX_RUNS = 24;
const MAX_OUTPUT = 64 * 1024;
const MAX_SEGMENTS = 256;

function plain(value, length) {
  if (typeof value !== 'string') return '';
  return value.slice(0, length)
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b(?:\[[0-?]*[ -/]*[@-~]|[ -/]*[@-Z\\-_])/g, '')
    .replace(/\r\n?/g, '\n')
    .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, '');
}

function appendOutput(run, stream, value) {
  if (!['stdout', 'stderr', 'text'].includes(stream)) return false;
  const text = plain(value, MAX_OUTPUT);
  if (!text) return false;
  const tail = run.output.at(-1);
  if (tail?.stream === stream) tail.text += text;
  else run.output.push({stream, text});
  run.size += text.length;
  while (run.output.length > MAX_SEGMENTS) {
    run.size -= run.output.shift().text.length;
    run.clipped = true;
  }
  while (run.size > MAX_OUTPUT) {
    const first = run.output[0];
    const remove = Math.min(first.text.length, run.size - MAX_OUTPUT);
    if (remove === first.text.length) run.output.shift();
    else first.text = first.text.slice(remove);
    run.size -= remove;
    run.clipped = true;
  }
  if (value.length > MAX_OUTPUT) run.clipped = true;
  return true;
}

export class TerminalFeed {
  constructor() {
    this.runs = new Map();
    this.listeners = new Set();
  }

  consume(event) {
    if (typeof event.id !== 'string' || !event.id || event.id.length > 240) return false;
    let run = this.runs.get(event.id);
    const finishedWithoutStart = !run && event.stage === 'completed' && typeof event.command === 'string';
    if (event.stage === 'started' || finishedWithoutStart) {
      if (run) return false;
      if (this.runs.size >= MAX_RUNS) {
        const finished = [...this.runs.values()].find(run => run.status !== 'running');
        if (!finished) return false;
        this.runs.delete(finished.id);
      }
      run = {
        id:event.id, command:plain(event.command, 8192), cwd:plain(event.cwd, 2048),
        cancellable:event.cancellable === true, status:'running', exitCode:null, output:[], size:0, clipped:false,
      };
      this.runs.set(event.id, run);
    }
    if (!run || run.status !== 'running') return false;
    if (event.stage === 'output') {
      if (!appendOutput(run, event.stream, event.text)) return false;
    } else if (event.stage === 'completed') {
      if (finishedWithoutStart) {
        appendOutput(run, 'stdout', event.stdout);
        appendOutput(run, 'stderr', event.stderr);
      }
      const exit = event.exit_code;
      run.exitCode = Number.isSafeInteger(exit) ? exit : null;
      if (event.truncated === true) run.clipped = true;
      if (['cancelled', 'timed_out', 'blocked', 'failed', 'declined', 'unconfirmed'].includes(event.status)) run.status = event.status;
      else if (run.exitCode !== null) run.status = run.exitCode === 0 ? 'completed' : 'failed';
      else run.status = event.status === 'completed' ? 'completed' : 'finished';
    } else if (event.stage !== 'started') {
      return false;
    }
    for (const listener of this.listeners) listener(event);
    return true;
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

const STATUS = {
  running:'Running', completed:'Completed', failed:'Failed', cancelled:'Cancelled',
  timed_out:'Timed out', blocked:'Blocked', declined:'Declined', unconfirmed:'Unconfirmed', finished:'Finished',
};

export function renderTerminal(w, {make, feed}) {
  const shell = make('div', 'terminal-console');
  const sidebar = make('aside', 'terminal-sidebar');
  const items = make('ul', 'terminal-runs');
  items.setAttribute('aria-label', 'Command history');
  sidebar.append(make('h2', '', 'Runs'), items);

  const content = make('section', 'terminal-content');
  const head = make('header', 'terminal-header');
  const command = make('code', 'terminal-command');
  const status = make('span', 'terminal-status');
  status.setAttribute('role', 'status');
  const stop = make('button', 'terminal-stop', 'Stop');
  head.append(command, status, stop);
  const directory = make('p', 'terminal-cwd');
  const output = make('pre', 'terminal-output');
  output.tabIndex = 0;
  output.setAttribute('aria-label', 'Command output');
  const empty = make('p', 'terminal-empty', 'Commands run by ARGOS appear here.');
  const follow = make('input');
  follow.type = 'checkbox'; follow.checked = true;
  const followLabel = make('label', 'terminal-follow');
  followLabel.append(follow, document.createTextNode('Follow output'));
  const stopMessage = make('span', 'terminal-stop-message');
  stopMessage.setAttribute('role', 'status');
  const footer = make('div', 'terminal-footer');
  footer.append(followLabel, stopMessage);
  content.append(head, directory, output, empty, footer);
  shell.append(sidebar, content);
  w.body.append(shell);

  let selected = null, frame = 0, scrollOnNextPaint = true;
  const stopRequests = new Map();
  function repaint() {
    frame = 0;
    const runs = [...feed.runs.values()].reverse();
    if (!feed.runs.has(selected)) selected = runs[0]?.id;
    const current = feed.runs.get(selected);
    head.hidden = directory.hidden = output.hidden = footer.hidden = !current;
    empty.hidden = !!current;
    const focusedRun = items.contains(document.activeElement) ? document.activeElement.dataset.run : null;
    items.replaceChildren();
    for (const run of runs) {
      const item = make('li');
      const button = make('button');
      button.title = run.command || 'Command';
      button.dataset.run = run.id;
      if (run.id === selected) button.setAttribute('aria-current', 'true');
      if (run.status === 'running') button.dataset.running = 'true';
      button.append(make('code', '', run.command || 'Command'), make('span', '', STATUS[run.status]));
      button.onclick = () => select(run.id);
      item.append(button); items.append(item);
      if (run.id === focusedRun) button.focus({preventScroll:true});
    }
    if (!current) return;
    command.textContent = current.command || 'Command';
    directory.textContent = current.cwd;
    directory.hidden = !current.cwd;
    const exit = current.exitCode === null ? '' : ' · exit ' + current.exitCode;
    status.textContent = STATUS[current.status] + exit;
    status.dataset.state = current.status;
    stop.hidden = !current.cancellable || current.status !== 'running';
    stop.disabled = stopRequests.get(current.id)?.pending === true;
    stopMessage.textContent = current.status === 'running' ? stopRequests.get(current.id)?.text || '' : '';
    const before = output.scrollTop;
    const scroll = scrollOnNextPaint || follow.checked;
    if (current.clipped) output.replaceChildren(make('span', 'terminal-output-marker', 'Some output was omitted.\n'));
    else output.replaceChildren();
    if (!current.output.length) {
      output.append(make('span', 'terminal-output-marker', current.status === 'running' ? 'Waiting for output…' : 'No output.'));
    }
    for (const part of current.output) output.append(make('span', 'terminal-' + part.stream, part.text));
    output.scrollTop = scroll ? output.scrollHeight : before;
    scrollOnNextPaint = false;
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(repaint);
  }
  function select(id) {
    if (!feed.runs.has(id)) return;
    selected = id; follow.checked = true; scrollOnNextPaint = true;
    schedule();
  }
  const unsubscribe = feed.subscribe(event => {
    if (event.stage === 'started') select(event.id);
    else if (event.stage === 'completed') { stopRequests.delete(event.id); schedule(); }
    else if (event.id === selected) schedule();
  });
  stop.onclick = async () => {
    const run = feed.runs.get(selected);
    if (!run?.cancellable || run.status !== 'running' || stopRequests.get(run.id)?.pending) return;
    stopRequests.set(run.id, {pending:true,text:'Requesting stop…'});
    schedule();
    try {
      const result = await window.argosDesktop.capability({tool:'workspace', arguments:{action:'terminal', terminal_action:'cancel', id:run.id}});
      if (run.status !== 'running') return;
      if (result?.cancellation_requested !== true) throw Error(result?.message || result?.error || 'Could not confirm the stop request.');
      stopRequests.set(run.id, {pending:true,text:'Stop requested'});
    } catch (error) {
      if (run.status === 'running') stopRequests.set(run.id, {pending:false,text:error.message});
    }
    schedule();
  };
  follow.onchange = () => { if (follow.checked) output.scrollTop = output.scrollHeight; };
  output.onscroll = () => {
    if (output.scrollHeight - output.clientHeight - output.scrollTop > 12) follow.checked = false;
  };
  w.dispose = () => { unsubscribe(); if (frame) cancelAnimationFrame(frame); };
  repaint();
}
