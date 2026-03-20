import { initBuilder, loadTeamIntoBuilder, getTeamFromBuilder, rerenderGraph } from './team-builder.js';
import { initRunner, startRun } from './runner.js';
import { initFiles, refreshFiles } from './dashboard.js';

// Tab routing
function switchTab(tabName) {
    document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.tab === tabName));
    document.querySelectorAll('.tab-content').forEach(t => t.classList.toggle('active', t.id === `tab-${tabName}`));
    if (tabName === 'files') refreshFiles();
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

// Global: load from files
window.loadTeamFromFile = async (filename) => {
    const res = await fetch(`/api/teams/${filename}`);
    const data = await res.json();
    if (data.error) { toast(data.error, 'error'); return; }
    loadTeamIntoBuilder(data);
    switchTab('builder');
    toast(`Loaded: ${filename}`, 'success');
};
