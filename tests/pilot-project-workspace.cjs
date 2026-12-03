const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {resolve} = require('node:path');
const {test} = require('node:test');

const dist = resolve(__dirname, '../experiments/hermes-pilot/ui-workbench/dist');
const moduleURL = source => 'data:text/javascript;base64,' + Buffer.from(source).toString('base64');
const renderSource = name => readFileSync(resolve(dist, name), 'utf8');
const artifactModule = moduleURL('export const artifactView = (...args) => globalThis.fixtureArtifact(...args)');

class Element {
    constructor(tag, className = '', textContent = '') {
        this.tag = tag;
        this.className = className;
        this.textContent = textContent;
        this.children = [];
        this.dataset = {};
        this.attributes = {};
        this.classList = new Set();
        this.classList.remove = this.classList.delete.bind(this.classList);
        this.value = '';
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(name, value) { this.attributes[name] = value; }
    get isConnected() { return true; }
    querySelectorAll(selector) {
        const predicate = typeof selector === 'function' ? selector :
            selector === '[data-task]' ? node => Boolean(node.dataset.task) : node => node.tag === selector;
        return this.children.flatMap(node => (predicate(node) ? [node] : []).concat(node.querySelectorAll(predicate)));
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0]; }
    contains(other) { return other === this || this.children.some(child => child.contains(other)); }
}

function environment(t, capability) {
    const listeners = new Set();
    const values = new Map();
    const clock = new Map();
    let ms = 0;
    let id = 0;
    const globals = {
        document: {hidden: false, activeElement: null, createTextNode: text => new Element('#text', '', text), addEventListener() {}, removeEventListener() {}},
        localStorage: {getItem: key => values.get(key), setItem: (key, value) => values.set(key, value)},
        window: {argosDesktop: {capability, onRuntimeEvent: callback => {listeners.add(callback);return () => listeners.delete(callback)}}, addEventListener() {}, removeEventListener() {}},
        performance: {now: () => ms},
        setTimeout: (callback, delay) => {const handle = ++id;clock.set(handle, {at: ms + delay, callback});return handle;},
        clearTimeout: handle => clock.delete(handle),
    };
    for (const [key, value] of Object.entries(globals)) {
        const previous = Object.getOwnPropertyDescriptor(globalThis, key);
        Object.defineProperty(globalThis, key, {configurable: true, writable: true, value});
        t.after(() => previous ? Object.defineProperty(globalThis, key, previous) : delete globalThis[key]);
    }
    return {
        event: value => listeners.forEach(callback => callback(value)),
        async advance(duration) {
            const until = ms + duration;
            for (;;) {
                const next = [...clock].sort((a, b) => a[1].at - b[1].at)[0];
                if (!next || next[1].at > until) break;
                const [handle, timer] = next;
                clock.delete(handle);
                ms = timer.at;
                timer.callback();
                await new Promise(setImmediate);
            }
            ms = until;
        },
        make: (...args) => new Element(...args),
    };
}

function task(id, status, artifacts = []) {
    return {id, title: id, goal: id, kind: 'engineering', status, state: status, revision: id + status,
        parents: [], runs: [], controller_evidence: [], events: [], criteria: [], artifacts};
}

test('idle Project Map reconciles four times per minute and keeps unrelated task updates from closing a 3D preview', async t => {
    const fixture = {
        project: {id: 'p_first', name: 'First', revision: 'fixed', brief: {objective: 'Fixture'}},
        tasks: [task('t_model', 'done', [{path: 'part.stl'}]), task('t_update', 'running')],
        revision: 'initial',
    };
    let reads = 0;
    let disposed = 0;
    const env = environment(t, ({arguments: args}) => {
        if (args.action === 'availability') return {project_map: true, notes: true};
        if (args.action === 'list') return {projects: [fixture.project]};
        if (args.action === 'map') {reads++;return structuredClone(fixture);}
        if (args.action === 'artifact') return {path:args.path, kind:'html', viewer:'model'};
        throw Error(args.action);
    });
    globalThis.fixtureArtifact = () => Object.assign(env.make('fixture-model'), {dispose() {disposed++;}, setVisible() {}});
    t.after(() => delete globalThis.fixtureArtifact);
    const {renderProjectMap} = await import(moduleURL(renderSource('project-map.js').replace('./artifact-view.js', artifactModule)));
    const windowState = {spec: {text: 'p_first', selected_task: 't_model'}, body:env.make('div')};
    await renderProjectMap(windowState, {make:env.make, manager:{changed() {}}});
    await env.advance(60000);
    assert.equal(reads, 5, 'initial load plus four reconciliations, versus 25 previously');
    const buttons = label => windowState.body.querySelectorAll('button').find(node => node.textContent === label);
    await buttons('part.stl').onclick();
    const view = windowState.body.querySelector('fixture-model');
    assert.ok(view);
    fixture.tasks[1] = task('t_update', 'done');
    fixture.revision = 'task update';
    const completed = {type:'activity.updated', item:{kind:'task', project:'p_first', task_id:'t_update', native_status:'done'}};
    env.event(completed);env.event(completed);
    await env.advance(199);
    assert.equal(reads, 5);
    await env.advance(1);
    assert.equal(reads, 6);
    assert.strictEqual(windowState.body.querySelector('fixture-model'), view);
    assert.equal(disposed, 0);
    env.event(completed);
    await env.advance(200);
    assert.equal(reads, 6, 'the current native status does not cause a feedback refresh');
    windowState.visibility(false);
    await env.advance(60000);
    assert.equal(reads, 6, 'hidden panels do not load');
    windowState.visibility(true);
    await env.advance(0);
    assert.equal(reads, 7, 'restoring the panel reconciles once');
    windowState.dispose();
    await env.advance(60000);
    assert.equal(reads, 7);
    assert.equal(disposed, 1);
});

test('late preview from a previous project is released without attaching it to the new project', async t => {
    const projects = [{id:'p_first', name:'First'}, {id:'p_second', name:'Second'}];
    const token = 'a'.repeat(64);
    let releasePreview;
    const pending = new Promise(resolve => { releasePreview = resolve; });
    const releases = [];
    const env = environment(t, ({arguments: args}) => {
        if (args.action === 'availability') return {project_map:true};
        if (args.action === 'list') return {projects};
        if (args.action === 'map') {
            const project = projects.find(item => item.id === args.project);
            return {project:{...project, revision:'unchanged', brief:{objective:'Fixture'}}, revision:project.id,
                tasks:[task('t_model','done',[{path:'part.stl'}])]};
        }
        if (args.action === 'artifact') {assert.equal(args.project, 'p_first');return pending;}
        if (args.action === 'release_preview') {releases.push(args.token);return {ok:true};}
        throw Error(args.action);
    });
    globalThis.fixtureArtifact = () => assert.fail('A discarded response must never construct an iframe');
    t.after(() => delete globalThis.fixtureArtifact);
    const {renderProjectMap} = await import(moduleURL(renderSource('project-map.js').replace('./artifact-view.js', artifactModule)));
    const windowState = {spec:{text:'p_first', selected_task:'t_model'}, body:env.make('div')};
    await renderProjectMap(windowState, {make:env.make, manager:{changed() {}}});
    const selected = windowState.body.querySelectorAll('button').find(node => node.textContent === 'part.stl');
    const opening = selected.onclick();
    const chooser = windowState.body.querySelector('select');
    chooser.value = 'p_second';
    await chooser.onchange();
    releasePreview({path:'part.stl', kind:'html', viewer:'model', preview_url:'/project-preview/' + token});
    await opening;
    assert.equal(windowState.spec.text, 'p_second');
    assert.equal(windowState.spec.selected_artifact, undefined);
    assert.deepEqual(releases, [token]);
    windowState.dispose();
});

test('shared vault reading view opens local wiki links and leaves untrusted markup as text', async t => {
    const names = ['Project.md', 'Measurements.md'];
    const notes = new Map([
        ['Project.md', '# Fixture\n\nSee [[Measurements|the caliper notes]].\n<script>never execute this</script>'],
        ['Measurements.md', '# Check fit\n- 26 mm'],
    ]);
    const env = environment(t, ({arguments: args}) => {
        if (args.action === 'vault_read') return {note:args.note, notes:names, document:notes.get(args.note) || '', exists:notes.has(args.note), revision:'current'};
        if (args.action === 'vault_save') {notes.set(args.note,args.text);return {note:args.note, document:args.text, exists:true, revision:'saved'};}
        throw Error(args.action);
    });
    const {renderNotes} = await import(moduleURL(renderSource('notes.js')));
    const windowState = {spec:{text:'project:p_fixture'}, body:env.make('div')};
    await renderNotes(windowState, {make:env.make});
    const buttons = label => windowState.body.querySelectorAll('button').find(node => node.textContent === label);
    buttons('Reading view').onclick();
    assert.ok(windowState.body.querySelector('h1'));
    assert.equal(windowState.body.querySelector('script'), undefined);
    await buttons('the caliper notes').onclick();
    const editor = windowState.body.querySelector('textarea');
    assert.match(editor.value, /26 mm/);
    buttons('Edit Markdown').onclick();
    editor.value += '\n- Keep clearance';
    editor.oninput();
    const chooser = windowState.body.querySelector('select');
    chooser.value = 'Project.md';
    await chooser.onchange();
    assert.equal(chooser.value, 'Measurements.md', 'changing notes does not discard an unsaved draft');
    await buttons('Save notes').onclick();
    assert.match(notes.get('Measurements.md'), /clearance/);
    windowState.dispose();
});

test('panel snapshots carry project identifiers and omit note text', async () => {
    const {WindowManager} = await import(moduleURL(renderSource('window-manager.js')));
    const windows = new Map([
        ['linked', {id:'linked', kind:'notes', spec:{text:'project:p_fixture'}}],
        ['standalone', {id:'standalone', kind:'notes', spec:{text:'legacy-notebook'}}],
        ['projects', {id:'projects', kind:'project', spec:{text:'p_fixture', selected_task:'t_fixture'}}],
    ]);
    const [linked, standalone, projects] = WindowManager.prototype.snapshot.call({windows, focused:'linked'});
    assert.equal(linked.project, 'p_fixture');
    assert.equal(linked.text, undefined);
    assert.equal(linked.task_id, undefined);
    assert.equal(standalone.project, undefined);
    assert.equal(projects.project, 'p_fixture');
    assert.equal(projects.task_id, 't_fixture');
});
