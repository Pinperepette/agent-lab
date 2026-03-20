// Runner module — WebSocket client for real-time agent execution

import { toast } from './app.js';

let ws = null;
let agentOutputs = {};
let agentStatuses = {};
let activeAgent = null;
let wavePlan = [];
let currentRunId = null;
let isRunning = false;
let outputDirty = false;
let rafPending = false;
let currentState = null;
let goalsStatus = [];
let runMetrics = { iterations: 0, agents: 0, tokens: 0 };
const MAX_OUTPUT_LINES = 5000;

export function initRunner() {
    document.getElementById('btn-cancel')?.addEventListener('click', cancelRun);
    document.getElementById('btn-export')?.addEventListener('click', exportOutput);
    document.getElementById('btn-copy')?.addEventListener('click', copyOutput);
}

export function startRun(team, permissionMode = 'default') {
    agentOutputs = {};
    agentStatuses = {};
    activeAgent = null;
    wavePlan = [];
    isRunning = true;
    currentState = null;
    goalsStatus = [];
    runMetrics = { iterations: 0, agents: 0, tokens: 0 };

    updateRunControls();

    document.getElementById('wave-progress').innerHTML =
        '<div class="empty-state"><div class="icon" style="animation:dot-pulse 1s infinite">&#9654;</div><p>Connecting...</p></div>';
    document.getElementById('agent-tabs').innerHTML = '';
    document.getElementById('output-content').innerHTML = '';
    document.getElementById('output-content').className = 'markdown-output';

    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = new WebSocket(`${proto}://${location.host}/ws/run`);

    ws.onopen = () => {
        ws.send(JSON.stringify({
            type: 'run_start',
            team: team,
            permission_mode: permissionMode,
        }));
    };

    ws.onmessage = (event) => handleEvent(JSON.parse(event.data));
    ws.onerror = () => { toast('WebSocket error', 'error'); setFinished(); };
    ws.onclose = () => { setFinished(); };
}

function cancelRun() {
    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'run_cancel' }));
        toast('Cancelling...', 'info');
    }
}

function setFinished() {
    isRunning = false;
    updateRunControls();
}

function updateRunControls() {
    const cancelBtn = document.getElementById('btn-cancel');
    const exportBtn = document.getElementById('btn-export');
    const copyBtn = document.getElementById('btn-copy');
    if (cancelBtn) cancelBtn.style.display = isRunning ? 'inline-flex' : 'none';
    if (exportBtn) exportBtn.style.display = !isRunning && Object.keys(agentOutputs).length ? 'inline-flex' : 'none';
    if (copyBtn) copyBtn.style.display = !isRunning && Object.keys(agentOutputs).length ? 'inline-flex' : 'none';
}

function handleEvent(data) {
    switch (data.type) {
        case 'run_id':
            currentRunId = data.run_id;
            break;

        case 'run_plan':
            wavePlan = data.waves;
            wavePlan.flat().forEach(a => {
                agentOutputs[a.name] = [];
                agentStatuses[a.name] = { status: 'pending', duration: null };
            });
            renderWaveProgress();
            renderAgentTabs();
            break;

        case 'agent_start':
            agentStatuses[data.agent] = { status: 'running', duration: null };
            if (!activeAgent) selectAgent(data.agent);
            renderWaveProgress();
            renderAgentTabs();
            break;

        case 'agent_output':
            if (!agentOutputs[data.agent]) agentOutputs[data.agent] = [];
            agentOutputs[data.agent].push(data.line);
            if (activeAgent === data.agent) scheduleStreamingRender();
            break;

        case 'agent_done':
            agentStatuses[data.agent] = {
                status: data.exit_code === 0 ? 'done' : 'failed',
                duration: data.duration,
            };
            renderWaveProgress();
            renderAgentTabs();
            if (activeAgent === data.agent) renderActiveOutput();
            break;

        case 'merge_info':
            toast(`Merge ${data.branch}: ${data.status}`, data.status === 'merged' ? 'success' : 'error');
            break;

        case 'merge_conflict':
            toast(`Merge conflict: ${data.branch} — ${data.status}`, 'error');
            break;

        case 'merge_resolved':
            toast(`Smart merge resolved: ${data.branch}`, 'success');
            break;

        case 'review_start':
            toast(`Reviewing ${data.agent} by ${data.reviewer} (loop ${data.loop})`, 'info');
            break;

        case 'review_result':
            toast(`Review ${data.agent}: ${data.verdict}`, data.verdict === 'PASS' ? 'success' : 'error');
            break;

        case 'review_retry':
            toast(`Re-running ${data.agent} (attempt ${data.loop}/${data.max_loops})`, 'info');
            break;

        case 'verify_start':
            toast(`Verifying ${data.agent} (attempt ${data.attempt})`, 'info');
            break;

        case 'verify_result':
            toast(
                `Verify ${data.agent}: ${data.exit_code === 0 ? 'PASS' : 'FAIL'}`,
                data.exit_code === 0 ? 'success' : 'error'
            );
            break;

        case 'verify_retry':
            toast(`Re-running ${data.agent} after verify fail (attempt ${data.attempt}/${data.max_retries})`, 'info');
            break;

        case 'state_update':
            currentState = data.state;
            renderStatePanel();
            break;

        case 'goals':
            goalsStatus = data.details || [];
            renderGoalsPanel();
            break;

        case 'iteration_start':
            runMetrics.iterations = data.iteration || runMetrics.iterations + 1;
            break;

        case 'stop':
            toast(`Runtime stopped: ${data.reason}`, data.reason?.includes('goals met') ? 'success' : 'info');
            break;

        case 'info':
            toast(data.message);
            break;

        case 'run_done':
            renderRunSummary(data.results);
            setFinished();
            break;

        case 'run_cancelled':
            toast('Run cancelled', 'info');
            setFinished();
            break;

        case 'error':
            toast(data.message, 'error');
            setFinished();
            break;
    }
}

function renderWaveProgress() {
    const container = document.getElementById('wave-progress');
    let html = '';

    wavePlan.forEach((wave, wi) => {
        if (wi > 0) html += '<span class="wave-arrow">&#8594;</span>';
        html += '<div class="wave-group">';
        html += `<span class="wave-label">Wave ${wi + 1}</span>`;
        html += '<div class="wave-agents">';
        wave.forEach(a => {
            const st = agentStatuses[a.name] || { status: 'pending' };
            const dur = st.duration != null ? ` (${st.duration.toFixed(1)}s)` : '';
            html += `<span class="agent-badge ${st.status}">${a.name}${dur}</span>`;
        });
        html += '</div></div>';
    });

    container.innerHTML = html;
}

function renderAgentTabs() {
    const container = document.getElementById('agent-tabs');
    const allAgents = wavePlan.flat();

    container.innerHTML = allAgents.map(a => {
        const st = agentStatuses[a.name] || { status: 'pending' };
        const isActive = activeAgent === a.name ? 'active' : '';
        const dur = st.duration != null ? `<span class="duration">${st.duration.toFixed(1)}s</span>` : '';
        return `<button class="agent-tab ${isActive}" data-agent="${a.name}">
            <span class="status-dot ${st.status}"></span>
            ${a.name} ${dur}
        </button>`;
    }).join('');

    container.querySelectorAll('.agent-tab').forEach(tab => {
        tab.addEventListener('click', () => selectAgent(tab.dataset.agent));
    });
}

function selectAgent(name) {
    activeAgent = name;
    document.querySelectorAll('.agent-tab').forEach(t =>
        t.classList.toggle('active', t.dataset.agent === name)
    );
    renderActiveOutput();
}

function scheduleStreamingRender() {
    outputDirty = true;
    if (!rafPending) {
        rafPending = true;
        requestAnimationFrame(() => {
            rafPending = false;
            if (outputDirty) {
                outputDirty = false;
                renderStreamingOutput();
            }
        });
    }
}

function renderStreamingOutput() {
    const content = document.getElementById('output-content');
    const lines = agentOutputs[activeAgent] || [];

    if (!lines.length) {
        content.innerHTML = '<span style="color:var(--text-muted)">Waiting for output...</span>';
        return;
    }

    // During streaming: show raw text in a <pre> for performance
    let displayLines = lines;
    let truncated = false;
    if (lines.length > MAX_OUTPUT_LINES) {
        displayLines = lines.slice(lines.length - MAX_OUTPUT_LINES);
        truncated = true;
    }

    const raw = displayLines.join('\n');
    content.className = 'streaming-raw-output';
    if (truncated) {
        content.innerHTML = `<div class="truncated-notice">[Truncated: showing last ${MAX_OUTPUT_LINES} of ${lines.length} lines]</div><pre class="streaming-pre"></pre>`;
        content.querySelector('.streaming-pre').textContent = raw;
    } else {
        // Re-use existing <pre> if possible, just update text
        let pre = content.querySelector('.streaming-pre');
        if (!pre) {
            content.innerHTML = '<pre class="streaming-pre"></pre>';
            pre = content.querySelector('.streaming-pre');
        }
        pre.textContent = raw;
    }

    const area = document.getElementById('agent-output-area');
    area.scrollTop = area.scrollHeight;
}

function renderActiveOutput() {
    const content = document.getElementById('output-content');
    const lines = agentOutputs[activeAgent] || [];

    if (!lines.length) {
        content.innerHTML = '<span style="color:var(--text-muted)">Waiting for output...</span>';
        return;
    }

    const st = agentStatuses[activeAgent] || {};
    const agentDone = st.status === 'done' || st.status === 'failed';

    let displayLines = lines;
    let truncated = false;
    if (lines.length > MAX_OUTPUT_LINES) {
        displayLines = lines.slice(lines.length - MAX_OUTPUT_LINES);
        truncated = true;
    }

    const raw = displayLines.join('\n');
    const truncNotice = truncated
        ? `<div class="truncated-notice">[Truncated: showing last ${MAX_OUTPUT_LINES} of ${lines.length} lines]</div>`
        : '';

    if (agentDone) {
        // Agent finished: render full markdown once
        try {
            if (typeof marked !== 'undefined') {
                marked.setOptions({ breaks: true });
                const parsed = marked.parse(raw);
                if (typeof DOMPurify !== 'undefined') {
                    content.innerHTML = truncNotice + DOMPurify.sanitize(parsed);
                } else {
                    content.innerHTML = truncNotice + parsed;
                }
                content.className = 'markdown-output';
            } else {
                content.className = 'streaming-raw-output';
                content.innerHTML = truncNotice + '<pre class="streaming-pre"></pre>';
                content.querySelector('.streaming-pre').textContent = raw;
            }
        } catch (e) {
            content.className = 'streaming-raw-output';
            content.innerHTML = truncNotice + '<pre class="streaming-pre"></pre>';
            content.querySelector('.streaming-pre').textContent = raw;
        }
    } else {
        // Still running: raw text
        renderStreamingOutput();
    }

    const area = document.getElementById('agent-output-area');
    area.scrollTop = area.scrollHeight;
}

function renderRunSummary(results) {
    const ok = results.filter(r => r.exit_code === 0).length;
    const total = results.length;
    const totalTime = results.reduce((s, r) => s + r.duration, 0);
    const totalTokens = results.reduce((s, r) => s + (r.token_count || 0), 0);
    const totalRetries = results.reduce((s, r) => s + (r.retry_count || 0), 0);
    let msg = `Done: ${ok}/${total} agents in ${totalTime.toFixed(1)}s`;
    if (totalTokens > 0) msg += ` (~${totalTokens.toLocaleString()} tokens)`;
    if (totalRetries > 0) msg += ` (${totalRetries} retries)`;
    toast(msg, ok === total ? 'success' : 'error');
}

// ─── Export / Copy ───

function exportOutput() {
    const allOutput = {};
    for (const [name, lines] of Object.entries(agentOutputs)) {
        allOutput[name] = lines.join('\n');
    }

    const blob = new Blob(
        [JSON.stringify({ run_id: currentRunId, agents: allOutput }, null, 2)],
        { type: 'application/json' }
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `agent-lab-run-${currentRunId || 'export'}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast('Exported!', 'success');
}

function copyOutput() {
    const lines = agentOutputs[activeAgent] || [];
    const text = lines.join('\n');
    navigator.clipboard.writeText(text).then(
        () => toast(`Copied ${activeAgent} output`, 'success'),
        () => toast('Copy failed', 'error')
    );
}

// ─── State / Goals / Metrics panels ───

function renderStatePanel() {
    const panel = document.getElementById('state-panel');
    const content = document.getElementById('state-content');
    if (!currentState) {
        panel.style.display = 'none';
        return;
    }
    panel.style.display = 'block';
    // Filter out internal fields for display
    const display = {};
    for (const [k, v] of Object.entries(currentState)) {
        if (!k.startsWith('_')) display[k] = v;
    }
    content.textContent = JSON.stringify(display, null, 2);
    renderMetricsPanel();
}

function renderGoalsPanel() {
    const el = document.getElementById('goals-content');
    if (!goalsStatus.length) {
        el.innerHTML = '<span style="color:var(--text-muted)">No goals defined</span>';
        return;
    }
    el.innerHTML = goalsStatus.map(g => {
        const icon = g.met ? '<span style="color:#22c55e">&#10003;</span>' : '<span style="color:#ef4444">&#10007;</span>';
        const key = g.key ? ` (${g.key})` : '';
        return `<div>${icon} ${g.type}${key}: ${g.reason}</div>`;
    }).join('');
}

function renderMetricsPanel() {
    const el = document.getElementById('metrics-content');
    const agents = Object.keys(agentStatuses).length;
    const done = Object.values(agentStatuses).filter(s => s.status === 'done').length;
    const failed = Object.values(agentStatuses).filter(s => s.status === 'failed').length;
    el.innerHTML = `
        <div>Iteration: ${runMetrics.iterations}</div>
        <div>Agents: ${done} done, ${failed} failed / ${agents} total</div>
    `;
}
