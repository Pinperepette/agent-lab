import { initBuilder, loadTeamIntoBuilder, getTeamFromBuilder, rerenderGraph } from './team-builder.js';
import { initRunner, startRun } from './runner.js';
import { initFiles, refreshFiles } from './dashboard.js';

// Tab routing
function switchTab(tabName) {
    document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === tabName));
    document.querySelectorAll('.tab-content').forEach(t => t.classList.toggle('active', t.id === `tab-${tabName}`));
    if (tabName === 'files') refreshFiles();
    if (tabName === 'projects') loadProjects();
}

document.querySelectorAll('.tab').forEach(tab => {
    tab.addEventListener('click', () => switchTab(tab.dataset.tab));
});

// Toast
export function toast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
        el.style.opacity = '0';
        el.style.transform = 'translateY(8px)';
        el.style.transition = '0.3s ease';
        setTimeout(() => el.remove(), 300);
    }, 3500);
}

// ─── Theme Toggle ───
function initTheme() {
    const saved = localStorage.getItem('agent-lab-theme') || 'dark';
    document.documentElement.dataset.theme = saved;
    updateThemeButton(saved);
}

function updateThemeButton(theme) {
    const btn = document.getElementById('theme-toggle');
    if (btn) {
        // Sun for dark mode (click to go light), moon for light mode (click to go dark)
        btn.innerHTML = theme === 'dark' ? '&#9788;' : '&#9790;';
        btn.title = theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme';
    }
}

document.getElementById('theme-toggle').addEventListener('click', () => {
    const current = document.documentElement.dataset.theme || 'dark';
    const next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('agent-lab-theme', next);
    updateThemeButton(next);
});

initTheme();

// Init
initBuilder();
initRunner();
initFiles();

// Strategy change
document.getElementById('team-strategy').addEventListener('change', () => {
    rerenderGraph();
    updateStrategyHelp();
});

function updateStrategyHelp() {
    const strategy = document.getElementById('team-strategy').value;
    const helpEl = document.getElementById('strategy-help');
    if (!helpEl) return;
    if (strategy === 'orchestrated') {
        helpEl.textContent = 'One agent (orchestrator) decides which agents to call and when.';
    } else {
        helpEl.textContent = 'Agents run in waves. Connect them to pass output between agents.';
    }
}

// Validate
document.getElementById('btn-validate').addEventListener('click', async () => {
    const team = getTeamFromBuilder();
    const res = await fetch('/api/teams/validate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(team),
    });
    const data = await res.json();
    toast(data.valid ? `Valid! ${data.waves.length} wave(s)` : `Invalid: ${data.error}`, data.valid ? 'success' : 'error');
});

// Dry Run
document.getElementById('btn-dryrun').addEventListener('click', async () => {
    const team = getTeamFromBuilder();
    const res = await fetch('/api/teams/dry-run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(team),
    });
    const data = await res.json();

    if (!data.valid) {
        toast(`Invalid: ${data.error}`, 'error');
        return;
    }

    // Show dry-run results in a modal-like toast
    if (data.strategy === 'pipeline') {
        const lines = data.waves.map(w => {
            const agents = w.agents.map(a => `${a.name}(${a.mode}/${a.model})`).join(', ');
            return `W${w.wave}${w.parallel ? ' ||' : ''}: ${agents}`;
        });
        toast(`Dry run OK: ${data.total_waves} waves, ${data.total_agents} agents\n${lines.join(' -> ')}`, 'success');
    } else {
        toast(`Dry run OK: orchestrator="${data.orchestrator}", ${data.workers.length} workers available`, 'success');
    }
});

// Save
document.getElementById('btn-save').addEventListener('click', async () => {
    const team = getTeamFromBuilder();
    const res = await fetch('/api/teams', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(team),
    });
    const data = await res.json();
    if (data.saved) toast(`Saved: ${data.saved}`, 'success');
});

// Run
document.getElementById('btn-run').addEventListener('click', () => {
    const team = getTeamFromBuilder();
    const permissionMode = document.getElementById('permission-mode').value;
    switchTab('runner');
    startRun(team, permissionMode);
});

// ─── Projects Tab ───

async function loadProjects() {
    const list = document.getElementById('project-list');
    if (!list) return;
    try {
        const res = await fetch('/api/projects');
        const projects = await res.json();
        if (!projects.length) {
            list.innerHTML = '<div class="empty-state"><div class="icon">&#128203;</div><p>No projects yet. Create one to get started.</p></div>';
            return;
        }
        list.innerHTML = projects.map(p => {
            const statusColor = p.status === 'completed' ? 'var(--green)' : p.status === 'failed' ? 'var(--red)' : 'var(--yellow)';
            const pct = p.tasks_total > 0 ? Math.round(p.tasks_done / p.tasks_total * 100) : 0;
            return `<div class="card" style="padding:12px;margin-bottom:8px;cursor:pointer" onclick="viewProject('${p.name}')">
                <div style="display:flex;justify-content:space-between;align-items:center">
                    <div>
                        <strong>${p.name}</strong>
                        <span style="color:var(--text-muted);margin-left:8px;font-size:13px">${p.goal.substring(0,60)}${p.goal.length>60?'...':''}</span>
                    </div>
                    <div style="display:flex;align-items:center;gap:8px">
                        <span style="font-size:12px;color:var(--text-secondary)">${p.tasks_done}/${p.tasks_total}</span>
                        <span style="display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:600;color:${statusColor};border:1px solid ${statusColor}">${p.status}</span>
                    </div>
                </div>
                <div style="margin-top:6px;background:var(--bg);border-radius:3px;height:4px;overflow:hidden">
                    <div style="width:${pct}%;height:100%;background:var(--green);transition:width 0.3s"></div>
                </div>
            </div>`;
        }).join('');
    } catch (e) {
        list.innerHTML = '<p style="color:var(--red)">Failed to load projects</p>';
    }
}

// ─── Task rendering helpers ───

function taskIcon(t) {
    if (t.goal_type === 'debug') return '&#128736;';  // wrench
    if (t.status === 'done' && t.confidence >= 0.8) return '&#10004;';
    if (t.status === 'done') return '&#9888;';  // partial
    if (t.status === 'failed') return '&#10008;';
    if (t.status === 'running') return '&#9654;';
    if (t.status === 'needs_refinement') return '&#128260;';  // retry
    return '&#9679;';
}

function confBadge(c) {
    if (c <= 0) return '';
    const cls = c >= 0.8 ? 'high' : c >= 0.5 ? 'mid' : 'low';
    return `<span class="tl-conf ${cls}">${Math.round(c*100)}%</span>`;
}

function statusColor(s) {
    return s === 'done' ? 'var(--green)' : s === 'failed' ? 'var(--red)' : s === 'running' ? 'var(--yellow)' : s === 'needs_refinement' ? 'var(--orange)' : 'var(--text-muted)';
}

function isFollowup(t) {
    // Heuristic: tasks with IDs beyond the initial decomposition count,
    // or debug tasks, are follow-ups
    return t.goal_type === 'debug' || (t.id && parseInt(t.id.split('-')[1]) > 6);
}

let _currentProject = null;

window.viewProject = async function(name) {
    document.getElementById('project-list').style.display = 'none';
    document.getElementById('project-detail').style.display = 'block';
    document.querySelector('.project-header').style.display = 'none';
    document.getElementById('new-project-form').style.display = 'none';

    try {
        const res = await fetch(`/api/projects/${name}`);
        const p = await res.json();
        if (p.error) { toast(p.error, 'error'); return; }
        _currentProject = p;

        // Header
        document.getElementById('pd-name').textContent = p.name;
        document.getElementById('pd-goal').textContent = p.goal;

        const statusEl = document.getElementById('pd-status');
        const sc = p.status === 'completed' ? 'var(--green)' : p.status === 'failed' ? 'var(--red)' : 'var(--yellow)';
        statusEl.textContent = p.status;
        statusEl.style.color = sc;
        statusEl.style.border = `1px solid ${sc}`;
        statusEl.style.background = p.status === 'completed' ? 'var(--green-glow)' : p.status === 'failed' ? 'var(--red-glow)' : 'var(--yellow-glow)';

        // Show "View Changes" button when project is done
        const diffBtn = document.getElementById('btn-view-diff');
        if (diffBtn) diffBtn.style.display = (p.status === 'completed' || p.status === 'failed') ? 'inline-block' : 'none';

        // Cost
        const costEl = document.getElementById('pd-cost');
        if (p.total_tokens > 0) {
            costEl.textContent = `~${p.total_tokens.toLocaleString()} tokens | ${(p.total_duration||0).toFixed(0)}s`;
        } else {
            costEl.textContent = '';
        }

        // Progress
        const pct = Math.round((p.progress || 0) * 100);
        document.getElementById('pd-progress-bar').style.width = pct + '%';
        document.getElementById('pd-pct').textContent = pct + '%';

        const tc = p.task_counts || {};
        document.getElementById('pd-counts').innerHTML =
            `<span style="color:var(--green)">&#10004; ${tc.done||0}</span>
             <span style="color:var(--yellow)">&#9654; ${tc.running||0}</span>
             <span style="color:var(--text-secondary)">&#9679; ${tc.pending||0}</span>
             <span style="color:var(--red)">&#10008; ${tc.failed||0}</span>`;

        // Timeline
        renderTimeline(p.tasks || []);

    } catch (e) {
        toast('Failed to load project', 'error');
    }
};

function renderTimeline(tasks) {
    const el = document.getElementById('pd-tasks');
    if (!tasks.length) {
        el.innerHTML = '<div style="padding:16px;color:var(--text-muted);font-size:13px">No tasks yet</div>';
        return;
    }

    el.innerHTML = tasks.map((t, i) => {
        const followup = isFollowup(t);
        const extraCls = followup ? (t.goal_type === 'debug' ? ' is-debug' : ' is-followup') : '';
        const icon = taskIcon(t);
        const conf = confBadge(t.confidence);
        const summary = t.result?.summary ? `<div class="tl-summary">${t.result.summary}</div>` : '';
        const tag = t.goal_type !== 'generic' ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:var(--bg-elevated);color:var(--text-muted)">${t.goal_type}</span>` : '';
        const adapter = t.adapter_type && t.adapter_type !== 'code' ? `<span style="font-size:10px;padding:1px 5px;border-radius:3px;background:var(--purple-glow);color:var(--purple)">${t.adapter_type}</span>` : '';
        const origin = followup ? `<span style="font-size:10px;color:var(--cyan)">&#8627; follow-up</span>` : '';
        const duration = t.result?.duration ? `${t.result.duration.toFixed(0)}s` : '';
        const files = t.result?.files_modified?.length ? `${t.result.files_modified.length} files` : '';
        const metaParts = [duration, files, t.attempts > 1 ? `attempt ${t.attempts}` : ''].filter(Boolean);
        const meta = metaParts.length ? `<div class="tl-meta">${metaParts.join(' &middot; ')}</div>` : '';

        const progress = t.status === 'running' ? '<div class="tl-progress"><div class="tl-progress-bar" style="width:30%;animation:progress-pulse 2s ease-in-out infinite"></div></div>' :
            t.status === 'done' || t.status === 'failed' ? '<div class="tl-progress"><div class="tl-progress-bar"></div></div>' : '';

        return `<div class="tl-node status-${t.status}${extraCls}" data-task-idx="${i}" onclick="showTaskDetail(${i})">
            <div class="tl-header">
                <span class="tl-icon" style="color:${statusColor(t.status)}">${icon}</span>
                <span style="font-size:11px;color:var(--text-muted);font-weight:600">${t.id}</span>
                <span class="tl-title">${t.title}</span>
                ${conf}
                ${tag}
                ${adapter}
                ${origin}
            </div>
            ${summary}
            ${meta}
            ${progress}
        </div>`;
    }).join('');
}

// ─── Task Detail Panel ───

window.showTaskDetail = function(idx) {
    const p = _currentProject;
    if (!p || !p.tasks[idx]) return;
    const t = p.tasks[idx];

    // Show panel
    const wrap = document.getElementById('task-detail-wrap');
    wrap.style.display = 'block';
    document.getElementById('pd-layout').classList.add('has-detail');

    // Highlight selected node
    document.querySelectorAll('.tl-node').forEach(n => n.classList.remove('selected'));
    const node = document.querySelector(`.tl-node[data-task-idx="${idx}"]`);
    if (node) node.classList.add('selected');

    const panel = document.getElementById('task-detail');
    let html = '';

    // Header
    html += `<div class="tdp-header">
        <div>
            <h3>${t.id} ${t.title}</h3>
            <div style="margin-top:4px;font-size:12px;color:var(--text-muted)">${t.description || ''}</div>
        </div>
        <button class="btn-ghost" onclick="closeTaskDetail()" style="font-size:18px;cursor:pointer">&times;</button>
    </div>`;

    // WHY section
    html += `<div class="tdp-section">
        <div class="tdp-section-title">Why</div>`;
    if (isFollowup(t)) {
        html += `<div style="font-size:12px;color:var(--cyan);margin-bottom:4px">&#8627; Generated as follow-up task</div>`;
    }
    if (t.goal_type === 'debug') {
        html += `<div style="font-size:12px;color:var(--orange);margin-bottom:4px">&#128736; Auto-debug: analyzing why previous tasks failed</div>`;
    }
    if (t.failure_reasons?.length) {
        html += `<div style="font-size:12px;margin-top:4px"><strong>Previous failures:</strong></div>
            <ul class="tdp-list">${t.failure_reasons.map(r => `<li class="fail">${r}</li>`).join('')}</ul>`;
    }
    if (!isFollowup(t) && !t.failure_reasons?.length && t.goal_type !== 'debug') {
        html += `<div style="font-size:12px;color:var(--text-muted)">Created during initial goal decomposition</div>`;
    }
    html += `</div>`;

    // DECISION section (if result exists)
    if (t.result) {
        html += `<div class="tdp-section">
            <div class="tdp-section-title">Decision</div>
            <div class="tdp-kv"><span class="tdp-kv-label">Result</span><span class="tdp-kv-value" style="color:${t.result.success ? 'var(--green)' : 'var(--red)'}">${t.result.success ? 'Success' : 'Failed'}</span></div>
            <div class="tdp-kv"><span class="tdp-kv-label">Summary</span><span class="tdp-kv-value">${t.result.summary || '—'}</span></div>`;
        if (t.result.issues_found?.length) {
            html += `<div style="margin-top:6px;font-size:12px"><strong>Issues found:</strong></div>
                <ul class="tdp-list">${t.result.issues_found.map(i => `<li class="fail">${i}</li>`).join('')}</ul>`;
        }
        html += `</div>`;
    }

    // SIGNALS section
    if (t.acceptance_criteria?.length) {
        html += `<div class="tdp-section">
            <div class="tdp-section-title">Acceptance Criteria</div>
            <ul class="tdp-list">${t.acceptance_criteria.map(c => {
                const cls = t.result?.success ? 'pass' : t.status === 'failed' ? 'fail' : 'info';
                return `<li class="${cls}">${c}</li>`;
            }).join('')}</ul>`;
        if (t.result?.tests_passed !== null && t.result?.tests_passed !== undefined) {
            html += `<div class="tdp-kv" style="margin-top:6px"><span class="tdp-kv-label">Tests</span><span class="tdp-kv-value" style="color:${t.result.tests_passed ? 'var(--green)' : 'var(--red)'}">${t.result.tests_passed ? 'Passed' : 'Failed'}</span></div>`;
        }
        html += `</div>`;
    }

    // CONFIDENCE section
    if (t.confidence > 0) {
        const cls = t.confidence >= 0.8 ? 'high' : t.confidence >= 0.5 ? 'mid' : 'low';
        const pct = Math.round(t.confidence * 100);
        html += `<div class="tdp-section">
            <div class="tdp-section-title">Confidence</div>
            <div style="display:flex;align-items:center;gap:10px">
                <div style="flex:1;background:var(--bg);border-radius:3px;height:8px;overflow:hidden">
                    <div style="width:${pct}%;height:100%;background:${t.confidence >= 0.8 ? 'var(--green)' : t.confidence >= 0.5 ? 'var(--yellow)' : 'var(--red)'};transition:width 0.3s"></div>
                </div>
                <span class="tl-conf ${cls}">${pct}%</span>
            </div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:4px">${
                t.confidence >= 0.9 ? 'High confidence — all checks passed' :
                t.confidence >= 0.7 ? 'Good — minor concerns' :
                t.confidence >= 0.5 ? 'Moderate — some issues detected' :
                'Low — significant problems detected'
            }</div>
        </div>`;
    }

    // CHANGES section — clickable files
    if (t.result?.files_modified?.length) {
        html += `<div class="tdp-section">
            <div class="tdp-section-title">Files Modified</div>`;
        t.result.files_modified.forEach(f => {
            html += `<div style="display:flex;align-items:center;gap:6px;padding:4px 0;cursor:pointer" onclick="viewFile('${f.replace(/'/g, "\\'")}')">
                <span style="color:var(--accent);font-size:12px">&#128196;</span>
                <span style="font-size:12px;color:var(--accent);text-decoration:underline">${f}</span>
            </div>`;
        });
        if (t.result.tokens_used) {
            html += `<div style="font-size:11px;color:var(--text-muted);margin-top:4px">~${t.result.tokens_used.toLocaleString()} tokens</div>`;
        }
        html += `</div>`;
    }

    // FILE VIEWER (container for showing file content)
    html += `<div id="tdp-file-viewer" style="display:none">
        <div class="tdp-section">
            <div style="display:flex;justify-content:space-between;align-items:center">
                <div class="tdp-section-title" id="tdp-file-name"></div>
                <button onclick="document.getElementById('tdp-file-viewer').style.display='none'" style="background:none;border:none;color:var(--text-muted);cursor:pointer;font-size:14px">&times;</button>
            </div>
            <pre id="tdp-file-content" style="background:var(--bg-input);border:1px solid var(--border);border-radius:var(--radius-xs);padding:10px;font-family:var(--font-mono);font-size:11px;max-height:300px;overflow:auto;white-space:pre-wrap;word-break:break-word;color:var(--text-secondary)"></pre>
        </div>
    </div>`;

    // META section
    html += `<div class="tdp-section">
        <div class="tdp-section-title">Details</div>
        <div class="tdp-kv"><span class="tdp-kv-label">Type</span><span class="tdp-kv-value">${t.goal_type}</span></div>
        <div class="tdp-kv"><span class="tdp-kv-label">Adapter</span><span class="tdp-kv-value">${t.adapter_type || 'code'}</span></div>
        <div class="tdp-kv"><span class="tdp-kv-label">Attempts</span><span class="tdp-kv-value">${t.attempts} / ${t.max_attempts}</span></div>
        <div class="tdp-kv"><span class="tdp-kv-label">Priority</span><span class="tdp-kv-value">${t.priority}</span></div>`;
    if (t.depends_on?.length) {
        html += `<div class="tdp-kv"><span class="tdp-kv-label">Depends on</span><span class="tdp-kv-value">${t.depends_on.join(', ')}</span></div>`;
    }
    html += `</div>`;

    panel.innerHTML = html;
};

window.viewDiff = async function() {
    try {
        const res = await fetch('/api/diff');
        const data = await res.json();
        if (!data.diff && !data.stat) { toast('No changes detected', 'info'); return; }
        // Show in live output area
        const out = document.getElementById('live-agent-output');
        const dot = document.getElementById('live-agent-dot');
        dot.className = 'live-dot idle';
        document.getElementById('live-agent-name').textContent = 'Git Diff';
        document.getElementById('live-agent-type').textContent = 'changes';
        document.getElementById('live-agent-timer').textContent = '';
        out.innerHTML = '';
        const lines = (data.stat + '\n\n' + data.diff).split('\n');
        lines.forEach(l => {
            const div = document.createElement('div');
            div.textContent = l;
            if (l.startsWith('+') && !l.startsWith('+++')) div.style.color = 'var(--green)';
            else if (l.startsWith('-') && !l.startsWith('---')) div.style.color = 'var(--red)';
            else if (l.startsWith('@@')) div.style.color = 'var(--cyan)';
            else if (l.startsWith('diff ')) div.style.color = 'var(--accent)';
            out.appendChild(div);
        });
    } catch (e) {
        toast('Failed to load diff', 'error');
    }
};

window.viewFile = async function(filepath) {
    try {
        const res = await fetch(`/api/file?path=${encodeURIComponent(filepath)}`);
        const data = await res.json();
        if (data.error) { toast(data.error, 'error'); return; }
        const viewer = document.getElementById('tdp-file-viewer');
        viewer.style.display = 'block';
        document.getElementById('tdp-file-name').textContent = filepath;
        document.getElementById('tdp-file-content').textContent = data.content;
    } catch (e) {
        toast('Failed to load file', 'error');
    }
};

window.closeTaskDetail = function() {
    document.getElementById('task-detail-wrap').style.display = 'none';
    document.getElementById('pd-layout').classList.remove('has-detail');
    document.querySelectorAll('.tl-node').forEach(n => n.classList.remove('selected'));
};

document.getElementById('btn-back-projects')?.addEventListener('click', () => {
    document.getElementById('project-detail').style.display = 'none';
    document.getElementById('project-list').style.display = 'block';
    document.querySelector('.project-header').style.display = 'flex';
    loadProjects();
});

document.getElementById('btn-new-project')?.addEventListener('click', () => {
    document.getElementById('new-project-form').style.display = 'block';
    document.getElementById('project-goal').focus();
});

document.getElementById('btn-cancel-project')?.addEventListener('click', () => {
    document.getElementById('new-project-form').style.display = 'none';
});

document.getElementById('btn-create-project')?.addEventListener('click', async () => {
    const goal = document.getElementById('project-goal').value.trim();
    const name = document.getElementById('project-name').value.trim();
    const mode = document.getElementById('project-mode').value;
    const dryRun = document.getElementById('project-dryrun')?.checked;
    if (!goal) { toast('Goal is required', 'error'); return; }

    // Create project via API
    const res = await fetch('/api/projects', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ goal, name: name || undefined, mode }),
    });
    const data = await res.json();
    if (data.error) { toast(data.error, 'error'); return; }

    toast(`Project "${data.name}" created`, 'success');
    document.getElementById('new-project-form').style.display = 'none';

    // Dry run: just show the project (tasks will be decomposed on first WS event)
    if (dryRun) {
        // Use WS to trigger decomposition only, then show result
        const dryWs = new WebSocket(`ws://${location.host}/ws/project`);
        dryWs.onopen = () => {
            dryWs.send(JSON.stringify({
                type: 'project_start', name: data.name, goal, mode,
                permission_mode: 'auto',
            }));
        };
        dryWs.onmessage = (e) => {
            const evt = JSON.parse(e.data);
            if (evt.type === 'project_state' || evt.type === 'project_complete') {
                window.viewProject(evt.project?.name || data.name);
            }
            if (evt.type === 'info' && evt.message.includes('Created')) {
                toast('Plan generated — review tasks below', 'success');
                // Close WS to stop execution (project will be "paused")
                dryWs.close();
                setTimeout(() => window.viewProject(data.name), 500);
            }
        };
        return;
    }

    // Connect WebSocket and run
    const ws = new WebSocket(`ws://${location.host}/ws/project`);
    const logEl = document.getElementById('pd-log');

    ws.onopen = () => {
        ws.send(JSON.stringify({
            type: 'project_start',
            name: data.name,
            goal,
            mode,
            permission_mode: 'auto',
        }));
    };

    const _runStart = Date.now();
    let _agentTimer = null;
    let _agentStartTime = 0;
    let _currentAgentLines = 0;

    function logTime() {
        const s = Math.floor((Date.now() - _runStart) / 1000);
        const m = Math.floor(s / 60);
        const sec = String(s % 60).padStart(2, '0');
        return `${m}:${sec}`;
    }

    function addLogEvent(icon, msg, color) {
        if (logEl.querySelector('.empty-state')) logEl.innerHTML = '';
        const ev = document.createElement('div');
        ev.className = 'exec-event';
        ev.innerHTML = `<span class="exec-time">${logTime()}</span><span class="exec-msg" style="color:${color||'var(--text-secondary)'}">${icon} ${msg}</span>`;
        logEl.appendChild(ev);
        logEl.scrollTop = logEl.scrollHeight;
    }

    function showLiveAgent(name, role, agentType, model) {
        document.getElementById('live-agent-name').textContent = name;
        document.getElementById('live-agent-type').textContent = agentType || 'worker';
        document.getElementById('live-agent-model').textContent = model || '';
        document.getElementById('live-agent-output').innerHTML = '';
        const dot = document.getElementById('live-agent-dot');
        dot.className = 'live-dot running';
        _currentAgentLines = 0;
        _agentStartTime = Date.now();
        clearInterval(_agentTimer);
        document.getElementById('live-agent-timer').textContent = '0s';
        _agentTimer = setInterval(() => {
            const s = Math.floor((Date.now() - _agentStartTime) / 1000);
            const m = Math.floor(s / 60);
            const sec = s % 60;
            document.getElementById('live-agent-timer').textContent = m > 0 ? `${m}m${sec}s` : `${s}s`;
        }, 1000);

        // Add/update agent pill
        const list = document.getElementById('task-agents-list');
        const existing = list.querySelector(`[data-agent="${name}"]`);
        if (!existing) {
            const pill = document.createElement('span');
            pill.className = 'agent-pill active';
            pill.dataset.agent = name;
            pill.innerHTML = `<span class="pill-dot"></span>${name}<span class="pill-time" data-pill-timer="${name}">0s</span>`;
            list.appendChild(pill);
        } else {
            existing.className = 'agent-pill active';
        }
        document.getElementById('task-agents').style.display = 'block';
    }

    function hideLiveAgent(name, success) {
        clearInterval(_agentTimer);
        const dot = document.getElementById('live-agent-dot');
        dot.className = `live-dot ${success ? 'done' : 'failed'}`;
        document.getElementById('live-agent-name').textContent = success ? `${name} ✓` : `${name} ✗`;
        // Update pill
        const pill = document.getElementById('task-agents-list')?.querySelector(`[data-agent="${name}"]`);
        if (pill) {
            pill.className = `agent-pill ${success ? 'done' : 'failed'}`;
            const timer = pill.querySelector('.pill-time');
            if (timer) {
                const s = Math.floor((Date.now() - _agentStartTime) / 1000);
                timer.textContent = s + 's';
            }
        }
    }

    ws.onmessage = (e) => {
        const event = JSON.parse(e.data);

        if (event.type === 'project_state') {
            window.viewProject(event.project.name);
        } else if (event.type === 'info') {
            addLogEvent('', event.message,
                event.message.includes('FAIL') || event.message.includes('WARNING') ? 'var(--red)' :
                event.message.includes('COMPLETED') || event.message.includes('goals met') ? 'var(--green)' :
                event.message.includes('follow-up') || event.message.includes('Controller') ? 'var(--cyan)' :
                'var(--text-secondary)');
        } else if (event.type === 'iteration_start') {
            addLogEvent('&#8635;', `Iteration ${event.iteration}/${event.max_iterations}`, 'var(--text-muted)');
        } else if (event.type === 'agent_start') {
            showLiveAgent(event.agent, event.role, event.agent_type, event.model);
            addLogEvent('&#9654;', `<strong>${event.agent}</strong> <span style="color:var(--text-muted)">(${event.agent_type || 'worker'})</span>`, 'var(--accent)');
        } else if (event.type === 'agent_output') {
            // Streaming output — append to live panel
            const out = document.getElementById('live-agent-output');
            if (out) {
                _currentAgentLines++;
                if (_currentAgentLines <= 500) {
                    const line = document.createElement('div');
                    line.textContent = event.line;
                    out.appendChild(line);
                    out.scrollTop = out.scrollHeight;
                }
            }
        } else if (event.type === 'agent_done') {
            hideLiveAgent(event.agent, event.success);
            const dur = event.duration ? ` ${event.duration.toFixed(1)}s` : '';
            const icon = event.success ? '&#10004;' : '&#10008;';
            addLogEvent(icon, `<strong>${event.agent}</strong>${dur}`, event.success ? 'var(--green)' : 'var(--red)');
        } else if (event.type === 'state_update') {
            // Could show state panel here
        } else if (event.type === 'goals_update') {
            const color = event.all_met ? 'var(--green)' : 'var(--yellow)';
            addLogEvent('&#9673;', `Goals: ${event.status}`, color);
        } else if (event.type === 'task_start') {
            // Clear agent pills for new task
            const list = document.getElementById('task-agents-list');
            if (list) list.innerHTML = '';
            document.getElementById('task-agents').style.display = 'none';
            addLogEvent('&#9654;', `<strong>${event.task_id}</strong> ${event.title} (attempt ${event.attempt||1})`, 'var(--accent-bright)');
        } else if (event.type === 'task_done') {
            document.getElementById('live-agent-panel').style.display = 'none';
            clearInterval(_agentTimer);
            const color = event.success ? 'var(--green)' : 'var(--red)';
            const icon = event.success ? '&#10004;' : '&#10008;';
            const confStr = event.confidence > 0 ? ` [${Math.round(event.confidence*100)}%]` : '';
            addLogEvent(icon, `<strong>${event.task_id}</strong> ${event.summary || event.title}${confStr}`, color);
            window.viewProject(data.name);
        } else if (event.type === 'run_done') {
            addLogEvent('', `Adaptive loop done: ${event.stop_reason || 'completed'}`, 'var(--text-muted)');
        } else if (event.type === 'project_complete') {
            document.getElementById('live-agent-panel').style.display = 'none';
            clearInterval(_agentTimer);
            const color = event.status === 'completed' ? 'var(--green)' : 'var(--red)';
            addLogEvent(event.status === 'completed' ? '&#10004;' : '&#10008;',
                `<strong>Project ${event.status}</strong>`, color);
            window.viewProject(event.project.name);
            toast(`Project ${event.status}`, event.status === 'completed' ? 'success' : 'error');
        } else if (event.type === 'error') {
            addLogEvent('&#10008;', event.message, 'var(--red)');
            toast(event.message, 'error');
        }
    };

    ws.onerror = () => toast('WebSocket error', 'error');
});

// Load projects when tab is activated
const origSwitchTab = switchTab;

// Global: load from files
window.loadTeamFromFile = async (filename) => {
    const res = await fetch(`/api/teams/${filename}`);
    const data = await res.json();
    if (data.error) { toast(data.error, 'error'); return; }
    loadTeamIntoBuilder(data);
    switchTab('builder');
    toast(`Loaded: ${filename}`, 'success');
};
