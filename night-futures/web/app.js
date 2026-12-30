// 화면 스크립트: data/latest.json, data/series.json을 5초마다 읽어 그립니다.
// 서버 데이터가 없으면(미리보기 등) 샘플 모드로 움직입니다.
{
const UP = '#FF4D57', DN = '#3D8BFF', EST = '#FFB020', OPENC = '#C9D1DD';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, dp) => Number(v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
const sign = (v, dp = 2) => (v >= 0 ? '+' : '') + Number(v).toFixed(dp);
const GROUP_TABS = [['전체', '전체'], ['지수·선물', '지수'], ['환율·금리', '환율'], ['원자재', '원자재'], ['코인', '코인']];

let D = null;            // latest.json
let points = [];         // [[분, 값], ...]
let demo = false;
let tab = '전체';
const spark = {};        // 심볼별 최근 가격 기록 (미니 차트)
const prevPx = {};       // 깜빡임용 직전 가격

// ---------------------------------------------------------------- 데이터 읽기
async function load() {
  try {
    const [a, b] = await Promise.all([
      fetch('data/latest.json?t=' + Date.now(), { cache: 'no-store' }),
      fetch('data/series.json?t=' + Date.now(), { cache: 'no-store' })
    ]);
    if (!a.ok || !b.ok) throw new Error('no data');
    D = await a.json();
    points = (await b.json()).points || [];
    demo = false;
  } catch (e) {
    if (!demo) startDemo();
    demoTick();
  }
  for (const w of D.watchlist || []) {
    const s = spark[w.symbol] || (spark[w.symbol] = []);
    if (s[s.length - 1] !== w.price) s.push(w.price);
    if (s.length > 40) s.shift();
  }
  drawAll();
}

// ---------------------------------------------------------------- 샘플 모드
function startDemo() {
  demo = true;
  const base = { K200F: 765.45, NQ: 25730, ES: 6890, EWY: 119.3, VIX: 18.4, USDKRW: 1339.7, DXY: 98.3, US10Y: 4.21, CL: 76.1, GC: 3703, NG: 3.84, BTC: 44930, ETH: 2457 };
  const wl = [['지수·선물','K200F','코스피200 선물(추정)',2],['지수·선물','NQ','나스닥100 선물',1],['지수·선물','ES','S&P500 선물',2],['지수·선물','EWY','EWY',2],['지수·선물','VIX','VIX',2],['환율·금리','USDKRW','원/달러',2],['환율·금리','DXY','달러인덱스',2],['환율·금리','US10Y','미국 10년물',3],['원자재','CL','WTI 원유',2],['원자재','GC','금',1],['원자재','NG','천연가스',3],['코인','BTC','비트코인',1],['코인','ETH','이더리움',1]];
  let v = 765.4; points = [];
  for (let i = 0; i < 240; i++) { v += (Math.random() - 0.45) * 0.6; points.push([i, v]); }
  const rv = 22.9, sd = 765.4 * rv / 100 / Math.sqrt(252), k = [1, 2, 3.65];
  D = {
    demo: true, open: 765.4, base_close: 765.45, status: 'demo', source: 'sample',
    targets: [...k.map((m, i) => ({ name: `상승 ${i + 1}차`, side: 'up', value: 765.4 + m * sd })).reverse(), { name: '시가', side: 'open', value: 765.4 }, ...k.map((m, i) => ({ name: `하락 ${i + 1}차`, side: 'down', value: 765.4 - m * sd }))],
    watchlist: wl.map(([group, symbol, name, dp]) => ({ group, symbol, name, dp, price: base[symbol], pct: 0, _b: base[symbol] })),
    weights: [['NQ', '나스닥100 선물', 0.48], ['ES', 'S&P500 선물', 0.30], ['USDKRW', '원/달러 환율', -0.12], ['EWY', 'EWY', 0.34]],
    checks: [{ level: 'info', msg: '서버 데이터가 없어 샘플 화면을 보여주는 중' }]
  };
  for (const w of D.watchlist) { const s = spark[w.symbol] = []; let x = 0; for (let i = 0; i < 30; i++) { x += Math.random() - 0.5; s.push(w._b * (1 + x / 400)); } }
}
function demoTick() {
  if (points.length >= 720) points = [[0, 765.4]];
  const [m, v] = points[points.length - 1];
  points.push([m + 1, v + (Math.random() - 0.46) * 0.6]);
  const last = points[points.length - 1][1];
  for (const w of D.watchlist) {
    if (w.symbol === 'K200F') w.price = last;
    else if (Math.random() < 0.35) w.price *= 1 + (Math.random() - 0.5) * 0.0012;
    w.pct = (w.price / (w.symbol === 'K200F' ? 765.45 : w._b) - 1) * 100;
  }
  D.estimate = last;
  D.minute = m + 1;
  D.high = Math.max(...points.map((p) => p[1])); D.low = Math.min(...points.map((p) => p[1]));
  const sum = D.weights.reduce((a, w) => a + w[2], 0);
  D.contrib = D.weights.map(([symbol, name, weight]) => ({ symbol, name, weight, points: (last - 765.45) * weight / sum }));
  const mm = 18 * 60 + m + 1;
  D.updated_at = 'T' + String(Math.floor(mm / 60) % 24).padStart(2, '0') + ':' + String(mm % 60).padStart(2, '0');
}

// ---------------------------------------------------------------- 그리기
const sideColor = (s) => (s === 'up' ? UP : s === 'down' ? DN : OPENC);

function drawTabs() {
  $('tabs').innerHTML = GROUP_TABS.map(([k, l]) => `<button type="button" data-k="${k}" class="${tab === k ? 'on' : ''}" aria-pressed="${tab === k}">${l}</button>`).join('');
}
$('tabs').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; tab = b.dataset.k; drawTabs(); drawQuotes(); });

function drawQuotes() {
  const wl = D.watchlist || [];
  const groups = [...new Set(wl.map((w) => w.group))].filter((g) => tab === '전체' || tab === g);
  $('quotes').innerHTML = groups.map((g) => `<div class="gt">${esc(g)}</div>` + wl.filter((w) => w.group === g).map((w) => {
    const c = w.pct >= 0 ? UP : DN, s = spark[w.symbol] || [w.price];
    const mn = Math.min(...s), rg = (Math.max(...s) - mn) || 1, n = Math.max(s.length - 1, 1);
    const d = s.map((v, i) => (i ? 'L' : 'M') + (i * 56 / n).toFixed(1) + ' ' + (20 - (v - mn) / rg * 18).toFixed(1)).join(' ');
    const pv = prevPx[w.symbol]; prevPx[w.symbol] = w.price;
    const fl = pv !== undefined && pv !== w.price ? (w.price > pv ? ' fu' : ' fd') : '';
    return `<div class="q${w.symbol === 'K200F' ? ' me' : ''}${fl}"><span style="display:flex;flex-direction:column"><span class="n">${esc(w.name)}</span><span class="c num">${esc(w.symbol)}</span></span>
      <svg viewBox="0 0 56 22" width="56" height="22" aria-hidden="true"><path d="${d}" fill="none" stroke="${c}" stroke-width="1.3" stroke-linejoin="round"/></svg>
      <span class="r"><span class="p num">${fmt(w.price, w.dp ?? 2)}</span><span class="g num" style="color:${c}">${sign(w.pct)}%</span></span></div>`;
  }).join('')).join('');
}

function drawChart() {
  const el = $('chart'), H = el.clientHeight;
  const open = D.open ?? D.base_close ?? (points[0] && points[0][1]);
  if (!points.length || open == null) { el.innerHTML = '<div style="inset:0;display:flex;align-items:center;justify-content:center;color:#8893A3">야간장 데이터가 아직 없습니다</div>'; return; }
  const vals = points.map((p) => p[1]);
  const mn = Math.min(open, ...vals), mx = Math.max(open, ...vals);
  const pad = Math.max((mx - mn) * 0.12, 0.5), LO = mn - pad, HI = mx + pad;
  const y = (v) => (HI - v) / (HI - LO) * H;
  const [lm, last] = points[points.length - 1];
  let h = '';
  for (let i = 1; i < 12; i++) h += `<div style="top:0;bottom:0;left:${i / 12 * 100}%;border-left:1px solid #1C232E"></div>`;
  for (let v = Math.ceil(LO); v <= HI; v += 1) h += `<div style="left:0;right:0;top:${y(v)}px;border-top:1px solid #1C232E"><span class="num" style="position:absolute;left:calc(100% + 10px);top:-8px;font-size:12px;color:#8893A3;white-space:nowrap">${v.toFixed(2)}</span></div>`;
  for (const t of D.targets || []) {
    if (t.value < LO || t.value > HI) continue;
    const c = sideColor(t.side);
    h += `<div style="left:0;right:0;top:${y(t.value)}px;border-top:1.5px ${t.side === 'open' ? 'solid' : 'dashed'} ${c}"><span class="num" style="position:absolute;left:8px;top:-11px;font-size:12px;font-weight:600;color:${c};background:#12171F;padding:1px 6px;border-radius:4px">${esc(t.name)} ${Number(t.value).toFixed(2)}</span></div>`;
  }
  const line = points.map(([m, v], i) => (i ? 'L' : 'M') + m + ' ' + y(v).toFixed(1)).join(' ');
  h += `<svg viewBox="0 0 720 ${H}" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;overflow:visible" aria-hidden="true">
    <defs><linearGradient id="fg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${EST}" stop-opacity=".22"/><stop offset="1" stop-color="${EST}" stop-opacity="0"/></linearGradient></defs>
    <path d="${line} L${lm} ${H} L${points[0][0]} ${H} Z" fill="url(#fg)"/>
    <path d="${line}" fill="none" stroke="${EST}" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>`;
  h += `<div style="left:0;right:0;top:${y(last)}px;border-top:1px dotted rgba(255,176,32,.6)"></div>`;
  h += `<div style="width:9px;height:9px;border-radius:50%;background:${EST};box-shadow:0 0 0 5px rgba(255,176,32,.22);left:calc(${lm / 720 * 100}% - 4.5px);top:${y(last) - 4.5}px"></div>`;
  h += `<div class="num" style="left:calc(100% + 4px);top:${y(last) - 12}px;height:24px;line-height:24px;padding:0 8px;border-radius:6px;background:${EST};color:#0B0E13;font-size:12px;font-weight:700;z-index:2">${last.toFixed(2)}</div>`;
  el.innerHTML = h;
}

function drawXAxis() {
  let h = '';
  for (let i = 0; i <= 12; i++) {
    const tx = i === 0 ? '0' : i === 12 ? '-100%' : '-50%';
    h += `<span style="left:${i / 12 * 100}%;transform:translateX(${tx})">${String((18 + i) % 24).padStart(2, '0')}:00</span>`;
  }
  $('xax').innerHTML = h;
}

const BADGE = {
  ok: ['실시간', '#3DDC97', 'rgba(61,220,151,.12)'],
  hold: ['검증 대기', EST, 'rgba(255,176,32,.12)'],
  error: ['검증 실패 · 직전 값 표시', UP, 'rgba(255,77,87,.12)'],
  demo: ['샘플', '#A9B6C8', 'rgba(169,182,200,.12)'],
  closed: ['장 마감', '#A9B6C8', 'rgba(169,182,200,.12)']
};

async function loadAccuracy() {
  try {
    const r = await fetch('data/accuracy.json?t=' + Date.now(), { cache: 'no-store' });
    if (!r.ok) return;
    const j = await r.json();
    $('sErr').textContent = j.ready ? `±${j.mae}%p · 방향 ${j.hit_rate}%` : `집계 중 (${j.n}/${j.min_n}일)`;
    $('sErr').title = `최근 ${j.n}거래일 실제 시가 갭과 비교한 평균 절대오차와 방향 적중률`;
  } catch (e) { /* 파일이 없으면 '집계 중' 유지 */ }
}
loadAccuracy(); setInterval(loadAccuracy, 600000);

function drawNumbers() {
  const open = D.open ?? D.base_close;
  const last = D.estimate ?? (points.length ? points[points.length - 1][1] : null);
  const st = D.demo ? 'demo' : (D.in_night === false && D.status !== 'error') ? 'closed' : (D.status || 'hold');
  const [bt, bc, bb] = BADGE[st] || BADGE.hold;
  $('badge').innerHTML = `<i style="background:${bc}"></i>${bt}`; $('badge').style.color = bc; $('badge').style.background = bb;
  $('srcnote').textContent = D.demo ? '샘플 데이터' : `데이터: ${D.source}`;
  $('upd').textContent = (D.updated_at || '').slice(11, 16);
  if (last == null || open == null) return;
  const d = last - open, c = d >= 0 ? UP : DN;
  $('price').textContent = Number(last).toFixed(2); $('price').style.color = c;
  const chg = $('chg');
  chg.textContent = `${d >= 0 ? '▲' : '▼'} ${Math.abs(d).toFixed(2)}  ${sign(d / open * 100)}%`;
  chg.style.color = c; chg.style.background = d >= 0 ? 'rgba(255,77,87,.12)' : 'rgba(61,139,255,.12)';
  $('sOpen').textContent = Number(open).toFixed(2);
  $('sHi').textContent = D.high != null ? Number(D.high).toFixed(2) : '—';
  $('sLo').textContent = D.low != null ? Number(D.low).toFixed(2) : '—';
  $('targets').innerHTML = (D.targets || []).map((t) => { const c2 = sideColor(t.side); return `<div class="li"><span style="color:${c2}">${esc(t.name)}</span><span style="display:flex;gap:12px;align-items:baseline"><span class="num" style="color:${c2}">${Number(t.value).toFixed(2)}</span><span class="num gap">${sign(t.value - last)}</span></span></div>`; }).join('') || '<div class="li" style="color:#8893A3">목표가 계산 전</div>';
  const cb = D.contrib || [], tot = cb.reduce((a, x) => a + Math.abs(x.weight), 0) || 1;
  $('contrib').innerHTML = cb.map((x) => { const cc = x.points >= 0 ? UP : DN; return `<div class="li" style="padding-bottom:6px"><span style="color:#C9D1DD">${esc(x.name)}</span><span class="num" style="color:${cc}">${sign(x.points)}</span></div><div class="bar"><i style="width:${Math.abs(x.weight) / tot * 100}%;background:${cc}"></i></div>`; }).join('');
  const ICON = { ok: ['✓', '#3DDC97'], info: ['·', '#8893A3'], warn: ['!', EST], error: ['✕', UP] };
  $('checks').innerHTML = (D.checks || []).map((k) => { const [ic, col] = ICON[k.level] || ICON.info; return `<div style="display:flex;gap:8px;padding:5px 0;border-top:1px solid #1A202A"><b style="color:${col};width:12px;flex:none">${ic}</b><span style="color:#C9D1DD">${esc(k.msg)}</span></div>`; }).join('');
}

function drawClocks() {
  const t = (z) => new Date().toLocaleTimeString('en-GB', { timeZone: z, hour12: false });
  $('clocks').innerHTML = [['서울', 'Asia/Seoul'], ['뉴욕', 'America/New_York'], ['런던', 'Europe/London']].map(([c, z]) => `<span>${c}<b class="num">${t(z)}</b></span>`).join('');
}

function drawAll() { drawChart(); drawNumbers(); drawQuotes(); }

// ---------------------------------------------------------------- 관리자 갱신 버튼
if (new URLSearchParams(location.search).get('admin') === '1') {
  $('admin').hidden = false;
  try { $('tok').value = sessionStorage.getItem('tok') || ''; } catch (e) {}
  $('refreshBtn').addEventListener('click', async () => {
    const btn = $('refreshBtn'), msg = $('adminMsg');
    btn.disabled = true; msg.textContent = '갱신 중… (수집 → 검증 → 계산)';
    try { sessionStorage.setItem('tok', $('tok').value); } catch (e) {}
    try {
      const r = await fetch('api/refresh', { method: 'POST', headers: { 'X-Admin-Token': $('tok').value } });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      const bad = (j.checks || []).filter((c) => c.level === 'error' || c.level === 'warn').length;
      msg.textContent = `완료: 상태 ${j.status} · 경고/오류 ${bad}건`;
      await load();
    } catch (e) {
      msg.textContent = '실패: ' + e.message;
    } finally { btn.disabled = false; }
  });
}

drawTabs(); drawXAxis(); drawClocks();
const poll = async () => { await load(); setTimeout(poll, demo ? 1000 : 5000); };
poll();
setInterval(drawClocks, 1000);
const ro = new ResizeObserver(drawChart); ro.observe($('chart'));
}
