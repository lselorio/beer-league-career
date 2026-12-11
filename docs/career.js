(() => {
  'use strict';

  const state = {
    data: null,
    charts: new Map(),
    seasonCache: new Map(),
    activeTab: 'overview',
    // Filter & sort states (all default to Regular Season for apples-to-apples across 2008–2027)
    ovChartMetric: 'pts',       // 'pts' | 'gp'
    tlTeam: 'all',
    tlExpanded: new Set(),      // expanded multi-team season_ids
    tlSort: { col: 'season_id', dir: 'desc' },
    splitsMode: 'regular',      // 'regular' | 'playoffs' | 'all'
    splitsTimeMode: 'slot',     // 'slot' | 'hour'
    hlMode: 'regular',          // 'regular' | 'playoffs' | 'all'
    mateSubTab: 'all',          // 'all' | 'multi' | 'chem'
    mateSearch: '',
    mateSort: { col: 'reg_games', dir: 'desc' },
    oppMode: 'regular',         // 'regular' | 'playoffs' | 'all'
    oppSubTab: 'teams',         // 'teams' | 'goalies'
    oppSearch: '',
    oppMinGp: 1,
    oppSort: { col: 'pts', dir: 'desc' },
    oppGoalieSort: { col: 'g', dir: 'desc' },
    logSubTab: 'games',         // 'games' | 'goals' | 'penalties'
    logTeam: 'all',
    logType: 'R',               // 'R' | 'P' | 'all'
    logSeason: 'all',
    logSearch: '',
    logSort: { col: 'd', dir: 'desc' },
    logLimit: 100,
    bevCareer: null,
    bevBoxScores: null,
    bevView: 'career',          // 'career' | 'h2h'
    bevLogTab: 'games',         // 'games' | 'goals' | 'penalties'
    bevTeam: 'all',
    bevSeason: 'all',
    bevSearch: '',
    bevVsLowellOnly: false,
    bevSort: { col: 'd', dir: 'desc' },
  };

  // ---- Utilities ----
  const esc = (s) => {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  };

  const resultBadge = (res) => {
    if (!res) return '<span class="badge badge-muted">—</span>';
    const r = res.toUpperCase();
    if (r === 'W') return '<span class="badge badge-w">W</span>';
    if (r === 'L') return '<span class="badge badge-l">L</span>';
    if (r === 'T') return '<span class="badge badge-t">T</span>';
    if (r === 'OTL') return '<span class="badge badge-otl">OTL</span>';
    return `<span class="badge badge-muted">${esc(res)}</span>`;
  };

  const finishBadge = (finish) => {
    if (!finish || finish === '—') return '<span class="badge badge-muted">—</span>';
    if (finish.includes('Champ')) return `<span class="badge badge-gold">🏆 ${esc(finish)}</span>`;
    if (finish.includes('Finalist')) return `<span class="badge badge-blue">🥈 ${esc(finish)}</span>`;
    if (finish === 'In Progress') return `<span class="badge badge-w">Live</span>`;
    return `<span class="badge badge-muted">${esc(finish)}</span>`;
  };

  const teamBadge = (name, color) =>
    `<span class="team-badge-inline"><span class="team-dot" style="background:${esc(color || '#38bdf8')}"></span>${esc(name)}</span>`;

  const hubTeamUrl = (url, isExternal, hash = '') => {
    if (!url) return '#';
    if (isExternal) return `${url}${hash}`;
    const sep = url.includes('?') ? '&' : '?';
    return `${url}${sep}hub=1${hash}`;
  };

  const modeLabelText = (m) => (m === 'regular' ? 'Regular Season' : m === 'playoffs' ? 'Playoffs (2024+ Box Scores)' : 'Regular + 2024+ Playoffs');

  const destroyChart = (key) => {
    const ch = state.charts.get(key);
    if (ch) {
      ch.destroy();
      state.charts.delete(key);
    }
  };

  const makeChart = (key, canvasId, config) => {
    destroyChart(key);
    if (typeof Chart === 'undefined') return;
    const el = document.getElementById(canvasId);
    if (!el) return;
    state.charts.set(key, new Chart(el.getContext('2d'), config));
  };

  const chartDefaults = {
    gridColor: 'rgba(43, 66, 109, 0.45)',
    tickColor: '#8ea3c7',
  };

  function applyStickyColumns(root) {
    if (!root) return;
    root.querySelectorAll('table.data-table').forEach((tbl) => {
      const ths = tbl.querySelectorAll('thead th');
      if (ths.length >= 5) {
        const firstTxt = (ths[0].textContent || '').trim().toLowerCase();
        const idx = (firstTxt === '#' || firstTxt === 'pos') && ths.length > 1 ? 1 : 0;
        ths[idx].classList.add('col-sticky');
        tbl.querySelectorAll('tbody tr').forEach((tr) => {
          const td = tr.children[idx];
          if (td && !td.hasAttribute('colspan')) td.classList.add('col-sticky');
        });
      }
    });
    requestAnimationFrame(() => {
      root.querySelectorAll('.table-wrap').forEach((wrap) => {
        const canScroll = wrap.scrollWidth > wrap.clientWidth + 2;
        wrap.classList.toggle('is-scrollable', canScroll);
        if (canScroll) {
          wrap.classList.toggle('at-end', wrap.scrollLeft + wrap.clientWidth >= wrap.scrollWidth - 4);
        } else {
          wrap.classList.remove('at-end');
        }
        if (!wrap.dataset.scrollBound) {
          wrap.dataset.scrollBound = '1';
          wrap.addEventListener('scroll', () => {
            if (wrap.classList.contains('is-scrollable')) {
              wrap.classList.toggle('at-end', wrap.scrollLeft + wrap.clientWidth >= wrap.scrollWidth - 4);
            }
          }, { passive: true });
        }
      });
    });
  }

  // ---- Navigation ----
  const VALID_TABS = ['overview', 'timeline', 'splits', 'highlights', 'teammates', 'opponents', 'logs', 'beverly'];

  function switchTab(tab) {
    state.activeTab = VALID_TABS.includes(tab) ? tab : 'overview';
    let activeBtn = null;
    document.querySelectorAll('.nav-btn').forEach((b) => {
      const isAct = b.dataset.tab === state.activeTab;
      b.classList.toggle('active', isAct);
      if (isAct) activeBtn = b;
    });
    if (activeBtn && activeBtn.scrollIntoView) {
      activeBtn.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
    }
    document.querySelectorAll('.tab-panel').forEach((p) => {
      p.classList.toggle('hidden', p.id !== `tab-${state.activeTab}`);
    });
    const newHash = `#${state.activeTab}`;
    if (window.location.hash !== newHash) {
      history.replaceState(null, '', newHash);
    }
    renderActiveTab();
  }

  function renderActiveTab() {
    if (!state.data) return;
    switch (state.activeTab) {
      case 'overview': renderOverview(); break;
      case 'timeline': renderTimeline(); break;
      case 'splits': renderSplits(); break;
      case 'highlights': renderHighlights(); break;
      case 'teammates': renderTeammates(); break;
      case 'opponents': renderOpponents(); break;
      case 'logs': renderLogs(); break;
      case 'beverly': renderBeverly(); break;
    }
    applyStickyColumns(document.getElementById(`tab-${state.activeTab}`));
  }

  function renderHeaderMeta() {
    const ov = state.data.overview;
    const reg = ov.regular;
    const po = ov.playoffs;
    document.getElementById('career-header-meta').innerHTML = `
      <span class="badge badge-blue">Reg: ${reg.gp} GP • ${reg.g}G ${reg.a}A • ${reg.pts} Pts</span>
      ${po.gp ? `<span class="badge badge-muted">PO (24+): ${po.gp} GP • ${po.pts} Pts</span>` : ''}
      <span class="badge badge-gold">🏆 ${ov.championships_count} Titles</span>
    `;
    document.getElementById('footer-updated').textContent = `Last synced: ${state.data.generated_at}`;
  }

  // =========================================================================
  // TAB 1: OVERVIEW & FRANCHISES
  // =========================================================================
  function renderOverview() {
    const el = document.getElementById('tab-overview');
    const ov = state.data.overview;
    const reg = ov.regular;
    const po = ov.playoffs;
    const teams = state.data.teams;
    const bySlug = Object.fromEntries(teams.map((t) => [t.slug, t]));

    const bd = bySlug['blue-devils'];
    const rs = bySlug['randy-savages'];
    const th = bySlug['tar-heels'];
    const pg = bySlug['peter-griffins'];
    const begTeams = ['knights', 'ice-dogs', 'predators'].map((s) => bySlug[s]).filter(Boolean);
    const begTot = {
      gp: begTeams.reduce((s, t) => s + t.gp, 0),
      g: begTeams.reduce((s, t) => s + t.g, 0),
      a: begTeams.reduce((s, t) => s + t.a, 0),
      pts: begTeams.reduce((s, t) => s + t.pts, 0),
    };

    const renderTeamCard = (t, ctaText) => `
      <a class="franchise-card" style="--card-accent:${esc(t.badge_color)}" href="${esc(hubTeamUrl(t.dashboard_url, t.is_external))}" ${t.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
        <div>
          <div class="fc-top">
            <div>
              <h3 class="fc-name">${esc(t.display_name)}</h3>
              <p class="fc-sub">${esc(t.league_label)} • ${t.seasons_played} Seasons (Regular Season)</p>
            </div>
            ${t.status === 'active'
              ? '<span class="badge badge-w">Active ↗</span>'
              : (t.championships > 0 ? `<span class="badge badge-gold">🏆 ${t.championships}x</span>` : '<span class="badge badge-muted">Archived</span>')}
          </div>
          <div class="fc-stats mt-16">
            <div><div class="fc-stat-lbl">Reg GP</div><div class="fc-stat-val">${t.gp}</div></div>
            <div><div class="fc-stat-lbl">G-A</div><div class="fc-stat-val">${t.g}-${t.a}</div></div>
            <div><div class="fc-stat-lbl">Pts</div><div class="fc-stat-val" style="color:${esc(t.badge_color)}">${t.pts}</div></div>
            <div><div class="fc-stat-lbl">PPG</div><div class="fc-stat-val">${t.reg_ppg.toFixed(2)}</div></div>
          </div>
        </div>
        <div class="fc-footer">
          <span>Reg: <strong>${t.reg_w}-${t.reg_l}-${t.reg_t}</strong> (${t.reg_pts_pct}%)${t.po_gp ? ` • PO (24+): <strong>${t.po_gp} GP, ${t.po_pts} Pts</strong>` : ''}</span>
          <span class="fc-cta">${ctaText}</span>
        </div>
      </a>
    `;

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Career Overview &amp; Franchises</h2>
          <p class="section-sub">Complete personal hockey stats across all ${ov.teams_count} True North Hockey teams (${esc(ov.years_span)}) — Regular Season &amp; Playoff box scores separated.</p>
        </div>
      </div>

      <div class="grid grid-4 mb-24">
        <div class="kpi-card">
          <div class="kpi-label">Career Regular Season (${reg.gp} GP • ${reg.att_pct}% Att)</div>
          <div class="kpi-value">${reg.pts} Pts</div>
          <div class="kpi-detail">${reg.g}G • ${reg.a}A • ${reg.ppg.toFixed(2)} PPG • ${reg.pim} PIM • ${reg.gp}/${reg.team_gp} Team Gms</div>
        </div>
        <div class="kpi-card green">
          <div class="kpi-label">Regular Season Record</div>
          <div class="kpi-value">${reg.w}-${reg.l}-${reg.t}</div>
          <div class="kpi-detail">${reg.pts_pct}% Pts% • ${reg.win_pct}% Win% • ${reg.multi_pt_games_count} Multi-Pt Gms</div>
        </div>
        <div class="kpi-card gold">
          <div class="kpi-label">Playoffs (2024+ Box Scores)</div>
          <div class="kpi-value">${po.pts} Pts <span style="font-size:18px;color:var(--text-muted)">(${po.gp} GP)</span></div>
          <div class="kpi-detail">${po.g}G • ${po.a}A • ${po.ppg.toFixed(2)} PPG • Rec: ${po.w}-${po.l}${po.otl ? `-${po.otl}` : ''} (Blue Devils)</div>
        </div>
        <div class="kpi-card purple">
          <div class="kpi-label">Championships &amp; Longevity</div>
          <div class="kpi-value">${ov.championships_count} Titles</div>
          <div class="kpi-detail">${ov.finalists_count} Finals • ${ov.seasons_count} Seasons • ${ov.teams_count} Teams • ${state.data.teammates.length} Teammates</div>
        </div>
      </div>

      ${(state.data.banners.championships.length || state.data.banners.finalists.length || (state.data.banners.first_place_regular || []).length) ? `
        <div class="card mb-24">
          <h3 class="card-title">Career Trophy Case &amp; Banners <small>Click any banner to open that team's season dashboard</small></h3>

          ${state.data.banners.championships.length ? `
            <div style="margin-bottom:14px">
              <div class="kpi-label" style="margin-bottom:8px;color:var(--gold)">🏆 Championships (${state.data.banners.championships.length})</div>
              <div class="banners-row">
                ${state.data.banners.championships.map((b) => `
                  <a class="banner-chip" style="text-decoration:none" href="${esc(hubTeamUrl(b.dashboard_url, b.is_external, `#season/${b.season_id}`))}" ${b.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                    <span class="banner-tag">🏆 ${esc(b.title)}</span>
                    <span class="banner-season">${esc(b.team_name)}</span>
                    <span class="banner-div">${esc(b.label)} • ${esc(b.division_name)}</span>
                  </a>
                `).join('')}
              </div>
            </div>
          ` : ''}

          ${state.data.banners.finalists.length ? `
            <div style="margin-bottom:14px">
              <div class="kpi-label" style="margin-bottom:8px;color:#cbd5e1">🥈 Finals Runner-Up (${state.data.banners.finalists.length})</div>
              <div class="banners-row">
                ${state.data.banners.finalists.map((b) => `
                  <a class="banner-chip silver" style="text-decoration:none" href="${esc(hubTeamUrl(b.dashboard_url, b.is_external, `#season/${b.season_id}`))}" ${b.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                    <span class="banner-tag">🥈 ${esc(b.title)}</span>
                    <span class="banner-season">${esc(b.team_name)}</span>
                    <span class="banner-div">${esc(b.label)} • ${esc(b.division_name)}</span>
                  </a>
                `).join('')}
              </div>
            </div>
          ` : ''}

          ${(state.data.banners.first_place_regular || []).length ? `
            <div>
              <div class="kpi-label" style="margin-bottom:8px;color:var(--cyan)">★ Presidents' Trophies — 1st Place Regular Season (${state.data.banners.first_place_regular.length})</div>
              <div class="banners-row">
                ${state.data.banners.first_place_regular.map((b) => `
                  <a class="banner-chip blue" style="text-decoration:none" href="${esc(hubTeamUrl(b.dashboard_url, b.is_external, `#season/${b.season_id}`))}" ${b.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                    <span class="banner-tag">★ 1st Regular Season${b.status === 'in_progress' ? ' (Live)' : ''}</span>
                    <span class="banner-season">${esc(b.team_name)}</span>
                    <span class="banner-div">${esc(b.label)} • ${esc(b.division_name)}${b.record ? ` • ${esc(b.record)}` : ''}</span>
                  </a>
                `).join('')}
              </div>
            </div>
          ` : ''}
        </div>
      ` : ''}

      <div class="section-head">
        <div>
          <h2 class="section-title">Team Dashboards</h2>
          <p class="section-sub">Click any franchise card to launch its full standalone team dashboard with rosters, box scores, and splits.</p>
        </div>
      </div>

      <div class="franchise-grid mb-24">
        ${bd ? renderTeamCard(bd, 'Open Blue Devils Hub ↗') : ''}
        ${rs ? renderTeamCard(rs, 'Open Dashboard &rarr;') : ''}
        ${th ? renderTeamCard(th, 'Open Dashboard &rarr;') : ''}
        ${pg ? renderTeamCard(pg, 'Open Dashboard &rarr;') : ''}
        <a class="franchise-card wide" style="--card-accent:#38bdf8" href="beginner/?hub=1">
          <div>
            <div class="fc-top">
              <div>
                <h3 class="fc-name">Beginner League Teams</h3>
                <p class="fc-sub">Where It All Started • Old Knights (2008-09) • Brampton Ice Dogs (2009-10) • True North Predators (2013-14)</p>
              </div>
              <span class="badge badge-blue">3 Teams • Grouped Hub</span>
            </div>
            <div class="beginner-subrows mt-16">
              ${begTeams.map((bt) => `
                <div class="beginner-subrow">
                  <span>${teamBadge(bt.display_name, bt.badge_color)} <span style="color:var(--text-muted);margin-left:6px">${esc(bt.league_label)}</span></span>
                  <span class="num"><strong>${bt.gp || '—'} GP</strong> • ${bt.g}G ${bt.a}A • <strong style="color:${esc(bt.badge_color)}">${bt.pts} Pts</strong></span>
                </div>
              `).join('')}
            </div>
          </div>
          <div class="fc-footer">
            <span>Combined: <strong>${begTot.gp} tracked GP • ${begTot.g}G ${begTot.a}A ${begTot.pts} Pts</strong></span>
            <span class="fc-cta">Open Beginner Hub &rarr;</span>
          </div>
        </a>
      </div>

      <div class="card mb-24">
        <div class="controls-bar">
          <h3 class="card-title" style="margin:0">Regular Season Career Trajectory Across All 7 Teams <small>Stacked by franchise — spot the 2-team &amp; 3-team seasons!</small></h3>
          <div class="pill-group" id="ov-metric-pills">
            <button class="pill-btn ${state.ovChartMetric === 'pts' ? 'active' : ''}" data-m="pts">Points by Season</button>
            <button class="pill-btn ${state.ovChartMetric === 'gp' ? 'active' : ''}" data-m="gp">Games Played by Season</button>
          </div>
        </div>
        <div class="chart-box tall">
          <canvas id="chart-career-trajectory"></canvas>
        </div>
      </div>

      <div class="card mb-16">
        <h3 class="card-title">Complete Team-by-Team Career Summary <small>Regular Season stats separated from 2024+ Playoff box scores</small></h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Team</th><th>League</th><th>Era</th><th class="num">Seasons</th>
                <th class="num">Reg GP</th><th class="num">Att%</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th>
                <th class="num">PPG</th><th class="num">PIM</th><th class="num">Reg W-L-T</th><th class="num">Pts%</th>
                <th class="num">PO Box (24+)</th><th class="num">Titles</th>
              </tr>
            </thead>
            <tbody>
              ${teams.map((t) => `
                <tr>
                  <td>
                    <a class="link-btn" style="text-decoration:none" href="${esc(hubTeamUrl(t.dashboard_url, t.is_external))}" ${t.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                      ${teamBadge(t.display_name, t.badge_color)}${t.is_external ? ' ↗' : ''}
                    </a>
                  </td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(t.league_label)}</td>
                  <td><span class="badge ${t.era === 'beginner' ? 'badge-muted' : 'badge-blue'}">${t.era === 'beginner' ? 'Beginner' : 'Regular'}</span></td>
                  <td class="num">${t.seasons_played}</td>
                  <td class="num">${t.gp || '—'}</td>
                  <td class="num" style="color:var(--text-muted)" title="${t.gp} of ${t.team_gp} team games">${t.team_gp ? `${t.att_pct}%` : '—'}</td>
                  <td class="num">${t.g}</td>
                  <td class="num">${t.a}</td>
                  <td class="num"><strong>${t.pts}</strong></td>
                  <td class="num">${t.gp ? t.reg_ppg.toFixed(2) : '—'}</td>
                  <td class="num">${t.pim}</td>
                  <td class="num">${t.gp ? `${t.reg_w}-${t.reg_l}-${t.reg_t}` : '—'}</td>
                  <td class="num">${t.gp ? `${t.reg_pts_pct}%` : '—'}</td>
                  <td class="num" style="font-size:12px;color:var(--text-muted)">${t.po_gp ? `<strong style="color:var(--gold)">${t.po_gp} GP</strong> (${t.po_g}G-${t.po_a}A-${t.po_pts}P)` : '—'}</td>
                  <td class="num">${t.championships ? `<span class="badge badge-gold">🏆 ${t.championships}</span>` : '—'}</td>
                </tr>
              `).join('')}
              <tr class="highlight-row">
                <td><strong>REGULAR SEASON TOTAL</strong></td>
                <td style="font-size:12px;color:var(--text-muted)">All 7 Franchises</td>
                <td></td>
                <td class="num"><strong>${ov.seasons_count}</strong></td>
                <td class="num"><strong>${reg.gp}</strong></td>
                <td class="num" title="${reg.gp} of ${reg.team_gp} team games"><strong>${reg.att_pct}%</strong></td>
                <td class="num"><strong>${reg.g}</strong></td>
                <td class="num"><strong>${reg.a}</strong></td>
                <td class="num"><strong>${reg.pts}</strong></td>
                <td class="num"><strong>${reg.ppg.toFixed(2)}</strong></td>
                <td class="num"><strong>${reg.pim}</strong></td>
                <td class="num"><strong>${reg.w}-${reg.l}-${reg.t}</strong></td>
                <td class="num"><strong>${reg.pts_pct}%</strong></td>
                <td class="num">—</td>
                <td class="num"><strong>🏆 ${ov.championships_count}</strong></td>
              </tr>
              ${po.gp ? `
                <tr>
                  <td><strong style="color:var(--gold)">PLAYOFFS (2024+ BOX SCORES)</strong></td>
                  <td style="font-size:12px;color:var(--text-muted)">Blue Devils (S24–S26)</td>
                  <td><span class="badge badge-gold">Playoffs</span></td>
                  <td class="num">5</td>
                  <td class="num"><strong>${po.gp}</strong></td>
                  <td class="num" style="color:var(--text-dim)">—</td>
                  <td class="num"><strong>${po.g}</strong></td>
                  <td class="num"><strong>${po.a}</strong></td>
                  <td class="num"><strong style="color:var(--gold)">${po.pts}</strong></td>
                  <td class="num">${po.ppg.toFixed(2)}</td>
                  <td class="num">${po.pim}</td>
                  <td class="num">${po.w}-${po.l}${po.otl ? `-${po.otl}` : ''}</td>
                  <td class="num">${po.pts_pct}%</td>
                  <td class="num" style="font-size:12px;color:var(--text-muted)">2008–23 PO N/A</td>
                  <td class="num">—</td>
                </tr>
              ` : ''}
            </tbody>
          </table>
        </div>
      </div>

      <div class="note-bar">
        <strong>Archive Note:</strong> ${esc(ov.untracked_gp_note)}
      </div>
    `;

    el.querySelectorAll('#ov-metric-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.ovChartMetric = b.dataset.m;
        renderOverview();
      });
    });

    const tc = state.data.timeline_chart;
    const isPts = state.ovChartMetric === 'pts';
    const datasets = teams.map((t) => ({
      label: t.short_name,
      data: tc.map((x) => (isPts ? (x.by_team[t.slug] || 0) : (x.gp_by_team[t.slug] || 0))),
      backgroundColor: t.badge_color,
      borderRadius: 3,
    }));

    makeChart('career_traj', 'chart-career-trajectory', {
      type: 'bar',
      data: {
        labels: tc.map((x) => x.short_label),
        datasets,
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { labels: { color: '#cbd5e1', boxWidth: 12 } },
        },
        scales: {
          x: { stacked: true, ticks: { color: chartDefaults.tickColor }, grid: { color: 'transparent' } },
          y: {
            stacked: true,
            beginAtZero: true,
            title: { display: true, text: isPts ? 'Regular Season Points' : 'Regular Season GP', color: '#8ea3c7' },
            ticks: { color: chartDefaults.tickColor },
            grid: { color: chartDefaults.gridColor },
          },
        },
      },
    });
  }

  // =========================================================================
  // TAB 2: SEASON-BY-SEASON TIMELINE (EXPANDABLE MULTI-TEAM AGGREGATION)
  // =========================================================================
  function renderTimeline() {
    const el = document.getElementById('tab-timeline');
    const filterTeam = state.tlTeam;
    const isFiltered = filterTeam !== 'all';

    const tripleCount = new Set(state.data.seasons.filter((s) => s.simultaneous_teams >= 3).map((s) => s.season_id)).size;
    const doubleCount = new Set(state.data.seasons.filter((s) => s.simultaneous_teams === 2).map((s) => s.season_id)).size;
    const distinctCount = new Set(state.data.seasons.map((s) => s.season_id)).size;

    const col = state.tlSort.col;
    const dir = state.tlSort.dir === 'asc' ? 1 : -1;
    const th = (key, label, isNum = true) => {
      const cls = [isNum ? 'num' : '', 'sortable', state.tlSort.col === key ? `sort-${state.tlSort.dir}` : ''].join(' ');
      return `<th class="${cls}" data-tl-sort="${key}">${label}</th>`;
    };

    // Group seasons by season_id when viewing all teams (single-team seasons render flat; multi-team aggregate & expand on click)
    const filteredSeasons = state.data.seasons.filter((s) => !isFiltered || s.team_slug === filterTeam);
    const bySid = new Map();
    filteredSeasons.forEach((s) => {
      if (!bySid.has(s.season_id)) {
        bySid.set(s.season_id, {
          season_id: s.season_id,
          label: s.label,
          teams: [],
          teams_count: 0,
          gp: 0, team_gp: 0, g: 0, a: 0, pts: 0, pim: 0,
          po_gp: 0, po_g: 0, po_a: 0, po_pts: 0,
          has_live: false,
          finishes: [],
        });
      }
      const agg = bySid.get(s.season_id);
      agg.teams.push(s);
      agg.teams_count += 1;
      agg.gp += s.gp || 0;
      agg.team_gp += s.team_gp || 0;
      agg.g += s.g || 0;
      agg.a += s.a || 0;
      agg.pts += s.pts || 0;
      agg.pim += s.pim || 0;
      agg.po_gp += s.po_gp || 0;
      agg.po_g += s.po_g || 0;
      agg.po_a += s.po_a || 0;
      agg.po_pts += s.po_pts || 0;
      if (s.status === 'in_progress') agg.has_live = true;
      if (s.playoff_finish && (s.playoff_finish.includes('Champ') || s.playoff_finish.includes('Finalist'))) {
        agg.finishes.push({ team: s.team_name, finish: s.playoff_finish });
      }
    });

    const seasonAge = (sid) => {
      const yr = parseInt(String(sid).slice(0, 4), 10);
      return String(sid).endsWith('05') ? (yr - 1980) : (yr - 1979);
    };

    const groups = Array.from(bySid.values()).map((r) => ({
      ...r,
      age: seasonAge(r.season_id),
      team_name: r.teams_count === 1 ? r.teams[0].team_name : `${r.teams_count} Teams`,
      ppg: r.gp ? +(r.pts / r.gp).toFixed(2) : 0,
      att_pct: r.team_gp ? +((r.gp / r.team_gp) * 100).toFixed(1) : 0,
    }));

    groups.sort((a, b) => {
      const va = a[col] ?? '';
      const vb = b[col] ?? '';
      if (typeof va === 'string') return va.localeCompare(vb) * dir;
      return (va - vb) * dir;
    });

    const multiSids = groups.filter((g) => g.teams_count > 1).map((g) => g.season_id);
    const allExpanded = multiSids.length > 0 && multiSids.every((sid) => state.tlExpanded.has(sid));

    const bodyHtml = groups.map((r) => {
      if (r.teams_count === 1) {
        const s = r.teams[0];
        const seasonUrl = hubTeamUrl(s.dashboard_url, s.is_external, `#season/${s.season_id}`);
        return `<tr class="${s.status === 'in_progress' ? 'highlight-row' : ''}">
          <td style="white-space:nowrap">
            <a class="link-btn" style="text-decoration:none" href="${esc(seasonUrl)}" ${s.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>${esc(s.label)}</a>
          </td>
          <td class="num" style="color:var(--text-muted)">${r.age}</td>
          <td>${teamBadge(s.team_name, s.badge_color)}</td>
          <td style="font-size:12px;color:var(--text-muted)">${esc(s.division_name || '—')}</td>
          <td style="color:var(--text-muted)">${esc(s.jersey || '—')}</td>
          <td class="num">${s.gp_tracked ? s.gp : '<span style="color:var(--text-dim)">—*</span>'}</td>
          <td class="num" style="color:var(--text-muted);font-size:12px" title="${s.gp} of ${s.team_gp} team games">${s.team_gp ? `${s.att_pct}%` : '—'}</td>
          <td class="num">${s.g}</td>
          <td class="num">${s.a}</td>
          <td class="num"><strong>${s.pts}</strong></td>
          <td class="num">${s.gp ? s.ppg.toFixed(2) : '—'}</td>
          <td class="num">${s.pim}</td>
          <td class="num" style="font-size:12px;color:var(--text-muted)">${s.po_gp ? `<strong style="color:var(--gold)">${s.po_gp}GP</strong> ${s.po_g}G-${s.po_a}A (${s.po_pts}P)` : '—'}</td>
          <td style="white-space:nowrap;font-size:12px">${s.team_w != null ? `${s.team_w}-${s.team_l}-${s.team_t}` : '—'}</td>
          <td>${finishBadge(s.playoff_finish)}</td>
        </tr>`;
      }

      const isExp = state.tlExpanded.has(r.season_id);
      const simul = r.teams_count >= 3
        ? `<span class="simul-badge triple" title="Played on 3 teams simultaneously — click to expand">3x</span>`
        : `<span class="simul-badge" title="Played on 2 teams simultaneously — click to expand">2x</span>`;

      const parentRow = `
        <tr class="clickable tl-parent-row ${isExp ? 'is-expanded' : ''} ${r.has_live ? 'highlight-row' : ''}" data-toggle-sid="${esc(r.season_id)}">
          <td style="white-space:nowrap">
            <span class="tl-chevron">${isExp ? '▾' : '▸'}</span><strong>${esc(r.label)}</strong>${simul}
          </td>
          <td class="num" style="color:var(--text-muted)">${r.age}</td>
          <td>
            <div class="team-pills-wrap">
              ${r.teams.map((s) => `<span class="mini-team-pill"><span class="team-dot" style="background:${esc(s.badge_color || '#38bdf8')}"></span>${esc(s.team_name.replace(/^The /, ''))}</span>`).join('')}
            </div>
          </td>
          <td style="font-size:12px;color:var(--text-dim)">${isExp ? 'Click to collapse' : 'Click to expand'}</td>
          <td style="color:var(--text-dim)">—</td>
          <td class="num"><strong>${r.gp}</strong></td>
          <td class="num" style="color:var(--text-muted);font-size:12px" title="${r.gp} of ${r.team_gp} combined team games"><strong>${r.team_gp ? `${r.att_pct}%` : '—'}</strong></td>
          <td class="num"><strong>${r.g}</strong></td>
          <td class="num"><strong>${r.a}</strong></td>
          <td class="num"><strong style="color:var(--cyan)">${r.pts}</strong></td>
          <td class="num">${r.gp ? r.ppg.toFixed(2) : '—'}</td>
          <td class="num">${r.pim}</td>
          <td class="num" style="font-size:12px;color:var(--text-muted)">${r.po_gp ? `<strong style="color:var(--gold)">${r.po_gp}GP</strong> ${r.po_g}G-${r.po_a}A (${r.po_pts}P)` : '—'}</td>
          <td style="font-size:12px;color:var(--text-dim)">Combined</td>
          <td>${r.finishes.length ? r.finishes.map((f) => `<span style="margin-right:4px">${finishBadge(`${f.team.split(' ').slice(-1)[0]}: ${f.finish}`)}</span>`).join('') : '<span style="color:var(--text-dim)">—</span>'}</td>
        </tr>
      `;

      if (!isExp) return parentRow;

      const childRows = r.teams.map((s) => {
        const seasonUrl = hubTeamUrl(s.dashboard_url, s.is_external, `#season/${s.season_id}`);
        return `
          <tr class="tl-child-row" style="--child-accent:${esc(s.badge_color || '#38bdf8')}">
            <td style="white-space:nowrap;font-size:12px">
              <a class="link-btn" style="text-decoration:none" href="${esc(seasonUrl)}" ${s.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>↳ ${esc(s.label)}</a>
            </td>
            <td class="num" style="color:var(--text-dim);font-size:12px">${r.age}</td>
            <td>
              <a class="link-btn" style="text-decoration:none" href="${esc(seasonUrl)}" ${s.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                ${teamBadge(s.team_name, s.badge_color)}${s.is_external ? ' ↗' : ''}
              </a>
            </td>
            <td style="font-size:12px;color:var(--text-muted)">${esc(s.division_name || '—')}</td>
            <td style="color:var(--text-muted)">${esc(s.jersey || '—')}</td>
            <td class="num">${s.gp}</td>
            <td class="num" style="color:var(--text-muted);font-size:12px" title="${s.gp} of ${s.team_gp} team games">${s.team_gp ? `${s.att_pct}%` : '—'}</td>
            <td class="num">${s.g}</td>
            <td class="num">${s.a}</td>
            <td class="num"><strong>${s.pts}</strong></td>
            <td class="num">${s.gp ? s.ppg.toFixed(2) : '—'}</td>
            <td class="num">${s.pim}</td>
            <td class="num" style="font-size:12px;color:var(--text-muted)">${s.po_gp ? `<strong style="color:var(--gold)">${s.po_gp}GP</strong> ${s.po_g}G-${s.po_a}A (${s.po_pts}P)` : '—'}</td>
            <td style="white-space:nowrap;font-size:12px">${s.team_w != null ? `${s.team_w}-${s.team_l}-${s.team_t}` : '—'}</td>
            <td>${finishBadge(s.playoff_finish)}</td>
          </tr>
        `;
      }).join('');

      return parentRow + childRows;
    }).join('');

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Season-by-Season Career Timeline</h2>
          <p class="section-sub">${distinctCount} distinct seasons (${state.data.seasons.length} team-seasons) — multi-team seasons (<strong>${tripleCount} triple-duty</strong>, <strong>${doubleCount} double-duty</strong>) are combined by default. Click any <strong>2x / 3x</strong> row to expand each team.</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          ${multiSids.length ? `
            <button class="pill-btn active" id="tl-toggle-all">${allExpanded ? 'Collapse All' : 'Expand All Multi-Team'}</button>
          ` : ''}
          <select class="select-input" id="tl-team-filter">
            <option value="all" ${state.tlTeam === 'all' ? 'selected' : ''}>All 7 Teams (${distinctCount} seasons)</option>
            ${state.data.teams.map((t) => `<option value="${esc(t.slug)}" ${state.tlTeam === t.slug ? 'selected' : ''}>${esc(t.display_name)} (${t.seasons_played})</option>`).join('')}
          </select>
        </div>
      </div>

      <div class="card">
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                ${th('season_id', 'Season', false)}
                ${th('age', 'Age')}
                ${th('team_name', 'Team(s)', false)}
                <th>Division</th>
                <th>#</th>
                ${th('gp', 'Reg GP')}
                ${th('att_pct', 'Att%')}
                ${th('g', 'G')}
                ${th('a', 'A')}
                ${th('pts', 'Pts')}
                ${th('ppg', 'PPG')}
                ${th('pim', 'PIM')}
                <th class="num">PO Box (24+)</th>
                <th>Team Rec</th>
                <th>Finish</th>
              </tr>
            </thead>
            <tbody>
              ${bodyHtml}
            </tbody>
          </table>
        </div>
      </div>
    `;

    const toggleAllBtn = document.getElementById('tl-toggle-all');
    if (toggleAllBtn) {
      toggleAllBtn.addEventListener('click', () => {
        if (allExpanded) state.tlExpanded.clear();
        else multiSids.forEach((sid) => state.tlExpanded.add(sid));
        renderTimeline();
      });
    }
    const tf = document.getElementById('tl-team-filter');
    if (tf) {
      tf.addEventListener('change', (e) => {
        state.tlTeam = e.target.value;
        renderTimeline();
      });
    }
    el.querySelectorAll('tr[data-toggle-sid]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const sid = tr.dataset.toggleSid;
        if (state.tlExpanded.has(sid)) state.tlExpanded.delete(sid);
        else state.tlExpanded.add(sid);
        renderTimeline();
      });
    });
    el.querySelectorAll('[data-tl-sort]').forEach((h) => {
      h.addEventListener('click', () => {
        const k = h.dataset.tlSort;
        state.tlSort = state.tlSort.col === k
          ? { col: k, dir: state.tlSort.dir === 'desc' ? 'asc' : 'desc' }
          : { col: k, dir: k === 'team_name' ? 'asc' : 'desc' };
        renderTimeline();
      });
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 3: SPLITS & ERAS
  // =========================================================================
  function renderSplits() {
    const el = document.getElementById('tab-splits');
    const mode = state.splitsMode;
    const sp = state.data.splits[mode];

    const renderCompareCard = (title, pair, accents) => `
      <div class="card">
        <h3 class="card-title">${title}</h3>
        <div class="compare-box">
          ${pair.map((r, i) => `
            <div class="compare-side ${accents[i] || 'accent-blue'}">
              <div class="compare-head">${esc(r.label)}</div>
              <div class="compare-rec" style="font-size:24px">${r.pts} Pts <span style="font-size:15px;color:var(--cyan)">(${r.ppg.toFixed(2)} PPG)</span></div>
              <div class="compare-metrics">
                <span>GP: <strong>${r.gp}</strong></span>
                <span>G-A: <strong>${r.g}-${r.a}</strong></span>
                <span>Rec: <strong>${r.w}-${r.l}-${r.t}</strong> (${r.pts_pct}%)</span>
                <span>PIM: <strong>${r.pim}</strong></span>
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    `;

    const renderSplitTable = (rows, labelHead) => `
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>${labelHead}</th><th class="num">GP</th><th class="num">G</th><th class="num">A</th>
              <th class="num">Pts</th><th class="num">PPG</th><th class="num">PIM</th>
              <th class="num">W-L-T</th><th class="num">Pts%</th>
            </tr>
          </thead>
          <tbody>
            ${rows.length ? rows.map((r) => `
              <tr>
                <td><strong>${esc(r.label)}</strong></td>
                <td class="num">${r.gp}</td>
                <td class="num">${r.g}</td>
                <td class="num">${r.a}</td>
                <td class="num"><strong style="color:var(--cyan)">${r.pts}</strong></td>
                <td class="num">${r.ppg.toFixed(2)}</td>
                <td class="num">${r.pim}</td>
                <td class="num">${r.w}-${r.l}-${r.t}</td>
                <td class="num">${r.pts_pct}%</td>
              </tr>
            `).join('') : '<tr><td colspan="9" style="color:var(--text-dim)">No games in this category.</td></tr>'}
          </tbody>
        </table>
      </div>
    `;

    const timeRows = state.splitsTimeMode === 'slot' ? sp.by_time_slot : sp.by_hour;

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Career Splits &amp; Era Breakdowns</h2>
          <p class="section-sub">Showing <strong>${modeLabelText(mode)}</strong> (${sp.games_count} box-score games).</p>
        </div>
        <div class="pill-group" id="sp-mode-pills">
          <button class="pill-btn ${mode === 'regular' ? 'active' : ''}" data-m="regular">Regular Season</button>
          <button class="pill-btn ${mode === 'playoffs' ? 'active' : ''}" data-m="playoffs">Playoffs (2024+)</button>
          <button class="pill-btn ${mode === 'all' ? 'active' : ''}" data-m="all">Combined</button>
        </div>
      </div>

      <div class="grid grid-2 mb-24">
        ${renderCompareCard('905 Brampton vs. 416 Toronto', sp.by_league_area, ['accent-blue', 'accent-gold'])}
        ${renderCompareCard('Regular League vs. Beginner Era', sp.by_era, ['accent-green', 'accent-cyan'])}
      </div>

      <div class="grid grid-2 mb-24">
        ${renderCompareCard('Winter vs. Summer Seasons', sp.by_term, ['accent-cyan', 'accent-gold'])}
        ${renderCompareCard('Home vs. Away', sp.by_home_away, ['accent-blue', 'accent-green'])}
      </div>

      <div class="grid grid-2 mb-24">
        <div class="card">
          <h3 class="card-title">Performance by Day of Week <small>Mon / Wed / Thu / Sun</small></h3>
          <div class="chart-box short mb-16"><canvas id="chart-splits-day"></canvas></div>
          ${renderSplitTable(sp.by_day, 'Day of Week')}
        </div>

        <div class="card">
          <div class="controls-bar" style="margin-bottom:10px">
            <h3 class="card-title" style="margin:0">Performance by Start Time</h3>
            <div class="pill-group" id="splits-time-pills">
              <button class="pill-btn ${state.splitsTimeMode === 'slot' ? 'active' : ''}" data-tm="slot">Time Slots</button>
              <button class="pill-btn ${state.splitsTimeMode === 'hour' ? 'active' : ''}" data-tm="hour">By Hour</button>
            </div>
          </div>
          <div class="chart-box short mb-16"><canvas id="chart-splits-time"></canvas></div>
          ${renderSplitTable(timeRows, state.splitsTimeMode === 'slot' ? 'Time Slot' : 'Start Hour')}
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">Performance by Rink (${sp.by_rink.length} Rinks)</h3>
        ${renderSplitTable(sp.by_rink, 'Rink')}
      </div>
    `;

    el.querySelectorAll('#sp-mode-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.splitsMode = b.dataset.m;
        renderSplits();
      });
    });
    el.querySelectorAll('#splits-time-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.splitsTimeMode = b.dataset.tm;
        renderSplits();
      });
    });

    makeChart('sp_day', 'chart-splits-day', {
      type: 'bar',
      data: {
        labels: sp.by_day.map((r) => r.label),
        datasets: [
          { label: 'PPG', data: sp.by_day.map((r) => r.ppg), backgroundColor: '#38bdf8', borderRadius: 4, yAxisID: 'y' },
          { label: 'GP', data: sp.by_day.map((r) => r.gp), backgroundColor: 'rgba(147, 51, 234, 0.55)', borderRadius: 4, yAxisID: 'y1' },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { labels: { color: '#cbd5e1' } } },
        scales: {
          x: { ticks: { color: chartDefaults.tickColor }, grid: { color: 'transparent' } },
          y: { position: 'left', beginAtZero: true, title: { display: true, text: 'PPG', color: '#38bdf8' }, ticks: { color: '#38bdf8' }, grid: { color: chartDefaults.gridColor } },
          y1: { position: 'right', beginAtZero: true, title: { display: true, text: 'GP', color: '#c084fc' }, ticks: { color: '#c084fc' }, grid: { drawOnChartArea: false } },
        },
      },
    });

    makeChart('sp_time', 'chart-splits-time', {
      type: 'bar',
      data: {
        labels: timeRows.map((r) => r.label),
        datasets: [
          { label: 'PPG', data: timeRows.map((r) => r.ppg), backgroundColor: '#10b981', borderRadius: 4 },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: chartDefaults.tickColor }, grid: { color: 'transparent' } },
          y: { beginAtZero: true, title: { display: true, text: 'Points / Game', color: '#8ea3c7' }, ticks: { color: chartDefaults.tickColor }, grid: { color: chartDefaults.gridColor } },
        },
      },
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 4: BEST GAMES, STREAKS & MILESTONES
  // =========================================================================
  function renderHighlights() {
    const el = document.getElementById('tab-highlights');
    const mode = state.hlMode;
    const bg = state.data.best_games[mode];
    const milestones = state.data.best_games.milestones;

    const renderGameTable = (title, rows, metricKey, metricLabel, color) => `
      <div class="card">
        <h3 class="card-title">${title} <small>Click any row for game box score</small></h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>#</th><th>Date</th><th>Team</th><th class="num">${metricLabel}</th><th class="num">Line</th><th>Opponent</th><th class="num">Score</th></tr>
            </thead>
            <tbody>
              ${rows.length ? rows.map((r, i) => `
                <tr class="clickable" data-open-cgame="${esc(r.team_slug)}:${esc(r.season_id)}:${r.game_id}:${r.game_type === 'playoff' ? 'P' : 'R'}">
                  <td class="num">${i + 1}</td>
                  <td style="white-space:nowrap;font-size:12px">${esc(r.date_iso)}${r.game_type === 'playoff' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(r.team_name, r.badge_color)}</td>
                  <td class="num"><strong style="color:${color}">${r[metricKey]}</strong></td>
                  <td class="num" style="white-space:nowrap;font-size:12px">${r.g}G ${r.a}A${r.pim ? ` ${r.pim}P` : ''}</td>
                  <td>${esc(r.opponent)}</td>
                  <td class="num" style="white-space:nowrap">${esc(r.score)} ${resultBadge(r.result)}</td>
                </tr>
              `).join('') : '<tr><td colspan="7" style="color:var(--text-dim)">No games in this category.</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    `;

    const renderStreakTable = (title, rows, color, kind) => `
      <div>
        <h4 style="margin:0 0 8px;color:${color}">${title} <small style="color:var(--text-muted);font-weight:400">(click any streak to view its games)</small></h4>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>#</th><th class="num">Streak</th><th class="num">Stats</th><th>Dates</th><th>Team(s)</th></tr></thead>
            <tbody>
              ${rows.length ? rows.map((r, i) => `
                <tr class="clickable ${r.active ? 'highlight-row' : ''}" data-open-streak="${kind}:${i}">
                  <td class="num">${i + 1}</td>
                  <td class="num"><strong style="color:${color}">${r.len} GP</strong>${r.active ? ' <span class="badge badge-w">ACTIVE</span>' : ''}</td>
                  <td class="num" style="white-space:nowrap">${r.g}G ${r.a}A <strong>(${r.pts}P)</strong></td>
                  <td style="white-space:nowrap;font-size:12px;color:var(--text-muted)">${esc(r.start_date)} → ${esc(r.end_date)}</td>
                  <td style="font-size:12px">${esc(r.teams.join(', '))}</td>
                </tr>
              `).join('') : '<tr><td colspan="5" style="color:var(--text-dim)">No 2+ game streaks recorded.</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    `;

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Best Career Games, Streaks &amp; Milestones</h2>
          <p class="section-sub">Showing <strong>${modeLabelText(mode)}</strong> top outings, personal streaks, and Regular Season career milestones.</p>
        </div>
        <div class="pill-group" id="hl-mode-pills">
          <button class="pill-btn ${mode === 'regular' ? 'active' : ''}" data-m="regular">Regular Season</button>
          <button class="pill-btn ${mode === 'playoffs' ? 'active' : ''}" data-m="playoffs">Playoffs (2024+)</button>
          <button class="pill-btn ${mode === 'all' ? 'active' : ''}" data-m="all">Combined</button>
        </div>
      </div>

      <div class="grid grid-5 mb-24">
        <div class="kpi-card">
          <div class="kpi-label">Single-Game High Pts</div>
          <div class="kpi-value">${bg.top_points[0] ? `${bg.top_points[0].pts} Pts` : '—'}</div>
          <div class="kpi-detail">${bg.top_points[0] ? `${bg.top_points[0].g}G ${bg.top_points[0].a}A vs ${esc(bg.top_points[0].opponent)}` : ''}</div>
        </div>
        <div class="kpi-card green">
          <div class="kpi-label">Multi-Point Games</div>
          <div class="kpi-value">${bg.multi_pt_count}</div>
          <div class="kpi-detail">${bg.three_pt_count} games with 3+ pts • ${bg.multi_g_count} multi-goal</div>
        </div>
        <div class="kpi-card gold">
          <div class="kpi-label">Hat Tricks &amp; GWG*</div>
          <div class="kpi-value">${bg.hat_tricks_count} HT${(() => {
            const gwgCnt = state.data.logs.goals.filter((g) => g.gwg && (mode === 'all' || (mode === 'playoffs' ? g.gt === 'P' : g.gt === 'R'))).length;
            return gwgCnt ? ` • <button class="link-btn" id="hl-jump-gwg" style="color:var(--gold);font-size:inherit;font-weight:800">${gwgCnt} GWG</button>` : '';
          })()}</div>
          <div class="kpi-detail">${bg.multi_a_count} multi-assist games • GWG tracked 2012-13+</div>
        </div>
        <div class="kpi-card purple">
          <div class="kpi-label">Longest Point Streak</div>
          <div class="kpi-value">${bg.point_streaks[0] ? `${bg.point_streaks[0].len} GP` : '—'}</div>
          <div class="kpi-detail">${bg.point_streaks[0] ? `${bg.point_streaks[0].pts} Pts (${bg.point_streaks[0].start_date})` : '—'}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Longest Goal Streak</div>
          <div class="kpi-value">${bg.goal_streaks[0] ? `${bg.goal_streaks[0].len} GP` : '—'}</div>
          <div class="kpi-detail">${bg.goal_streaks[0] ? `${bg.goal_streaks[0].g} Goals (${bg.goal_streaks[0].start_date})` : '—'}</div>
        </div>
      </div>

      <div class="card mb-24">
        <h3 class="card-title">Personal Scoring Streaks <small>${modeLabelText(mode)}</small></h3>
        <div class="grid grid-2">
          ${renderStreakTable('Longest Point Streaks', bg.point_streaks, 'var(--cyan)', 'pts')}
          ${renderStreakTable('Longest Goal Streaks', bg.goal_streaks, '#34d399', 'goals')}
        </div>
      </div>

      <div class="grid grid-2 mb-24">
        ${renderGameTable('Top Point Games', bg.top_points, 'pts', 'Pts', 'var(--cyan)')}
        ${renderGameTable('Top Goal Games', bg.top_goals, 'g', 'G', '#34d399')}
      </div>

      <div class="grid grid-2 mb-24">
        ${renderGameTable('Top Assist Games', bg.top_assists, 'a', 'A', '#c084fc')}
        ${renderGameTable('Most Penalized Games', bg.top_pim, 'pim', 'PIM', 'var(--gold)')}
      </div>

      <div class="card">
        <h3 class="card-title">Regular Season Career Milestones Timeline <small>Click any milestone to open its game box score</small></h3>
        <div class="milestone-list">
          ${milestones.map((m) => {
            if (m.game_id) {
              return `
                <div class="milestone-item clickable" role="button" tabindex="0" style="--ms-color:${esc(m.badge_color || '#38bdf8')}" data-open-cgame="${esc(m.team_slug)}:${esc(m.season_id)}:${m.game_id}:${esc(m.game_type || 'R')}">
                  <div class="ms-date">${esc(m.date_iso)}</div>
                  <div class="ms-body">
                    <div class="ms-title">${esc(m.milestone)}</div>
                    <div class="ms-detail">${esc(m.detail)}</div>
                  </div>
                  <span class="ms-cta">Box Score &rarr;</span>
                </div>
              `;
            }
            if (m.season_id) {
              const sUrl = hubTeamUrl(m.dashboard_url || 'beginner/', !!m.is_external, `#season/${m.season_id}`);
              return `
                <a class="milestone-item clickable" style="--ms-color:${esc(m.badge_color || '#38bdf8')}" href="${esc(sUrl)}" ${m.is_external ? 'target="_blank" rel="noopener noreferrer"' : ''}>
                  <div class="ms-date">${esc(m.date_iso)}</div>
                  <div class="ms-body">
                    <div class="ms-title">${esc(m.milestone)}</div>
                    <div class="ms-detail">${esc(m.detail)}</div>
                  </div>
                  <span class="ms-cta">Season &rarr;</span>
                </a>
              `;
            }
            return `
              <div class="milestone-item" style="--ms-color:${esc(m.badge_color || '#38bdf8')}">
                <div class="ms-date">${esc(m.date_iso)}</div>
                <div class="ms-body">
                  <div class="ms-title">${esc(m.milestone)}</div>
                  <div class="ms-detail">${esc(m.detail)}</div>
                </div>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;

    el.querySelectorAll('#hl-mode-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.hlMode = b.dataset.m;
        renderHighlights();
      });
    });
    el.querySelectorAll('tr[data-open-streak]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const [kind, idxStr] = tr.dataset.openStreak.split(':');
        const arr = kind === 'pts' ? bg.point_streaks : bg.goal_streaks;
        const st = arr[parseInt(idxStr, 10)];
        if (st) openStreakModal(st, kind === 'pts' ? 'Point Streak' : 'Goal-Scoring Streak', mode);
      });
    });
    el.querySelectorAll('[data-open-cgame]').forEach((node) => {
      const openIt = () => {
        const [ts, sid, gid, gt] = node.dataset.openCgame.split(':');
        openGameBoxScoreModal(ts, sid, parseInt(gid, 10), gt);
      };
      node.addEventListener('click', openIt);
      if (node.getAttribute('role') === 'button') {
        node.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            openIt();
          }
        });
      }
    });
    const hlJumpGwg = document.getElementById('hl-jump-gwg');
    if (hlJumpGwg) {
      hlJumpGwg.addEventListener('click', () => {
        state.logSubTab = 'gwg';
        state.logType = mode === 'playoffs' ? 'P' : (mode === 'all' ? 'all' : 'R');
        switchTab('logs');
      });
    }
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 5: ALL-TIME TEAMMATES & CHEMISTRY
  // =========================================================================
  function renderTeammates() {
    const el = document.getElementById('tab-teammates');
    const q = state.mateSearch.trim().toLowerCase();
    let rows = state.mateSubTab === 'multi'
      ? [...state.data.multi_team_teammates]
      : state.mateSubTab === 'chem'
        ? [...state.data.chemistry]
        : [...state.data.teammates];

    if (q) {
      rows = rows.filter((m) => m.teammate_name.toLowerCase().includes(q) || m.teams.some((t) => t.toLowerCase().includes(q)));
    }

    const col = state.mateSort.col;
    const dir = state.mateSort.dir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const va = a[col] ?? 0;
      const vb = b[col] ?? 0;
      if (typeof va === 'string') return va.localeCompare(vb) * dir;
      return (va - vb) * dir;
    });

    const th = (key, label, isNum = true) => {
      const cls = [isNum ? 'num' : '', 'sortable', state.mateSort.col === key ? `sort-${state.mateSort.dir}` : ''].join(' ');
      return `<th class="${cls}" data-mt-sort="${key}">${label}</th>`;
    };

    const top12 = state.data.teammates.slice(0, 12);

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">All-Time Teammates &amp; Chemistry</h2>
          <p class="section-sub">${state.data.teammates.length} total teammates across all 7 franchises — including <strong>${state.data.multi_team_teammates.length} multi-team teammates</strong> and 2012-13+ goal/assist linemate chemistry.</p>
        </div>
      </div>

      <div class="card mb-24">
        <h3 class="card-title">Top 12 All-Time Teammates by Regular Season Games Together</h3>
        <div class="chart-box">
          <canvas id="chart-top-mates"></canvas>
        </div>
      </div>

      <div class="card">
        <div class="controls-bar">
          <div class="pill-group" id="mt-sub-pills">
            <button class="pill-btn ${state.mateSubTab === 'all' ? 'active' : ''}" data-sub="all">All Teammates (${state.data.teammates.length})</button>
            <button class="pill-btn ${state.mateSubTab === 'multi' ? 'active' : ''}" data-sub="multi">Multi-Team (${state.data.multi_team_teammates.length})</button>
            <button class="pill-btn ${state.mateSubTab === 'chem' ? 'active' : ''}" data-sub="chem">Goal/Assist Chemistry (${state.data.chemistry.length})</button>
          </div>
          <input class="search-input" id="mt-search" placeholder="Search teammate or team..." value="${esc(state.mateSearch)}" />
        </div>

        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>#</th>
                ${th('teammate_name', 'Teammate', false)}
                ${th('reg_games', 'Reg GP')}
                ${th('po_games', 'PO (24+)')}
                ${th('teams_count', 'Teams')}
                <th>Team Breakdown</th>
                ${th('seasons_count', 'Seasons')}
                ${th('chem_total', 'Chem')}
                ${th('chem_lowell_scored', 'L-G / M-A')}
                ${th('chem_mate_scored', 'M-G / L-A')}
              </tr>
            </thead>
            <tbody>
              ${rows.map((m, i) => `
                <tr class="${m.teams_count >= 3 ? 'highlight-row' : ''}">
                  <td class="num">${i + 1}</td>
                  <td><strong>${esc(m.teammate_name)}</strong>${m.teams_count >= 2 ? ` <span class="badge badge-gold">${m.teams_count} Teams</span>` : ''}</td>
                  <td class="num"><strong style="color:var(--cyan)">${m.reg_games}</strong></td>
                  <td class="num" style="color:var(--text-muted)">${m.po_games || '—'}</td>
                  <td class="num">${m.teams_count}</td>
                  <td>
                    <div class="team-pills-wrap">
                      ${m.team_breakdown.map((tb) => `<span class="mini-team-pill"><span class="team-dot" style="background:${esc(tb.color)}"></span>${esc(tb.name)} (${tb.gp})</span>`).join('')}
                    </div>
                  </td>
                  <td class="num">${m.seasons_count}</td>
                  <td class="num"><strong>${m.chem_total || '—'}</strong></td>
                  <td class="num" style="color:var(--text-muted)">${m.chem_lowell_scored || '—'}</td>
                  <td class="num" style="color:var(--text-muted)">${m.chem_mate_scored || '—'}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;

    el.querySelectorAll('#mt-sub-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.mateSubTab = b.dataset.sub;
        state.mateSort = b.dataset.sub === 'chem'
          ? { col: 'chem_total', dir: 'desc' }
          : { col: 'reg_games', dir: 'desc' };
        renderTeammates();
      });
    });

    const inp = document.getElementById('mt-search');
    if (inp) {
      inp.addEventListener('input', (e) => {
        state.mateSearch = e.target.value;
        const pos = e.target.selectionStart;
        renderTeammates();
        const fresh = document.getElementById('mt-search');
        if (fresh) { fresh.focus(); fresh.setSelectionRange(pos, pos); }
      });
    }

    el.querySelectorAll('[data-mt-sort]').forEach((h) => {
      h.addEventListener('click', () => {
        const k = h.dataset.mtSort;
        state.mateSort = state.mateSort.col === k
          ? { col: k, dir: state.mateSort.dir === 'desc' ? 'asc' : 'desc' }
          : { col: k, dir: k === 'teammate_name' ? 'asc' : 'desc' };
        renderTeammates();
      });
    });

    makeChart('top_mates', 'chart-top-mates', {
      type: 'bar',
      data: {
        labels: top12.map((m) => m.teammate_name),
        datasets: [{
          label: 'Regular Season Games Together',
          data: top12.map((m) => m.reg_games),
          backgroundColor: top12.map((m) => (m.teams_count >= 3 ? '#f59e0b' : m.teams_count === 2 ? '#a855f7' : '#38bdf8')),
          borderRadius: 4,
        }],
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { beginAtZero: true, ticks: { color: chartDefaults.tickColor }, grid: { color: chartDefaults.gridColor } },
          y: { ticks: { color: '#e6eefc' }, grid: { color: 'transparent' } },
        },
      },
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 6: TOP OPPONENTS & GOALIES SCORED ON
  // =========================================================================
  function renderOpponents() {
    const el = document.getElementById('tab-opponents');
    const mode = state.oppMode;
    const bundle = state.data.opponents[mode];
    const isTeams = state.oppSubTab === 'teams';
    const q = state.oppSearch.trim().toLowerCase();
    const raw = isTeams ? bundle.teams : bundle.goalies;
    const sortObj = isTeams ? state.oppSort : state.oppGoalieSort;

    let rows = raw.filter((r) => {
      if (r.gp < state.oppMinGp) return false;
      if (q) {
        const extra = isTeams ? r.my_teams.join(' ') : r.opp_teams.join(' ');
        if (!r.label.toLowerCase().includes(q) && !extra.toLowerCase().includes(q)) return false;
      }
      return true;
    });

    const col = sortObj.col;
    const dir = sortObj.dir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const va = a[col] ?? 0;
      const vb = b[col] ?? 0;
      if (typeof va === 'string') return va.localeCompare(vb) * dir;
      return (va - vb) * dir;
    });

    const th = (key, label, isNum = true) => {
      const cls = [isNum ? 'num' : '', 'sortable', sortObj.col === key ? `sort-${sortObj.dir}` : ''].join(' ');
      return `<th class="${cls}" data-op-sort="${key}">${label}</th>`;
    };

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Top Opponents &amp; Goalies Scored On</h2>
          <p class="section-sub">Showing <strong>${modeLabelText(mode)}</strong> — ${bundle.teams.length} opposing teams &amp; ${bundle.goalies.length} opposing goalies across 905 &amp; 416.</p>
        </div>
        <div class="pill-group" id="op-mode-pills">
          <button class="pill-btn ${mode === 'regular' ? 'active' : ''}" data-m="regular">Regular Season</button>
          <button class="pill-btn ${mode === 'playoffs' ? 'active' : ''}" data-m="playoffs">Playoffs (2024+)</button>
          <button class="pill-btn ${mode === 'all' ? 'active' : ''}" data-m="all">Combined</button>
        </div>
      </div>

      <div class="card">
        <div class="controls-bar">
          <div class="pill-group" id="op-sub-pills">
            <button class="pill-btn ${isTeams ? 'active' : ''}" data-sub="teams">Opposing Teams (${bundle.teams.length})</button>
            <button class="pill-btn ${!isTeams ? 'active' : ''}" data-sub="goalies">Opposing Goalies (${bundle.goalies.length})</button>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <input class="search-input" id="op-search" placeholder="${isTeams ? 'Search opponent team...' : 'Search goalie or team...'}" value="${esc(state.oppSearch)}" />
            <select class="select-input" id="op-mingp">
              <option value="1" ${state.oppMinGp === 1 ? 'selected' : ''}>Min GP: 1+</option>
              <option value="3" ${state.oppMinGp === 3 ? 'selected' : ''}>Min GP: 3+</option>
              <option value="5" ${state.oppMinGp === 5 ? 'selected' : ''}>Min GP: 5+</option>
              <option value="10" ${state.oppMinGp === 10 ? 'selected' : ''}>Min GP: 10+</option>
            </select>
          </div>
        </div>

        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">
          Click any ${isTeams ? 'opponent team' : 'opposing goalie'} row to view every game log against them.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>#</th>
                ${th('label', isTeams ? 'Opponent Team' : 'Opposing Goalie', false)}
                <th>League</th>
                <th>${isTeams ? 'Played With' : 'Team(s)'}</th>
                ${th('gp', 'GP')}
                ${th('g', 'G')}
                ${th('a', 'A')}
                ${th('pts', 'Pts')}
                ${th('ppg', 'PPG')}
                <th class="num">W-L-T</th>
                ${th('pts_pct', 'Pts%')}
              </tr>
            </thead>
            <tbody>
              ${rows.slice(0, 120).map((r, i) => `
                <tr class="clickable" data-open-opp="${esc(r.label)}">
                  <td class="num">${i + 1}</td>
                  <td><button class="link-btn" data-open-opp="${esc(r.label)}">${esc(r.label)}</button></td>
                  <td><span class="badge badge-muted">${esc(r.areas.join(' / '))}</span></td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc((isTeams ? r.my_teams : r.opp_teams).slice(0, 3).join(', '))}</td>
                  <td class="num">${r.gp}</td>
                  <td class="num"><strong style="color:#34d399">${r.g}</strong></td>
                  <td class="num">${r.a}</td>
                  <td class="num"><strong style="color:var(--cyan)">${r.pts}</strong></td>
                  <td class="num">${r.ppg.toFixed(2)}</td>
                  <td class="num">${r.w}-${r.l}-${r.t}</td>
                  <td class="num">${r.pts_pct}%</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;

    el.querySelectorAll('#op-mode-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.oppMode = b.dataset.m;
        state.oppMinGp = 1;
        renderOpponents();
      });
    });
    el.querySelectorAll('#op-sub-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.oppSubTab = b.dataset.sub;
        state.oppMinGp = 1;
        renderOpponents();
      });
    });
    const inp = document.getElementById('op-search');
    if (inp) {
      inp.addEventListener('input', (e) => {
        state.oppSearch = e.target.value;
        const pos = e.target.selectionStart;
        renderOpponents();
        const fresh = document.getElementById('op-search');
        if (fresh) { fresh.focus(); fresh.setSelectionRange(pos, pos); }
      });
    }
    document.getElementById('op-mingp').addEventListener('change', (e) => {
      state.oppMinGp = parseInt(e.target.value, 10) || 1;
      renderOpponents();
    });
    el.querySelectorAll('[data-op-sort]').forEach((h) => {
      h.addEventListener('click', () => {
        const k = h.dataset.opSort;
        const cur = isTeams ? state.oppSort : state.oppGoalieSort;
        const next = cur.col === k
          ? { col: k, dir: cur.dir === 'desc' ? 'asc' : 'desc' }
          : { col: k, dir: k === 'label' ? 'asc' : 'desc' };
        if (isTeams) state.oppSort = next;
        else state.oppGoalieSort = next;
        renderOpponents();
      });
    });
    el.querySelectorAll('tr[data-open-opp]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const name = tr.dataset.openOpp;
        if (isTeams) openOpponentGamesModal(name, mode, 'team');
        else openOpponentGamesModal(name, mode, 'goalie');
      });
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 7: COMPLETE CAREER GAME LOG, GOAL LOG & PENALTY LOG
  // =========================================================================
  function renderLogs() {
    const el = document.getElementById('tab-logs');
    const sub = state.logSubTab; // 'games' | 'goals' | 'penalties'
    const q = state.logSearch.trim().toLowerCase();
    const allSeasons = [...new Set(state.data.seasons.map((s) => `${s.season_id}|${s.label}`))].sort().reverse();

    const filterRow = (r) => {
      if (state.logTeam !== 'all' && r.ts !== state.logTeam) return false;
      if (state.logType !== 'all' && r.gt !== state.logType) return false;
      if (state.logSeason !== 'all' && r.sid !== state.logSeason) return false;
      if (q) {
        const hay = `${r.tn} ${r.opp} ${r.rk || ''} ${r.og || ''} ${r.a1 || ''} ${r.a2 || ''} ${r.inf || ''} ${r.d}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    };

    let rows = (sub === 'gwg'
      ? state.data.logs.goals.filter((g) => g.gwg)
      : state.data.logs[sub]
    ).filter(filterRow);

    if (sub === 'games') {
      const col = state.logSort.col;
      const dir = state.logSort.dir === 'asc' ? 1 : -1;
      rows.sort((a, b) => {
        const va = a[col] ?? 0;
        const vb = b[col] ?? 0;
        if (typeof va === 'string') return va.localeCompare(vb) * dir;
        return (va - vb) * dir;
      });
    }

    const visible = rows.slice(0, state.logLimit);
    const th = (key, label, isNum = true) => {
      const cls = [isNum ? 'num' : '', 'sortable', state.logSort.col === key ? `sort-${state.logSort.dir}` : ''].join(' ');
      return `<th class="${cls}" data-lg-sort="${key}">${label}</th>`;
    };

    let tableHtml = '';
    if (sub === 'games') {
      const sumG = rows.reduce((s, r) => s + r.g, 0);
      const sumA = rows.reduce((s, r) => s + r.a, 0);
      const sumP = rows.reduce((s, r) => s + r.p, 0);
      const sumPim = rows.reduce((s, r) => s + r.pim, 0);
      tableHtml = `
        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">
          Showing <strong>${visible.length}</strong> of <strong>${rows.length}</strong> filtered games — Totals: <strong>${sumG}G, ${sumA}A, ${sumP} Pts, ${sumPim} PIM</strong>. Click any row for details.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                ${th('d', 'Date', false)}
                ${th('tn', 'Team', false)}
                <th>Season</th>
                ${th('opp', 'Opponent', false)}
                <th class="num">Score</th>
                <th class="center">Res</th>
                ${th('g', 'G')}
                ${th('a', 'A')}
                ${th('p', 'Pts')}
                ${th('pim', 'PIM')}
                <th>Rink</th>
              </tr>
            </thead>
            <tbody>
              ${visible.map((r) => `
                <tr class="clickable" data-open-cgame="${esc(r.ts)}:${esc(r.sid)}:${r.gid}:${esc(r.gt)}">
                  <td style="white-space:nowrap;font-size:12px">${esc(r.d)}${r.gt === 'P' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(r.tn, r.bc)}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(r.sl)}</td>
                  <td><strong>${r.ha === 'H' ? 'vs ' : '@ '}${esc(r.opp)}</strong></td>
                  <td class="num" style="white-space:nowrap">${esc(r.sc)}</td>
                  <td class="center">${resultBadge(r.res)}</td>
                  <td class="num">${r.g}</td>
                  <td class="num">${r.a}</td>
                  <td class="num"><strong style="color:${r.p > 0 ? 'var(--cyan)' : 'inherit'}">${r.p}</strong></td>
                  <td class="num">${r.pim || '—'}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(r.rk)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `;
    } else if (sub === 'goals' || sub === 'gwg') {
      tableHtml = `
        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">
          Showing <strong>${visible.length}</strong> of <strong>${rows.length}</strong> filtered ${sub === 'gwg' ? 'game-winning goals (2012-13+)' : 'goals'}. Click any row for the full game box score.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>#</th><th>Date</th><th>Team</th><th>Opponent</th><th>Goalie</th><th class="num">Per / Time</th><th>Assists</th><th class="num">Score</th></tr>
            </thead>
            <tbody>
              ${visible.length ? visible.map((r) => `
                <tr class="clickable" data-open-cgame="${esc(r.ts)}:${esc(r.sid)}:${r.gid}:${esc(r.gt)}">
                  <td class="num" style="white-space:nowrap"><strong>${esc(r.n)}</strong>${r.gwg ? ' <span class="badge badge-gold">GWG</span>' : ''}</td>
                  <td style="white-space:nowrap;font-size:12px">${esc(r.d)}${r.gt === 'P' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(r.tn, r.bc)}</td>
                  <td><strong>${esc(r.opp)}</strong></td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(r.og || '—')}</td>
                  <td class="num" style="font-size:12px;color:var(--text-muted)">${r.per ? `P${esc(r.per)}` : '—'} ${esc(r.tm)}</td>
                  <td style="font-size:12px">${[r.a1, r.a2].filter(Boolean).map(esc).join(', ') || '<span style="color:var(--text-dim)">Unassisted</span>'}</td>
                  <td class="num" style="white-space:nowrap">${esc(r.sc)} ${resultBadge(r.res)}</td>
                </tr>
              `).join('') : `<tr><td colspan="8" style="color:var(--text-dim)">No ${sub === 'gwg' ? 'game-winning goals' : 'goals'} in this filter.</td></tr>`}
            </tbody>
          </table>
        </div>
      `;
    } else {
      tableHtml = `
        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">
          Showing <strong>${rows.length}</strong> filtered penalty box visits (${rows.reduce((s, r) => s + r.pim, 0)} PIM). Click any row for the full game box score.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>Date</th><th>Team</th><th>Infraction</th><th class="num">PIM</th><th>Per / Time</th><th>Opponent</th><th class="num">Score</th></tr>
            </thead>
            <tbody>
              ${visible.length ? visible.map((r) => `
                <tr class="clickable" data-open-cgame="${esc(r.ts)}:${esc(r.sid)}:${r.gid}:${esc(r.gt)}">
                  <td style="white-space:nowrap;font-size:12px">${esc(r.d)}${r.gt === 'P' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(r.tn, r.bc)}</td>
                  <td><span class="badge badge-otl">${esc(r.inf)}</span></td>
                  <td class="num"><strong style="color:var(--gold)">${r.pim}</strong></td>
                  <td style="font-size:12px;color:var(--text-muted)">${r.per ? `P${esc(r.per)}` : '—'} ${esc(r.tm)}</td>
                  <td>${esc(r.opp)}</td>
                  <td class="num" style="white-space:nowrap">${esc(r.sc)} ${resultBadge(r.res)}</td>
                </tr>
              `).join('') : '<tr><td colspan="7" style="color:var(--text-dim)">No penalties in this filter.</td></tr>'}
            </tbody>
          </table>
        </div>
      `;
    }

    const regGamesCnt = state.data.logs.games.filter((g) => g.gt === 'R').length;
    const regGoalsCnt = state.data.logs.goals.filter((g) => g.gt === 'R').length;
    const regGwgCnt = state.data.logs.goals.filter((g) => g.gwg && g.gt === 'R').length;
    const allGwgCnt = state.data.logs.goals.filter((g) => g.gwg).length;
    const regPensCnt = state.data.logs.penalties.filter((g) => g.gt === 'R').length;

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Complete Career Game, Goal &amp; Penalty Logs</h2>
          <p class="section-sub">Filter by Regular Season vs. Playoffs, franchise, season, or search any opponent, goalie, linemate, or rink.</p>
        </div>
        <div class="pill-group" id="lg-type-pills">
          <button class="pill-btn ${state.logType === 'R' ? 'active' : ''}" data-gt="R">Regular Season</button>
          <button class="pill-btn ${state.logType === 'P' ? 'active' : ''}" data-gt="P">Playoffs (2024+)</button>
          <button class="pill-btn ${state.logType === 'all' ? 'active' : ''}" data-gt="all">Combined</button>
        </div>
      </div>

      <div class="card">
        <div class="controls-bar">
          <div class="pill-group" id="lg-sub-pills">
            <button class="pill-btn ${sub === 'games' ? 'active' : ''}" data-sub="games">Game Log (${state.logType === 'R' ? regGamesCnt : state.logType === 'P' ? (state.data.logs.games.length - regGamesCnt) : state.data.logs.games.length})</button>
            <button class="pill-btn ${sub === 'goals' ? 'active' : ''}" data-sub="goals">Goal Log (${state.logType === 'R' ? regGoalsCnt : state.logType === 'P' ? (state.data.logs.goals.length - regGoalsCnt) : state.data.logs.goals.length})</button>
            <button class="pill-btn ${sub === 'gwg' ? 'active' : ''}" data-sub="gwg">GWG Log (${state.logType === 'R' ? regGwgCnt : state.logType === 'P' ? (allGwgCnt - regGwgCnt) : allGwgCnt})</button>
            <button class="pill-btn ${sub === 'penalties' ? 'active' : ''}" data-sub="penalties">Penalty Log (${state.logType === 'R' ? regPensCnt : state.logType === 'P' ? (state.data.logs.penalties.length - regPensCnt) : state.data.logs.penalties.length})</button>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <select class="select-input" id="lg-team">
              <option value="all">All Teams</option>
              ${state.data.teams.map((t) => `<option value="${esc(t.slug)}" ${state.logTeam === t.slug ? 'selected' : ''}>${esc(t.display_name)}</option>`).join('')}
            </select>
            <select class="select-input" id="lg-season">
              <option value="all">All Seasons</option>
              ${allSeasons.map((x) => {
                const [sid, lbl] = x.split('|');
                return `<option value="${esc(sid)}" ${state.logSeason === sid ? 'selected' : ''}>${esc(lbl)}</option>`;
              }).join('')}
            </select>
            <input class="search-input" id="lg-search" placeholder="Search opp, rink, goalie..." value="${esc(state.logSearch)}" />
          </div>
        </div>
        ${tableHtml}
        ${rows.length > visible.length ? `
          <div style="text-align:center;margin-top:14px">
            <button class="pill-btn active" id="lg-show-more">Show All ${rows.length} Rows</button>
          </div>
        ` : ''}
      </div>
    `;

    el.querySelectorAll('#lg-type-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.logType = b.dataset.gt;
        state.logLimit = 100;
        renderLogs();
      });
    });
    el.querySelectorAll('#lg-sub-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => {
        state.logSubTab = b.dataset.sub;
        state.logLimit = 100;
        renderLogs();
      });
    });
    document.getElementById('lg-team').addEventListener('change', (e) => { state.logTeam = e.target.value; state.logLimit = 100; renderLogs(); });
    document.getElementById('lg-season').addEventListener('change', (e) => { state.logSeason = e.target.value; state.logLimit = 100; renderLogs(); });
    const inp = document.getElementById('lg-search');
    if (inp) {
      inp.addEventListener('input', (e) => {
        state.logSearch = e.target.value;
        const pos = e.target.selectionStart;
        renderLogs();
        const fresh = document.getElementById('lg-search');
        if (fresh) { fresh.focus(); fresh.setSelectionRange(pos, pos); }
      });
    }
    el.querySelectorAll('[data-lg-sort]').forEach((h) => {
      h.addEventListener('click', () => {
        const k = h.dataset.lgSort;
        state.logSort = state.logSort.col === k
          ? { col: k, dir: state.logSort.dir === 'desc' ? 'asc' : 'desc' }
          : { col: k, dir: k === 'opp' || k === 'tn' ? 'asc' : 'desc' };
        renderLogs();
      });
    });
    const moreBtn = document.getElementById('lg-show-more');
    if (moreBtn) {
      moreBtn.addEventListener('click', () => {
        state.logLimit = rows.length + 100;
        renderLogs();
      });
    }
    el.querySelectorAll('tr[data-open-cgame]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const [ts, sid, gid, gt] = tr.dataset.openCgame.split(':');
        openGameBoxScoreModal(ts, sid, parseInt(gid, 10), gt);
      });
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // TAB 8: LOWELL & BEVERLY TANG (BEVERLY'S FULL CAREER + HEAD-TO-HEAD)
  // =========================================================================
  async function ensureBeverlyCareer() {
    if (state.bevCareer) return state.bevCareer;
    try {
      const res = await fetch('data/beverly_career.json', { cache: 'no-cache' });
      if (!res.ok) return null;
      state.bevCareer = await res.json();
      return state.bevCareer;
    } catch (_) {
      return null;
    }
  }

  async function ensureBeverlyBoxScores() {
    if (state.bevBoxScores) return state.bevBoxScores;
    try {
      const res = await fetch('data/beverly_boxscores.json', { cache: 'no-cache' });
      if (!res.ok) return null;
      state.bevBoxScores = await res.json();
      return state.bevBoxScores;
    } catch (_) {
      return null;
    }
  }

  function openBeverlyPlayoffModal(s) {
    const games = s.playoff_games || [];
    showModal(
      `
        <h3 class="modal-title">${esc(s.team_name)} — ${esc(s.label)} Playoffs</h3>
        <p class="modal-sub">${esc(s.division_name)} • Final Result: ${esc(s.playoff_finish)} • Playoff Record: ${s.po_w}-${s.po_l}${s.po_otl ? `-${s.po_otl}` : s.po_t ? `-${s.po_t}` : ''}</p>
      `,
      `
        ${games.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Stage</th><th>Date</th><th>Home</th><th class="num">Score</th><th>Away</th><th class="center">Res</th></tr></thead>
              <tbody>
                ${games.map((g) => `
                  <tr>
                    <td><strong>${esc(g.stage)}</strong></td>
                    <td style="white-space:nowrap;font-size:12px;color:var(--text-muted)">${esc(g.date)}</td>
                    <td>${g.home === s.team_name ? `<strong>${esc(g.home)}</strong>` : esc(g.home)}</td>
                    <td class="num" style="white-space:nowrap"><strong>${g.home_score}–${g.away_score}</strong>${g.is_ot ? ' <span class="badge badge-muted">OT</span>' : ''}</td>
                    <td>${g.away === s.team_name ? `<strong>${esc(g.away)}</strong>` : esc(g.away)}</td>
                    <td class="center">${resultBadge(g.res)}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        ` : '<p style="color:var(--text-muted)">No playoff games were held for this division.</p>'}
        <p style="margin:12px 0 0;font-size:12px;color:var(--text-muted)">Note: True North Hockey historical archives (pre-2024) record playoff game scores and bracket finishes without individual playoff skater box scores.</p>
      `
    );
  }

  async function openBeverlyBoxScoreModal(bsKey) {
    const g = state.bevCareer && state.bevCareer.logs.games.find((x) => x.key === bsKey);
    const titleBase = g
      ? `<h3 class="modal-title">${esc(g.tn)} ${g.ha === 'H' ? 'vs.' : '@'} ${esc(g.opp)} (${esc(g.sc)})</h3>
         <p class="modal-sub">${esc(g.d)} ${esc(g.tm)} • ${esc(g.sl)} • ${esc(g.rk)}</p>`
      : '<h3 class="modal-title">Game Box Score</h3>';

    showModal(titleBase, '<div class="loading-box" style="padding:36px"><div class="spinner"></div><p>Loading official box score...</p></div>');

    const map = await ensureBeverlyBoxScores();
    const bs = map && map[bsKey];
    if (!bs) {
      showModal(titleBase, '<p style="color:var(--text-muted)">Box score could not be loaded.</p>');
      return;
    }

    const bevGoalie = bs.is_bev_home ? bs.home_goalie : bs.away_goalie;
    const oppGoalie = bs.is_bev_home ? bs.away_goalie : bs.home_goalie;

    const renderRoster = (teamName, roster, goalie) => `
      <div class="card" style="background:var(--bg-card)">
        <h4 style="margin:0 0 6px">${esc(teamName)}</h4>
        <div style="font-size:12px;color:var(--text-muted);margin-bottom:8px">Goalie: <strong style="color:var(--text)">${esc(goalie || '—')}</strong></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>#</th><th>Player</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th><th class="num">PIM</th></tr></thead>
            <tbody>
              ${roster.length ? roster.map((p) => {
                const low = (p.player_name || '').toLowerCase();
                const isBev = low === 'beverly tang';
                const isLowell = low === 'lowell selorio';
                return `
                  <tr class="${isBev ? 'highlight-pink' : isLowell ? 'highlight-row' : ''}">
                    <td style="color:var(--text-muted)">${esc(p.jersey || '—')}</td>
                    <td>${isBev || isLowell ? `<strong>${esc(p.player_name)}</strong>` : esc(p.player_name)}</td>
                    <td class="num">${p.g}</td>
                    <td class="num">${p.a}</td>
                    <td class="num"><strong>${p.pts}</strong></td>
                    <td class="num">${p.pim || '—'}</td>
                  </tr>
                `;
              }).join('') : '<tr><td colspan="6" style="color:var(--text-dim)">No roster recorded.</td></tr>'}
            </tbody>
          </table>
        </div>
      </div>
    `;

    const scoringAll = [
      ...(bs.home_scoring || []).map((s) => ({ ...s, team: bs.home_team })),
      ...(bs.away_scoring || []).map((s) => ({ ...s, team: bs.away_team })),
    ].sort((a, b) => (parseInt(a.period, 10) || 0) - (parseInt(b.period, 10) || 0));

    const pensAll = [
      ...(bs.home_penalties || []).map((p) => ({ ...p, team: bs.home_team })),
      ...(bs.away_penalties || []).map((p) => ({ ...p, team: bs.away_team })),
    ].sort((a, b) => (parseInt(a.period, 10) || 0) - (parseInt(b.period, 10) || 0));

    showModal(
      `
        <h3 class="modal-title">${esc(bs.away_team)} @ ${esc(bs.home_team)} — Final ${bs.away_score}–${bs.home_score}</h3>
        <p class="modal-sub">${esc(bs.date_iso)} ${esc(bs.time_raw)} • ${esc(bs.season_label)} • ${esc(bs.rink)}</p>
      `,
      `
        ${g ? `
          <div class="grid grid-4 mb-16">
            <div class="kpi-card pink"><div class="kpi-label">Beverly's Line</div><div class="kpi-value">${g.g}G ${g.a}A (${g.p}P)</div><div class="kpi-detail">#${esc(g.j)} • ${esc(g.tn)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Game Result</div><div class="kpi-value">${esc(g.sc)} ${g.res}</div><div class="kpi-detail">${g.ha === 'H' ? 'Home' : 'Away'} vs ${esc(g.opp)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Beverly's PIM</div><div class="kpi-value">${g.pim}</div><div class="kpi-detail">${g.pim === 0 ? 'Clean game' : 'Penalty minutes'}</div></div>
            <div class="kpi-card"><div class="kpi-label">Opposing Goalie</div><div class="kpi-value" style="font-size:18px">${esc(oppGoalie || '—')}</div><div class="kpi-detail">Team G: ${esc(bevGoalie || '—')}</div></div>
          </div>
        ` : ''}

        <div class="grid grid-2 mb-16">
          ${renderRoster(`${bs.away_team} (Away)`, bs.away_roster || [], bs.away_goalie)}
          ${renderRoster(`${bs.home_team} (Home)`, bs.home_roster || [], bs.home_goalie)}
        </div>

        ${scoringAll.length ? `
          <div class="card mb-16" style="background:var(--bg-card)">
            <h4 style="margin:0 0 8px">Scoring Summary (${scoringAll.length})</h4>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Per</th><th>Time</th><th>Team</th><th>Goal Scorer</th><th>Assists</th></tr></thead>
                <tbody>
                  ${scoringAll.map((s) => {
                    const isBevEv = [s.scorer_name, s.assist1_name, s.assist2_name].some((n) => (n || '').toLowerCase() === 'beverly tang');
                    const isLowellEv = [s.scorer_name, s.assist1_name, s.assist2_name].some((n) => (n || '').toLowerCase() === 'lowell selorio');
                    return `
                      <tr class="${isBevEv ? 'highlight-pink' : isLowellEv ? 'highlight-row' : ''}">
                        <td>${s.period ? `P${esc(s.period)}` : '—'}</td>
                        <td>${esc(s.time_remaining || '—')}</td>
                        <td>${esc(s.team)}</td>
                        <td><strong>${esc(s.scorer_name || `#${s.scorer_jersey}`)}</strong>${s.is_gwg ? ' <span class="badge badge-gold">GWG</span>' : ''}</td>
                        <td style="color:var(--text-muted)">${[s.assist1_name, s.assist2_name].filter(Boolean).map(esc).join(', ') || 'Unassisted'}</td>
                      </tr>
                    `;
                  }).join('')}
                </tbody>
              </table>
            </div>
          </div>
        ` : ''}

        ${pensAll.length ? `
          <div class="card" style="background:var(--bg-card)">
            <h4 style="margin:0 0 8px;color:var(--gold)">Penalties (${pensAll.length})</h4>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Per</th><th>Time</th><th>Team</th><th>Player</th><th class="num">PIM</th><th>Infraction</th></tr></thead>
                <tbody>
                  ${pensAll.map((p) => {
                    const low = (p.player_name || '').toLowerCase();
                    const isBev = low === 'beverly tang';
                    const isLowell = low === 'lowell selorio';
                    return `
                      <tr class="${isBev ? 'highlight-pink' : isLowell ? 'highlight-row' : ''}">
                        <td>${p.period ? `P${esc(p.period)}` : '—'}</td>
                        <td>${esc(p.time_remaining || '—')}</td>
                        <td>${esc(p.team)}</td>
                        <td>${esc(p.player_name || `#${p.player_jersey}`)}</td>
                        <td class="num">${p.pim}</td>
                        <td>${esc(p.infraction)}</td>
                      </tr>
                    `;
                  }).join('')}
                </tbody>
              </table>
            </div>
          </div>
        ` : ''}
      `
    );
  }

  async function renderBeverly() {
    const el = document.getElementById('tab-beverly');
    const bv = state.data.vs_beverly;

    if (state.bevView === 'career' && !state.bevCareer) {
      el.innerHTML = '<div class="loading-box" style="padding:48px"><div class="spinner"></div><p>Loading Beverly Tang\'s full career stats and game logs...</p></div>';
      await ensureBeverlyCareer();
      if (state.activeTab !== 'beverly') return;
    }

    const bc = state.bevCareer;
    const switcherHtml = `
      <div class="pill-group" id="bev-view-pills">
        <button class="pill-btn ${state.bevView === 'career' ? 'active' : ''}" data-bv="career">Beverly's Career${bc ? ` (${bc.overview.gp} GP)` : ''}</button>
        <button class="pill-btn ${state.bevView === 'h2h' ? 'active' : ''}" data-bv="h2h">Lowell vs. Beverly (${bv ? bv.gp : 0} GP)</button>
      </div>
    `;

    if (state.bevView === 'career') {
      if (!bc) {
        el.innerHTML = `<div class="section-head"><div><h2 class="section-title">Beverly Tang — Career Stats</h2></div>${switcherHtml}</div><div class="card"><p style="color:var(--text-muted)">Could not load Beverly Tang career archive.</p></div>`;
        el.querySelectorAll('#bev-view-pills .pill-btn').forEach((b) => b.addEventListener('click', () => { state.bevView = b.dataset.bv; renderBeverly(); }));
        return;
      }

      const ov = bc.overview;
      const seasons = bc.seasons;
      const teams = bc.teams;
      const q = state.bevSearch.trim().toLowerCase();

      const distinctSids = [];
      const seenSid = new Set();
      seasons.forEach((s) => {
        if (!seenSid.has(s.season_id)) {
          seenSid.add(s.season_id);
          distinctSids.push({ id: s.season_id, label: s.label });
        }
      });

      let logContentHtml = '';
      if (state.bevLogTab === 'games') {
        let rows = bc.logs.games.filter((g) => {
          if (state.bevTeam !== 'all' && g.tn !== state.bevTeam) return false;
          if (state.bevSeason !== 'all' && g.sid !== state.bevSeason) return false;
          if (state.bevVsLowellOnly && !g.vs_lowell) return false;
          if (q && !`${g.tn} ${g.opp} ${g.rk} ${g.og} ${g.sl} ${g.d}`.toLowerCase().includes(q)) return false;
          return true;
        });

        const col = state.bevSort.col;
        const dir = state.bevSort.dir === 'asc' ? 1 : -1;
        rows.sort((a, b) => {
          const va = a[col] ?? '';
          const vb = b[col] ?? '';
          if (typeof va === 'string') return va.localeCompare(vb) * dir;
          return (va - vb) * dir;
        });

        const fW = rows.filter((x) => x.res === 'W').length;
        const fL = rows.filter((x) => x.res === 'L').length;
        const fT = rows.filter((x) => x.res === 'T').length;
        const fG = rows.reduce((s, x) => s + x.g, 0);
        const fA = rows.reduce((s, x) => s + x.a, 0);
        const fP = rows.reduce((s, x) => s + x.p, 0);
        const fPim = rows.reduce((s, x) => s + x.pim, 0);

        const th = (key, label, isNum = true) => {
          const cls = [isNum ? 'num' : '', 'sortable', state.bevSort.col === key ? `sort-${state.bevSort.dir}` : ''].join(' ');
          return `<th class="${cls}" data-bev-sort="${key}">${label}</th>`;
        };

        logContentHtml = `
          <div style="font-size:12px;color:var(--text-muted);margin-bottom:10px">
            Showing <strong style="color:var(--text)">${rows.length}</strong> games —
            Record: <strong style="color:var(--text)">${fW}-${fL}-${fT}</strong> •
            Line: <strong style="color:#f472b6">${fG}G ${fA}A (${fP} Pts)</strong> •
            PIM: <strong style="color:var(--text)">${fPim}</strong> •
            <em>Click any row for official box score</em>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  ${th('d', 'Date', false)}
                  ${th('tn', 'Team', false)}
                  <th>Season</th>
                  <th>H/A</th>
                  ${th('opp', 'Opponent', false)}
                  <th class="num">Score</th>
                  <th class="center">Res</th>
                  ${th('g', 'G')}
                  ${th('a', 'A')}
                  ${th('p', 'Pts')}
                  ${th('pim', 'PIM')}
                  <th>Opp Goalie</th>
                  <th>Rink</th>
                </tr>
              </thead>
              <tbody>
                ${rows.length ? rows.map((g) => `
                  <tr class="clickable ${g.vs_lowell ? 'highlight-pink' : ''}" data-open-bgame="${esc(g.key)}">
                    <td style="white-space:nowrap;font-size:12px">${esc(g.d)}</td>
                    <td>${teamBadge(g.tn, g.bc)}</td>
                    <td style="font-size:12px;color:var(--text-muted);white-space:nowrap">${esc(g.sl)}</td>
                    <td>${g.ha === 'H' ? '<span class="badge badge-blue">H</span>' : '<span class="badge badge-muted">A</span>'}</td>
                    <td><strong>${esc(g.opp)}</strong>${g.vs_lowell ? ' <span class="badge" style="background:rgba(236,72,153,0.22);color:#f9a8d4;border:1px solid rgba(244,114,182,0.45)">vs Lowell</span>' : ''}</td>
                    <td class="num" style="white-space:nowrap">${esc(g.sc)}</td>
                    <td class="center">${resultBadge(g.res)}</td>
                    <td class="num"><strong style="color:${g.g > 0 ? '#34d399' : 'inherit'}">${g.g}</strong></td>
                    <td class="num">${g.a}</td>
                    <td class="num"><strong style="color:${g.p > 0 ? '#f472b6' : 'inherit'}">${g.p}</strong></td>
                    <td class="num">${g.pim || '—'}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(g.og || '—')}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(g.rk)}</td>
                  </tr>
                `).join('') : '<tr><td colspan="13" style="color:var(--text-dim)">No games match these filters.</td></tr>'}
              </tbody>
            </table>
          </div>
        `;
      } else if (state.bevLogTab === 'goals') {
        const rows = bc.logs.goals.filter((gl) => {
          if (state.bevTeam !== 'all' && gl.tn !== state.bevTeam) return false;
          if (state.bevSeason !== 'all' && gl.sid !== state.bevSeason) return false;
          if (state.bevVsLowellOnly && !gl.vs_lowell) return false;
          if (q && !`${gl.tn} ${gl.opp} ${gl.a1} ${gl.a2} ${gl.sl} ${gl.d}`.toLowerCase().includes(q)) return false;
          return true;
        });

        logContentHtml = `
          <div style="font-size:12px;color:var(--text-muted);margin-bottom:10px">
            Showing <strong style="color:var(--text)">${rows.length}</strong> career goals — <em>Click any row for official box score</em>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr><th>Goal #</th><th>Date</th><th>Team</th><th>Season</th><th>Opponent</th><th>Per / Time</th><th>Assists</th><th class="num">Score</th><th class="center">Res</th></tr>
              </thead>
              <tbody>
                ${rows.length ? rows.map((gl) => `
                  <tr class="clickable" data-open-bgame="${esc(gl.key)}">
                    <td><strong style="color:#f472b6">${esc(gl.n)}</strong></td>
                    <td style="white-space:nowrap;font-size:12px">${esc(gl.d)}</td>
                    <td>${teamBadge(gl.tn, gl.bc)}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(gl.sl)}</td>
                    <td><strong>${esc(gl.opp)}</strong></td>
                    <td style="white-space:nowrap;font-size:12px">${gl.per ? `P${esc(gl.per)}` : '—'} ${esc(gl.tm)}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${[gl.a1, gl.a2].filter(Boolean).map(esc).join(', ') || 'Unassisted'}</td>
                    <td class="num" style="white-space:nowrap">${esc(gl.sc)}</td>
                    <td class="center">${resultBadge(gl.res)}</td>
                  </tr>
                `).join('') : '<tr><td colspan="9" style="color:var(--text-dim)">No goals match these filters.</td></tr>'}
              </tbody>
            </table>
          </div>
        `;
      } else {
        const rows = bc.logs.penalties.filter((pn) => {
          if (state.bevTeam !== 'all' && pn.tn !== state.bevTeam) return false;
          if (state.bevSeason !== 'all' && pn.sid !== state.bevSeason) return false;
          if (state.bevVsLowellOnly && !pn.vs_lowell) return false;
          if (q && !`${pn.tn} ${pn.opp} ${pn.inf} ${pn.sl} ${pn.d}`.toLowerCase().includes(q)) return false;
          return true;
        });

        logContentHtml = rows.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr><th>Date</th><th>Team</th><th>Season</th><th>Opponent</th><th>Per / Time</th><th>Infraction</th><th class="num">PIM</th></tr>
              </thead>
              <tbody>
                ${rows.map((pn) => `
                  <tr class="clickable" data-open-bgame="${esc(pn.key)}">
                    <td style="white-space:nowrap;font-size:12px">${esc(pn.d)}</td>
                    <td>${teamBadge(pn.tn, pn.bc)}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(pn.sl)}</td>
                    <td><strong>${esc(pn.opp)}</strong></td>
                    <td style="white-space:nowrap;font-size:12px">${pn.per ? `P${esc(pn.per)}` : '—'} ${esc(pn.tm)}</td>
                    <td>${esc(pn.inf)}</td>
                    <td class="num"><strong style="color:var(--gold)">${pn.pim}</strong></td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        ` : `
          <div class="note-bar" style="padding:16px;text-align:center;border-color:rgba(244,114,182,0.35);background:rgba(236,72,153,0.08)">
            <strong style="color:#f9a8d4;font-size:14px">Lady Byng Clean Sheet — 0 Career Penalty Minutes!</strong>
            <div style="margin-top:4px;color:var(--text-muted)">Beverly Tang played all <strong>${ov.gp} career games</strong> across 5 teams without taking a single penalty.</div>
          </div>
        `;
      }

      el.innerHTML = `
        <div class="section-head">
          <div>
            <h2 class="section-title">Beverly Tang — Career Stats &amp; Logs</h2>
            <p class="section-sub">${esc(bc.player.league)} • ${esc(bc.player.span)} • #${esc(bc.player.jerseys.join(' / #'))} • ${ov.teams_count} Teams • ${ov.team_seasons_count} Team-Seasons</p>
          </div>
          ${switcherHtml}
        </div>

        <div class="grid grid-4 mb-24">
          <div class="kpi-card pink">
            <div class="kpi-label">Career Regular Season</div>
            <div class="kpi-value">${ov.gp} GP</div>
            <div class="kpi-detail">${esc(bc.player.first_date)} → ${esc(bc.player.last_date)}</div>
          </div>
          <div class="kpi-card green">
            <div class="kpi-label">Career Scoring</div>
            <div class="kpi-value">${ov.pts} Pts</div>
            <div class="kpi-detail">${ov.g}G • ${ov.a}A • ${ov.ppg.toFixed(2)} PPG • ${ov.multi_pt_games} multi-pt games</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Career W-L-T (Games Played)</div>
            <div class="kpi-value">${ov.w}-${ov.l}-${ov.t}</div>
            <div class="kpi-detail">${ov.pts_pct}% Pts% • ${ov.win_pct}% Win% • GF ${ov.gf}–GA ${ov.ga}</div>
          </div>
          <div class="kpi-card gold">
            <div class="kpi-label">Playoffs &amp; Discipline</div>
            <div class="kpi-value">${ov.pim} PIM</div>
            <div class="kpi-detail">${ov.championships_count} Title (Snowbirds) • 2 Semi-Finals • 0 Career PIM</div>
          </div>
        </div>

        <div class="card mb-24">
          <h3 class="card-title">Season-by-Season Career &amp; Playoff Results <small>Click any season with playoffs to view playoff game scores</small></h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Season</th><th>Team</th><th>Division</th><th>#</th>
                  <th class="num">GP</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th>
                  <th class="num">PPG</th><th class="num">PIM</th>
                  <th class="num">Bev W-L-T</th><th class="num">Pts%</th>
                  <th class="num">Team Reg</th><th class="num">PO Rec</th><th>Playoff Result</th>
                </tr>
              </thead>
              <tbody>
                ${seasons.map((s, idx) => `
                  <tr class="${s.playoff_games && s.playoff_games.length ? 'clickable' : ''}" ${s.playoff_games && s.playoff_games.length ? `data-bev-po="${idx}"` : ''}>
                    <td style="white-space:nowrap"><strong>${esc(s.label)}</strong></td>
                    <td>${teamBadge(s.team_name, s.badge_color)}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(s.division_name)}</td>
                    <td style="color:var(--text-muted)">${esc(s.jersey || '—')}</td>
                    <td class="num">${s.gp}</td>
                    <td class="num">${s.g}</td>
                    <td class="num">${s.a}</td>
                    <td class="num"><strong style="color:#f472b6">${s.pts}</strong></td>
                    <td class="num">${s.ppg.toFixed(2)}</td>
                    <td class="num">${s.pim}</td>
                    <td class="num" style="white-space:nowrap"><strong>${s.w}-${s.l}-${s.t}</strong></td>
                    <td class="num">${s.pts_pct}%</td>
                    <td class="num" style="white-space:nowrap;font-size:12px;color:var(--text-muted)">${s.team_w != null ? `${s.team_w}-${s.team_l}-${s.team_t}${s.standing_pos ? ` (#${s.standing_pos}/${s.division_teams})` : ''}` : '—'}</td>
                    <td class="num" style="white-space:nowrap;font-size:12px;color:var(--text-muted)">${s.playoff_games && s.playoff_games.length ? `${s.po_w}-${s.po_l}${s.po_otl ? `-${s.po_otl}` : s.po_t ? `-${s.po_t}` : ''}` : '—'}</td>
                    <td>${finishBadge(s.playoff_finish)}</td>
                  </tr>
                `).join('')}
                <tr class="highlight-pink">
                  <td><strong>CAREER TOTAL</strong></td>
                  <td style="font-size:12px">${ov.teams_count} Teams • ${ov.distinct_seasons_count} Seasons</td>
                  <td></td>
                  <td></td>
                  <td class="num"><strong>${ov.gp}</strong></td>
                  <td class="num"><strong>${ov.g}</strong></td>
                  <td class="num"><strong>${ov.a}</strong></td>
                  <td class="num"><strong>${ov.pts}</strong></td>
                  <td class="num"><strong>${ov.ppg.toFixed(2)}</strong></td>
                  <td class="num"><strong>${ov.pim}</strong></td>
                  <td class="num" style="white-space:nowrap"><strong>${ov.w}-${ov.l}-${ov.t}</strong></td>
                  <td class="num"><strong>${ov.pts_pct}%</strong></td>
                  <td></td>
                  <td></td>
                  <td><span class="badge badge-gold">🏆 1 Title</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="card mb-24">
          <h3 class="card-title">Summary by Team</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Team</th><th>Seasons</th><th class="num">GP</th><th class="num">G</th><th class="num">A</th>
                  <th class="num">Pts</th><th class="num">PPG</th><th class="num">PIM</th>
                  <th class="num">W-L-T</th><th class="num">Pts%</th><th>Playoff Finishes</th>
                </tr>
              </thead>
              <tbody>
                ${teams.map((t) => `
                  <tr>
                    <td>${teamBadge(t.team_name, t.badge_color)}</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(t.seasons.join(', '))}</td>
                    <td class="num"><strong>${t.gp}</strong></td>
                    <td class="num">${t.g}</td>
                    <td class="num">${t.a}</td>
                    <td class="num"><strong style="color:#f472b6">${t.pts}</strong></td>
                    <td class="num">${t.ppg.toFixed(2)}</td>
                    <td class="num">${t.pim}</td>
                    <td class="num" style="white-space:nowrap">${t.w}-${t.l}-${t.t}</td>
                    <td class="num">${t.pts_pct}%</td>
                    <td style="font-size:12px;color:var(--text-muted)">${esc(t.finishes.join(' • '))}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="controls-bar">
            <div class="pill-group" id="bev-log-pills">
              <button class="pill-btn ${state.bevLogTab === 'games' ? 'active' : ''}" data-blt="games">Game Log (${bc.logs.games.length})</button>
              <button class="pill-btn ${state.bevLogTab === 'goals' ? 'active' : ''}" data-blt="goals">Goal Log (${bc.logs.goals.length})</button>
              <button class="pill-btn ${state.bevLogTab === 'penalties' ? 'active' : ''}" data-blt="penalties">Penalty Log (${bc.logs.penalties.length})</button>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
              <select class="select-input" id="bev-team-filter">
                <option value="all" ${state.bevTeam === 'all' ? 'selected' : ''}>All 5 Teams</option>
                ${teams.map((t) => `<option value="${esc(t.team_name)}" ${state.bevTeam === t.team_name ? 'selected' : ''}>${esc(t.team_name)} (${t.gp})</option>`).join('')}
              </select>
              <select class="select-input" id="bev-season-filter">
                <option value="all" ${state.bevSeason === 'all' ? 'selected' : ''}>All Seasons</option>
                ${distinctSids.map((s) => `<option value="${esc(s.id)}" ${state.bevSeason === s.id ? 'selected' : ''}>${esc(s.label)}</option>`).join('')}
              </select>
              <button class="pill-btn ${state.bevVsLowellOnly ? 'active' : ''}" id="bev-vs-lowell-toggle">vs. Lowell Only (${bv ? bv.gp : 0})</button>
              <input class="search-input" id="bev-log-search" placeholder="Search opponent, rink, assist..." value="${esc(state.bevSearch)}" />
            </div>
          </div>
          ${logContentHtml}
        </div>
      `;

      el.querySelectorAll('#bev-view-pills .pill-btn').forEach((b) => {
        b.addEventListener('click', () => { state.bevView = b.dataset.bv; renderBeverly(); });
      });
      el.querySelectorAll('#bev-log-pills .pill-btn').forEach((b) => {
        b.addEventListener('click', () => { state.bevLogTab = b.dataset.blt; renderBeverly(); });
      });
      const bt = document.getElementById('bev-team-filter');
      if (bt) bt.addEventListener('change', (e) => { state.bevTeam = e.target.value; renderBeverly(); });
      const bs = document.getElementById('bev-season-filter');
      if (bs) bs.addEventListener('change', (e) => { state.bevSeason = e.target.value; renderBeverly(); });
      const bvl = document.getElementById('bev-vs-lowell-toggle');
      if (bvl) bvl.addEventListener('click', () => { state.bevVsLowellOnly = !state.bevVsLowellOnly; renderBeverly(); });
      const bq = document.getElementById('bev-log-search');
      if (bq) {
        bq.addEventListener('input', (e) => {
          state.bevSearch = e.target.value;
          const pos = e.target.selectionStart;
          renderBeverly();
          const nbq = document.getElementById('bev-log-search');
          if (nbq) { nbq.focus(); try { nbq.setSelectionRange(pos, pos); } catch (_) {} }
        });
      }
      el.querySelectorAll('[data-bev-sort]').forEach((h) => {
        h.addEventListener('click', () => {
          const k = h.dataset.bevSort;
          state.bevSort = state.bevSort.col === k
            ? { col: k, dir: state.bevSort.dir === 'desc' ? 'asc' : 'desc' }
            : { col: k, dir: (k === 'tn' || k === 'opp') ? 'asc' : 'desc' };
          renderBeverly();
        });
      });
      el.querySelectorAll('tr[data-bev-po]').forEach((tr) => {
        tr.addEventListener('click', () => {
          const s = seasons[parseInt(tr.dataset.bevPo, 10)];
          if (s) openBeverlyPlayoffModal(s);
        });
      });
      el.querySelectorAll('tr[data-open-bgame]').forEach((tr) => {
        tr.addEventListener('click', () => openBeverlyBoxScoreModal(tr.dataset.openBgame));
      });
      applyStickyColumns(el);
      return;
    }

    // ---- Head-to-Head View ----
    if (!bv || !bv.gp) {
      el.innerHTML = `<div class="section-head"><div><h2 class="section-title">Lowell Selorio vs. Beverly Tang</h2></div>${switcherHtml}</div><div class="card"><p style="color:var(--text-muted)">No head-to-head games found.</p></div>`;
      el.querySelectorAll('#bev-view-pills .pill-btn').forEach((b) => b.addEventListener('click', () => { state.bevView = b.dataset.bv; renderBeverly(); }));
      return;
    }
    const rsTeam = state.data.teams.find((t) => t.slug === 'randy-savages');
    const rsOverallPpg = rsTeam ? rsTeam.reg_ppg : 0;
    const ppgBoost = +(bv.lowell.ppg - rsOverallPpg).toFixed(2);

    el.innerHTML = `
      <div class="section-head">
        <div>
          <h2 class="section-title">Lowell Selorio vs. Beverly Tang</h2>
          <p class="section-sub">Head-to-head matchups on 416 Sunday ice where you met your wife (${esc(bv.first_date)} – ${esc(bv.last_date)} • ${bv.gp} Games Played Against Each Other).</p>
        </div>
        ${switcherHtml}
      </div>

      <div class="grid grid-4 mb-24">
        <div class="kpi-card purple">
          <div class="kpi-label">Head-to-Head Games</div>
          <div class="kpi-value">${bv.gp} GP</div>
          <div class="kpi-detail">${esc(bv.first_date)} → ${esc(bv.last_date)}</div>
        </div>
        <div class="kpi-card green">
          <div class="kpi-label">Lowell's H2H Record</div>
          <div class="kpi-value">${bv.lowell.w}-${bv.lowell.l}-${bv.lowell.t}</div>
          <div class="kpi-detail">${bv.lowell.pts_pct}% Pts% • Goals: ${bv.lowell.gf}–${bv.lowell.ga}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Lowell vs. Beverly</div>
          <div class="kpi-value">${bv.lowell.pts} Pts</div>
          <div class="kpi-detail">${bv.lowell.g}G • ${bv.lowell.a}A • ${bv.lowell.ppg.toFixed(2)} PPG (${ppgBoost >= 0 ? `+${ppgBoost.toFixed(2)}` : ppgBoost.toFixed(2)} vs RS avg!)</div>
        </div>
        <div class="kpi-card pink">
          <div class="kpi-label">Beverly vs. Lowell</div>
          <div class="kpi-value">${bv.beverly.pts} Pts</div>
          <div class="kpi-detail">${bv.beverly.g}G • ${bv.beverly.a}A • ${bv.beverly.ppg.toFixed(2)} PPG • ${bv.beverly.w}-${bv.beverly.l}-${bv.beverly.t}</div>
        </div>
      </div>

      <div class="card mb-24">
        <h3 class="card-title">Tale of the Tape — Head-to-Head</h3>
        <div class="compare-box">
          <div class="compare-side accent-purple">
            <div class="compare-head">Lowell Selorio • #9 • The Randy Savages</div>
            <div class="compare-rec" style="font-size:26px">${bv.lowell.g}G, ${bv.lowell.a}A, ${bv.lowell.pts} Pts <span style="font-size:15px;color:#c084fc">(${bv.lowell.ppg.toFixed(2)} PPG)</span></div>
            <div class="compare-metrics">
              <span>Record: <strong>${bv.lowell.w}-${bv.lowell.l}-${bv.lowell.t}</strong></span>
              <span>PIM: <strong>${bv.lowell.pim}</strong></span>
              <span>Best Game: <strong>3 Pts (twice vs Bobcats!)</strong></span>
            </div>
          </div>
          <div class="compare-side accent-pink">
            <div class="compare-head">Beverly Tang • #23 / #24 • ${esc(bv.beverly.teams.join(', '))}</div>
            <div class="compare-rec" style="font-size:26px">${bv.beverly.g}G, ${bv.beverly.a}A, ${bv.beverly.pts} Pts <span style="font-size:15px;color:#f472b6">(${bv.beverly.ppg.toFixed(2)} PPG)</span></div>
            <div class="compare-metrics">
              <span>Record: <strong>${bv.beverly.w}-${bv.beverly.l}-${bv.beverly.t}</strong></span>
              <span>PIM: <strong>${bv.beverly.pim}</strong></span>
              <span>Best Game: <strong>2A vs Randy Savages (May 18, 2016)</strong></span>
            </div>
          </div>
        </div>
      </div>

      <div class="card mb-24">
        <h3 class="card-title">Breakdown by Beverly's Team</h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Beverly's Team</th><th>Seasons</th><th class="num">GP</th>
                <th class="num">Lowell Rec</th><th class="num">Lowell Line</th>
                <th class="num">Beverly Line</th>
              </tr>
            </thead>
            <tbody>
              ${bv.by_team.map((r) => `
                <tr>
                  <td><strong>${esc(r.team)}</strong></td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(r.seasons.join(', '))}</td>
                  <td class="num"><strong>${r.gp}</strong></td>
                  <td class="num">${esc(r.lowell_rec)}</td>
                  <td class="num"><strong style="color:#c084fc">${r.lowell_g}G ${r.lowell_a}A (${r.lowell_pts}P)</strong></td>
                  <td class="num"><strong style="color:#f472b6">${r.bev_g}G ${r.bev_a}A (${r.bev_pts}P)</strong></td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <h3 class="card-title">All ${bv.gp} Head-to-Head Games <small>Click any row for the full official box score (both Lowell &amp; Beverly highlighted)</small></h3>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Date</th><th>Season</th><th>Beverly's Team</th><th class="num">Score</th><th class="center">RS Res</th>
                <th class="num">Lowell (#9)</th><th class="num">Beverly</th><th>Rink</th>
              </tr>
            </thead>
            <tbody>
              ${bv.games.map((g) => `
                <tr class="clickable" data-open-cgame="randy-savages:${esc(g.sid)}:${g.gid}:${esc(g.gt)}">
                  <td style="white-space:nowrap;font-size:12px">${esc(g.d)}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(g.sl)}</td>
                  <td><strong>${g.ha === 'H' ? 'vs ' : '@ '}${esc(g.beverly.team)}</strong> <span style="font-size:11px;color:var(--text-muted)">(#${esc(g.beverly.jersey)})</span></td>
                  <td class="num" style="white-space:nowrap"><strong>${esc(g.sc)}</strong></td>
                  <td class="center">${resultBadge(g.res)}</td>
                  <td class="num" style="white-space:nowrap">
                    <strong style="color:${g.lowell.pts > 0 ? '#c084fc' : 'var(--text-muted)'}">${g.lowell.g}G ${g.lowell.a}A (${g.lowell.pts}P)</strong>
                  </td>
                  <td class="num" style="white-space:nowrap">
                    <strong style="color:${g.beverly.pts > 0 ? '#f472b6' : 'var(--text-muted)'}">${g.beverly.g}G ${g.beverly.a}A (${g.beverly.pts}P)</strong>
                  </td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(g.rk)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </div>
    `;

    el.querySelectorAll('#bev-view-pills .pill-btn').forEach((b) => {
      b.addEventListener('click', () => { state.bevView = b.dataset.bv; renderBeverly(); });
    });
    el.querySelectorAll('tr[data-open-cgame]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const [ts, sid, gid, gt] = tr.dataset.openCgame.split(':');
        openGameBoxScoreModal(ts, sid, parseInt(gid, 10), gt);
      });
    });
    applyStickyColumns(el);
  }

  // =========================================================================
  // INTERACTIVE MODALS (STREAKS, OPPONENTS, FULL GAME BOX SCORES)
  // =========================================================================
  function showModal(titleHtml, bodyHtml) {
    document.getElementById('modal-title-wrap').innerHTML = titleHtml;
    document.getElementById('modal-body').innerHTML = bodyHtml;
    document.getElementById('modal-backdrop').classList.remove('hidden');
    applyStickyColumns(document.getElementById('modal-body'));
  }

  function closeModal() {
    document.getElementById('modal-backdrop').classList.add('hidden');
  }

  function openStreakModal(st, kindLabel, mode) {
    const games = st.games || [];
    showModal(
      `
        <h3 class="modal-title">${st.len}-Game ${esc(kindLabel)}</h3>
        <p class="modal-sub">${esc(st.start_date)} → ${esc(st.end_date)} • ${esc(st.teams.join(', '))} • ${modeLabelText(mode)}</p>
      `,
      `
        <div class="grid grid-4 mb-16">
          <div class="kpi-card"><div class="kpi-label">Streak Length</div><div class="kpi-value">${st.len} GP</div></div>
          <div class="kpi-card green"><div class="kpi-label">Goals</div><div class="kpi-value">${st.g} G</div></div>
          <div class="kpi-card"><div class="kpi-label">Assists</div><div class="kpi-value">${st.a} A</div></div>
          <div class="kpi-card gold"><div class="kpi-label">Total Points</div><div class="kpi-value">${st.pts} Pts</div></div>
        </div>
        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">Click any game row below to open its full box score.</p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>#</th><th>Date</th><th>Team</th><th>Season</th><th>Opponent</th><th class="num">Score</th><th class="center">Res</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th><th class="num">PIM</th></tr>
            </thead>
            <tbody>
              ${games.map((g, idx) => `
                <tr class="clickable" data-st-game="${esc(g.team_slug)}:${esc(g.season_id)}:${g.game_id}:${g.game_type === 'playoff' ? 'P' : 'R'}">
                  <td class="num">${idx + 1}</td>
                  <td style="white-space:nowrap;font-size:12px">${esc(g.date_iso)}${g.game_type === 'playoff' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(g.team_name, g.badge_color)}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(g.season_label)}</td>
                  <td><strong>${esc(g.opponent)}</strong></td>
                  <td class="num" style="white-space:nowrap">${esc(g.score)}</td>
                  <td class="center">${resultBadge(g.result)}</td>
                  <td class="num"><strong style="color:${g.g > 0 ? '#34d399' : 'inherit'}">${g.g}</strong></td>
                  <td class="num">${g.a}</td>
                  <td class="num"><strong style="color:var(--cyan)">${g.pts}</strong></td>
                  <td class="num">${g.pim || '—'}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `
    );
    document.getElementById('modal-body').querySelectorAll('tr[data-st-game]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const [ts, sid, gid, gt] = tr.dataset.stGame.split(':');
        openGameBoxScoreModal(ts, sid, parseInt(gid, 10), gt, {
          label: `Back to ${st.len}-Game ${kindLabel}`,
          fn: () => openStreakModal(st, kindLabel, mode),
        });
      });
    });
  }

  function openOpponentGamesModal(name, mode, kind) {
    const typeOk = (gt) => (mode === 'all' ? true : mode === 'playoffs' ? gt === 'P' : gt === 'R');
    const matched = state.data.logs.games.filter((g) => {
      if (!typeOk(g.gt)) return false;
      return kind === 'team' ? g.opp === name : g.og === name;
    });
    const gp = matched.length;
    const gTot = matched.reduce((s, x) => s + x.g, 0);
    const aTot = matched.reduce((s, x) => s + x.a, 0);
    const pTot = matched.reduce((s, x) => s + x.p, 0);
    const pimTot = matched.reduce((s, x) => s + x.pim, 0);
    const w = matched.filter((x) => x.res === 'W').length;
    const l = matched.filter((x) => x.res === 'L').length;
    const t = matched.filter((x) => x.res === 'T' || x.res === 'OTL').length;
    const ppg = gp ? (pTot / gp).toFixed(2) : '0.00';

    showModal(
      `
        <h3 class="modal-title">${kind === 'team' ? `vs. ${esc(name)}` : `vs. Goalie ${esc(name)}`}</h3>
        <p class="modal-sub">${modeLabelText(mode)} • ${gp} Games Played</p>
      `,
      `
        <div class="grid grid-4 mb-16">
          <div class="kpi-card"><div class="kpi-label">Games Played</div><div class="kpi-value">${gp} GP</div><div class="kpi-detail">Record: ${w}-${l}-${t}</div></div>
          <div class="kpi-card green"><div class="kpi-label">Scoring</div><div class="kpi-value">${pTot} Pts</div><div class="kpi-detail">${gTot}G • ${aTot}A • ${ppg} PPG</div></div>
          <div class="kpi-card gold"><div class="kpi-label">Goals Scored</div><div class="kpi-value">${gTot} G</div><div class="kpi-detail">${gp ? (gTot / gp).toFixed(2) : '0.00'} G/GP</div></div>
          <div class="kpi-card purple"><div class="kpi-label">Penalty Minutes</div><div class="kpi-value">${pimTot} PIM</div><div class="kpi-detail">Across ${gp} games</div></div>
        </div>
        <p style="margin:0 0 10px;font-size:12px;color:var(--text-muted)">Click any game row below to open its full box score.</p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr><th>Date</th><th>Team</th><th>Season</th><th>${kind === 'team' ? 'H/A' : 'Opponent'}</th><th class="num">Score</th><th class="center">Res</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th><th class="num">PIM</th><th>Rink</th></tr>
            </thead>
            <tbody>
              ${matched.map((g) => `
                <tr class="clickable" data-opp-game="${esc(g.ts)}:${esc(g.sid)}:${g.gid}:${esc(g.gt)}">
                  <td style="white-space:nowrap;font-size:12px">${esc(g.d)}${g.gt === 'P' ? ' <span class="badge badge-gold">PO</span>' : ''}</td>
                  <td>${teamBadge(g.tn, g.bc)}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(g.sl)}</td>
                  <td>${kind === 'team' ? (g.ha === 'H' ? '<span class="badge badge-blue">HOME</span>' : '<span class="badge badge-muted">AWAY</span>') : `<strong>${esc(g.opp)}</strong>`}</td>
                  <td class="num" style="white-space:nowrap">${esc(g.sc)}</td>
                  <td class="center">${resultBadge(g.res)}</td>
                  <td class="num"><strong style="color:${g.g > 0 ? '#34d399' : 'inherit'}">${g.g}</strong></td>
                  <td class="num">${g.a}</td>
                  <td class="num"><strong style="color:${g.p > 0 ? 'var(--cyan)' : 'inherit'}">${g.p}</strong></td>
                  <td class="num">${g.pim || '—'}</td>
                  <td style="font-size:12px;color:var(--text-muted)">${esc(g.rk)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `
    );
    document.getElementById('modal-body').querySelectorAll('tr[data-opp-game]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const [ts, sid, gid, gt] = tr.dataset.oppGame.split(':');
        openGameBoxScoreModal(ts, sid, parseInt(gid, 10), gt, {
          label: `Back to ${name}`,
          fn: () => openOpponentGamesModal(name, mode, kind),
        });
      });
    });
  }

  async function loadSeasonBoxScores(teamObj, sid) {
    if (!teamObj || !teamObj.dashboard_url) return null;
    const key = `${teamObj.dashboard_group}:${sid}`;
    if (state.seasonCache.has(key)) return state.seasonCache.get(key);
    const url = `${teamObj.dashboard_url}data/seasons/${sid}.json`;
    try {
      const res = await fetch(url, { cache: 'no-cache' });
      if (!res.ok) return null;
      const data = await res.json();
      state.seasonCache.set(key, data);
      return data;
    } catch (_) {
      return null;
    }
  }

  async function openGameBoxScoreModal(ts, sid, gid, gt, backOpts = null) {
    const teamObj = state.data.teams.find((t) => t.slug === ts);
    const g = state.data.logs.games.find((x) => x.ts === ts && x.sid === sid && x.gid === gid && x.gt === gt)
      || state.data.logs.games.find((x) => x.ts === ts && x.sid === sid && x.gid === gid);
    const dashUrl = teamObj ? hubTeamUrl(teamObj.dashboard_url, teamObj.is_external, `#season/${sid}`) : '#';
    const isExt = !!(teamObj && teamObj.is_external);
    const backBtnHtml = backOpts ? `<button class="modal-back-btn" id="modal-back-btn">&larr; ${esc(backOpts.label)}</button>` : '';

    const gameGoals = state.data.logs.goals.filter((x) => x.ts === ts && x.sid === sid && x.gid === gid && (!gt || x.gt === gt));
    const gamePens = state.data.logs.penalties.filter((x) => x.ts === ts && x.sid === sid && x.gid === gid && (!gt || x.gt === gt));

    const titleBase = g
      ? `<h3 class="modal-title">${esc(g.tn)} ${g.ha === 'H' ? 'vs.' : '@'} ${esc(g.opp)} (${esc(g.sc)})${g.gt === 'P' ? ' <span class="badge badge-gold">PO</span>' : ''}</h3>
         <p class="modal-sub">${esc(g.d)} ${esc(g.tm)} • ${esc(g.sl)} • ${esc(g.rk)}</p>`
      : `<h3 class="modal-title">Game Box Score</h3><p class="modal-sub">${esc(sid)} • Game #${gid}</p>`;

    showModal(titleBase, `${backBtnHtml}<div class="loading-box" style="padding:36px"><div class="spinner"></div><p>Loading official box score...</p></div>`);
    if (backOpts) {
      const bb = document.getElementById('modal-back-btn');
      if (bb) bb.addEventListener('click', backOpts.fn);
    }

    const sData = await loadSeasonBoxScores(teamObj, sid);
    const list = sData ? (gt === 'P' ? (sData.playoff_game_logs || []) : (sData.game_logs || [])) : [];
    const bs = list.find((x) => String(x.game_id) === String(gid));

    if (bs) {
      const renderRoster = (roster, teamTitle, isOurs) => `
        <div>
          <h4 style="margin:0 0 8px;color:${isOurs ? 'var(--cyan)' : 'var(--text)'}">${esc(teamTitle)} Roster</h4>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>#</th><th>Player</th><th class="num">G</th><th class="num">A</th><th class="num">Pts</th><th class="num">PIM</th></tr></thead>
              <tbody>
                ${roster.length ? roster.map((p) => {
                  const low = (p.player_name || '').toLowerCase();
                  const isLowell = low === 'lowell selorio';
                  const isBev = low === 'beverly tang';
                  const cls = isLowell ? 'highlight-row' : (isBev ? 'highlight-pink' : '');
                  return `<tr class="${cls}">
                    <td style="color:var(--text-muted)">${esc(p.jersey)}</td>
                    <td>${esc(p.player_name)}${isLowell ? ' <span class="badge badge-blue">YOU</span>' : (isBev ? ' <span class="badge badge-gold">BEV</span>' : '')}</td>
                    <td class="num">${p.g}</td><td class="num">${p.a}</td>
                    <td class="num"><strong>${p.pts}</strong></td><td class="num">${p.pim}</td>
                  </tr>`;
                }).join('') : '<tr><td colspan="6" style="color:var(--text-dim)">No roster recorded on game sheet.</td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
      `;

      const scoringAll = [
        ...(bs.home_scoring || []).map((s) => ({ ...s, team: bs.home_team, isOurs: bs.is_blue_devils_home })),
        ...(bs.away_scoring || []).map((s) => ({ ...s, team: bs.away_team, isOurs: !bs.is_blue_devils_home })),
      ].sort((a, b) => (String(a.period || '').localeCompare(String(b.period || '')) || String(b.time_remaining || '').localeCompare(String(a.time_remaining || ''))));

      const pensAll = [
        ...(bs.home_penalties || []).map((p) => ({ ...p, team: bs.home_team })),
        ...(bs.away_penalties || []).map((p) => ({ ...p, team: bs.away_team })),
      ];

      showModal(
        titleBase,
        `
          ${backBtnHtml}
          <div class="scoreboard">
            <div class="sb-team">
              <span class="sb-side">Home</span>
              <span class="sb-name ${bs.is_blue_devils_home ? 'bd' : ''}">${esc(bs.home_team)}</span>
              <span class="sb-goalie">G: ${esc(bs.home_goalie || '—')}</span>
            </div>
            <div>
              <div class="sb-score">${bs.home_score} – ${bs.away_score}</div>
              <div class="sb-meta">${esc(bs.status || 'Final')}${bs.ref1 ? ` • Ref: ${esc([bs.ref1, bs.ref2].filter(Boolean).join(', '))}` : ''}</div>
            </div>
            <div class="sb-team away">
              <span class="sb-side">Away</span>
              <span class="sb-name ${!bs.is_blue_devils_home ? 'bd' : ''}">${esc(bs.away_team)}</span>
              <span class="sb-goalie">G: ${esc(bs.away_goalie || '—')}</span>
            </div>
          </div>

          ${g ? `
            <div class="grid grid-4 mb-16">
              <div class="kpi-card"><div class="kpi-label">Lowell Goals</div><div class="kpi-value">${g.g}</div></div>
              <div class="kpi-card"><div class="kpi-label">Lowell Assists</div><div class="kpi-value">${g.a}</div></div>
              <div class="kpi-card green"><div class="kpi-label">Lowell Points</div><div class="kpi-value">${g.p}</div></div>
              <div class="kpi-card gold"><div class="kpi-label">PIM / Result</div><div class="kpi-value">${g.pim} • ${esc(g.res)}</div></div>
            </div>
          ` : ''}

          <div class="card mb-16" style="background:var(--bg-card)">
            <h4 style="margin:0 0 8px;color:var(--cyan)">Scoring Summary (${scoringAll.length} Goals)</h4>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>Per</th><th>Time</th><th>Team</th><th>Scorer</th><th>Assists</th></tr></thead>
                <tbody>
                  ${scoringAll.length ? scoringAll.map((s) => {
                    const isLowellEv = [s.scorer_name, s.assist1_name, s.assist2_name].some((n) => (n || '').toLowerCase() === 'lowell selorio');
                    const isBevEv = [s.scorer_name, s.assist1_name, s.assist2_name].some((n) => (n || '').toLowerCase() === 'beverly tang');
                    const cls = isLowellEv ? 'highlight-row' : (isBevEv ? 'highlight-pink' : '');
                    const asts = [s.assist1_name || (s.assist1_jersey ? `#${s.assist1_jersey}` : ''), s.assist2_name || (s.assist2_jersey ? `#${s.assist2_jersey}` : '')].filter(Boolean).join(', ');
                    return `<tr class="${cls}">
                      <td>${s.period ? `P${esc(s.period)}` : '—'}</td>
                      <td style="white-space:nowrap">${esc(s.time_remaining || '—')}</td>
                      <td>${esc(s.team)}</td>
                      <td><strong>${esc(s.scorer_name || `#${s.scorer_jersey}`)}</strong>${s.is_gwg ? ' <span class="badge badge-gold">GWG</span>' : ''}</td>
                      <td style="font-size:12px;color:var(--text-muted)">${esc(asts) || 'Unassisted'}</td>
                    </tr>`;
                  }).join('') : '<tr><td colspan="5" style="color:var(--text-dim)">No goals scored.</td></tr>'}
                </tbody>
              </table>
            </div>
          </div>

          <div class="grid grid-2 mb-16">
            ${renderRoster(bs.home_roster || [], bs.home_team, bs.is_blue_devils_home)}
            ${renderRoster(bs.away_roster || [], bs.away_team, !bs.is_blue_devils_home)}
          </div>

          ${pensAll.length ? `
            <div class="card mb-16" style="background:var(--bg-card)">
              <h4 style="margin:0 0 8px;color:var(--gold)">Penalties (${pensAll.length})</h4>
              <div class="table-wrap">
                <table class="data-table">
                  <thead><tr><th>Per</th><th>Time</th><th>Team</th><th>Player</th><th class="num">PIM</th><th>Infraction</th></tr></thead>
                  <tbody>
                    ${pensAll.map((p) => `
                      <tr class="${(p.player_name || '').toLowerCase() === 'lowell selorio' ? 'highlight-row' : ''}">
                        <td>${p.period ? `P${esc(p.period)}` : '—'}</td>
                        <td>${esc(p.time_remaining || '—')}</td>
                        <td>${esc(p.team)}</td>
                        <td>${esc(p.player_name || `#${p.player_jersey}`)}</td>
                        <td class="num">${p.pim}</td>
                        <td>${esc(p.infraction)}</td>
                      </tr>
                    `).join('')}
                  </tbody>
                </table>
              </div>
            </div>
          ` : ''}

          <div style="display:flex;justify-content:flex-end;margin-top:8px">
            <a class="back-hub-link" href="${esc(dashUrl)}" ${isExt ? 'target="_blank" rel="noopener noreferrer"' : ''}>Open Full ${esc(teamObj ? teamObj.display_name : '')} Season Dashboard ${isExt ? '↗' : '&rarr;'}</a>
          </div>
        `
      );
    } else {
      // Fallback when full external Blue Devils season JSON isn't reachable offline
      showModal(
        titleBase,
        `
          ${backBtnHtml}
          ${g ? `
            <div class="grid grid-4 mb-16">
              <div class="kpi-card"><div class="kpi-label">Goals</div><div class="kpi-value">${g.g}</div></div>
              <div class="kpi-card"><div class="kpi-label">Assists</div><div class="kpi-value">${g.a}</div></div>
              <div class="kpi-card green"><div class="kpi-label">Points</div><div class="kpi-value">${g.p}</div></div>
              <div class="kpi-card gold"><div class="kpi-label">PIM / Result</div><div class="kpi-value">${g.pim} • ${esc(g.res)}</div></div>
            </div>
            ${g.og ? `<p style="font-size:13px;color:var(--text-muted);margin:0 0 12px">Opposing Goalie: <strong style="color:var(--text)">${esc(g.og)}</strong></p>` : ''}
          ` : ''}
          ${gameGoals.length ? `
            <h4 style="margin:0 0 8px;color:#34d399">Lowell's Goals in This Game</h4>
            <div class="table-wrap mb-16">
              <table class="data-table">
                <thead><tr><th>Goal #</th><th>Per / Time</th><th>Assists</th></tr></thead>
                <tbody>
                  ${gameGoals.map((gl) => `<tr><td><strong>${esc(gl.n)}</strong></td><td>${gl.per ? `P${esc(gl.per)}` : '—'} ${esc(gl.tm)}</td><td>${[gl.a1, gl.a2].filter(Boolean).map(esc).join(', ') || 'Unassisted'}</td></tr>`).join('')}
                </tbody>
              </table>
            </div>
          ` : ''}
          ${gamePens.length ? `
            <h4 style="margin:0 0 8px;color:var(--gold)">Lowell's Penalties in This Game</h4>
            <div class="table-wrap mb-16">
              <table class="data-table">
                <thead><tr><th>Per / Time</th><th>Infraction</th><th class="num">PIM</th></tr></thead>
                <tbody>
                  ${gamePens.map((pn) => `<tr><td>${pn.per ? `P${esc(pn.per)}` : '—'} ${esc(pn.tm)}</td><td>${esc(pn.inf)}</td><td class="num">${pn.pim}</td></tr>`).join('')}
                </tbody>
              </table>
            </div>
          ` : ''}
          <div style="display:flex;justify-content:flex-end;margin-top:12px">
            <a class="back-hub-link" href="${esc(dashUrl)}" ${isExt ? 'target="_blank" rel="noopener noreferrer"' : ''}>Open Full ${esc(teamObj ? teamObj.display_name : '')} Season Dashboard ${isExt ? '↗' : '&rarr;'}</a>
          </div>
        `
      );
    }

    if (backOpts) {
      const bb = document.getElementById('modal-back-btn');
      if (bb) bb.addEventListener('click', backOpts.fn);
    }
  }

  // ---- Init ----
  async function init() {
    document.querySelectorAll('.nav-btn').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    document.getElementById('career-home').addEventListener('click', () => switchTab('overview'));
    document.getElementById('modal-close').addEventListener('click', closeModal);
    document.getElementById('modal-backdrop').addEventListener('click', (e) => {
      if (e.target.id === 'modal-backdrop') closeModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeModal();
    });
    window.addEventListener('hashchange', () => {
      const h = (window.location.hash || '#overview').replace(/^#/, '');
      switchTab(h);
    });

    try {
      const res = await fetch('data/career.json', { cache: 'no-cache' });
      if (!res.ok) throw new Error(`HTTP ${res.status} loading data/career.json`);
      state.data = await res.json();
      document.getElementById('loading-state').classList.add('hidden');
      renderHeaderMeta();
      const h = (window.location.hash || '#overview').replace(/^#/, '');
      switchTab(h);
    } catch (err) {
      document.getElementById('loading-state').innerHTML = `
        <p style="color:#f87171"><strong>Could not load career dashboard data.</strong></p>
        <p style="font-size:12px">Serve <code>docs/</code> via <code>python3 -m http.server 8000 --directory docs</code>.</p>
        <pre style="font-size:11px;color:#8ea3c7">${esc(err.message)}</pre>
      `;
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
