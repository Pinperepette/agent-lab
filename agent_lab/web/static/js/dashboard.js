// Files + History dashboard

import { toast } from './app.js';

export function initFiles() {}

export async function refreshFiles() {
    await Promise.all([loadTeamFiles(), loadHistory()]);
}

async function loadTeamFiles() {
    const container = document.getElementById('files-list');
    container.innerHTML = '<div class="empty-state"><div class="icon">&#128193;</div><p>Loading...</p></div>';

    try {
        const res = await fetch('/api/teams');
        const files = await res.json();

        if (!files.length) {
            container.innerHTML = '<div class="empty-state"><div class="icon">&#128193;</div><p>No YAML files found.<br>Create a team in the Builder tab.</p></div>';
            return;
        }

        container.innerHTML = files.map(f => {
            if (f.error) {
                return `<div class="file-card">
                    <h4>${esc(f.filename)}</h4>
                    <div class="file-meta" style="color:var(--red)">Parse error</div>
                    <div class="file-actions">
                        <button class="btn btn-sm btn-danger" onclick="event.stopPropagation(); deleteFile('${esc(f.filename)}')">Delete</button>
                    </div>
                </div>`;
            }
            const badge = f.strategy === 'orchestrated' ? ' <span class="strategy-badge">orchestrated</span>' : '';
            return `<div class="file-card" onclick="loadTeamFromFile('${esc(f.filename)}')">
                <h4>${esc(f.name)}${badge}</h4>
                <div class="file-meta">${esc(f.filename)} &middot; ${f.agent_count} agents</div>
                <div class="file-task">${esc(f.task)}</div>
                <div class="file-actions">
                    <button class="btn btn-sm" onclick="event.stopPropagation(); loadTeamFromFile('${esc(f.filename)}')">Load</button>
                    <button class="btn btn-sm btn-danger" onclick="event.stopPropagation(); deleteFile('${esc(f.filename)}')">Delete</button>
                </div>
            </div>`;
        }).join('');
    } catch (e) {
        container.innerHTML = `<div class="empty-state"><div class="icon">&#9888;</div><p>Error: ${esc(e.message)}</p></div>`;
    }
}

async function loadHistory() {
    const container = document.getElementById('history-list');

    try {
        const res = await fetch('/api/history');
        const runs = await res.json();

        if (!runs.length) {
            container.innerHTML = '<div class="empty-state" style="padding:24px"><p class="muted">No runs yet</p></div>';
            return;
        }

        container.innerHTML = '<div class="history-grid">' + runs.map(r => {
            const statusColor = r.status === 'completed' ? 'var(--green)' : r.status === 'cancelled' ? 'var(--yellow)' : 'var(--red)';
            const dur = r.duration ? `${r.duration.toFixed(1)}s` : '?';
            const date = r.started_at ? new Date(r.started_at).toLocaleString() : '?';
            return `<div class="history-card">
                <div class="history-header">
                    <span style="color:${statusColor};font-weight:600">${r.status}</span>
                    <span class="muted">${date}</span>
                </div>
                <div><strong>${esc(r.team_name)}</strong> &middot; ${r.agent_count} agents &middot; ${dur}</div>
                <div class="file-actions" style="margin-top:8px">
                    <button class="btn btn-sm" onclick="viewRun('${r.id}')">View</button>
                    <button class="btn btn-sm btn-danger" onclick="deleteRun('${r.id}')">Delete</button>
                </div>
            </div>`;
        }).join('') + '</div>';
    } catch (e) {
        container.innerHTML = '<div class="empty-state" style="padding:24px"><p class="muted">Could not load history</p></div>';
    }
}

function esc(s) {
    const d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

window.deleteFile = async (filename) => {
    if (!confirm(`Delete ${filename}?`)) return;
    const res = await fetch(`/api/teams/${filename}`, { method: 'DELETE' });
    const data = await res.json();
    if (data.deleted) { toast(`Deleted: ${filename}`, 'success'); refreshFiles(); }
};

window.deleteRun = async (runId) => {
    if (!confirm('Delete this run?')) return;
    await fetch(`/api/history/${runId}`, { method: 'DELETE' });
    toast('Deleted', 'success');
    loadHistory();
};

window.viewRun = async (runId) => {
    const res = await fetch(`/api/history/${runId}`);
    const data = await res.json();
    if (data.error) { toast(data.error, 'error'); return; }

    // Open a simple modal/overlay with the run data
    const overlay = document.createElement('div');
    overlay.className = 'run-overlay';
    overlay.innerHTML = `
        <div class="run-overlay-content">
            <div class="run-overlay-header">
                <h3>${esc(data.team_name)} — ${data.status}</h3>
                <button class="btn-ghost" onclick="this.closest('.run-overlay').remove()">&times;</button>
            </div>
            <div class="run-overlay-body">
                <div class="run-overlay-meta">
                    <span>Started: ${new Date(data.started_at).toLocaleString()}</span>
                    <span>Duration: ${data.duration?.toFixed(1)}s</span>
                    <span>Agents: ${data.results?.length || 0}</span>
                </div>
                <div class="run-overlay-agents">
                    ${(data.results || []).map(r => {
                        const output = data.agent_outputs?.[r.agent_name] || '(no output)';
                        const statusIcon = r.exit_code === 0 ? '&#10003;' : '&#10007;';
                        const color = r.exit_code === 0 ? 'var(--green)' : 'var(--red)';
                        return `<details>
                            <summary style="cursor:pointer;padding:8px 0">
                                <span style="color:${color}">${statusIcon}</span>
                                <strong>${esc(r.agent_name)}</strong> (${r.duration?.toFixed(1)}s)
                            </summary>
                            <pre class="run-output-pre">${esc(output)}</pre>
                        </details>`;
                    }).join('')}
                </div>
            </div>
        </div>
    `;
    overlay.addEventListener('click', (e) => { if (e.target === overlay) overlay.remove(); });
    document.body.appendChild(overlay);
};
