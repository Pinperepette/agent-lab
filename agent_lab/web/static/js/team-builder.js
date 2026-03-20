// Team Builder — Interactive Graph Editor

let agents = [];
let waves = [[],[]]; // array of arrays of agent indices
let nextId = 1;
let selectedAgent = null;
let dragging = null;
let connecting = null;
let orchestratorName = null; // name of the orchestrator agent (if strategy=orchestrated)
let graphZoom = 1;

const ALL_TOOLS = [
    'Read', 'Write', 'Edit', 'Glob', 'Grep', 'Bash',
    'Agent', 'WebFetch', 'WebSearch', 'NotebookEdit',
];
const DEFAULT_CODE_TOOLS = ['Read', 'Write', 'Edit', 'Glob', 'Grep', 'Bash'];
const DEFAULT_REPORT_TOOLS = ['Read', 'Glob', 'Grep', 'Bash'];

// ─── Node layout constants ───
const NODE_W = 160;
const NODE_H = 60;
const WAVE_PAD_TOP = 36;
const WAVE_GAP = 100;
const NODE_GAP_X = 20;
const LANE_PAD_X = 20;
const PORT_R = 6;

function makeAgent(overrides = {}) {
    const a = {
        id: nextId++,
        name: `agent-${nextId - 1}`,
        role: '',
        task: '',
        mode: 'code',
        model: 'sonnet',
        effort: 'high',
        timeout: 600,
        depends_on: [],
        allowed_tools: null,
        // v0.2 fields
        cache_ttl: 0,
        context_mode: 'full',
        max_context_lines: 500,
        review_by: null,
        max_review_loops: 0,
        review_criteria: '',
        verify_command: '',
        max_verify_retries: 2,
        dynamic: false,
        // visual position (computed)
        x: 0, y: 0,
        ...overrides,
    };
    return a;
}

// ─── Init ───
export function initBuilder() {
    document.getElementById('btn-add-agent').addEventListener('click', () => {
        const a = makeAgent();
        agents.push(a);
        // Add to first wave that has fewest agents
        let minWave = 0, minCount = Infinity;
        waves.forEach((w, i) => { if (w.length < minCount) { minCount = w.length; minWave = i; }});
        waves[minWave].push(agents.length - 1);
        renderGraph();
    });

    document.getElementById('btn-add-wave').addEventListener('click', () => {
        waves.push([]);
        renderGraph();
    });

    document.getElementById('detail-close').addEventListener('click', () => {
        selectedAgent = null;
        renderDetailPanel();
        renderGraph();
    });

    // Zoom via mouse wheel on graph wrapper
    const graphWrap = document.getElementById('graph-canvas-wrap');
    graphWrap.addEventListener('wheel', (e) => {
        e.preventDefault();
        const delta = e.deltaY > 0 ? -0.1 : 0.1;
        graphZoom = Math.min(3, Math.max(0.2, graphZoom + delta));
        const svg = document.getElementById('graph-svg');
        svg.style.transform = `scale(${graphZoom})`;
        svg.style.transformOrigin = '0 0';
    }, { passive: false });

    // Fit button
    document.getElementById('btn-graph-fit').addEventListener('click', () => {
        const wrap = document.getElementById('graph-canvas-wrap');
        const svg = document.getElementById('graph-svg');
        const svgW = parseFloat(svg.style.width) || svg.getBoundingClientRect().width;
        const svgH = parseFloat(svg.style.height) || svg.getBoundingClientRect().height;
        const wrapW = wrap.clientWidth;
        const wrapH = wrap.clientHeight;
        graphZoom = Math.min(wrapW / svgW, wrapH / svgH, 1);
        graphZoom = Math.max(0.2, graphZoom);
        svg.style.transform = `scale(${graphZoom})`;
        svg.style.transformOrigin = '0 0';
        wrap.scrollTop = 0;
        wrap.scrollLeft = 0;
    });

    // Templates dropdown
    const templateSelect = document.getElementById('template-select');
    if (templateSelect) {
        templateSelect.addEventListener('change', async () => {
            const templateId = templateSelect.value;
            if (!templateId) return;
            templateSelect.value = '';
            try {
                const res = await fetch('/api/templates');
                const templates = await res.json();
                const tpl = templates.find(t => t.id === templateId);
                if (tpl) {
                    loadTeamIntoBuilder(tpl);
                }
            } catch (e) {
                console.error('Failed to load template', e);
            }
        });
    }

    // Default team
    agents.push(makeAgent({ name: 'planner', role: 'Analyze the task and create a plan', mode: 'report' }));
    agents.push(makeAgent({ name: 'developer', role: 'Implement the plan by writing code', mode: 'code', depends_on: ['planner'] }));
    agents.push(makeAgent({ name: 'reviewer', role: 'Review code, fix issues, ensure quality', mode: 'code', depends_on: ['developer'] }));
    waves = [[0], [1], [2]];

    renderGraph();
    renderDetailPanel();
}

export function rerenderGraph() {
    renderGraph();
    renderDetailPanel();
}

export function loadTeamIntoBuilder(team) {
    document.getElementById('team-name').value = team.name || '';
    document.getElementById('team-task').value = team.task || '';
    document.getElementById('team-workdir').value = team.work_dir || '.';
    document.getElementById('team-strategy').value = team.strategy || 'pipeline';
    orchestratorName = team.orchestrator || null;
    const dynCheckbox = document.getElementById('team-allow-dynamic');
    if (dynCheckbox) dynCheckbox.checked = team.allow_dynamic_deps || false;
    const mergeCheckbox = document.getElementById('team-smart-merge');
    if (mergeCheckbox) mergeCheckbox.checked = team.smart_merge || false;
    // Store adaptive fields for passthrough
    window._teamExtra = {
        goals: team.goals || null,
        stop: team.stop || null,
        system_agents: team.system_agents || null,
        shared_state: team.shared_state || null,
        budget_tokens: team.budget_tokens || 0,
    };

    agents = (team.agents || []).map(a => makeAgent({
        name: a.name,
        role: a.role,
        task: a.task || '',
        mode: a.mode || 'code',
        model: a.model || 'sonnet',
        effort: a.effort || 'high',
        timeout: a.timeout || 600,
        depends_on: a.depends_on || [],
        allowed_tools: a.allowed_tools || null,
        cache_ttl: a.cache_ttl || 0,
        context_mode: a.context_mode || 'full',
        max_context_lines: a.max_context_lines || 500,
        review_by: a.review_by || null,
        max_review_loops: a.max_review_loops || 0,
        review_criteria: a.review_criteria || '',
        verify_command: a.verify_command || '',
        max_verify_retries: a.max_verify_retries != null ? a.max_verify_retries : 2,
        dynamic: a.dynamic || false,
    }));

    // Compute waves from depends_on
    waves = computeWavesFromDeps();
    selectedAgent = null;
    renderGraph();
    renderDetailPanel();
}

export function getTeamFromBuilder() {
    const strategy = document.getElementById('team-strategy').value;
    const result = {
        name: document.getElementById('team-name').value,
        task: document.getElementById('team-task').value,
        work_dir: document.getElementById('team-workdir').value,
        strategy: strategy,
    };
    if (strategy === 'orchestrated' && orchestratorName) {
        result.orchestrator = orchestratorName;
    }
    if (document.getElementById('team-allow-dynamic')?.checked) {
        result.allow_dynamic_deps = true;
    }
    if (document.getElementById('team-smart-merge')?.checked) {
        result.smart_merge = true;
    }
    // Pass through adaptive fields
    const extra = window._teamExtra || {};
    if (extra.goals) result.goals = extra.goals;
    if (extra.stop) result.stop = extra.stop;
    if (extra.system_agents) result.system_agents = extra.system_agents;
    if (extra.shared_state) result.shared_state = extra.shared_state;
    if (extra.budget_tokens) result.budget_tokens = extra.budget_tokens;
    result.agents = agents.map(a => {
            const out = { name: a.name, role: a.role, mode: a.mode, model: a.model };
            if (a.task) out.task = a.task;
            if (a.depends_on.length) out.depends_on = [...a.depends_on];
            if (a.effort !== 'high') out.effort = a.effort;
            if (a.timeout !== 600) out.timeout = a.timeout;
            if (a.allowed_tools) out.allowed_tools = [...a.allowed_tools];
            if (a.cache_ttl > 0) out.cache_ttl = a.cache_ttl;
            if (a.context_mode !== 'full') out.context_mode = a.context_mode;
            if (a.max_context_lines !== 500) out.max_context_lines = a.max_context_lines;
            if (a.review_by) out.review_by = a.review_by;
            if (a.max_review_loops > 0) out.max_review_loops = a.max_review_loops;
            if (a.review_criteria) out.review_criteria = a.review_criteria;
            if (a.verify_command) out.verify_command = a.verify_command;
            if (a.max_verify_retries !== 2) out.max_verify_retries = a.max_verify_retries;
            if (a.dynamic) out.dynamic = true;
            return out;
        });
    return result;
}

function computeWavesFromDeps() {
    const resolved = new Set();
    const result = [];
    const remaining = agents.map((_, i) => i);

    while (remaining.length) {
        const wave = [];
        for (const idx of remaining) {
            const deps = new Set(agents[idx].depends_on || []);
            let ok = true;
            for (const d of deps) { if (!resolved.has(d)) { ok = false; break; } }
            if (ok) wave.push(idx);
        }
        if (!wave.length) { wave.push(...remaining); }
        for (const idx of wave) {
            resolved.add(agents[idx].name);
            remaining.splice(remaining.indexOf(idx), 1);
        }
        result.push(wave);
    }
    return result;
}

// ─── SVG Graph Rendering ───
function renderGraph() {
    const svg = document.getElementById('graph-svg');
    const wrap = document.getElementById('graph-canvas-wrap');

    // Remove empty trailing waves
    while (waves.length > 1 && waves[waves.length - 1].length === 0) {
        waves.pop();
    }

    // Compute node positions
    const maxNodesInWave = Math.max(...waves.map(w => w.length), 1);
    const svgW = Math.max(wrap.clientWidth - 4, LANE_PAD_X * 2 + maxNodesInWave * (NODE_W + NODE_GAP_X));
    const svgH = WAVE_PAD_TOP + waves.length * (NODE_H + WAVE_GAP) + 40;

    waves.forEach((wave, wi) => {
        const totalW = wave.length * NODE_W + (wave.length - 1) * NODE_GAP_X;
        const startX = (svgW - totalW) / 2;
        wave.forEach((agentIdx, ni) => {
            agents[agentIdx].x = startX + ni * (NODE_W + NODE_GAP_X);
            agents[agentIdx].y = WAVE_PAD_TOP + wi * (NODE_H + WAVE_GAP);
        });
    });

    svg.setAttribute('viewBox', `0 0 ${svgW} ${svgH}`);
    svg.style.width = svgW + 'px';
    svg.style.height = svgH + 'px';

    let html = `<defs>
        <marker id="ah" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
            <polygon points="0 0, 10 3.5, 0 7" fill="#71717a"/>
        </marker>
        <marker id="ah-active" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
            <polygon points="0 0, 10 3.5, 0 7" fill="#c084fc"/>
        </marker>
    </defs>`;

    // Wave lane backgrounds
    waves.forEach((wave, wi) => {
        const y = WAVE_PAD_TOP + wi * (NODE_H + WAVE_GAP) - 12;
        const h = NODE_H + 24;
        html += `<rect class="wave-lane" x="0" y="${y}" width="${svgW}" height="${h}" rx="8"
                  data-wave="${wi}"/>`;
        html += `<text x="12" y="${y + 18}" class="wave-label-svg">WAVE ${wi + 1}</text>`;
    });

    // Connection lines (depends_on)
    agents.forEach((agent, toIdx) => {
        (agent.depends_on || []).forEach(depName => {
            const fromIdx = agents.findIndex(a => a.name === depName);
            if (fromIdx < 0) return;
            const from = agents[fromIdx];
            const to = agent;
            const x1 = from.x + NODE_W / 2;
            const y1 = from.y + NODE_H + PORT_R;
            const x2 = to.x + NODE_W / 2;
            const y2 = to.y - PORT_R;
            const cy = (y1 + y2) / 2;
            const isSelected = selectedAgent === toIdx || selectedAgent === fromIdx;
            const cls = isSelected ? 'conn-line conn-active' : 'conn-line';
            const marker = isSelected ? 'url(#ah-active)' : 'url(#ah)';
            html += `<path class="${cls}" d="M${x1},${y1} C${x1},${cy} ${x2},${cy} ${x2},${y2}" marker-end="${marker}"
                      data-from="${fromIdx}" data-to="${toIdx}"/>`;
        });
    });

    // Temp connection line while dragging
    if (connecting) {
        html += `<line class="conn-temp" x1="${connecting.x1}" y1="${connecting.y1}" x2="${connecting.x}" y2="${connecting.y}"/>`;
    }

    // Agent nodes
    const isOrchMode = document.getElementById('team-strategy').value === 'orchestrated';
    agents.forEach((agent, idx) => {
        const sel = selectedAgent === idx ? ' node-selected' : '';
        const modeClass = agent.mode === 'code' ? 'node-code' : 'node-report';
        const hasTask = agent.task ? ' has-task' : '';
        const isOrch = isOrchMode && agent.name === orchestratorName;
        const orchClass = isOrch ? ' node-orchestrator' : '';
        const dynClass = agent.dynamic ? ' node-dynamic' : '';
        html += `
            <g class="agent-node ${modeClass}${sel}${hasTask}${orchClass}${dynClass}" data-idx="${idx}" transform="translate(${agent.x},${agent.y})">
                <rect class="node-bg" width="${NODE_W}" height="${NODE_H}" rx="10" ${agent.dynamic ? 'stroke-dasharray="6 3"' : ''}/>
                ${isOrch ? `<text x="8" y="16" fill="#fbbf24" font-size="14">&#9733;</text>` : ''}
                <text class="node-name" x="${NODE_W/2}" y="24" text-anchor="middle">${agent.name}</text>
                <text class="node-meta" x="${NODE_W/2}" y="42" text-anchor="middle">${isOrch ? 'orchestrator' : agent.mode} · ${agent.model}</text>
                <!-- Top port (input) -->
                <circle class="port port-in" cx="${NODE_W/2}" cy="${-PORT_R}" r="${PORT_R}" data-idx="${idx}" data-port="in"/>
                <!-- Bottom port (output) -->
                <circle class="port port-out" cx="${NODE_W/2}" cy="${NODE_H + PORT_R}" r="${PORT_R}" data-idx="${idx}" data-port="out"/>
                ${agent.task ? `<circle class="task-indicator" cx="${NODE_W - 8}" cy="8" r="4"/>` : ''}
            </g>`;
    });

    svg.innerHTML = html;

    // Attach events
    svg.querySelectorAll('.agent-node').forEach(node => {
        node.addEventListener('pointerdown', onNodePointerDown);
    });

    svg.querySelectorAll('.port-out').forEach(port => {
        port.addEventListener('pointerdown', onPortPointerDown);
    });

    svg.querySelectorAll('.conn-line').forEach(line => {
        line.addEventListener('dblclick', onConnDblClick);
    });
}

// ─── Node Drag (with click detection via threshold) ───
const DRAG_THRESHOLD = 5;

function onNodePointerDown(e) {
    if (e.target.classList.contains('port')) return;
    const idx = parseInt(e.currentTarget.dataset.idx);
    const agent = agents[idx];
    const svg = document.getElementById('graph-svg');
    const startPt = svgPoint(svg, e);
    let isDragging = false;
    let totalDist = 0;

    const origX = agent.x;
    const origY = agent.y;
    const offsetX = startPt.x - agent.x;
    const offsetY = startPt.y - agent.y;
    const startWave = getWaveOf(idx);

    const nodeEl = e.currentTarget;

    const onMove = (ev) => {
        const p = svgPoint(svg, ev);
        const dx = p.x - startPt.x;
        const dy = p.y - startPt.y;
        totalDist = Math.sqrt(dx * dx + dy * dy);

        if (totalDist > DRAG_THRESHOLD) {
            isDragging = true;
            // Move just the node transform — don't re-render the whole graph
            agent.x = p.x - offsetX;
            agent.y = p.y - offsetY;
            nodeEl.setAttribute('transform', `translate(${agent.x},${agent.y})`);
        }
    };

    const onUp = (ev) => {
        document.removeEventListener('pointermove', onMove);
        document.removeEventListener('pointerup', onUp);

        if (isDragging) {
            // Determine drop wave
            const p = svgPoint(svg, ev);
            const targetWave = getWaveAtY(p.y);

            if (targetWave !== startWave && targetWave >= 0) {
                waves[startWave] = waves[startWave].filter(i => i !== idx);
                if (targetWave >= waves.length) waves.push([]);
                waves[targetWave].push(idx);
                autoFixDeps();
            }
            renderGraph();
        } else {
            // It was a click — select the agent
            selectedAgent = (selectedAgent === idx) ? null : idx;
            renderGraph();
            renderDetailPanel();
        }
    };

    document.addEventListener('pointermove', onMove);
    document.addEventListener('pointerup', onUp);
    e.preventDefault();
}

// ─── Port Drag (Connection) ───
function onPortPointerDown(e) {
    e.stopPropagation();
    const idx = parseInt(e.target.dataset.idx);
    const agent = agents[idx];
    const svg = document.getElementById('graph-svg');

    connecting = {
        fromIdx: idx,
        x1: agent.x + NODE_W / 2,
        y1: agent.y + NODE_H + PORT_R,
        x: agent.x + NODE_W / 2,
        y: agent.y + NODE_H + PORT_R + 20,
    };

    const hint = document.getElementById('graph-hint');
    hint.textContent = `Connecting from "${agent.name}" — drop on another agent's input port`;
    hint.classList.add('hint-active');

    const onMove = (ev) => {
        const p = svgPoint(svg, ev);
        connecting.x = p.x;
        connecting.y = p.y;
        renderGraph();
    };

    const onUp = (ev) => {
        document.removeEventListener('pointermove', onMove);
        document.removeEventListener('pointerup', onUp);

        // Check if we're over an input port
        const target = ev.target;
        if (target.classList && target.classList.contains('port-in')) {
            const toIdx = parseInt(target.dataset.idx);
            if (toIdx !== idx) {
                const fromName = agents[idx].name;
                if (!agents[toIdx].depends_on.includes(fromName)) {
                    agents[toIdx].depends_on.push(fromName);
                }
            }
        }

        connecting = null;
        hint.textContent = 'Drag agents between waves. Drag from port to port to connect.';
        hint.classList.remove('hint-active');
        renderGraph();
    };

    document.addEventListener('pointermove', onMove);
    document.addEventListener('pointerup', onUp);
    e.preventDefault();
}

// ─── Delete Connection ───
function onConnDblClick(e) {
    const fromIdx = parseInt(e.target.dataset.from);
    const toIdx = parseInt(e.target.dataset.to);
    const fromName = agents[fromIdx].name;
    agents[toIdx].depends_on = agents[toIdx].depends_on.filter(d => d !== fromName);
    renderGraph();
}

// ─── Wave Drop ───
function onWaveDrop(e) {
    // Handled in node drag onUp
}

// ─── Helpers ───
function svgPoint(svg, e) {
    const rect = svg.getBoundingClientRect();
    const viewBox = svg.viewBox.baseVal;
    // getBoundingClientRect accounts for CSS transform scale,
    // so viewBox/rect ratio already incorporates zoom correctly.
    const scaleX = viewBox.width / rect.width;
    const scaleY = viewBox.height / rect.height;
    return {
        x: (e.clientX - rect.left) * scaleX,
        y: (e.clientY - rect.top) * scaleY,
    };
}

function getWaveOf(agentIdx) {
    for (let i = 0; i < waves.length; i++) {
        if (waves[i].includes(agentIdx)) return i;
    }
    return 0;
}

function getWaveAtY(y) {
    for (let wi = 0; wi < waves.length; wi++) {
        const laneY = WAVE_PAD_TOP + wi * (NODE_H + WAVE_GAP) - 12;
        const laneH = NODE_H + 24;
        if (y >= laneY && y <= laneY + laneH) return wi;
    }
    // If below all waves, target a new wave
    return waves.length;
}

function autoFixDeps() {
    // Warn/hint if deps violate wave order (but don't auto-remove)
}

// ─── Detail Panel ───
function renderDetailPanel() {
    const title = document.getElementById('detail-title');
    const body = document.getElementById('detail-body');
    const panel = document.getElementById('detail-panel');

    if (selectedAgent === null || selectedAgent >= agents.length) {
        panel.classList.remove('open');
        title.textContent = 'Select an agent';
        body.innerHTML = '<p class="muted">Click an agent node in the graph to edit it.</p>';
        return;
    }

    panel.classList.add('open');
    const agent = agents[selectedAgent];
    const idx = selectedAgent;

    const codeActive = agent.mode === 'code' ? 'active-code' : '';
    const reportActive = agent.mode === 'report' ? 'active-report' : '';

    const activeTools = agent.allowed_tools
        || (agent.mode === 'code' ? DEFAULT_CODE_TOOLS : DEFAULT_REPORT_TOOLS);
    const isCustomTools = agent.allowed_tools !== null;

    const toolChips = ALL_TOOLS.map(tool => {
        const active = activeTools.includes(tool);
        return `<span class="tool-chip ${active ? 'active' : ''}" data-tool="${tool}">${tool}</span>`;
    }).join('') + (isCustomTools ? '<span class="tool-reset" title="Reset to defaults">reset</span>' : '');

    const depsList = agent.depends_on.map(d =>
        `<span class="dep-tag" data-dep="${d}">${d} &times;</span>`
    ).join('');

    const availDeps = agents.filter((a, i) => i !== idx && !agent.depends_on.includes(a.name));
    const depOptions = availDeps.map(a => `<option value="${a.name}">${a.name}</option>`).join('');

    title.textContent = agent.name;

    body.innerHTML = `
        <div class="detail-section">
            <div class="field">
                <label>Name</label>
                <input type="text" value="${agent.name}" data-field="name" spellcheck="false" autocomplete="off"/>
            </div>
            <div class="field">
                <label>Mode</label>
                <div class="mode-toggle">
                    <button class="${codeActive}" data-mode="code">code</button>
                    <button class="${reportActive}" data-mode="report">report</button>
                </div>
            </div>
            <div class="field">
                <label>Role</label>
                <textarea rows="2" data-field="role" spellcheck="true" lang="">${agent.role}</textarea>
            </div>
            <div class="field">
                <label>Task <span class="label-hint">(specific to this agent, optional)</span></label>
                <textarea rows="3" data-field="task" spellcheck="true" lang="" placeholder="Leave empty to use the team goal...">${agent.task || ''}</textarea>
            </div>
        </div>
        <div class="detail-section">
            <div class="detail-row">
                <div class="field">
                    <label>Model</label>
                    <input type="text" list="model-list" data-field="model" value="${agent.model}" spellcheck="false" autocomplete="off"/>
                    <datalist id="model-list">
                        <option value="haiku">
                        <option value="sonnet">
                        <option value="opus">
                    </datalist>
                </div>
                <div class="field">
                    <label>Effort</label>
                    <select data-field="effort">
                        <option value="low" ${agent.effort === 'low' ? 'selected' : ''}>low</option>
                        <option value="medium" ${agent.effort === 'medium' ? 'selected' : ''}>medium</option>
                        <option value="high" ${agent.effort === 'high' ? 'selected' : ''}>high</option>
                        <option value="max" ${agent.effort === 'max' ? 'selected' : ''}>max</option>
                    </select>
                </div>
            </div>
            <div class="field">
                <label>Timeout <span class="label-hint">(seconds)</span></label>
                <input type="number" value="${agent.timeout}" data-field="timeout" min="30" max="3600" step="30"/>
            </div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Tools</label>
            <div class="tool-chips">${toolChips}</div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Receives from</label>
            <div class="dep-tags-detail">${depsList}
                ${depOptions ? `<select class="dep-add-select"><option value="">+ add...</option>${depOptions}</select>` : ''}
            </div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Memory / Context</label>
            <div class="detail-row">
                <div class="field">
                    <label>Context mode</label>
                    <select data-field="context_mode">
                        <option value="full" ${agent.context_mode === 'full' ? 'selected' : ''}>full</option>
                        <option value="summary" ${agent.context_mode === 'summary' ? 'selected' : ''}>summary</option>
                        <option value="relevant" ${agent.context_mode === 'relevant' ? 'selected' : ''}>relevant</option>
                    </select>
                </div>
                <div class="field">
                    <label>Max context lines</label>
                    <input type="number" value="${agent.max_context_lines}" data-field="max_context_lines" min="10" max="5000" step="50"/>
                </div>
            </div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Review Loop</label>
            <div class="detail-row">
                <div class="field">
                    <label>Reviewed by</label>
                    <select data-field="review_by">
                        <option value="">none</option>
                        ${agents.filter((a, i) => i !== idx).map(a =>
                            `<option value="${a.name}" ${agent.review_by === a.name ? 'selected' : ''}>${a.name}</option>`
                        ).join('')}
                    </select>
                </div>
                <div class="field">
                    <label>Max loops</label>
                    <input type="number" value="${agent.max_review_loops}" data-field="max_review_loops" min="0" max="5"/>
                </div>
            </div>
            <div class="field">
                <label>Review criteria <span class="label-hint">(optional)</span></label>
                <textarea rows="2" data-field="review_criteria" placeholder="Custom review prompt...">${agent.review_criteria || ''}</textarea>
            </div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Verification Sandbox</label>
            <div class="field">
                <label>Verify command <span class="label-hint">(e.g. pytest, npm test)</span></label>
                <input type="text" value="${agent.verify_command || ''}" data-field="verify_command" spellcheck="false" placeholder="Leave empty to skip"/>
            </div>
            <div class="detail-row">
                <div class="field">
                    <label>Max retries</label>
                    <input type="number" value="${agent.max_verify_retries}" data-field="max_verify_retries" min="0" max="5"/>
                </div>
                <div class="field">
                    <label>Cache TTL <span class="label-hint">(seconds)</span></label>
                    <input type="number" value="${agent.cache_ttl}" data-field="cache_ttl" min="0" step="60"/>
                </div>
            </div>
        </div>
        <div class="detail-section">
            <label class="tools-label">Dynamic Agent</label>
            <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
                <input type="checkbox" ${agent.dynamic ? 'checked' : ''} class="dynamic-toggle"/>
                <span>Only activated via directives from other agents</span>
            </label>
        </div>
        ${document.getElementById('team-strategy').value === 'orchestrated' ? `
        <div class="detail-section">
            <label class="tools-label">Orchestrator</label>
            <button class="btn btn-sm orch-toggle ${orchestratorName === agent.name ? 'btn-orch-active' : ''}">
                ${orchestratorName === agent.name ? '&#9733; This is the orchestrator' : 'Set as orchestrator'}
            </button>
            <p class="muted" style="margin-top:6px;font-size:11px">
                ${orchestratorName === agent.name
                    ? 'This agent decides which workers to call and when.'
                    : 'The orchestrator dynamically coordinates other agents.'}
            </p>
        </div>` : ''}
        <div class="detail-section">
            <button class="btn btn-sm btn-danger delete-agent-btn">Delete Agent</button>
        </div>
    `;

    // Wire events
    body.querySelectorAll('input, textarea').forEach(el => {
        el.addEventListener('input', (e) => {
            const field = e.target.dataset.field;
            if (field) {
                if (field === 'name') {
                    const oldName = agents[idx].name;
                    const newName = e.target.value;
                    agents[idx].name = newName;
                    // Update depends_on references in all other agents
                    if (oldName !== newName) {
                        agents.forEach((a, i) => {
                            if (i !== idx) {
                                a.depends_on = a.depends_on.map(d => d === oldName ? newName : d);
                            }
                        });
                        // Update orchestratorName if it matches the old name
                        if (orchestratorName === oldName) {
                            orchestratorName = newName;
                        }
                        // Update review_by references
                        agents.forEach((a, i) => {
                            if (i !== idx && a.review_by === oldName) {
                                a.review_by = newName;
                            }
                        });
                    }
                    title.textContent = newName;
                    renderGraph();
                } else {
                    const intFields = ['timeout', 'max_context_lines', 'max_review_loops', 'max_verify_retries', 'cache_ttl'];
                    if (intFields.includes(field)) {
                        agents[idx][field] = parseInt(e.target.value) || 0;
                    } else {
                        agents[idx][field] = e.target.value;
                    }
                    if (field === 'model') renderGraph();
                }
            }
        });
    });

    body.querySelectorAll('select[data-field]').forEach(el => {
        el.addEventListener('change', (e) => {
            const field = e.target.dataset.field;
            if (field === 'review_by') {
                agents[idx].review_by = e.target.value || null;
            } else {
                agents[idx][field] = e.target.value;
            }
            renderGraph();
        });
    });

    const dynamicToggle = body.querySelector('.dynamic-toggle');
    if (dynamicToggle) {
        dynamicToggle.addEventListener('change', () => {
            agents[idx].dynamic = dynamicToggle.checked;
            renderGraph();
        });
    }

    body.querySelectorAll('.mode-toggle button').forEach(btn => {
        btn.addEventListener('click', () => {
            agents[idx].mode = btn.dataset.mode;
            if (agents[idx].allowed_tools === null) {} // keep default
            renderGraph();
            renderDetailPanel();
        });
    });

    body.querySelectorAll('.tool-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            const tool = chip.dataset.tool;
            if (agents[idx].allowed_tools === null) {
                agents[idx].allowed_tools = [...(agents[idx].mode === 'code' ? DEFAULT_CODE_TOOLS : DEFAULT_REPORT_TOOLS)];
            }
            if (agents[idx].allowed_tools.includes(tool)) {
                agents[idx].allowed_tools = agents[idx].allowed_tools.filter(t => t !== tool);
            } else {
                agents[idx].allowed_tools.push(tool);
            }
            renderDetailPanel();
        });
    });

    const resetBtn = body.querySelector('.tool-reset');
    if (resetBtn) {
        resetBtn.addEventListener('click', () => {
            agents[idx].allowed_tools = null;
            renderDetailPanel();
        });
    }

    body.querySelectorAll('.dep-tag').forEach(tag => {
        tag.addEventListener('click', () => {
            agents[idx].depends_on = agents[idx].depends_on.filter(d => d !== tag.dataset.dep);
            renderGraph();
            renderDetailPanel();
        });
    });

    const depSelect = body.querySelector('.dep-add-select');
    if (depSelect) {
        depSelect.addEventListener('change', () => {
            if (depSelect.value) {
                agents[idx].depends_on.push(depSelect.value);
                renderGraph();
                renderDetailPanel();
            }
        });
    }

    const orchBtn = body.querySelector('.orch-toggle');
    if (orchBtn) {
        orchBtn.addEventListener('click', () => {
            if (orchestratorName === agent.name) {
                orchestratorName = null;
            } else {
                orchestratorName = agent.name;
            }
            renderGraph();
            renderDetailPanel();
        });
    }

    body.querySelector('.delete-agent-btn').addEventListener('click', () => {
        const name = agents[idx].name;
        if (orchestratorName === name) orchestratorName = null;
        agents.splice(idx, 1);
        waves = waves.map(w => w.filter(i => i !== idx).map(i => i > idx ? i - 1 : i));
        agents.forEach(a => { a.depends_on = a.depends_on.filter(d => d !== name); });
        selectedAgent = null;
        renderGraph();
        renderDetailPanel();
    });
}
